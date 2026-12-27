import csv
import difflib
import glob
import json
import logging
import os
import re
import time
from collections import defaultdict
from pathlib import Path
import requests
from opensearchpy import OpenSearch, helpers
from openalex_taxonomy import load_openalex_taxonomy, get_default_categories
from config_loader import apply_clustering_config, resolve_merged_root
from id_alignment import align_openalex_ids

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# --- CONFIGURATION ---
apply_clustering_config(override=True)

OLLAMA_URL = os.getenv("CLUSTERING_OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("CLUSTERING_CLASSIFY_MODEL", "llama3.2:3b")
OLLAMA_API = os.getenv("CLUSTERING_OLLAMA_API", "").strip().lower()

OPENSEARCH_HOST = os.getenv("CLUSTERING_OPENSEARCH_HOST", "localhost")
OPENSEARCH_PORT = int(os.getenv("CLUSTERING_OPENSEARCH_PORT", "9200"))
INDEX_NAME = os.getenv("CLUSTERING_INDEX_NAME", "tuwien_index")
SAMPLE_DOCS = int(os.getenv("CLUSTERING_SAMPLE_DOCS", "0"))
CLASSIFY_SOURCE = os.getenv("CLUSTERING_CLASSIFY_SOURCE", "opensearch").strip().lower()
CLASSIFY_FALLBACK = os.getenv("CLUSTERING_CLASSIFY_FALLBACK", "1").strip() == "1"

_results_env = os.getenv("CLUSTERING_RESULTS_DIR", "").strip()
RESULTS_DIR = Path(_results_env).expanduser() if _results_env else (Path(__file__).resolve().parents[1] / "data" / "clustering_results")
if not RESULTS_DIR.is_absolute():
    RESULTS_DIR = (Path(__file__).resolve().parents[1] / RESULTS_DIR).resolve()
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_CLASSIFICATION = str(RESULTS_DIR / "openalex_classification_results.csv")

_bulk_env = os.getenv("CLUSTERING_BULK_OUTPUT", "").strip()
_default_bulk = RESULTS_DIR / "bulk_data.json"
if _bulk_env:
    BULK_DATA_FILE = Path(_bulk_env).expanduser()
    if not BULK_DATA_FILE.is_absolute():
        BULK_DATA_FILE = (Path(__file__).resolve().parents[1] / BULK_DATA_FILE).resolve()
else:
    BULK_DATA_FILE = _default_bulk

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

DEFAULT_BATCH = "100"
BATCH_SIZE = int(os.getenv("CLUSTERING_CLASSIFY_BATCH", DEFAULT_BATCH))
TEXT_TRIM = int(os.getenv("CLUSTERING_CLASSIFY_TEXT_TRIM", "400"))
NUM_PREDICT = int(os.getenv("CLUSTERING_CLASSIFY_NUM_PREDICT", "300"))
SLEEP_BETWEEN_BATCHES = float(os.getenv("CLUSTERING_CLASSIFY_SLEEP", "0"))
LOG_RAW_RESPONSE = os.getenv("CLUSTERING_CLASSIFY_LOG_RAW", "0").strip() == "1"
LOG_BATCH_TOP = int(os.getenv("CLUSTERING_CLASSIFY_LOG_TOP", "3"))
LOG_BATCH_SAMPLE = int(os.getenv("CLUSTERING_CLASSIFY_LOG_SAMPLE", "5"))
MIN_BATCH = int(os.getenv("CLUSTERING_CLASSIFY_MIN_BATCH", "5"))
RETRY_PARTIAL = os.getenv("CLUSTERING_CLASSIFY_RETRY_PARTIAL", "1").strip() == "1"


def load_categories():
    """Load OpenAlex categories from file or use defaults."""
    categories, _ = load_openalex_taxonomy()
    if not categories:
        logger.info("Using default OpenAlex categories")
        categories = get_default_categories()
    return categories


def ensure_model_available():
    """Ensure the requested Ollama model exists locally."""
    try:
        resp = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5)
        resp.raise_for_status()
        data = resp.json()
        models = data.get("models", []) if isinstance(data, dict) else []
        names = {m.get("name") or m.get("model") for m in models if isinstance(m, dict)}
        if OLLAMA_MODEL not in names:
            logger.error(f"Ollama model not found: {OLLAMA_MODEL}. Run: ollama pull {OLLAMA_MODEL}")
            return False
        return True
    except Exception as e:
        logger.error(f"Cannot connect to Ollama: {e}")
        return False


def _post_json(url, payload, timeout):
    response = requests.post(url, json=payload, timeout=timeout)
    if response.status_code == 404:
        return None, "not_found"
    response.raise_for_status()
    return response.json(), None


