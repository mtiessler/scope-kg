import pandas as pd

from .config import RAW_PROJECTS_PATENTS, RAW_REPOSITUM, RAW_ORG_SCH, RAW_PROFESSORSHIPS
from .utils import load_csv, log


def load_domain(domain_path, file_patterns):
    out = {}
    for pattern in file_patterns:
        p = domain_path / pattern
        if p.exists():
            out[pattern] = load_csv(p)
            log(f"Loaded {pattern}: {len(out[pattern])} rows")
    return out


def load_excel(path):
    out = {}
    try:
        sheets = pd.read_excel(path, sheet_name=None, dtype=str)
    except Exception as exc:
        log(f"Warning: failed to load Excel file {path}: {exc}")
        return out

    for sheet_name, df in sheets.items():
        key = f"{path.name}::{sheet_name}"
        out[key] = df
        log(f"Loaded {key}: {len(df)} rows")
    return out


def load_all_domains():
    log("=" * 80)
    log("Loading data from all domains...")
    log("=" * 80)

    pp_files = [
        "000_Keyword_nodes.csv",
        "001_Patent_nodes.csv",
        "002_Person_nodes.csv",
        "003_Project_nodes.csv",
        "100_invented_relationships.csv",
        "101_participated_in_relationships.csv",
        "102_project_has_keyword_relationships.csv",
    ]
    pp = load_domain(RAW_PROJECTS_PATENTS, pp_files)

    rt_files = [
        "029_Person_nodes.csv",
        "030_Keyword_nodes.csv",
        "031_Publication_nodes.csv",
        "121_authored_relationships.csv",
        "122_publication_has_keyword_relationships.csv",
    ]
    rt = load_domain(RAW_REPOSITUM, rt_files)

    osch = {}
    if RAW_ORG_SCH.exists():
        for p in sorted(RAW_ORG_SCH.glob("*.csv")):
            osch[p.name] = load_csv(p)
            log(f"Loaded {p.name}: {len(osch[p.name])} rows")

    prof = {}
    if RAW_PROFESSORSHIPS.exists():
        for p in sorted(RAW_PROFESSORSHIPS.glob("*.csv")):
            prof[p.name] = load_csv(p)
            log(f"Loaded {p.name}: {len(prof[p.name])} rows")
        for pattern in ("*.xlsx", "*.xls"):
            for p in sorted(RAW_PROFESSORSHIPS.glob(pattern)):
                prof.update(load_excel(p))

    return pp, rt, osch, prof
