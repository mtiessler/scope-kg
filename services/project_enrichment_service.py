import re
import html
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm
from typing import Optional, Tuple, List
from bs4 import BeautifulSoup

from utils.utils import parse_year, titles_similar, years_overlap
from services import tiss_api
from services.models.project import Project
from services.models.relationship import Relationship

logger = logging.getLogger("rkg_engine")


def clean_text(value):
    if not value or value is None:
        return None

    text = str(value)
    soup = BeautifulSoup(text, "html.parser")
    text = soup.get_text(separator=" ")
    text = html.unescape(text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'&[a-zA-Z]+;', ' ', text)
    text = re.sub(r'&#\d+;', ' ', text)
    text = text.replace("\xa0", " ")
    text = text.replace("&nbsp;", " ")
    text = text.replace("\n", " ")
    text = text.replace("\r", " ")
    text = text.replace("\t", " ")
    text = re.sub(r'\s+', ' ', text)
    text = text.strip()
    return text if text else None


def enrich_project_by_id(project_id: str) -> Optional[Project]:
    url = tiss_api.get_api_url_project_id(project_id)
    root = tiss_api.fetch_xml_from_api(url)
    if root is None:
        logger.warning(f"[PROJECT ENRICH] No data for project {project_id}")
        return None

    ns = {"ns": "http://tiss.tuwien.ac.at/api/schemas/project/v3_0"}
    project_elem = root.find("ns:project", ns)
    if project_elem is None:
        return None

    project = Project(
        project_nr=project_id,
        short_description=clean_text(project_elem.findtext("ns:shortDescription", default=None, namespaces=ns)),
        title_original=clean_text(project_elem.findtext("ns:title/ns:de", default=None, namespaces=ns)),
        title_en=clean_text(project_elem.findtext("ns:title/ns:en", default=None, namespaces=ns)),
        abstract_original=clean_text(project_elem.findtext("ns:abstract/ns:de", default=None, namespaces=ns)),
        abstract_en=clean_text(project_elem.findtext("ns:abstract/ns:en", default=None, namespaces=ns)),
        contract_begin=project_elem.findtext("ns:contractBegin", default=None, namespaces=ns),
        contract_end=project_elem.findtext("ns:contractEnd", default=None, namespaces=ns),
        project_begin=project_elem.findtext("ns:projectBegin", default=None, namespaces=ns),
        project_end=project_elem.findtext("ns:projectEnd", default=None, namespaces=ns),
        project_form=project_elem.findtext("ns:projectForm", default=None, namespaces=ns),
        project_type=project_elem.findtext("ns:projectType", default=None, namespaces=ns),
    )

    for kw in project_elem.findall("ns:keywords/ns:keyword", ns):
        de_kw = kw.findtext("ns:de", default="", namespaces=ns)
        en_kw = kw.findtext("ns:en", default="", namespaces=ns)
        if de_kw:
            project.keywords_de.append(de_kw.strip())
            project.keywords.append(de_kw.strip())
        if en_kw:
            project.keywords_en.append(en_kw.strip())
            project.keywords.append(en_kw.strip())

    funding = project_elem.find("ns:financiers/ns:fundingSource", ns)
    if funding is not None:
        project.funding_type_de = funding.findtext("ns:fundingType/ns:de", default=None, namespaces=ns)
        project.funding_type_en = funding.findtext("ns:fundingType/ns:en", default=None, namespaces=ns)
        project.funder_name_de = funding.findtext("ns:funderName/ns:de", default=None, namespaces=ns)
        project.funder_name_en = funding.findtext("ns:funderName/ns:en", default=None, namespaces=ns)

    for topic in project_elem.findall(".//ns:researchTopics/ns:researchTopic", ns):
        tid = topic.get("id")
        perc = topic.get("percentage")
        if tid:
            try:
                project.research_topics[tid] = int(perc) if perc else 0
            except ValueError:
                project.research_topics[tid] = 0

    for area in project_elem.findall("ns:researchAreas/ns:researchArea", ns):
        area_id = area.get("id")
        if area_id:
            project.research_areas.append(area_id)

    logger.debug(f"[PROJECT ENRICH] Enriched project {project_id} "
                 f"({project.title_en or project.title_original})")
    return project


