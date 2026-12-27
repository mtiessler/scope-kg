import os
import logging
from pathlib import Path

try:
    import yaml
except Exception:  # pragma: no cover - safe fallback when PyYAML is missing
    yaml = None


logger = logging.getLogger(__name__)

CLUSTERING_DIR = Path(__file__).resolve().parent
REPO_ROOT = CLUSTERING_DIR.parent
DEFAULT_CONFIG_PATH = CLUSTERING_DIR / "config.yaml"
DEFAULT_MERGED_CANDIDATES = [
    REPO_ROOT / "data" / "common_conservative",
    REPO_ROOT / "merging" / "data" / "common_conservative",
]


def _set_env(key, value, override):
    if value is None:
        return
    if isinstance(value, str) and value.strip() == "":
        return
    if not override and os.getenv(key) is not None:
        return
    os.environ[key] = str(value)


def _set_bool_env(key, value, override):
    if value is None:
        return
    if not override and os.getenv(key) is not None:
        return
    os.environ[key] = "1" if bool(value) else "0"


def _resolve_config_path(config_path=None):
    if config_path:
        return Path(config_path)
    env_path = os.getenv("CLUSTERING_CONFIG_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_CONFIG_PATH


def load_config(config_path=None):
    path = _resolve_config_path(config_path)
    if yaml is None:
        logger.warning("PyYAML is not available; skipping clustering_berttopic config load.")
        return {}, path
    if not path.exists():
        return {}, path
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        return cfg, path
    except Exception as e:
        logger.error(f"Failed to load clustering_berttopic config {path}: {e}")
        return {}, path


def apply_clustering_config(config_path=None, override=False, log=False):
    cfg, path = load_config(config_path)
    clustering = cfg.get("clustering_berttopic") or {}

    if log and clustering:
        logger.info(f"Loaded config from {path}")

    _set_env("CLUSTERING_SAMPLE_DOCS", clustering.get("sample_docs"), override)
    _set_env("CLUSTERING_INDEX_NAME", clustering.get("index_name"), override)
    _set_env("CLUSTERING_MERGED_ROOT", clustering.get("merged_root"), override)
    _set_env("CLUSTERING_RESULTS_DIR", clustering.get("results_dir"), override)
    _set_env("CLUSTERING_OUTPUT_ROOT", clustering.get("output_root"), override)
    _set_env("CLUSTERING_BULK_OUTPUT", clustering.get("bulk_output"), override)

    opensearch = clustering.get("opensearch") or {}
    _set_env("CLUSTERING_OPENSEARCH_HOST", opensearch.get("host"), override)
    _set_env("CLUSTERING_OPENSEARCH_PORT", opensearch.get("port"), override)
    _set_env("CLUSTERING_INDEX_POLICY", opensearch.get("index_policy"), override)
    _set_bool_env("CLUSTERING_FORCE_REINDEX", opensearch.get("force_reindex"), override)

    embed = clustering.get("embed") or {}
    _set_env("CLUSTERING_EMBED_SOURCE", embed.get("source"), override)
    _set_bool_env("CLUSTERING_EMBED_FALLBACK", embed.get("fallback"), override)
    _set_env("CLUSTERING_LOCAL_EMBED_MODEL", embed.get("local_model"), override)
    _set_env("CLUSTERING_LOCAL_EMBED_BATCH", embed.get("local_batch"), override)
    _set_env("CLUSTERING_LOCAL_EMBED_DEVICE", embed.get("local_device"), override)
    _set_env("CLUSTERING_OPENSEARCH_EMBED_SOURCE", embed.get("opensearch_embed_source"), override)
    _set_env("CLUSTERING_EMBED_MODEL", embed.get("model"), override)
    _set_env("CLUSTERING_EMBED_MODEL_VERSION", embed.get("model_version"), override)
    _set_env("CLUSTERING_EMBED_MODEL_GROUP", embed.get("model_group"), override)
    _set_env("CLUSTERING_EMBED_DIM", embed.get("dim"), override)

    classify = clustering.get("classify") or {}
    _set_env("CLUSTERING_CLASSIFY_MODEL", classify.get("model"), override)
    _set_env("CLUSTERING_CLASSIFY_BATCH", classify.get("batch"), override)
    _set_env("CLUSTERING_CLASSIFY_TEXT_TRIM", classify.get("text_trim"), override)
    _set_env("CLUSTERING_CLASSIFY_NUM_PREDICT", classify.get("num_predict"), override)
    _set_env("CLUSTERING_CLASSIFY_SLEEP", classify.get("sleep"), override)
    _set_env("CLUSTERING_CLASSIFY_SOURCE", classify.get("source"), override)
    _set_bool_env("CLUSTERING_CLASSIFY_FALLBACK", classify.get("fallback"), override)
    _set_bool_env("CLUSTERING_CLASSIFY_LOG_RAW", classify.get("log_raw"), override)
    _set_env("CLUSTERING_CLASSIFY_LOG_TOP", classify.get("log_top"), override)
    _set_env("CLUSTERING_CLASSIFY_LOG_SAMPLE", classify.get("log_sample"), override)
    _set_env("CLUSTERING_CLASSIFY_MIN_BATCH", classify.get("min_batch"), override)
    _set_bool_env("CLUSTERING_CLASSIFY_RETRY_PARTIAL", classify.get("retry_partial"), override)

    mapper = clustering.get("map") or {}
    _set_env("CLUSTERING_MAP_MODEL", mapper.get("model"), override)
    _set_env("CLUSTERING_MAP_LOG_EVERY", mapper.get("log_every"), override)
    _set_bool_env("CLUSTERING_MAP_LOG_ALL", mapper.get("log_all"), override)

    ollama = clustering.get("ollama") or {}
    _set_env("CLUSTERING_OLLAMA_URL", ollama.get("url"), override)
    _set_env("CLUSTERING_OLLAMA_API", ollama.get("api"), override)

    # If results_dir is configured but output_root is not, mirror results_dir.
    if clustering.get("results_dir") and not clustering.get("output_root"):
        _set_env("CLUSTERING_OUTPUT_ROOT", clustering.get("results_dir"), override)

    return clustering


def resolve_merged_root():
    merged_env = os.getenv("CLUSTERING_MERGED_ROOT", "").strip()
    if merged_env:
        merged_root = Path(merged_env).expanduser()
        if not merged_root.is_absolute():
            merged_root = (REPO_ROOT / merged_root).resolve()
        return merged_root
    for cand in DEFAULT_MERGED_CANDIDATES:
        if cand.exists():
            return cand
    return DEFAULT_MERGED_CANDIDATES[0]
