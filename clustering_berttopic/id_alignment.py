import csv
import json
import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MERGED_CANDIDATES = [
    REPO_ROOT / "data" / "common_conservative",
    REPO_ROOT / "merging" / "data" / "common_conservative",
]


def _norm_str(val):
    if val is None:
        return ""
    s = str(val).strip()
    if s.lower() in {"none", "nan"}:
        return ""
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _readable_uid(prefix, source, source_id):
    source_id_clean = _norm_str(source_id).replace(" ", "_")
    source_clean = _norm_str(source).replace(" ", "_")
    return f"{prefix}:{source_clean}:{source_id_clean}"


def _resolve_merged_root():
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


def _max_id_in_nodes(nodes_dir: Path) -> int:
    max_id = 0
    if not nodes_dir.exists():
        return max_id
    for path in nodes_dir.glob("*_nodes.csv"):
        try:
            with open(path, "r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames or "id" not in reader.fieldnames:
                    continue
                for row in reader:
                    raw = _norm_str(row.get("id"))
                    if raw.isdigit():
                        max_id = max(max_id, int(raw))
        except Exception as e:
            logger.warning(f"Failed to scan ids in {path}: {e}")
    return max_id


def _registry_path(results_dir: Path) -> Path:
    return results_dir / "id_registry.json"


def load_registry(results_dir: Path, merged_root: Optional[Path] = None):
    path = _registry_path(results_dir)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data, path
        except Exception as e:
            logger.warning(f"Failed to read id registry {path}: {e}")

    merged_root = merged_root or _resolve_merged_root()
    max_id = _max_id_in_nodes(merged_root / "nodes")
    registry = {"global_counter": max_id + 1, "registries": {}}
    save_registry(registry, path)
    logger.info(f"Initialized id registry at {path} (seed={max_id + 1})")
    return registry, path


def save_registry(registry: dict, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(registry, indent=2, sort_keys=True), encoding="utf-8")


def get_or_create_id(registry: dict, label: str, uid: str) -> int:
    registries = registry.setdefault("registries", {})
    label_map = registries.setdefault(label, {})
    if uid in label_map:
        return int(label_map[uid])
    next_id = int(registry.get("global_counter", 1))
    label_map[uid] = next_id
    registry["global_counter"] = next_id + 1
    return next_id


def align_topic_ids(topic_ids, results_dir: Path):
    registry, path = load_registry(results_dir)
    mapping = {}
    for topic_id in topic_ids:
        uid = _readable_uid("topic", "bertopic", topic_id)
        mapping[str(topic_id)] = get_or_create_id(registry, "Topic", uid)
    save_registry(registry, path)
    out_path = results_dir / "topic_id_map.json"
    out_path.write_text(json.dumps(mapping, indent=2, sort_keys=True), encoding="utf-8")
    return mapping


def align_openalex_ids(category_ids, results_dir: Path):
    registry, path = load_registry(results_dir)
    mapping = {}
    for category_id in category_ids:
        uid = _readable_uid("openalexcategory", "openalex", category_id)
        mapping[str(category_id)] = get_or_create_id(registry, "OpenAlexCategory", uid)
    save_registry(registry, path)
    out_path = results_dir / "openalex_id_map.json"
    out_path.write_text(json.dumps(mapping, indent=2, sort_keys=True), encoding="utf-8")
    return mapping
