import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _resolve_path(raw: str, default: Path) -> Path:
    value = (raw or "").strip()
    if not value:
        return default
    p = Path(value)
    if not p.is_absolute():
        p = (REPO_ROOT / p).resolve()
    return p


OUT_ROOT_BASE = _resolve_path(
    os.getenv("MERGING_OUT_ROOT_BASE", ""),
    REPO_ROOT / "data" / "merging_results",
)
RAW_ROOT = _resolve_path(
    os.getenv("MERGING_RAW_ROOT", ""),
    REPO_ROOT / "data" / "raw",
)

if not RAW_ROOT.exists():
    legacy_raw = REPO_ROOT / "merging" / "data" / "raw"
    if legacy_raw.exists():
        RAW_ROOT = legacy_raw

RAW_PROJECTS_PATENTS = RAW_ROOT / "projects_patents"
RAW_REPOSITUM = RAW_ROOT / "repositum"
RAW_ORG_SCH = RAW_ROOT / "org_sch"
RAW_PROFESSORSHIPS = _resolve_path(
    os.getenv("MERGING_RAW_PROFESSORSHIPS", ""),
    RAW_ROOT / "professorships",
)

PERSON_MERGE_OVERRIDES = REPO_ROOT / "merging" / "overrides" / "person_merge_overrides.json"
PERSON_NO_MERGE_OVERRIDES = REPO_ROOT / "merging" / "overrides" / "person_no_merge_overrides.json"

# Scopus affiliation of the institution and its e-mail domain. The defaults are
# the values of the evaluated graph (TU Wien).
ROOT_AFFILIATION_ID = os.getenv("SCOPE_ROOT_AFFILIATION_ID", "60018163").strip()
INSTITUTION_EMAIL_DOMAIN = os.getenv("SCOPE_EMAIL_DOMAIN", "tuwien.ac.at").strip()
