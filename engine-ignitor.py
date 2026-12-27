import logging
import time
from utils.utils import count_elements
from services.file_data_extraction_service import extract_data_and_mappers, extract_yaml_mappers
from services.entity_extraction_service import extract_entities_from_files
from services.enrichment_service import enrich
from services.merge_service import merge_all
from services.serialization_service import serialize_all

logger = logging.getLogger("rkg_engine")
logger.setLevel(logging.INFO)

if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    ch.setFormatter(formatter)
    logger.addHandler(ch)


def log_entity_summary(prefix, results):
    entity_counts = count_elements(results)
    total_entities = sum(entity_counts.values())
    total_relationships = sum(len(r.relationships) for r in results)

    details = ", ".join(f"{etype}: {count}" for etype, count in entity_counts.items())
    logger.info(f"{prefix} Totals → {total_entities} entities "
                f"({details}) and {total_relationships} relationships")


def engine_ignition():
    start_time = time.time()
    logger.info("[ENGINE] Starting RKG ingestion engine")

    # ---------------------
    # 1 - File Loading Phase
    # ---------------------
    logger.info("[ENGINE] Loading file layout and INPUT mappings...")
    pat_files, proj_files, pub_files = extract_data_and_mappers("input")
    logger.info("[ENGINE] Input file loading successful")

    # ---------------------
    # Entity Extraction Phase
    # ---------------------
    logger.info("[ENGINE] Running entity extraction...")
    extracted_entities = extract_entities_from_files(pat_files, proj_files, pub_files)
    log_entity_summary("[ENGINE]", extracted_entities)
    logger.info("[ENGINE] Entity extraction complete.")

    # ---------------------
    # Enrichment Phase
    # ---------------------
    logger.info("[ENGINE] Running entity enrichment...")
    enriched_entities, enriched_relationships = enrich(extracted_entities)
    logger.info("[ENGINE] Entity enrichment complete.")

    # ---------------------
    # Scientific taxonomy alignment (we won't tackle this now...)
    # ---------------------
    logger.info("[ENGINE] Aligning taxonomy...")
    logger.info("[ENGINE] Taxonomy alignment complete.")

    # ---------------------
    # Merge Phase
    # ---------------------
    logger.info("[ENGINE] Merging results...")
    merged_entities, merged_relationships = merge_all(enriched_entities, enriched_relationships)
    logger.info("[ENGINE] Merging complete.")

    # ---------------------
    # Serialization Phase
    # ---------------------
    logger.info("[ENGINE] Serializing to CSV...")

    # Load output mappers
    pat_output_maps, proj_output_maps, pub_output_maps = extract_yaml_mappers("output", load_content=True)

    logger.info(f"[ENGINE] Loaded {len(pat_output_maps)} patent output mappers")
    logger.info(f"[ENGINE] Loaded {len(proj_output_maps)} project output mappers")
    logger.info(f"[ENGINE] Loaded {len(pub_output_maps)} publication output mappers")

    output_mappers = pat_output_maps + proj_output_maps + pub_output_maps

    if not output_mappers:
        logger.error("[ENGINE] No output mappers found! Check your file_layout.yaml and output YAML files.")
        return extracted_entities

    serialize_all(
        merged_entities,
        merged_relationships,
        output_mappers=output_mappers
    )

    logger.info("[ENGINE] Serialization complete.")

    # ---------------------
    # Neo4j Ingestion Phase
    # ---------------------
    '''
    logger.info("[ENGINE] Starting Neo4j ingestion process...")

    db = Neo4jDatabase()
    importer = Neo4jImporter(db)
    importer.import_cypher_scripts()
    importer.import_csvs()
    db.close()
    logger.info("[ENGINE] Neo4j ingestion complete.")
    '''

    # ---------------------
    # Wrap-Up Phase
    # ---------------------
    elapsed_time = time.time() - start_time
    logger.info(f"[ENGINE] RKG ingestion engine finished in {elapsed_time:.2f} seconds")

    return extracted_entities


if __name__ == "__main__":
    engine_ignition()
