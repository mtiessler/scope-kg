import logging
import os
import sys
from pathlib import Path
import pandas as pd
from services.person_enrichment_service import enrich_persons


logger = logging.getLogger("repositum")
logger.setLevel(logging.INFO)

handler = logging.StreamHandler()
formatter = logging.Formatter("[%(levelname)s] %(message)s")
handler.setFormatter(formatter)
logger.addHandler(handler)

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))


def _norm_id(val):
    if val is None:
        return ""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def enrich_persons_batched(persons_df, batch_size):
    if persons_df.empty:
        logger.info("[ENRICH] No persons to enrich.")
        return persons_df

    batches = []
    total = len(persons_df)
    logger.info(f"[ENRICH] Starting batched enrichment for {total} persons (batch_size={batch_size})")

    for start in range(0, total, batch_size):
        end = min(start + batch_size, total)
        batch = persons_df.iloc[start:end]
        logger.info(f"[ENRICH] Enriching batch {start}-{end - 1} (size={len(batch)})")

        try:
            enriched_batch = enrich_persons(batch, batch_size=batch_size)
            batches.append(enriched_batch)
        except Exception as e:
            logger.error(f"[ENRICH] Error enriching batch {start}-{end - 1}: {e}")

    if not batches:
        logger.error("[ENRICH] No successful batches returned.")
        return pd.DataFrame()

    enriched = pd.concat(batches, ignore_index=True)
    logger.info(f"[ENRICH] Batched enrichment complete: {len(enriched)} records")
    return enriched


def main():
    input_override = os.getenv("REPOSITUM_INPUT_PATH", "").strip()
    output_override = os.getenv("REPOSITUM_OUTPUT_DIR", "").strip()

    input_path = Path(input_override) if input_override else ROOT / "data" / "papers" / "reposiTUm" / "reposiTUm_Publ_2018-2025_01042025.xlsx"
    if not input_path.is_absolute():
        input_path = (ROOT / input_path).resolve()

    output_dir = Path(output_override) if output_override else ROOT / "data" / "papers" / "reposiTUm" / "out"
    if not output_dir.is_absolute():
        output_dir = (ROOT / output_dir).resolve()
    output_dir.mkdir(exist_ok=True, parents=True)

    logger.info(f"Loading Excel file: {input_path}")

    df = pd.read_excel(input_path, dtype=str).fillna("")

    df = df[df["DOI"].str.strip() != ""].copy()
    logger.info(f"Rows after DOI filtering: {len(df)}")

    if df.empty:
        logger.warning("No publications with DOI found. Aborting.")
        return

    logger.info("Creating publication nodes...")

    pubs = (
        df[["DOI", "Title", "PubID reposiTUm", "Abstract EN"]]
        .drop_duplicates()
        .rename(columns={
            "DOI": "id",
            "Title": "title",
            "PubID reposiTUm": "reposiTUm_id",
            "Abstract EN": "abstract"
        })
    )

    pubs.to_csv(output_dir / "031_Publication_nodes.csv", index=False)
    logger.info(f"Generated 031_Publication_nodes.csv ({len(pubs)} rows)")

    logger.info("Creating keyword nodes...")

    # Filter for English keywords only and normalize to title case
    kw = (
        df[df["Keyword[Language]"] == "en"][["Keyword"]]
        .drop_duplicates()
    )
    kw["id"] = kw["Keyword"].str.title()  # Normalize to "Abc Def" format
    kw["keyword"] = kw["id"]
    kw = kw[["id", "keyword"]].drop_duplicates()

    kw.to_csv(output_dir / "030_Keyword_nodes.csv", index=False)
    logger.info(f"Generated 030_Keyword_nodes.csv ({len(kw)} rows)")

    logger.info("Preparing and enriching persons...")

    persons = (
        df[["PersNr", "PersName"]]
        .drop_duplicates()
        .rename(columns={"PersNr": "id", "PersName": "full_name"})
    )
    persons["id"] = persons["id"].map(_norm_id)

    logger.info(f"Unique persons found: {len(persons)}")

    enriched = enrich_persons_batched(persons, batch_size=100)

    if enriched.empty:
        logger.error("Enrichment returned no persons. Skipping person-related exports.")
        source_to_oid = {}
    else:
        enriched = enriched.rename(columns={"id": "source_id"})
        enriched = enriched.rename(columns={"oid": "id"})
        enriched["source_id"] = enriched["source_id"].map(_norm_id)
        enriched["id"] = enriched["id"].map(_norm_id)

        enriched = enriched[
            enriched["id"].notna() & (enriched["id"].astype(str).str.strip() != "")
        ]

        logger.info(f"Persons with valid oid: {len(enriched)}")

        person_cols = [
            "id", "tiss_id", "first_name", "last_name",
            "preceding_titles", "postpositioned_titles",
            "card_uri", "picture_uri", "emails", "phone_numbers",
            "addresses", "websites", "orcid", "scopus_id", "h_index"
        ]

        for col in person_cols:
            if col not in enriched.columns:
                enriched[col] = ""

        final_persons = enriched[person_cols].drop_duplicates()
        final_persons.to_csv(output_dir / "029_Person_nodes.csv", index=False)
        logger.info(f"Generated 029_Person_nodes.csv ({len(final_persons)} rows)")

        logger.info("Building PersNr → OID mapping...")
        source_to_oid = (
            enriched[["source_id", "id"]]
            .drop_duplicates()
            .set_index("source_id")["id"]
            .to_dict()
        )
        logger.info(f"Mapping entries: {len(source_to_oid)}")

    logger.info("Creating person → publication relationships (AUTHORED)...")

    if not source_to_oid:
        logger.warning("Skipping person-publication relationships (no persons enriched).")
    else:
        # FIXED: Person AUTHORED Publication (Person → Publication)
        rel_pp = (
            df[df["PersNr"].str.strip() != ""][["PersNr", "DOI"]]
            .drop_duplicates()
            .rename(columns={"PersNr": "start_id", "DOI": "end_id"})  # Person → Publication
        )

        rel_pp["start_id"] = rel_pp["start_id"].map(lambda x: source_to_oid.get(_norm_id(x), None))
        rel_pp = rel_pp.dropna(subset=["start_id"])

        rel_pp["type"] = "AUTHORED"
        rel_pp["file"] = "029_Person_nodes.csv"

        rel_pp.to_csv(output_dir / "121_authored_relationships.csv", index=False)
        logger.info(f"Generated 121_authored_relationships.csv ({len(rel_pp)} rows)")

    logger.info("Creating publication → keyword relationships...")

    rel_pk = (
        df[(df["Keyword[Language]"] == "en") & (df["Keyword"].str.strip() != "")]
        [["DOI", "Keyword"]]
        .drop_duplicates()
    )
    rel_pk["end_id"] = rel_pk["Keyword"].str.title()  # Normalize to match keyword nodes
    rel_pk = rel_pk[["DOI", "end_id"]].rename(columns={"DOI": "start_id"})

    rel_pk["type"] = "HAS_KEYWORD"
    rel_pk["file"] = "031_Publication_nodes.csv"

    rel_pk.to_csv(output_dir / "122_publication_has_keyword_relationships.csv", index=False)
    logger.info(f"Generated 122_publication_has_keyword_relationships.csv ({len(rel_pk)} rows)")

    logger.info(f"All CSV exports completed successfully in: {output_dir}")


if __name__ == "__main__":
    main()