def _call_ollama_generate(prompt):
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": NUM_PREDICT},
    }
    data, err = _post_json(f"{OLLAMA_URL}/api/generate", payload, timeout=180)
    if err:
        return None, err
    return (data or {}).get("response", "").strip(), None


def _call_ollama_chat(prompt):
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": NUM_PREDICT},
    }
    data, err = _post_json(f"{OLLAMA_URL}/api/chat", payload, timeout=180)
    if err:
        return None, err
    message = (data or {}).get("message") or {}
    return (message.get("content") or "").strip(), None


def _call_ollama_openai(prompt):
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": NUM_PREDICT,
    }
    data, err = _post_json(f"{OLLAMA_URL}/chat/completions", payload, timeout=180)
    if err:
        return None, err
    choices = (data or {}).get("choices") or []
    if not choices:
        return "", None
    message = (choices[0] or {}).get("message") or {}
    return (message.get("content") or "").strip(), None


def _extract_json_array(text):
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9]*", "", cleaned).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()
    # Try to locate first JSON array in the text
    match = re.search(r"\[[\s\S]*\]", cleaned)
    if not match:
        return None
    candidate = match.group(0)
    try:
        return json.loads(candidate)
    except Exception:
        return None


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


def _build_prompt(documents_batch, categories, mode):
    categories_text = "\n".join([f"{idx}. {cat}" for idx, cat in enumerate(categories, 1)])
    docs_text = ""
    for i, doc in enumerate(documents_batch, 1):
        title = doc.get('title', 'Untitled')
        text = doc.get('text_to_embed', '')[:TEXT_TRIM]
        docs_text += f"\n{i}. {title}\n   {text}\n"

    if mode == "names":
        response_format = (
            f"{len(documents_batch)} lines in order, each like:\n"
            f"1: Category Name\n"
            f"2: Category Name\n"
        )
    else:
        response_format = (
            f"Return exactly {len(documents_batch)} lines, each like:\n"
            f"1: 5\n"
            f"2: 12\n"
        )

    return f"""Classify each document to ONE OpenAlex field category.

CATEGORIES:
{categories_text}

DOCUMENTS:
{docs_text}

{response_format}

Each integer is the category NUMBER (from the list above) for the document in order.

Response:"""


def call_ollama_batch(documents_batch, categories, mode="indices"):
    """Classify batch using Ollama."""
    prompt = _build_prompt(documents_batch, categories, mode)

    try:
        if OLLAMA_API == "generate":
            text, err = _call_ollama_generate(prompt)
            if err:
                logger.error(f"Ollama API error: {err}")
                return None
            return text
        if OLLAMA_API == "chat":
            text, err = _call_ollama_chat(prompt)
            if err:
                logger.error(f"Ollama API error: {err}")
                return None
            return text
        if OLLAMA_API in ("openai", "openai_chat", "openai-compatible"):
            text, err = _call_ollama_openai(prompt)
            if err:
                logger.error(f"Ollama API error: {err}")
                return None
            return text

        text, err = _call_ollama_generate(prompt)
        if err == "not_found":
            logger.warning("Ollama /api/generate not found; trying /api/chat.")
            text, err = _call_ollama_chat(prompt)
        if err == "not_found":
            logger.warning("Ollama /api/chat not found; trying OpenAI-compatible /chat/completions.")
            text, err = _call_ollama_openai(prompt)
        if err:
            logger.error(f"Ollama API error: {err}")
            return None
        return text
    except Exception as e:
        logger.error(f"Ollama API error: {e}")
        return None


def _normalize_category(raw, valid_categories):
    if not raw:
        return None
    candidate = raw.strip().strip("[]()")
    candidate = re.sub(r"\s*\(.*?\)\s*$", "", candidate).strip()
    if not candidate:
        return None
    for cat in valid_categories:
        if cat.lower() == candidate.lower():
            return cat
    for cat in valid_categories:
        if candidate.lower() in cat.lower():
            return cat
    match = difflib.get_close_matches(candidate, valid_categories, n=1, cutoff=0.6)
    return match[0] if match else None


def _parse_index_lines(response_text, batch_size, num_categories):
    doc_map = {}
    index_list = []
    for line in response_text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^\s*(\d+)\s*[\)\.\:\-]\s*(\d+)\s*$", line)
        if match:
            doc_idx = int(match.group(1))
            cat_idx = int(match.group(2))
            if 1 <= doc_idx <= batch_size and 1 <= cat_idx <= num_categories:
                doc_map[doc_idx] = cat_idx
            continue
        if re.fullmatch(r"\d+", line):
            cat_idx = int(line)
            if 1 <= cat_idx <= num_categories:
                index_list.append(cat_idx)
    if doc_map:
        missing = [i for i in range(1, batch_size + 1) if i not in doc_map]
        return [doc_map.get(i + 1) for i in range(batch_size)], missing, True
    if index_list:
        return index_list, [], False
    return [], list(range(1, batch_size + 1)), False


