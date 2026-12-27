import logging
import pandas as pd
import uuid

from dataclasses import fields
from services.models.person import Person
from services.models.project import Project
from services.models.relationship import Relationship
from services.person_enrichment_service import enrich_persons as sv_enrich_persons
from services.project_enrichment_service import enrich_projects as sv_enrich_projects

from utils.utils import flatten_results

logger = logging.getLogger("rkg_engine")


def enrich_projects(entities, relationships):
    projects = [e for e in entities if isinstance(e, Project)]
    if not projects:
        logger.info("[ENRICH] No projects to enrich.")
        return entities, relationships

    logger.info(f"[ENRICH] Enriching {len(projects)} projects...")

    enriched_projects, new_relationships = sv_enrich_projects(projects)

    non_projects = [e for e in entities if not isinstance(e, Project)]
    entities = non_projects + enriched_projects
    relationships = relationships + new_relationships

    logger.info(
        f"[ENRICH] Finished project enrichment → "
        f"{len(enriched_projects)} projects enriched, "
        f"{len(non_projects)} other entities preserved"
    )
    return entities, relationships


def deduplicate_persons(persons_df):
    before = len(persons_df)
    persons_df = persons_df.drop_duplicates(subset=["tiss_id", "name"], keep="first")
    dropped = before - len(persons_df)
    if dropped > 0:
        logger.info(f"[ENRICH] Deduplicated {dropped} persons")
    return persons_df


def ensure_person_oids(persons):
    for p in persons:
        if not p.oid or str(p.oid).strip() == "" or str(p.oid) == "None":
            p.oid = str(uuid.uuid4())
            logger.debug(f"[ENRICH] Generated oid for person: {p.name}")
    return persons


def build_id_map(persons):
    id_map = {}
    for p in persons:
        person_id = p.oid

        if p.original_name:
            id_map[p.original_name] = person_id
        if p.name:
            id_map[p.name] = person_id
        if p.tiss_id:
            id_map[p.tiss_id] = person_id

    return id_map


def rewrite_relationships(relationships, id_map):
    updated = []
    for rel in relationships:
        new_source = id_map.get(rel.source, rel.source)
        updated.append(
            Relationship(
                type=rel.type,
                source=new_source,
                target=rel.target,
                file=rel.file,
            )
        )
    return updated


def enrich_persons(entities, relationships):
    persons = [e for e in entities if isinstance(e, Person)]
    if not persons:
        logger.info("[ENRICH] No persons to enrich.")
        return entities, relationships

    logger.info(f"[ENRICH] Enriching {len(persons)} persons...")
    persons_df = pd.DataFrame([p.__dict__ for p in persons])

    enriched_persons_df = sv_enrich_persons(persons_df)

    enriched_persons_df = deduplicate_persons(enriched_persons_df)

    allowed_fields = {f.name for f in fields(Person)}
    enriched_persons_df = enriched_persons_df[[c for c in enriched_persons_df.columns if c in allowed_fields]]

    enriched_persons = [Person(**row.to_dict()) for _, row in enriched_persons_df.iterrows()]

    enriched_persons = ensure_person_oids(enriched_persons)

    non_persons = [e for e in entities if not isinstance(e, Person)]
    entities = non_persons + enriched_persons

    id_map = build_id_map(enriched_persons)
    relationships = rewrite_relationships(relationships, id_map)

    logger.info(
        f"[ENRICH] Finished person enrichment → "
        f"{len(enriched_persons)} persons enriched, "
        f"{len(non_persons)} other entities preserved"
    )
    return entities, relationships


def enrich(results):
    logger.info("[ENRICH] Preparing data for enrichment...")

    entities, relationships = flatten_results(results)
    entities, relationships = enrich_projects(entities, relationships)
    entities, relationships = enrich_persons(entities, relationships)

    logger.info(
        f"[ENRICH] Final enrichment complete → {len(entities)} entities, "
        f"{len(relationships)} relationships"
    )

    return entities, relationships