import os
import time
import logging
import json
from pathlib import Path
import requests
from opensearchpy import OpenSearch
from train_export import run_training_workflow
from config_loader import apply_clustering_config

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# --- 1. CONFIGURATION ---
apply_clustering_config(override=True)

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENSEARCH_HOST = os.getenv("CLUSTERING_OPENSEARCH_HOST", "localhost")
OPENSEARCH_PORT = int(os.getenv("CLUSTERING_OPENSEARCH_PORT", "9200"))
OPENSEARCH_URL = f"http://{OPENSEARCH_HOST}:{OPENSEARCH_PORT}"

INDEX_NAME = os.getenv("CLUSTERING_INDEX_NAME", "tuwien_index")
RESULTS_DIR = Path(os.getenv("CLUSTERING_RESULTS_DIR", "")).expanduser()
if not str(RESULTS_DIR):
    RESULTS_DIR = Path(__file__).resolve().parents[1] / "data" / "clustering_results"
if not RESULTS_DIR.is_absolute():
    RESULTS_DIR = (Path(__file__).resolve().parents[1] / RESULTS_DIR).resolve()
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

_bulk_env = os.getenv("CLUSTERING_BULK_OUTPUT", "").strip()
_default_bulk = RESULTS_DIR / "bulk_data.json"
if _bulk_env:
    BULK_DATA_FILE = Path(_bulk_env).expanduser()
    if not BULK_DATA_FILE.is_absolute():
        BULK_DATA_FILE = (REPO_ROOT / BULK_DATA_FILE).resolve()
else:
    BULK_DATA_FILE = _default_bulk
if not BULK_DATA_FILE.exists() and _bulk_env:
    if _default_bulk.exists():
        logger.warning(
            f"CLUSTERING_BULK_OUTPUT='{BULK_DATA_FILE}' not found; "
            f"falling back to default '{_default_bulk}'."
        )
        BULK_DATA_FILE = _default_bulk

BULK_BATCH_SIZE = 500

# --- Embedding model configuration ---
_sample_docs = int(os.getenv("CLUSTERING_SAMPLE_DOCS", "0"))
FORCE_REINDEX = os.getenv("CLUSTERING_FORCE_REINDEX", "").strip() == "1" or _sample_docs > 0
INDEX_POLICY = os.getenv("CLUSTERING_INDEX_POLICY", "auto").strip().lower()
_default_model = "huggingface/sentence-transformers/all-mpnet-base-v2"
_default_version = "1.0.2"
_default_group = "all_mpnet_base_v2_group"
_default_dim = 768

# Use a smaller model automatically for samples (can be overridden by env vars)
if _sample_docs > 0:
    _default_model = "huggingface/sentence-transformers/all-MiniLM-L6-v2"
    _default_version = "1.0.2"
    _default_group = "all_minilm_l6_v2_group"
    _default_dim = 384

MODEL_NAME = os.getenv("CLUSTERING_EMBED_MODEL", _default_model)
MODEL_VERSION = os.getenv("CLUSTERING_EMBED_MODEL_VERSION", _default_version)
MODEL_GROUP_NAME = os.getenv("CLUSTERING_EMBED_MODEL_GROUP", _default_group)
VECTOR_DIMENSION = int(os.getenv("CLUSTERING_EMBED_DIM", str(_default_dim)))
OPENSEARCH_EMBED_SOURCE = os.getenv("CLUSTERING_OPENSEARCH_EMBED_SOURCE", "").strip().lower()
LOCAL_EMBED_MODEL = os.getenv("CLUSTERING_LOCAL_EMBED_MODEL", "all-MiniLM-L6-v2")
LOCAL_EMBED_BATCH = int(os.getenv("CLUSTERING_LOCAL_EMBED_BATCH", "64"))
LOCAL_EMBED_DEVICE = os.getenv("CLUSTERING_LOCAL_EMBED_DEVICE", "").strip()