def parse_response(response_text, batch_size, valid_categories):
    """Parse Ollama response."""
    classifications = []
    missing_indices = []
    response_text = (response_text or "").strip()
    data = _extract_json_array(response_text)
    if isinstance(data, list):
        for item in data:
            if isinstance(item, int):
                if 1 <= item <= len(valid_categories):
                    classifications.append(valid_categories[item - 1])
                    continue
            if isinstance(item, str) and item.strip().isdigit():
                idx = int(item.strip())
                if 1 <= idx <= len(valid_categories):
                    classifications.append(valid_categories[idx - 1])
                    continue
            cat = _normalize_category(str(item), valid_categories)
            if cat:
                classifications.append(cat)

    if not classifications:
        index_values, missing_indices, used_doc_map = _parse_index_lines(response_text, batch_size, len(valid_categories))
        if index_values:
            for idx in index_values:
                if idx is None:
                    classifications.append("Multidisciplinary")
                else:
                    classifications.append(valid_categories[idx - 1])
        if not used_doc_map:
            missing_indices = []

    if not classifications:
        for line in response_text.split('\n'):
            if not line.strip():
                continue
            match = re.match(r"^\s*\d+\s*[\)\.\:\-]\s*(.+)$", line)
            if not match and ":" in line:
                match = re.match(r"^\s*\d+\s*:\s*(.+)$", line)
            if not match:
                continue
            category_raw = match.group(1).strip()
            category = _normalize_category(category_raw, valid_categories)
            if category:
                classifications.append(category)

    parsed_count = len(classifications)
    if parsed_count < batch_size:
        logger.warning(
            f"Parsed only {parsed_count}/{batch_size} categories; filling rest with Multidisciplinary."
        )
    while len(classifications) < batch_size:
        classifications.append("Multidisciplinary")
    return classifications[:batch_size], parsed_count, missing_indices


def classify_batch_with_retry(documents_batch, categories, batch_label=None):
    response = call_ollama_batch(documents_batch, categories, mode="indices")
    if response is None:
        logger.error("Stopping classification due to Ollama API errors.")
        return None
    if LOG_RAW_RESPONSE:
        snippet = response.replace("\n", " ")[:500]
        logger.info(f"Raw Ollama response{f' ({batch_label})' if batch_label else ''} sample: {snippet}")

    classifications, parsed_count, missing_indices = parse_response(response, len(documents_batch), categories)
    if parsed_count == 0:
        logger.warning("No parsed categories; retrying with category-name format.")
        response = call_ollama_batch(documents_batch, categories, mode="names")
        if response is None:
            logger.error("Stopping classification due to Ollama API errors.")
            return None
        if LOG_RAW_RESPONSE:
            snippet = response.replace("\n", " ")[:500]
            logger.info(f"Raw Ollama response (names){f' ({batch_label})' if batch_label else ''} sample: {snippet}")
        classifications, parsed_count, missing_indices = parse_response(response, len(documents_batch), categories)

    if parsed_count == 0 and len(documents_batch) > max(1, MIN_BATCH):
        mid = len(documents_batch) // 2
        logger.warning(f"No parsed categories; splitting batch size {len(documents_batch)} -> {mid} + {len(documents_batch) - mid}.")
        left = classify_batch_with_retry(documents_batch[:mid], categories, batch_label=batch_label)
        right = classify_batch_with_retry(documents_batch[mid:], categories, batch_label=batch_label)
        if left is None or right is None:
            return None
        return left + right
    if parsed_count < len(documents_batch) and RETRY_PARTIAL:
        if missing_indices:
            logger.warning(
                f"Missing {len(missing_indices)}/{len(documents_batch)} classifications; retrying missing docs."
            )
            missing_docs = [documents_batch[i - 1] for i in missing_indices]
            retry = classify_batch_with_retry(missing_docs, categories, batch_label=batch_label)
            if retry is None:
                return None
            for offset, doc_idx in enumerate(missing_indices):
                if offset < len(retry):
                    classifications[doc_idx - 1] = retry[offset]
            return classifications
        if len(documents_batch) > max(1, MIN_BATCH):
            mid = len(documents_batch) // 2
            logger.warning(
                f"Partial parse ({parsed_count}/{len(documents_batch)}); splitting batch -> {mid} + {len(documents_batch) - mid}."
            )
            left = classify_batch_with_retry(documents_batch[:mid], categories, batch_label=batch_label)
            right = classify_batch_with_retry(documents_batch[mid:], categories, batch_label=batch_label)
            if left is None or right is None:
                return None
            return left + right

    return classifications


