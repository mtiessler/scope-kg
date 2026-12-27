import pandas as pd
import logging
from concurrent.futures import ProcessPoolExecutor, as_completed

from services.patent_extraction_service import process_patents
from services.project_extraction_service import process_projects, load_and_clean_csv
from utils.utils import load_mapping

logger = logging.getLogger("rkg_engine")
logger.setLevel(logging.INFO)


def process_file(file_path, entity_type, mapping):
    df = load_and_clean_csv(file_path)

    if entity_type == "patent":
        return process_patents(df, file_path, mapping)
    elif entity_type == "project":
        return process_projects(df, file_path, mapping)
    else:
        raise ValueError(f"Unsupported entity type: {entity_type}")


def process_entity_category(category, file_mapping_pairs, entity_type):
    if not file_mapping_pairs:
        logger.info(f"[{category}] No files found for entity extraction")
        return []

    logger.info(f"[{category}] Processing {len(file_mapping_pairs)} files...")

    results = []
    with ProcessPoolExecutor() as executor:
        futures = [
            executor.submit(extract_entities_from_file, f, m, entity_type)
            for f, m in file_mapping_pairs
        ]
        for future in as_completed(futures):
            try:
                result = future.result()
                results.append(result)
                logger.info(
                    f"[{category}] Completed {result.file} "
                    f"({len(result.entities)} entities, "
                    f"{len(result.relationships)} relationships)"
                )
            except Exception as e:
                logger.error(f"[{category}] Error processing file: {e}")

    return results


def extract_entities_from_files(pat_files, proj_files, pub_files):
    pub_results = process_entity_category("PUBLICATIONS", pub_files, "publication")
    pat_results = process_entity_category("PATENTS", pat_files, "patent")
    proj_results = process_entity_category("PROJECTS", proj_files, "project")
    return pub_results + pat_results + proj_results


def extract_entities_from_file(file_path, mapping_file, entity_type):
    logger.info(
        f"[ENGINE] Extracting {entity_type.upper()} from {file_path} "
        f"(mapping: {mapping_file})"
    )

    mapping = load_mapping(mapping_file)

    result = process_file(str(file_path), entity_type, mapping)

    logger.info(
        f"[ENGINE] Finished {entity_type.upper()} from {file_path} → "
        f"{len(result.entities)} entities, {len(result.relationships)} relationships"
    )

    return result