# --- 2. THE WORKFLOW SCRIPT ---
def wait_for_task(task_id, description):
    """Checks the status of a long-running OpenSearch task."""
    logger.info(f"Waiting for task '{description}' (ID: {task_id}) to complete...")
    while True:
        try:
            response = requests.get(f"{OPENSEARCH_URL}/_plugins/_ml/tasks/{task_id}")
            response.raise_for_status()
            task_status = response.json()
            if task_status.get("state") == "COMPLETED":
                logger.info(f"Task '{description}' completed successfully.")
                return task_status.get("model_id")
            elif task_status.get("state") in ["FAILED", "CANCELLED"]:
                logger.error(f"Task '{description}' failed. Error: {task_status.get('error')}")
                return None
            logger.info(f"Task status: {task_status.get('state')}...")
            time.sleep(5)
        except requests.exceptions.RequestException as e:
            logger.error(f"Error checking task status: {e}")
            return None


def _iter_bulk_docs(bulk_path):
    with open(bulk_path, "r", encoding="utf-8") as f:
        while True:
            action_line = f.readline()
            if not action_line:
                break
            action_line = action_line.strip()
            if not action_line:
                continue
            source_line = f.readline()
            if not source_line:
                break
            source_line = source_line.strip()
            if not source_line:
                continue
            try:
                action = json.loads(action_line)
                source = json.loads(source_line)
            except Exception:
                continue
            yield action, source


def _load_sentence_transformer():
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as e:
        logger.error(f"Local embedding requested but sentence-transformers is not available: {e}")
        return None
    device = LOCAL_EMBED_DEVICE or None
    logger.info(f"Embedding locally for OpenSearch with {LOCAL_EMBED_MODEL} (batch={LOCAL_EMBED_BATCH})")
    return SentenceTransformer(LOCAL_EMBED_MODEL, device=device)


def _bulk_upload_with_embeddings(model, bulk_path, index_name):
    batch_texts = []
    batch_actions = []
    batch_sources = []
    total_docs_uploaded = 0

    for action, source in _iter_bulk_docs(bulk_path):
        if "index" in action:
            action["index"]["_index"] = index_name
        batch_actions.append(action)
        batch_sources.append(source)
        batch_texts.append(source.get("text_to_embed", ""))

        if len(batch_texts) >= LOCAL_EMBED_BATCH:
            embeddings = model.encode(
                batch_texts,
                batch_size=LOCAL_EMBED_BATCH,
                show_progress_bar=False,
                normalize_embeddings=False,
            )
            bulk_lines = []
            for act, src, emb in zip(batch_actions, batch_sources, embeddings):
                src["embedding"] = emb.tolist()
                bulk_lines.append(json.dumps(act, ensure_ascii=False))
                bulk_lines.append(json.dumps(src, ensure_ascii=False))

            response = requests.post(
                f"{OPENSEARCH_URL}/_bulk",
                data="\n".join(bulk_lines) + "\n",
                headers={"Content-Type": "application/x-ndjson"},
            )
            if response.status_code >= 300 or response.json().get("errors"):
                logger.error("ERROR during bulk upload with local embeddings. Server response:")
                logger.error(response.text)
                return False

            docs_in_batch = len(batch_texts)
            total_docs_uploaded += docs_in_batch
            logger.info(f"Uploaded batch of {docs_in_batch} documents. Total uploaded: {total_docs_uploaded}")
            batch_texts = []
            batch_actions = []
            batch_sources = []

    if batch_texts:
        embeddings = model.encode(
            batch_texts,
            batch_size=LOCAL_EMBED_BATCH,
            show_progress_bar=False,
            normalize_embeddings=False,
        )
        bulk_lines = []
        for act, src, emb in zip(batch_actions, batch_sources, embeddings):
            src["embedding"] = emb.tolist()
            bulk_lines.append(json.dumps(act, ensure_ascii=False))
            bulk_lines.append(json.dumps(src, ensure_ascii=False))

        response = requests.post(
            f"{OPENSEARCH_URL}/_bulk",
            data="\n".join(bulk_lines) + "\n",
            headers={"Content-Type": "application/x-ndjson"},
        )
        if response.status_code >= 300 or response.json().get("errors"):
            logger.error("ERROR during final bulk upload with local embeddings. Server response:")
            logger.error(response.text)
            return False

        docs_in_batch = len(batch_texts)
        total_docs_uploaded += docs_in_batch
        logger.info(f"Uploaded final batch of {docs_in_batch} documents. Total uploaded: {total_docs_uploaded}")

    return True