def create_category_id(category_name):
    """Create ID from category name."""
    return category_name.lower().replace(", ", "_").replace(" ", "_").replace("&", "and")


def main():
    logger.info("=" * 70)
    logger.info("OPENALEX TAXONOMY CLASSIFICATION")
    logger.info("=" * 70)

    # Check Ollama
    logger.info("Checking Ollama connection")
    if not ensure_model_available():
        return

    # Load taxonomy
    logger.info("Loading OpenAlex taxonomy")
    categories = load_categories()
    logger.info(f"Using {len(categories)} categories")

    documents = []
    use_opensearch = CLASSIFY_SOURCE != "bulk"
    if use_opensearch:
        logger.info("Connecting to OpenSearch")
        try:
            client = OpenSearch([{'host': OPENSEARCH_HOST, 'port': OPENSEARCH_PORT, 'scheme': 'http'}])
            client.cluster.health()
            logger.info("Connected to OpenSearch")
        except Exception as e:
            logger.error(f"Cannot connect to OpenSearch: {e}")
            if CLASSIFY_FALLBACK:
                logger.warning("Falling back to bulk data for classification.")
                use_opensearch = False
            else:
                return

    if use_opensearch:
        logger.info(f"Fetching documents from {INDEX_NAME}")
        try:
            if not client.indices.exists(index=INDEX_NAME):
                logger.warning(f"Index not found: {INDEX_NAME}")
                use_opensearch = False
            else:
                query = {"query": {"match_all": {}}, "_source": ["doc_id", "entity_type", "title", "text_to_embed"]}
                for doc in helpers.scan(client, index=INDEX_NAME, query=query):
                    documents.append({
                        'doc_id': doc['_source'].get('doc_id'),
                        'entity_type': doc['_source'].get('entity_type'),
                        'title': doc['_source'].get('title', 'Untitled'),
                        'text_to_embed': doc['_source'].get('text_to_embed', '')
                    })
                    if SAMPLE_DOCS > 0 and len(documents) >= SAMPLE_DOCS:
                        logger.info(f"Sample limit reached while fetching documents: {SAMPLE_DOCS}")
                        break

                logger.info(f"Fetched {len(documents)} documents")
        except Exception as e:
            logger.error(f"Error fetching documents: {e}")
            if CLASSIFY_FALLBACK:
                logger.warning("Falling back to bulk data for classification.")
                use_opensearch = False
            else:
                return

    if not use_opensearch:
        logger.info(f"Loading documents from bulk data: {BULK_DATA_FILE}")
        documents = _load_documents_from_bulk(BULK_DATA_FILE, SAMPLE_DOCS)
        logger.info(f"Loaded {len(documents)} documents from bulk data")

    if not documents:
        logger.error("No documents found")
        return

    # Classify documents
    logger.info(f"Classifying documents (batch size: {BATCH_SIZE})")
    results = []
    total_batches = (len(documents) + BATCH_SIZE - 1) // BATCH_SIZE
    recommended_min = max(200, BATCH_SIZE * 4)
    if NUM_PREDICT < recommended_min:
        logger.warning(
            f"CLUSTERING_CLASSIFY_NUM_PREDICT={NUM_PREDICT} is low for batch size {BATCH_SIZE}. "
            f"Consider >= {recommended_min} to avoid truncated outputs."
        )

    for i in range(0, len(documents), BATCH_SIZE):
        batch = documents[i:i + BATCH_SIZE]
        batch_num = (i // BATCH_SIZE) + 1

        logger.info(f"[{batch_num}/{total_batches}] Classifying {len(batch)} documents")

        classifications = classify_batch_with_retry(batch, categories, batch_label=f"batch {batch_num}")
        if classifications is None:
            return

        for doc, category in zip(batch, classifications):
            results.append({
                'doc_id': doc['doc_id'],
                'entity_type': doc['entity_type'],
                'title': doc['title'],
                'openalex_category': category,
                'category_id': create_category_id(category)
            })

        if LOG_BATCH_TOP > 0 or LOG_BATCH_SAMPLE > 0:
            batch_counts = defaultdict(int)
            for cat in classifications:
                batch_counts[cat] += 1
            if LOG_BATCH_SAMPLE > 0:
                sample_list = classifications[:LOG_BATCH_SAMPLE]
                logger.info(f"[{batch_num}/{total_batches}] Sample categories: {sample_list}")
            if LOG_BATCH_TOP > 0:
                top_batch = sorted(batch_counts.items(), key=lambda x: x[1], reverse=True)[:LOG_BATCH_TOP]
                logger.info(f"[{batch_num}/{total_batches}] Top categories: {top_batch}")

        if SLEEP_BETWEEN_BATCHES > 0:
            time.sleep(SLEEP_BETWEEN_BATCHES)

    logger.info("Classification complete")

    legacy_ids = sorted({r['category_id'] for r in results})
    category_id_map = align_openalex_ids(legacy_ids, RESULTS_DIR)
    for result in results:
        legacy_id = result['category_id']
        aligned_id = category_id_map.get(str(legacy_id), legacy_id)
        result['legacy_category_id'] = legacy_id
        result['category_id'] = aligned_id


    # Export results
    logger.info(f"Exporting to {OUTPUT_CLASSIFICATION}")
    try:
        with open(OUTPUT_CLASSIFICATION, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['doc_id', 'entity_type', 'title', 'openalex_category', 'category_id', 'legacy_category_id'])
            for result in results:
                writer.writerow([result['doc_id'], result['entity_type'], result['title'],
                                 result['openalex_category'], result['category_id'], result.get('legacy_category_id')])
        logger.info(f"Exported {len(results)} classifications")
    except Exception as e:
        logger.error(f"Error exporting: {e}")
        return

    # Create Neo4j files
    logger.info("Creating Neo4j import files")
    node_idx = _next_prefix(NODES_DIR, "nodes", 0, extra_dirs=[MERGED_NODES_DIR])
    rel_idx = _next_prefix(RELS_DIR, "relationships", 100, extra_dirs=[MERGED_RELS_DIR])

    openalex_nodes_path = _node_path("OpenAlexCategory", node_idx)
    pub_rel_path = _rel_path("publication_has_openalex_category", rel_idx)
    proj_rel_path = _rel_path("project_has_openalex_category", rel_idx + 1)

    logger.info(f"  OpenAlex nodes -> {openalex_nodes_path}")
    logger.info(f"  Publication relationships -> {pub_rel_path}")
    logger.info(f"  Project relationships -> {proj_rel_path}")

    # Category nodes
    category_counts = defaultdict(int)
    for result in results:
        category_counts[result['openalex_category']] += 1

    try:
        with open(openalex_nodes_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['id', 'name', 'document_count', 'legacy_category_id'])
            for category in sorted(set(r['openalex_category'] for r in results)):
                cat_id = create_category_id(category)
                count = category_counts[category]
                writer.writerow([category_id_map.get(str(cat_id), cat_id), category, count, cat_id])
        logger.info(f"Created {openalex_nodes_path}")
    except Exception as e:
        logger.error(f"Error creating nodes: {e}")
        return

    # Publication relationships
    pub_rows = [
        [result['doc_id'], result['category_id'], 'has_openalex_category']
        for result in results if result['entity_type'] == 'publication'
    ]
    try:
        if pub_rows:
            with open(pub_rel_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['start_id', 'end_id', 'type'])
                writer.writerows(pub_rows)
            logger.info(f"Created {pub_rel_path} with {len(pub_rows)} relationships")
        else:
            if Path(pub_rel_path).exists():
                Path(pub_rel_path).unlink()
            logger.info("No publication relationships to write; skipped file creation.")
    except Exception as e:
        logger.error(f"Error creating publication relationships: {e}")
        return

    # Project relationships
    proj_rows = [
        [result['doc_id'], result['category_id'], 'has_openalex_category']
        for result in results if result['entity_type'] == 'project'
    ]
    try:
        if proj_rows:
            with open(proj_rel_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['start_id', 'end_id', 'type'])
                writer.writerows(proj_rows)
            logger.info(f"Created {proj_rel_path} with {len(proj_rows)} relationships")
        else:
            if Path(proj_rel_path).exists():
                Path(proj_rel_path).unlink()
            logger.info("No project relationships to write; skipped file creation.")
    except Exception as e:
        logger.error(f"Error creating project relationships: {e}")
        return

    # Statistics
    logger.info("=" * 70)
    logger.info(f"Total: {len(results)} documents, {len(category_counts)} categories")
    logger.info("Top 10 categories:")
    for i, (cat, count) in enumerate(sorted(category_counts.items(), key=lambda x: x[1], reverse=True)[:10], 1):
        logger.info(f"  {i}. {cat}: {count}")
    logger.info("=" * 70)


if __name__ == "__main__":
    main()
