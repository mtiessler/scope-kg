import logging
import os
import glob
import json
from pathlib import Path
import numpy as np
from opensearchpy import OpenSearch, helpers
from bertopic import BERTopic
from sklearn.feature_extraction.text import CountVectorizer
import csv
from collections import defaultdict
from config_loader import apply_clustering_config, resolve_merged_root
from id_alignment import align_topic_ids

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# --- CONFIGURATION ---
apply_clustering_config(override=True)

OPENSEARCH_HOST = os.getenv("CLUSTERING_OPENSEARCH_HOST", "localhost")
OPENSEARCH_PORT = int(os.getenv("CLUSTERING_OPENSEARCH_PORT", "9200"))
INDEX_NAME = os.getenv("CLUSTERING_INDEX_NAME", "tuwien_index")
SAMPLE_DOCS = int(os.getenv("CLUSTERING_SAMPLE_DOCS", "0"))
EMBED_SOURCE = os.getenv("CLUSTERING_EMBED_SOURCE", "opensearch").strip().lower()
EMBED_FALLBACK = os.getenv("CLUSTERING_EMBED_FALLBACK", "1").strip() == "1"
_results_env = os.getenv("CLUSTERING_RESULTS_DIR", "").strip()
RESULTS_DIR = Path(_results_env).expanduser() if _results_env else (Path(__file__).resolve().parents[1] / "data" / "clustering_results")
if not RESULTS_DIR.is_absolute():
    RESULTS_DIR = (Path(__file__).resolve().parents[1] / RESULTS_DIR).resolve()
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

RESULTS_CSV_FILE = str(RESULTS_DIR / "topic_results.csv")
TOPIC_SUMMARY_CSV_FILE = str(RESULTS_DIR / "topic_summary_by_title.csv")

_bulk_env = os.getenv("CLUSTERING_BULK_OUTPUT", "").strip()
_default_bulk = RESULTS_DIR / "bulk_data.json"
if _bulk_env:
    BULK_DATA_FILE = Path(_bulk_env).expanduser()
    if not BULK_DATA_FILE.is_absolute():
        BULK_DATA_FILE = (Path(__file__).resolve().parents[1] / BULK_DATA_FILE).resolve()
else:
    BULK_DATA_FILE = _default_bulk

LOCAL_EMBED_MODEL = os.getenv("CLUSTERING_LOCAL_EMBED_MODEL", "all-MiniLM-L6-v2")
LOCAL_EMBED_BATCH = int(os.getenv("CLUSTERING_LOCAL_EMBED_BATCH", "64"))
LOCAL_EMBED_DEVICE = os.getenv("CLUSTERING_LOCAL_EMBED_DEVICE", "").strip()

_output_env = os.getenv("CLUSTERING_OUTPUT_ROOT", "").strip()
OUTPUT_ROOT = Path(_output_env).expanduser() if _output_env else RESULTS_DIR
if not OUTPUT_ROOT.is_absolute():
    OUTPUT_ROOT = (Path(__file__).resolve().parents[1] / OUTPUT_ROOT).resolve()

NODES_DIR = OUTPUT_ROOT / "nodes"
RELS_DIR = OUTPUT_ROOT / "relationships"
NODES_DIR.mkdir(parents=True, exist_ok=True)
RELS_DIR.mkdir(parents=True, exist_ok=True)
MERGED_ROOT = resolve_merged_root()
MERGED_NODES_DIR = MERGED_ROOT / "nodes"
MERGED_RELS_DIR = MERGED_ROOT / "relationships"


def _next_prefix(dir_path, suffix, start, extra_dirs=None):
    search_dirs = [Path(dir_path)]
    for extra in extra_dirs or []:
        if extra:
            search_dirs.append(Path(extra))
    prefixes = []
    for d in search_dirs:
        pattern = str(Path(d) / f"*_{suffix}.csv")
        for f in glob.glob(pattern):
            base = os.path.basename(f)
            if len(base) >= 4 and base[:3].isdigit() and base[3] == "_":
                prefixes.append(int(base[:3]))
    if prefixes:
        return max(max(prefixes) + 1, start)
    return start


def _node_path(label, idx):
    return str(Path(NODES_DIR) / f"{idx:03d}_{label}_nodes.csv")


def _rel_path(rel_label, idx):
    return str(Path(RELS_DIR) / f"{idx:03d}_{rel_label}_relationships.csv")

MIN_TOPIC_SIZE = 10
N_GRAM_RANGE = (1, 2)


