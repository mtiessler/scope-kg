import ast
import csv
import hashlib
import re

import pandas as pd
from pandas.errors import EmptyDataError

try:
    from rapidfuzz import process, fuzz
    HAS_RAPIDFUZZ = True
except ImportError:
    HAS_RAPIDFUZZ = False
    process = None
    fuzz = None
    from difflib import SequenceMatcher


_EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.IGNORECASE)


def norm_str(s):
    if s is None:
        return ""
    try:
        if pd.isna(s):
            return ""
    except Exception:
        pass
    s = str(s).strip()
    if s.lower() in {"none", "nan"}:
        return ""
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def norm_orcid(orcid):
    return norm_str(orcid).replace(" ", "").replace("-", "")


def norm_name(first, last, full=""):
    full = norm_str(full)
    if full:
        base = full
    else:
        base = (norm_str(first) + " " + norm_str(last)).strip()

    base = base.replace("ẞ", "ss")
    base = base.lower()
    # Normalize German sharp s to avoid missing exact-name matches
    base = base.replace("ß", "ss")
    for char in ".,;:":
        base = base.replace(char, "")
    base = " ".join(base.split())
    return base


def name_variants(name_norm):
    if not name_norm:
        return []
    parts = name_norm.split()
    variants = [name_norm]
    if len(parts) == 2:
        variants.append(f"{parts[1]} {parts[0]}")
    return list(dict.fromkeys(variants))


def extract_emails(raw):
    s = norm_str(raw)
    if not s:
        return []

    candidates = []
    try:
        val = ast.literal_eval(s)
        if isinstance(val, (list, tuple, set)):
            for item in val:
                item_s = norm_str(item)
                if item_s:
                    candidates.append(item_s)
        elif isinstance(val, str):
            candidates.append(val)
        else:
            candidates.append(s)
    except Exception:
        candidates.append(s)

    found = set()
    for c in candidates:
        hits = _EMAIL_RE.findall(c)
        if hits:
            for h in hits:
                found.add(h.strip().lower())
        else:
            for part in re.split(r"[;,]\s*|\s+", c):
                part = part.strip().strip('"').strip("'")
                if _EMAIL_RE.fullmatch(part):
                    found.add(part.lower())

    return sorted(found)


def block_key(name_norm):
    parts = name_norm.split()
    if not parts:
        return ""
    first = parts[0]
    last = parts[-1]
    return f"{last[:6]}|{first[:1]}"


def similarity(a, b):
    if not a or not b:
        return 0.0
    if HAS_RAPIDFUZZ:
        return fuzz.WRatio(a, b) / 100.0
    return SequenceMatcher(None, a, b).ratio()


def stable_uid(prefix, *parts):
    joined = "|".join([norm_str(x) for x in parts])
    h = hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}:{h}"


def readable_uid(prefix, source, source_id):
    source_id_clean = norm_str(source_id).replace(" ", "_")
    source_clean = norm_str(source).replace(" ", "_")
    return f"{prefix}:{source_clean}:{source_id_clean}"


def ensure_dir(p):
    p.mkdir(parents=True, exist_ok=True)


def write_csv(df, path):
    ensure_dir(path.parent)
    df.to_csv(path, index=False, quoting=csv.QUOTE_MINIMAL)


def load_csv(path):
    if not path.exists():
        raise FileNotFoundError(f"Missing: {path}")
    try:
        return pd.read_csv(path, dtype=str, keep_default_na=True)
    except EmptyDataError:
        return pd.DataFrame()


def log(msg):
    print(f"[FUNNEL] {msg}")


ORG_LABEL_MAP = {
    "centraldivision": "CentralDivision",
    "central_division": "CentralDivision",
    "deanery": "Deanery",
    "faculty": "Faculty",
    "group": "Group",
    "institute": "Institute",
    "otherinstitution": "OtherInstitution",
    "other_institution": "OtherInstitution",
    "rectorate": "Rectorate",
    "researchgroup": "ResearchGroup",
    "research_group": "ResearchGroup",
    "researchunit": "ResearchUnit",
    "research_unit": "ResearchUnit",
    "seniorgovbody": "SeniorGovBody",
    "senior_gov_body": "SeniorGovBody",
    "servicedepartment": "ServiceDepartment",
    "service_department": "ServiceDepartment",
    "servicegroup": "ServiceGroup",
    "service_group": "ServiceGroup",
    "serviceunit": "ServiceUnit",
    "service_unit": "ServiceUnit",
    "specialbody": "SpecialBody",
    "special_body": "SpecialBody",
}


def org_label_from_type(t):
    t = norm_str(t).lower().replace(" ", "_")
    if not t:
        return "Unknown"
    if t in ORG_LABEL_MAP:
        return ORG_LABEL_MAP[t]
    t_flat = t.replace("_", "")
    if t_flat in ORG_LABEL_MAP:
        return ORG_LABEL_MAP[t_flat]
    return "".join([w.capitalize() for w in t.split("_")])


def make_unique_columns(df):
    cols = list(df.columns)
    seen = {}
    new_cols = []
    for c in cols:
        c = str(c)
        if c not in seen:
            seen[c] = 1
            new_cols.append(c)
        else:
            seen[c] += 1
            new_cols.append(f"{c}__{seen[c]}")
    df = df.copy()
    df.columns = new_cols
    return df
