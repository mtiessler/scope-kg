import os
import glob
import json
import logging
from pathlib import Path
from collections import defaultdict
import pandas as pd
from config_loader import apply_clustering_config

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

apply_clustering_config(override=True)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MERGED_CANDIDATES = [
    REPO_ROOT / "data" / "merging_results" / "common_moderate",
    REPO_ROOT / "data" / "merging_results" / "common_conservative",
    REPO_ROOT / "data" / "merging_results" / "common_aggressive",
    REPO_ROOT / "data" / "common_conservative",
    REPO_ROOT / "merging" / "data" / "common_conservative",
]
DEFAULT_RESULTS_DIR = REPO_ROOT / "data" / "clustering_results"

_merged_env = os.getenv("CLUSTERING_MERGED_ROOT", "").strip()
if _merged_env:
    MERGED_ROOT = Path(_merged_env)
    if not MERGED_ROOT.is_absolute():
        MERGED_ROOT = (REPO_ROOT / MERGED_ROOT).resolve()
else:
    MERGED_ROOT = next((p for p in DEFAULT_MERGED_CANDIDATES if p.exists()), DEFAULT_MERGED_CANDIDATES[0])

NODES_DIR = str(MERGED_ROOT / "nodes")
RELS_DIR = str(MERGED_ROOT / "relationships")

INDEX_NAME = os.getenv("CLUSTERING_INDEX_NAME", "tuwien_index")

_results_env = os.getenv("CLUSTERING_RESULTS_DIR", "").strip()
RESULTS_DIR = Path(_results_env) if _results_env else DEFAULT_RESULTS_DIR
if not RESULTS_DIR.is_absolute():
    RESULTS_DIR = (REPO_ROOT / RESULTS_DIR).resolve()
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_FILE = os.getenv("CLUSTERING_BULK_OUTPUT", str(RESULTS_DIR / "bulk_data.json"))
SAMPLE_DOCS = int(os.getenv("CLUSTERING_SAMPLE_DOCS", "0"))


def _load_nodes(label):
    pattern = os.path.join(NODES_DIR, f"*_{label}_nodes.csv")
    files = sorted(glob.glob(pattern))
    if not files:
        logger.warning(f"No {label} nodes found under {NODES_DIR}")
        return pd.DataFrame()
    dfs = [pd.read_csv(f, dtype=str, keep_default_na=False) for f in files]
    return pd.concat(dfs, ignore_index=True) if len(dfs) > 1 else dfs[0]


def _load_rels(rel_suffix):
    pattern = os.path.join(RELS_DIR, f"*_{rel_suffix}_relationships.csv")
    files = sorted(glob.glob(pattern))
    if not files:
        logger.warning(f"No {rel_suffix} relationships found under {RELS_DIR}")
        return pd.DataFrame()
    dfs = [pd.read_csv(f, dtype=str, keep_default_na=False) for f in files]
    return pd.concat(dfs, ignore_index=True) if len(dfs) > 1 else dfs[0]


def _first_non_empty(row, keys, default=""):
    for k in keys:
        v = row.get(k)
        if v is not None and str(v).strip() != "":
            return str(v)
    return default


def _person_name(row):
    name = _first_non_empty(row, ["name", "full_name"])
    if name:
        return name
    first = _first_non_empty(row, ["first_name", "given_name"])
    last = _first_non_empty(row, ["last_name", "family_name"])
    if first or last:
        return f"{first} {last}".strip()
    return ""


def _keyword_text(row):
    return _first_non_empty(row, ["source_id", "keyword", "name", "label", "id"])