def enrich_project_by_person_name(proj: Project) -> Optional[Tuple[Project, List[Relationship]]]:
    if not proj.person or not isinstance(proj.person, str):
        logger.warning(f"[PROJECT ENRICH] Invalid or missing person field: {proj.person}")
        return None

    names = [n.strip() for n in proj.person.replace(";", ",").split(",") if n.strip()]
    ns = {"ns": "http://tiss.tuwien.ac.at/api/schemas/project/v3_0"}
    best_match, best_score = None, 0.0

    for name in names:
        search_url = tiss_api.get_api_url_projects_by_person_name(name)
        resp = tiss_api.fetch_data_from_api(search_url)

        if not resp or resp.get("total_results", 0) == 0:
            continue

        for result in resp["results"]:
            proj_id = result.get("id")
            detail_url_rest = result.get("detail_url_rest")
            if not detail_url_rest:
                continue

            root = tiss_api.fetch_xml_from_api(detail_url_rest)
            if root is None:
                continue

            project_elem = root.find("ns:project", ns)
            if project_elem is None:
                continue

            title_de = project_elem.findtext("ns:title/ns:de", default="", namespaces=ns)
            title_en = project_elem.findtext("ns:title/ns:en", default="", namespaces=ns)
            contract_begin = project_elem.findtext("ns:contractBegin", default=None, namespaces=ns)
            contract_end = project_elem.findtext("ns:contractEnd", default=None, namespaces=ns)

            start2, end2 = parse_year(contract_begin), parse_year(contract_end)

            score = 0.0
            if proj.title_original and (
                titles_similar(proj.title_original, title_de)
                or titles_similar(proj.title_original, title_en)
            ):
                score += 1.0
            if years_overlap(proj.start_year, proj.end_year, start2, end2):
                score += 0.5

            if score > best_score:
                best_score = score
                best_match = proj_id

        if best_match:
            break

    if best_match:
        enriched = enrich_project_by_id(best_match)
        if enriched:
            enriched.project_nr = best_match
            logger.info(
                f"[PROJECT ENRICH] Successfully enriched project by name '{proj.person}' "
                f"(ID={best_match}, title={enriched.title_en or enriched.title_original})"
            )

            rels = []
            for name in names:
                if name:
                    rels.append(Relationship(
                        type="PARTICIPATED_IN",
                        source=name,
                        target=best_match,
                        file="enrichment"
                    ))

            return enriched, rels

    logger.warning(f"[PROJECT ENRICH] No matching enriched project found for '{proj.person}'")
    return None


def enrich_single_project(proj: Project) -> Tuple[Project, List[Relationship]]:
    if proj.project_nr:
        enriched = enrich_project_by_id(proj.project_nr)
        if enriched:
            enriched.project_volume = enriched.project_volume or proj.project_volume
            enriched.currency = enriched.currency or proj.currency
            enriched.start_year = enriched.start_year or proj.start_year
            enriched.end_year = enriched.end_year or proj.end_year
            enriched.fields_of_research = enriched.fields_of_research or proj.fields_of_research
            enriched.fields_of_research_code = enriched.fields_of_research_code or proj.fields_of_research_code
            enriched.research_area = enriched.research_area or proj.research_area
            enriched.research_area_code = enriched.research_area_code or proj.research_area_code
            enriched.abstract_original = enriched.abstract_original or proj.abstract_original
            enriched.abstract_en = enriched.abstract_en or proj.abstract_en
            enriched.title_original = enriched.title_original or proj.title_original
            enriched.title_en = enriched.title_en or proj.title_en
            enriched.file = proj.file or enriched.file
            return enriched, []
        return proj, []
    else:
        result = enrich_project_by_person_name(proj) if proj.person else None
        if result:
            enriched, rels = result
            enriched.project_volume = proj.project_volume or enriched.project_volume
            enriched.currency = proj.currency or enriched.currency
            enriched.start_year = proj.start_year or enriched.start_year
            enriched.end_year = proj.end_year or enriched.end_year
            return enriched, rels
    return proj, []


def enrich_projects(projects: List[Project], max_workers: int = 8) -> Tuple[List[Project], List[Relationship]]:
    if not projects:
        logger.info("[PROJECT ENRICH] No projects to enrich.")
        return [], []

    logger.info(f"[PROJECT ENRICH] Starting enrichment for {len(projects)} projects (workers={max_workers})")

    enriched_projects, all_relationships = [], []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(enrich_single_project, proj): proj for proj in projects}

        for future in tqdm(as_completed(futures), total=len(futures),
                           desc="Enriching projects", unit="project"):
            try:
                enriched, rels = future.result()
                enriched_projects.append(enriched)
                all_relationships.extend(rels)
            except Exception as e:
                logger.error(f"[PROJECT ENRICH] Error enriching project: {e}")

    logger.info(f"[PROJECT ENRICH] Finished enrichment → {len(enriched_projects)} projects, {len(all_relationships)} new relationships")
    return enriched_projects, all_relationships
