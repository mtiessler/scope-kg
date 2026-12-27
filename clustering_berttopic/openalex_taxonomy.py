import json
import os
from pathlib import Path


def _load_jsonl(path):
    items = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except Exception:
                continue
    return items


def _load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("results", "items", "data"):
            if key in data and isinstance(data[key], list):
                return data[key]
    return []


def load_openalex_taxonomy(path=None, types=("field",)):
    """
    Load OpenAlex taxonomy and return (categories, items).

    - path: optional file path; if omitted, uses OPENALEX_TAXONOMY_PATH or defaults.
    - types: taxonomy types to include (default: ("field",))
    """
    candidates = []
    if path:
        candidates.append(Path(path))
    else:
        env_path = os.getenv("OPENALEX_TAXONOMY_PATH", "").strip()
        if env_path:
            candidates.append(Path(env_path))

        repo_root = Path(__file__).resolve().parents[1]
        candidates.extend([
            repo_root / "openalex_taxonomy.jsonl",
            repo_root / "openalex_taxonomy.json",
            repo_root / "clustering_berttopic" / "openalex_taxonomy.jsonl",
            repo_root / "clustering_berttopic" / "openalex_taxonomy.json",
            repo_root / "clustering_berttopic" / "physical_sciences_taxonomy.jsonl",
        ])

    taxonomy_path = next((p for p in candidates if p.exists()), None)
    if taxonomy_path is None:
        return [], []

    if taxonomy_path.suffix.lower() == ".jsonl":
        items = _load_jsonl(taxonomy_path)
    else:
        items = _load_json(taxonomy_path)

    type_set = set(types) if types else set()
    categories = []
    for item in items:
        name = item.get("name")
        if not name:
            continue
        if type_set and item.get("type") not in type_set:
            continue
        categories.append(name)

    # Fallback: if no matches for requested type, use all names
    if not categories:
        categories = [item.get("name") for item in items if item.get("name")]

    # De-duplicate while preserving order
    seen = set()
    categories = [c for c in categories if not (c in seen or seen.add(c))]
    return categories, items


def get_default_categories():
    # Used only when no taxonomy file is available
    return [
        "Computer Science",
        "Engineering",
        "Mathematics",
        "Physics",
        "Chemistry",
        "Biology",
        "Medicine",
        "Economics",
        "Social Sciences",
        "Environmental Science",
        "Materials Science",
        "Earth Science",
        "Psychology",
        "Business",
        "Arts and Humanities",
    ]