def build_bulk_from_merged():
    if not os.path.isdir(NODES_DIR) or not os.path.isdir(RELS_DIR):
        searched = [str(p) for p in DEFAULT_MERGED_CANDIDATES]
        msg = (
            f"Merged output not found at: {MERGED_ROOT}. "
            f"Expected nodes/ and relationships/. "
            f"Searched defaults: {', '.join(searched)}. "
            "Set CLUSTERING_MERGED_ROOT to your merged output root."
        )
        raise FileNotFoundError(msg)

    publications = _load_nodes("Publication")
    projects = _load_nodes("Project")
    persons = _load_nodes("Person")
    keywords = _load_nodes("Keyword")

    authored = _load_rels("authored")
    participated = _load_rels("participated_in")
    pub_kw = _load_rels("publication_has_keyword")
    proj_kw = _load_rels("project_has_keyword")

    person_name_map = {}
    if not persons.empty and "id" in persons.columns:
        for _, row in persons.iterrows():
            pid = str(row.get("id", "")).strip()
            if not pid:
                continue
            name = _person_name(row)
            if name:
                person_name_map[pid] = name

    keyword_map = {}
    if not keywords.empty and "id" in keywords.columns:
        for _, row in keywords.iterrows():
            kid = str(row.get("id", "")).strip()
            if not kid:
                continue
            keyword_map[kid] = _keyword_text(row)

    pub_authors = defaultdict(set)
    if not authored.empty:
        for _, row in authored.iterrows():
            pid = str(row.get("start_id", "")).strip()
            pub_id = str(row.get("end_id", "")).strip()
            if not pub_id:
                continue
            name = person_name_map.get(pid, pid)
            if name:
                pub_authors[pub_id].add(name)

    proj_investigators = defaultdict(set)
    if not participated.empty:
        for _, row in participated.iterrows():
            pid = str(row.get("start_id", "")).strip()
            proj_id = str(row.get("end_id", "")).strip()
            if not proj_id:
                continue
            name = person_name_map.get(pid, pid)
            if name:
                proj_investigators[proj_id].add(name)

    pub_keywords = defaultdict(set)
    if not pub_kw.empty:
        for _, row in pub_kw.iterrows():
            pub_id = str(row.get("start_id", "")).strip()
            kid = str(row.get("end_id", "")).strip()
            if not pub_id or not kid:
                continue
            kw = keyword_map.get(kid, kid)
            if kw:
                pub_keywords[pub_id].add(kw)

    proj_keywords = defaultdict(set)
    if not proj_kw.empty:
        for _, row in proj_kw.iterrows():
            proj_id = str(row.get("start_id", "")).strip()
            kid = str(row.get("end_id", "")).strip()
            if not proj_id or not kid:
                continue
            kw = keyword_map.get(kid, kid)
            if kw:
                proj_keywords[proj_id].add(kw)

    if os.path.exists(OUTPUT_FILE):
        logger.info(f"Output file '{OUTPUT_FILE}' already exists and will be overwritten.")

    record_count = 0
    max_docs = SAMPLE_DOCS if SAMPLE_DOCS > 0 else None
    if max_docs:
        logger.info(f"Sampling enabled: exporting first {max_docs} documents.")
    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        if not publications.empty and "id" in publications.columns:
            for _, row in publications.iterrows():
                doc_id = str(row.get("id", "")).strip()
                if not doc_id:
                    continue
                title = _first_non_empty(row, ["title", "title_en", "display_name"], "Untitled Publication")
                abstract = _first_non_empty(row, ["abstract", "abstract_en", "description", "summary"], "Not available")
                keywords = sorted(pub_keywords.get(doc_id, []))
                authors = sorted(pub_authors.get(doc_id, []))

                text_to_embed = (
                    f"Type: Publication. Title: {title}. "
                    f"Abstract: {abstract}. "
                    f"Publication Keywords: {', '.join(keywords) if keywords else 'None'}. "
                    f"Authors: {', '.join(authors) if authors else 'Unknown'}"
                )

                action = {"index": {"_index": INDEX_NAME, "_id": f"publication_{doc_id}"}}
                source = {"doc_id": doc_id, "entity_type": "publication", "title": title, "text_to_embed": text_to_embed}
                f.write(json.dumps(action, ensure_ascii=False) + "\n")
                f.write(json.dumps(source, ensure_ascii=False) + "\n")
                record_count += 1
                if max_docs and record_count >= max_docs:
                    break

        if max_docs and record_count >= max_docs:
            logger.info("Sample limit reached; skipping remaining nodes.")
            logger.info(f"Successfully wrote {record_count} documents to '{OUTPUT_FILE}'.")
            return

        if not projects.empty and "id" in projects.columns:
            for _, row in projects.iterrows():
                doc_id = str(row.get("id", "")).strip()
                if not doc_id:
                    continue
                title = _first_non_empty(row, ["title_en", "title", "project_title"], "Untitled Project")
                abstract = _first_non_empty(row, ["abstract_en", "abstract", "description", "summary"], "Not available")
                keywords = sorted(proj_keywords.get(doc_id, []))
                investigators = sorted(proj_investigators.get(doc_id, []))

                text_to_embed = (
                    f"Type: Project. Title: {title}. "
                    f"Abstract: {abstract}. "
                    f"Project Keywords: {', '.join(keywords) if keywords else 'None'}. "
                    f"Investigators: {', '.join(investigators) if investigators else 'Unknown'}"
                )

                action = {"index": {"_index": INDEX_NAME, "_id": f"project_{doc_id}"}}
                source = {"doc_id": doc_id, "entity_type": "project", "title": title, "text_to_embed": text_to_embed}
                f.write(json.dumps(action, ensure_ascii=False) + "\n")
                f.write(json.dumps(source, ensure_ascii=False) + "\n")
                record_count += 1
                if max_docs and record_count >= max_docs:
                    break

    logger.info(f"Successfully wrote {record_count} documents to '{OUTPUT_FILE}'.")


if __name__ == "__main__":
    build_bulk_from_merged()