def _load_documents_from_bulk(bulk_path, sample_docs):
    documents = []
    if not bulk_path.exists():
        logger.error(f"Bulk data file not found: {bulk_path}")
        return documents

    expect_source = False
    with open(bulk_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue

            if isinstance(obj, dict) and "index" in obj:
                expect_source = True
                continue

            if expect_source and isinstance(obj, dict):
                documents.append({
                    "doc_id": obj.get("doc_id"),
                    "entity_type": obj.get("entity_type"),
                    "title": obj.get("title", "Untitled"),
                    "text_to_embed": obj.get("text_to_embed", ""),
                })
                expect_source = False
            elif isinstance(obj, dict) and "text_to_embed" in obj:
                documents.append({
                    "doc_id": obj.get("doc_id"),
                    "entity_type": obj.get("entity_type"),
                    "title": obj.get("title", "Untitled"),
                    "text_to_embed": obj.get("text_to_embed", ""),
                })

            if sample_docs > 0 and len(documents) >= sample_docs:
                logger.info(f"Sample limit reached while loading bulk data: {sample_docs}")
                break

    return documents


def _embed_locally(texts):
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as e:
        logger.error(f"Local embedding requested but sentence-transformers is not available: {e}")
        return None

    device = LOCAL_EMBED_DEVICE or None
    logger.info(f"Embedding locally with {LOCAL_EMBED_MODEL} (batch={LOCAL_EMBED_BATCH})")
    model = SentenceTransformer(LOCAL_EMBED_MODEL, device=device)
    vectors = model.encode(
        texts,
        batch_size=LOCAL_EMBED_BATCH,
        show_progress_bar=True,
        normalize_embeddings=False,
    )
    return np.array(vectors)


def run_training_workflow():
    logger.info("=" * 70)
    logger.info("BERTOPIC CLUSTERING WORKFLOW")
    logger.info("=" * 70)

    documents = []
    vectors = []
    texts = []
    use_opensearch = EMBED_SOURCE != "local"

    if use_opensearch:
        logger.info("Fetching documents from OpenSearch (this may take a few minutes for large datasets)")
        # Increased timeout and retries for large dataset
        client = OpenSearch(
            [{'host': OPENSEARCH_HOST, 'port': OPENSEARCH_PORT, 'scheme': 'http'}],
            timeout=120,
            max_retries=3,
            retry_on_timeout=True
        )
        try:
            query = {
                "query": {"exists": {"field": "embedding"}},
                "_source": ["embedding", "doc_id", "entity_type", "title", "text_to_embed"]
            }

            doc_count = 0
            for doc in helpers.scan(client, index=INDEX_NAME, query=query, request_timeout=120):
                vectors.append(doc['_source']['embedding'])
                texts.append(doc['_source']['text_to_embed'])
                documents.append(doc['_source'])

                doc_count += 1
                if doc_count % 5000 == 0:
                    logger.info(f"  Fetched {doc_count} documents...")
                if SAMPLE_DOCS > 0 and doc_count >= SAMPLE_DOCS:
                    logger.info(f"Sample limit reached while fetching embeddings: {SAMPLE_DOCS}")
                    break

            logger.info(f"Fetched {len(vectors)} documents with embeddings")
        except Exception as e:
            logger.error(f"Error fetching data from OpenSearch: {e}")
            if EMBED_FALLBACK:
                logger.warning("Falling back to local embeddings from bulk data.")
                use_opensearch = False
            else:
                return

    if not use_opensearch:
        documents = _load_documents_from_bulk(BULK_DATA_FILE, SAMPLE_DOCS)
        if not documents:
            logger.error("No documents found in bulk data")
            return
        texts = [doc.get("text_to_embed", "") for doc in documents]
        vectors = _embed_locally(texts)
        if vectors is None or len(vectors) == 0:
            logger.error("Local embedding failed; no vectors generated")
            return

    X = np.array(vectors)

    logger.info("Training BERTopic model")
    logger.info(f"  Min topic size: {MIN_TOPIC_SIZE}")
    logger.info(f"  N-gram range: {N_GRAM_RANGE}")

    vectorizer_model = CountVectorizer(ngram_range=N_GRAM_RANGE, stop_words='english')

    topic_model = BERTopic(
        embedding_model=None,
        vectorizer_model=vectorizer_model,
        min_topic_size=MIN_TOPIC_SIZE,
        nr_topics="auto",
        calculate_probabilities=False,
        verbose=False
    )

    topics, probs = topic_model.fit_transform(texts, embeddings=X)

    logger.info(f"BERTopic training complete")
    logger.info(f"Found {len(set(topics))} topics (including outliers)")

    topic_info = topic_model.get_topic_info()
    logger.info("Topic distribution (top 20):")
    for _, row in topic_info[['Topic', 'Count', 'Name']].head(20).iterrows():
        logger.info(f"  Topic {row['Topic']}: {row['Count']} docs - {row['Name']}")

    all_topic_ids = {int(t) for t in topics}

    topic_id_map = align_topic_ids(sorted(all_topic_ids), RESULTS_DIR)
    aligned_to_legacy = {int(v): int(k) for k, v in topic_id_map.items()}

    for i, doc_data in enumerate(documents):
        legacy_topic_id = int(topics[i])
        aligned_topic_id = topic_id_map.get(str(legacy_topic_id), legacy_topic_id)
        doc_data['topic_id'] = aligned_topic_id
        doc_data['legacy_topic_id'] = legacy_topic_id

    logger.info(f"Exporting results to {RESULTS_CSV_FILE}")
    try:
        with open(RESULTS_CSV_FILE, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["doc_id", "entity_type", "title", "topic_id", "legacy_topic_id"])

            for doc_data in documents:
                writer.writerow([
                    doc_data.get('doc_id'),
                    doc_data.get('entity_type'),
                    doc_data.get('title'),
                    doc_data.get('topic_id'),
                    doc_data.get('legacy_topic_id')
                ])

        logger.info(f"Exported {len(documents)} results")
    except Exception as e:
        logger.error(f"Error exporting results: {e}")
        return

    logger.info(f"Creating topic summary: {TOPIC_SUMMARY_CSV_FILE}")

    topics_dict = defaultdict(list)
    for doc in documents:
        title = doc.get('title') or "Untitled"
        topics_dict[doc['topic_id']].append(title)

    try:
        with open(TOPIC_SUMMARY_CSV_FILE, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["topic_id", "legacy_topic_id", "topic_label", "count", "titles"])

            for topic_id in sorted(topics_dict.keys()):
                legacy_id = aligned_to_legacy.get(topic_id, topic_id)
                topic_label = topic_model.get_topic(legacy_id)
                if topic_label:
                    top_words = [word for word, _ in topic_label[:3]]
                    label = "_".join(top_words)
                else:
                    label = "outlier" if legacy_id == -1 else f"topic_{topic_id}"

                all_titles = "; ".join(topics_dict[topic_id])
                writer.writerow([topic_id, legacy_id, label, len(topics_dict[topic_id]), all_titles])

        logger.info(f"Exported {len(topics_dict)} topic summaries")
    except Exception as e:
        logger.error(f"Error exporting topic summary: {e}")
        return

    logger.info("Generating Neo4j import files")
    node_idx = _next_prefix(NODES_DIR, "nodes", 0, extra_dirs=[MERGED_NODES_DIR])
    rel_idx = _next_prefix(RELS_DIR, "relationships", 100, extra_dirs=[MERGED_RELS_DIR])

    topic_nodes_path = _node_path("Topic", node_idx)
    pub_rel_path = _rel_path("publication_has_topic", rel_idx)
    proj_rel_path = _rel_path("project_has_topic", rel_idx + 1)

    logger.info(f"  Topic nodes -> {topic_nodes_path}")
    logger.info(f"  Publication relationships -> {pub_rel_path}")
    logger.info(f"  Project relationships -> {proj_rel_path}")

    try:
        with open(topic_nodes_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['id', 'label', 'count', 'legacy_topic_id'])

            for topic_id in sorted(list(aligned_to_legacy.keys())):
                legacy_id = aligned_to_legacy.get(topic_id, topic_id)
                topic_label = topic_model.get_topic(legacy_id)
                if topic_label:
                    top_words = [word for word, _ in topic_label[:3]]
                    label = "_".join(top_words)
                else:
                    label = "outlier" if legacy_id == -1 else f"topic_{topic_id}"

                count = len([d for d in documents if d['topic_id'] == topic_id])
                writer.writerow([topic_id, label, count, legacy_id])

        logger.info(f"Created {topic_nodes_path} with {len(all_topic_ids)} nodes")
    except Exception as e:
        logger.error(f"Error creating topic nodes: {e}")
        return

    try:
        pub_rows = []
        proj_rows = []

        for doc in documents:
            start_id = doc.get('doc_id')
            end_id = doc.get('topic_id')

            if doc.get('entity_type') == 'publication':
                pub_rows.append([start_id, end_id, 'has_topic'])
            elif doc.get('entity_type') == 'project':
                proj_rows.append([start_id, end_id, 'has_topic'])

        if pub_rows:
            with open(pub_rel_path, 'w', newline='', encoding='utf-8') as pub_f:
                pub_writer = csv.writer(pub_f)
                pub_writer.writerow(['start_id', 'end_id', 'type'])
                pub_writer.writerows(pub_rows)
            logger.info(f"Created {pub_rel_path} with {len(pub_rows)} relationships")
        else:
            if Path(pub_rel_path).exists():
                Path(pub_rel_path).unlink()
            logger.info("No publication relationships to write; skipped file creation.")

        if proj_rows:
            with open(proj_rel_path, 'w', newline='', encoding='utf-8') as proj_f:
                proj_writer = csv.writer(proj_f)
                proj_writer.writerow(['start_id', 'end_id', 'type'])
                proj_writer.writerows(proj_rows)
            logger.info(f"Created {proj_rel_path} with {len(proj_rows)} relationships")
        else:
            if Path(proj_rel_path).exists():
                Path(proj_rel_path).unlink()
            logger.info("No project relationships to write; skipped file creation.")
    except Exception as e:
        logger.error(f"Error creating relationship files: {e}")
        return

    logger.info("Saving BERTopic model")
    try:
        model_dir = RESULTS_DIR / "bertopic_model"
        topic_model.save(str(model_dir))
        logger.info(f"BERTopic model saved to {model_dir}/")
    except Exception as e:
        logger.warning(f"Could not save BERTopic model: {e}")

    logger.info("=" * 70)
    logger.info("BERTOPIC WORKFLOW COMPLETE")
    logger.info("=" * 70)


if __name__ == "__main__":
    run_training_workflow()