def run_opensearch_workflow():
    client = OpenSearch([{'host': OPENSEARCH_HOST, 'port': OPENSEARCH_PORT, 'scheme': 'http'}])
    use_local_embeddings = OPENSEARCH_EMBED_SOURCE == "local"
    local_model = None

    # Give plugins time to initialize
    logger.info("--- Initial pause for 15 seconds to allow OpenSearch plugins to initialize ---")
    time.sleep(15)

    # --- Step 1: Cleanup ---
    logger.info(f"--- Step 1: Checking if index '{INDEX_NAME}' exists ---")
    if client.indices.exists(index=INDEX_NAME):
        # Check if index has data
        try:
            count_response = client.count(index=INDEX_NAME)
            doc_count = count_response['count']
            logger.info(f"Index '{INDEX_NAME}' already exists with {doc_count} documents.")

            policy = INDEX_POLICY
            if FORCE_REINDEX:
                policy = "recreate"
            if policy not in {"auto", "recreate", "skip_upload", "skip", "reuse"}:
                logger.warning(f"Unknown CLUSTERING_INDEX_POLICY='{policy}', defaulting to auto.")
                policy = "auto"
            if policy == "auto":
                policy = "skip_upload" if doc_count > 0 else "recreate"
            if policy in {"skip_upload", "skip", "reuse"} and doc_count > 0:
                logger.info("Index policy=skip_upload; skipping model setup and data upload.")
                run_training_workflow()
                return True
            logger.info("Deleting existing index for reindexing.")
            client.indices.delete(index=INDEX_NAME)
            logger.info(f"Index '{INDEX_NAME}' deleted.")
        except Exception as e:
            logger.error(f"Error checking index: {e}")
            client.indices.delete(index=INDEX_NAME)
            logger.info(f"Index '{INDEX_NAME}' deleted.")
    else:
        logger.info(f"Index '{INDEX_NAME}' does not exist.")

    model_id = None
    if not use_local_embeddings:
        # --- Step 2: Register and Deploy the ML Model ---
        logger.info("--- Step 2: Registering and Deploying ML Model ---")
        actual_model_group_id = None
        logger.info(f"Attempting to create model group '{MODEL_GROUP_NAME}'...")
        model_group_payload = {"name": MODEL_GROUP_NAME, "description": "A group for the embedding model."}
        try:
            response = requests.post(f"{OPENSEARCH_URL}/_plugins/_ml/model_groups/_register", json=model_group_payload)
            response_json = response.json()

            if response.status_code == 200:
                actual_model_group_id = response_json.get("model_group_id")
                logger.info(f"Model group created successfully. Actual ID is: {actual_model_group_id}")
            elif response.status_code == 400:
                error_msg = response.text.lower()
                if "already exists" in error_msg or "duplicate" in error_msg or "already being used" in error_msg:
                    logger.info("Model group already exists. Finding its ID...")
                    search_payload = {"query": {"match": {"name": MODEL_GROUP_NAME}}}
                    search_response = requests.post(f"{OPENSEARCH_URL}/_plugins/_ml/model_groups/_search",
                                                    json=search_payload)
                    search_response.raise_for_status()
                    hits = search_response.json().get("hits", {}).get("hits", [])
                    if hits:
                        actual_model_group_id = hits[0]["_id"]
                        logger.info(f"Found existing model group. Actual ID is: {actual_model_group_id}")
                    else:
                        raise Exception("Could not find existing model group.")
                else:
                    logger.error(f"Error creating model group: {response.text}")
                    raise Exception(f"Model group creation failed: {response.text}")
            else:
                response.raise_for_status()
        except requests.exceptions.RequestException as e:
            logger.error(f"Fatal error during model group creation: {e}")
            return False

        logger.info(f"Registering model into group ID: {actual_model_group_id}")
        register_payload = {"name": MODEL_NAME, "version": MODEL_VERSION, "model_group_id": actual_model_group_id,
                            "model_format": "TORCH_SCRIPT"}
        try:
            response = requests.post(f"{OPENSEARCH_URL}/_plugins/_ml/models/_register", json=register_payload)
            response.raise_for_status()
            register_task_id = response.json().get("task_id")
            model_id = wait_for_task(register_task_id, "Register Model")
            if not model_id:
                return False
            response = requests.post(f"{OPENSEARCH_URL}/_plugins/_ml/models/{model_id}/_deploy")
            response.raise_for_status()
            deploy_task_id = response.json().get("task_id")
            deployed = wait_for_task(deploy_task_id, "Deploy Model")
            if deployed is None:
                logger.error("Model deploy failed; falling back to local embeddings for OpenSearch indexing.")
                use_local_embeddings = True
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to register/deploy model. Error: {e}")
            logger.warning("Falling back to local embeddings for OpenSearch indexing.")
            use_local_embeddings = True

    if use_local_embeddings:
        local_model = _load_sentence_transformer()
        if local_model is None:
            return False
        VECTOR_DIM = local_model.get_sentence_embedding_dimension()
    else:
        VECTOR_DIM = VECTOR_DIMENSION

    # --- Step 3: Create Ingest Pipeline ---
    if not use_local_embeddings:
        logger.info("--- Step 3: Creating Ingest Pipeline ---")
        client.ingest.put_pipeline(id="text-embedding-pipeline",
                                   body={"description": "Pipeline to generate text embeddings.", "processors": [{
                                       "text_embedding": {
                                           "model_id": model_id,
                                           "field_map": {
                                               "text_to_embed": "embedding"}}}]})
        logger.info("Ingest pipeline created successfully.")

    # --- Step 4: Create the Index ---
    logger.info("--- Step 4: Creating Index with Mapping ---")

    settings = {"index.knn": True, "number_of_replicas": 0}
    if not use_local_embeddings:
        settings["default_pipeline"] = "text-embedding-pipeline"

    index_payload = {
        "settings": settings,
        "mappings": {
            "properties": {
                "embedding": {
                    "type": "knn_vector",
                    "dimension": VECTOR_DIM
                },
                "text_to_embed": {"type": "text"},
                "doc_id": {"type": "keyword"},
                "entity_type": {"type": "keyword"},
                "title": {"type": "text"}
            }
        }
    }
    client.indices.create(index=INDEX_NAME, body=index_payload)
    logger.info(f"Index '{INDEX_NAME}' created successfully.")

    # --- Step 5: Upload Bulk Data in Batches ---
    logger.info(f"--- Step 5: Uploading data from '{BULK_DATA_FILE}' in batches of {BULK_BATCH_SIZE} ---")
    if not BULK_DATA_FILE.exists():
        logger.error(f"Bulk data file '{BULK_DATA_FILE}' not found. Please create it first.")
        return False

    if use_local_embeddings:
        ok = _bulk_upload_with_embeddings(local_model, BULK_DATA_FILE, INDEX_NAME)
        if not ok:
            return False
    else:
        batch = []
        total_docs_uploaded = 0
        with open(BULK_DATA_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                batch.append(line)
                # Each document is 2 lines (action + data), so we check for batch_size * 2
                if len(batch) >= BULK_BATCH_SIZE * 2:
                    # Join the lines for the batch and send the request
                    data_to_send = "".join(batch)
                    response = requests.post(f"{OPENSEARCH_URL}/_bulk", data=data_to_send,
                                             headers={"Content-Type": "application/x-ndjson"})

                    if response.status_code >= 300 or response.json().get("errors"):
                        logger.error("ERROR during bulk upload. Server response:")
                        logger.error(response.text)
                        return False  # Stop on first error

                    docs_in_batch = len(batch) // 2
                    total_docs_uploaded += docs_in_batch
                    logger.info(f"Uploaded batch of {docs_in_batch} documents. Total uploaded: {total_docs_uploaded}")
                    batch = []  # Reset for the next batch

        # Send any remaining documents that are left over
        if batch:
            data_to_send = "".join(batch)
            response = requests.post(f"{OPENSEARCH_URL}/_bulk", data=data_to_send,
                                     headers={"Content-Type": "application/x-ndjson"})
            if response.status_code >= 300 or response.json().get("errors"):
                logger.error("ERROR during final batch upload. Server response:")
                logger.error(response.text)
                return False

            docs_in_batch = len(batch) // 2
            total_docs_uploaded += docs_in_batch
            logger.info(f"Uploaded final batch of {docs_in_batch} documents. Total uploaded: {total_docs_uploaded}")

    logger.info("Bulk data upload complete.")
    time.sleep(5)

    run_training_workflow()
    return True


if __name__ == "__main__":
    run_opensearch_workflow()
