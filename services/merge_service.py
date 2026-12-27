import logging
import pandas as pd
from services.models.patent import Patent
from services.models.project import Project
from services.models.person import Person
from services.models.keyword import Keyword
from services.models.relationship import Relationship
from utils.utils import to_dataframe

logger = logging.getLogger("rkg_engine")


def merge_entities_by_type(all_entities):
    type_map = {
        "Person": Person,
        "Project": Project,
        "Patent": Patent,
        "Keyword": Keyword,
    }

    merged = {}

    for entity_type, cls in type_map.items():
        df = to_dataframe(all_entities, cls)
        if not df.empty:
            merged[entity_type] = df
            logger.info(f"[MERGE] Merged {len(df)} {entity_type} entities")
        else:
            merged[entity_type] = pd.DataFrame()

    return merged


def merge_relationships(all_relationships):
    rels_df = to_dataframe(all_relationships, Relationship)

    if not rels_df.empty:
        logger.info(f"[MERGE] Merged {len(rels_df)} relationships")

    return rels_df


def merge_all(all_entities, all_relationships):
    logger.info("[MERGE] Starting merge of entities and relationships...")

    merged_entities = merge_entities_by_type(all_entities)
    merged_relationships = merge_relationships(all_relationships)

    logger.info("[MERGE] Merge complete.")
    return merged_entities, merged_relationships
