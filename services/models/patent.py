from dataclasses import dataclass
from typing import Optional

@dataclass
class Patent:
    id: str
    # todo fix, no appearing
    application_nr: Optional[str] = None
    family_id: Optional[str] = None
    title: Optional[str] = None
    year_patented: Optional[int] = None
    year_application: Optional[int] = None
    abstract: Optional[str] = None
    fields_of_research: Optional[str] = None
    file: Optional[str] = None  # origin file
