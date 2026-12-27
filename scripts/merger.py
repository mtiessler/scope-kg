import os
import logging
import pandas as pd

# ====================================================
# CONFIG
# ====================================================

BASE_DIR = os.path.dirname(__file__)

PERSON_FILES = [
    "002_Person_nodes.csv",
    "008_Person_nodes.csv",
    "027_Person_nodes.csv",
    "029_Person_nodes.csv",
]

OUTPUT_DIR = os.path.join(BASE_DIR, "merged_output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

OUTPUT_PERSON = os.path.join(OUTPUT_DIR, "000_Person_nodes_merged.csv")
OUTPUT_MAPPING = os.path.join(OUTPUT_DIR, "000_person_id_mapping.csv")

LABEL_MAP = {
    "invented": ("Person", "Patent"),
    "participated_in": ("Person", "Project"),
    "project_has_keyword": ("Project", "Keyword"),
    "located_in": ("Affiliation", "Country"),
    "parent_of": ("Affiliation", "Affiliation"),
    "affiliated_with": ("Person", "Affiliation"),
    "authored": ("Person", "Publication"),
    "influences": ("Affiliation", "Affiliation"),
    "ext_collaboration": ("Person", "Person"),
    "close_collaboration": ("Person", "Person"),
    "coauthor": ("Person", "Person"),
    "publication_has_keyword": ("Publication", "Keyword"),
    "delegation": ("TUWienOrgUnit", "Function"),
    "branch": ("TUWienOrgUnit", "TUWienOrgUnit"),
    "component": ("TUWienOrgUnit", "TUWienOrgUnit"),
    "deanery": ("TUWienOrgUnit", "TUWienOrgUnit"),
    "research": ("TUWienOrgUnit", "TUWienOrgUnit"),
    "support_branch": ("TUWienOrgUnit", "TUWienOrgUnit"),
    "support": ("TUWienOrgUnit", "TUWienOrgUnit"),
    "role": ("Function", "Person"),
    "research_profile": ("Person", "Keyword"),
}

# ====================================================
# LOGGER
# ====================================================

logger = logging.getLogger("merge_orcid_only")
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(asctime)s - %(message)s"))
    logger.addHandler(handler)

# ====================================================
# HELPERS
# ====================================================

def normalize_id(val):
    s = str(val).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s

def choose_best_id(ids):
    clean = [normalize_id(i) for i in ids if str(i).strip()]
    if not clean:
        return ""
    non_zero = [i for i in clean if not i.startswith("0")]
    candidates = non_zero if non_zero else clean
    return sorted(candidates)[0]

def merge_group_rows(group_df, canonical_id):
    merged = {}
    for col in group_df.columns:
        if col == "id":
            merged[col] = canonical_id
            continue
        vals = [
            str(v).strip()
            for v in group_df[col].tolist()
            if str(v).strip() not in ("", "nan", "None")
        ]
        merged[col] = "" if not vals else " ; ".join(sorted(set(vals)))
    return pd.Series(merged)

def log_orcid_merge(orcid, group, canonical):
    logger.info("----------------------------------------------------------------")
    logger.info(f"ORCID MERGE DETECTED: {orcid}")
    for _, r in group.iterrows():
        logger.info(
            f"  src={r['source_file']} | id={normalize_id(r['id'])} | "
            f"{r.get('first_name','')} {r.get('last_name','')}"
        )
    logger.info(f"  → chosen canonical ID: {canonical}")
    logger.info("----------------------------------------------------------------")

def detect_relationship_type(file):
    if not file.endswith("_relationships.csv"):
        return ""
    no_prefix = file.split("_", 1)[1]
    return no_prefix.replace("_relationships.csv", "")

# ====================================================
# MERGE PERSON NODES (ORCID ONLY)
# ====================================================

def merge_person_nodes():
    frames = []

    # Load all sources
    for fname in PERSON_FILES:
        path = os.path.join(BASE_DIR, fname)
        if not os.path.exists(path):
            logger.warning(f"Missing: {fname}")
            continue

        df = pd.read_csv(path, dtype=str).fillna("")
        df["source_file"] = fname

        if "id" not in df.columns:
            df["id"] = ""

        df["id"] = df["id"].apply(normalize_id)
        frames.append(df)
        logger.info(f"Loaded {len(df)} rows from {fname}")

    df_all = pd.concat(frames, ignore_index=True)

    for col in ["id", "orcid"]:
        if col not in df_all.columns:
            df_all[col] = ""

    df_all["id"] = df_all["id"].apply(normalize_id)

    id_map = {normalize_id(i): normalize_id(i) for i in df_all["id"].tolist()}

    # ORCID-based merging only
    logger.info("=== ORCID-ONLY MERGING ===")

    grouped = df_all[df_all["orcid"] != ""].groupby("orcid")
    merge_count = 0

    for orcid_val, group in grouped:
        if len(group) < 2:
            continue

        ids = group["id"].unique()
        canonical = choose_best_id(ids)

        log_orcid_merge(orcid_val, group, canonical)

        for oid in ids:
            id_map[normalize_id(oid)] = canonical

        merge_count += 1

    logger.info(f"Total ORCID merge groups: {merge_count}")

    df_all["canonical_id"] = df_all["id"].apply(lambda x: id_map.get(x, x))

    merged_rows = []
    for canon_id, group in df_all.groupby("canonical_id"):
        merged_rows.append(merge_group_rows(group, canon_id))

    merged_df = pd.DataFrame(merged_rows)
    merged_df["id"] = merged_df["id"].apply(normalize_id)

    # Produce mapping file
    mapping = []
    for old, new in id_map.items():
        if old != new:
            mapping.append({"old_id": old, "new_id": new})
    mapping_df = pd.DataFrame(mapping).drop_duplicates()

    merged_df.to_csv(OUTPUT_PERSON, index=False)
    mapping_df.to_csv(OUTPUT_MAPPING, index=False)

    logger.info(f"Saved merged: {OUTPUT_PERSON}")
    logger.info(f"Saved mapping: {OUTPUT_MAPPING}")

    return merged_df, mapping_df

# ====================================================
# UPDATE RELATIONSHIPS
# ====================================================

def update_relationship_files(mapping_df):
    if mapping_df is None or mapping_df.empty:
        logger.info("No merges → skip relationship rewriting.")
        return

    mapping_df["old_id"] = mapping_df["old_id"].apply(normalize_id)
    mapping_df["new_id"] = mapping_df["new_id"].apply(normalize_id)
    id_map = dict(zip(mapping_df["old_id"], mapping_df["new_id"]))

    rel_files = [f for f in os.listdir(BASE_DIR) if f.endswith("_relationships.csv")]

    for rel_file in rel_files:
        path = os.path.join(BASE_DIR, rel_file)
        rel_type = detect_relationship_type(rel_file)

        if rel_type not in LABEL_MAP:
            df = pd.read_csv(path, dtype=str).fillna("")
            for col in ["start_id", ":START_ID", "end_id", ":END_ID"]:
                if col in df.columns:
                    df[col] = df[col].apply(normalize_id)
            df.to_csv(os.path.join(OUTPUT_DIR, rel_file), index=False)
            continue

        start_label, end_label = LABEL_MAP[rel_type]
        touches_start = start_label == "Person"
        touches_end = end_label == "Person"

        df = pd.read_csv(path, dtype=str).fillna("")
        for col in ["start_id", ":START_ID", "end_id", ":END_ID"]:
            if col in df.columns:
                df[col] = df[col].apply(normalize_id)

        updated_start = updated_end = 0
        examples = []

        if touches_start:
            col = "start_id" if "start_id" in df.columns else ":START_ID"
            for i, v in df[col].items():
                if v in id_map:
                    new = id_map[v]
                    if new != v:
                        df.at[i, col] = new
                        updated_start += 1
                        if len(examples) < 5:
                            examples.append(f"{v} → {new} (start)")

        if touches_end:
            col = "end_id" if "end_id" in df.columns else ":END_ID"
            for i, v in df[col].items():
                if v in id_map:
                    new = id_map[v]
                    if new != v:
                        df.at[i, col] = new
                        updated_end += 1
                        if len(examples) < 5:
                            examples.append(f"{v} → {new} (end)")

        df.to_csv(os.path.join(OUTPUT_DIR, rel_file), index=False)

        logger.info(
            f"{rel_file}: updated start={updated_start}, updated end={updated_end}"
        )
        for e in examples:
            logger.info(f"   {e}")

# ====================================================
# MAIN
# ====================================================

def main():
    merged, mapping = merge_person_nodes()
    update_relationship_files(mapping)
    logger.info("=== DONE ===")

if __name__ == "__main__":
    main()
