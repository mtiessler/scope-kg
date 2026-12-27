import os
import pandas as pd
import logging

# ----------------------------------------------------
# CONFIG
# ----------------------------------------------------
BASE_DIR = os.path.dirname(__file__)
DATA_TO_FIX = os.path.join(BASE_DIR, "data_to_fix")
DATA_FIXED = os.path.join(BASE_DIR, "data_fixed")
BACKUP_DIR = os.path.join(DATA_TO_FIX, "backups")

PERSON_NODES_FILE = os.path.join(DATA_FIXED, "008_Person_nodes.csv")
PUBLICATION_NODES_FILE = os.path.join(DATA_TO_FIX, "Publication_nodes.csv")

PERSON_PUB_REL_FILE = os.path.join(DATA_TO_FIX, "Person_Publication_relationships.csv")
PERSON_AFF_REL_FILE = os.path.join(DATA_TO_FIX, "Person_Affiliation_relationships.csv")

RELATIONSHIP_OUTPUTS = {
    "affiliation": "105_affiliated_with_relationships.csv",
    "authored": "106_authored_relationships.csv"
}

# ----------------------------------------------------
# LOGGER
# ----------------------------------------------------
logger = logging.getLogger("update_oids")
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)


# ----------------------------------------------------
# HELPERS
# ----------------------------------------------------
def create_id_mapping(df, external_col, internal_col, name="mapping"):
    """Builds mapping external_id → internal_id"""
    mapping = {}
    for _, row in df.iterrows():
        external = str(row.get(external_col, "")).strip()
        internal = str(row.get(internal_col, "")).strip()

        if (
            external
            and internal
            and external.lower() not in ("none", "nan", "")
            and internal.lower() not in ("none", "nan", "")
        ):
            mapping[external] = internal

    logger.info(f"Created {name}: {len(mapping)} pairs ({external_col} → {internal_col})")
    return mapping


def update_relationship_file(file_path, person_mapping, output_filename, pub_mapping=None):
    """Updates start_id and optionally end_id in relationship tables."""
    try:
        if not os.path.exists(file_path):
            logger.warning(f"File not found: {file_path}")
            return False

        df = pd.read_csv(file_path, dtype=str).fillna("")
        original_count = len(df)

        # Detect ID columns
        start_col = "start_id" if "start_id" in df.columns else ":START_ID" if ":START_ID" in df.columns else None
        end_col = "end_id" if "end_id" in df.columns else ":END_ID" if ":END_ID" in df.columns else None

        if not start_col:
            logger.warning(f"No start_id column found in {file_path}")
            return False

        # Backup original
        os.makedirs(BACKUP_DIR, exist_ok=True)
        backup_path = os.path.join(BACKUP_DIR, os.path.basename(file_path))
        df.to_csv(backup_path, index=False)
        logger.info(f"Backup saved: {backup_path}")

        updated_start = 0
        updated_end = 0
        unmatched_persons = set()
        unmatched_pubs = set()

        for idx, row in df.iterrows():
            start_id = str(row[start_col]).strip()

            # PERSON UPDATE
            if start_id in person_mapping:
                df.at[idx, start_col] = person_mapping[start_id]
                updated_start += 1
            elif start_id:
                unmatched_persons.add(start_id)

            # PUBLICATION UPDATE (optional)
            if pub_mapping and end_col:
                end_id = str(row[end_col]).strip()
                if end_id in pub_mapping:
                    df.at[idx, end_col] = pub_mapping[end_id]
                    updated_end += 1
                elif end_id:
                    unmatched_pubs.add(end_id)

        # Save updated file
        output_path = os.path.join(DATA_FIXED, output_filename)
        df.to_csv(output_path, index=False)

        logger.info(f"Updated {file_path}:")
        logger.info(f"  - Rows: {original_count}")
        logger.info(f"  - Updated start_id (Person → canonical id): {updated_start}")

        if unmatched_persons:
            logger.info(f"  - Unmatched person IDs: {len(unmatched_persons)} | sample: {list(unmatched_persons)[:10]}")

        if pub_mapping:
            logger.info(f"  - Updated end_id (Pub → DOI): {updated_end}")
            if unmatched_pubs:
                logger.info(f"  - Unmatched publication IDs: {len(unmatched_pubs)} | sample: {list(unmatched_pubs)[:10]}")

        logger.info(f"Saved updated file: {output_path}")
        return True

    except Exception as e:
        logger.error(f"Error updating {file_path}: {e}")
        return False


# ----------------------------------------------------
# MAIN
# ----------------------------------------------------
def main():
    logger.info("=== Updating relationship files with new person IDs and DOIs ===")

    # Load Person nodes
    logger.info(f"Loading Person nodes: {PERSON_NODES_FILE}")
    try:
        person_df = pd.read_csv(PERSON_NODES_FILE, dtype=str).fillna("")
    except FileNotFoundError:
        logger.error(f"❌ Person nodes file NOT FOUND: {PERSON_NODES_FILE}")
        return

    if "id" not in person_df.columns:
        logger.error("❌ Person file missing 'id' column.")
        return

    if "scopus_id" not in person_df.columns:
        logger.error("❌ Person file missing 'scopus_id' column.")
        return

    person_mapping = create_id_mapping(person_df, "scopus_id", "id", name="person_mapping")

    # Load Publications
    logger.info(f"Loading Publications: {PUBLICATION_NODES_FILE}")
    try:
        pub_df = pd.read_csv(PUBLICATION_NODES_FILE, dtype=str).fillna("")
    except FileNotFoundError:
        logger.error(f"❌ Publication nodes file not found: {PUBLICATION_NODES_FILE}")
        return

    if not {"pubid_scopus", "doi"}.issubset(pub_df.columns):
        logger.error("❌ Publication_nodes.csv must contain pubid_scopus and doi.")
        return

    publication_mapping = create_id_mapping(pub_df, "pubid_scopus", "doi", name="publication_mapping")

    # Run updates
    success_aff = update_relationship_file(
        PERSON_AFF_REL_FILE, person_mapping, RELATIONSHIP_OUTPUTS["affiliation"]
    )

    success_pub = update_relationship_file(
        PERSON_PUB_REL_FILE, person_mapping, RELATIONSHIP_OUTPUTS["authored"],
        pub_mapping=publication_mapping
    )

    logger.info("=" * 50)
    logger.info("UPDATE COMPLETE")
    logger.info(f"Affiliation updated: {success_aff}")
    logger.info(f"Publication updated: {success_pub}")
    logger.info(f"Outputs in: {DATA_FIXED}")
    logger.info(f"Backups in: {BACKUP_DIR}")


if __name__ == "__main__":
    main()
