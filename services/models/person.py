from dataclasses import dataclass
from typing import Optional, List


@dataclass
class Person:
    # --- IDS ---
    oid: Optional[str] = None
    tiss_id: Optional[str] = None
    scopus_id: Optional[str] = None

    # --- Names ---
    name: Optional[str] = None  # canonical, first name first (Ada Lovelace)
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    original_name: Optional[str] = None  # raw extracted name (TIESSLER MAX)

    # --- Enriched Fields ---
    preceding_titles: Optional[str] = None
    postpositioned_titles: Optional[str] = None
    card_uri: Optional[str] = None
    picture_uri: Optional[str] = None

    # Consolidated fields
    emails: Optional[str] = None  # Combined main_email + other_emails
    phone_numbers: Optional[str] = None  # Combined main_phone_number + functions
    addresses: Optional[str] = None  # Combined from TISS + functions
    websites: Optional[str] = None  # From functions

    orcid: Optional[str] = None
    h_index: Optional[str] = None

    # Provenance
    file: Optional[str] = None

    # Flags
    enriched: bool = False