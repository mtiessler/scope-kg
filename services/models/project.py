from dataclasses import dataclass, field
from typing import Optional, List, Dict


@dataclass
class Project:
    # Core IDs & titles
    project_nr: Optional[str] = None
    short_description: Optional[str] = None
    title_original: Optional[str] = None
    title_en: Optional[str] = None
    person: Optional[str] = None # if we dont have tiss id, we need the name :/

    # Dates (from Dimensions / TISS)
    start_year: Optional[int] = None
    end_year: Optional[int] = None
    project_begin: Optional[str] = None
    project_end: Optional[str] = None
    contract_begin: Optional[str] = None
    contract_end: Optional[str] = None

    # Types (from TISS)
    project_form: Optional[str] = None
    project_type: Optional[str] = None

    # Abstracts
    abstract_original: Optional[str] = None
    abstract_en: Optional[str] = None

    # Research classification (from ProjektDB CSV)
    fields_of_research: Optional[str] = None
    fields_of_research_code: Optional[str] = None
    research_area: Optional[str] = None
    research_area_code: Optional[str] = None

    # Keywords (kept in-memory; exporter drops these columns)
    keywords: List[str] = field(default_factory=list)
    keywords_de: List[str] = field(default_factory=list)
    keywords_en: List[str] = field(default_factory=list)

    # Financials (Dimensions / ProjektDB)
    project_volume: Optional[str] = None
    currency: Optional[str] = None

    # Funding (from TISS)
    funding_type_de: Optional[str] = None
    funding_type_en: Optional[str] = None
    funder_name_de: Optional[str] = None
    funder_name_en: Optional[str] = None

    # Enrichment extras (from TISS v3 XML)
    research_topics: Dict[str, int] = field(default_factory=dict)  # topic_id -> percentage
    research_areas: List[str] = field(default_factory=list)        # list of area IDs

    # Provenance
    file: Optional[str] = None
