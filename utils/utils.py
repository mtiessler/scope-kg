import os
import yaml
import re
from collections import Counter
import pandas as pd
from difflib import SequenceMatcher
from datetime import datetime


def safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_mapping(mapping_file):
    with open(mapping_file, "r") as f:
        return yaml.safe_load(f)


def canonicalize_name(name):
    if not name:
        return ""

    name = re.sub(r"\s+", " ", name.strip())

    if "," in name:
        parts = [p.strip() for p in name.split(",")]
        if len(parts) == 2:
            last, first = parts
            return f"{first.title()} {last.title()}"

    if name.isupper():
        parts = name.split(" ")
        if len(parts) >= 2:
            first, last = parts[0], " ".join(parts[1:])
            return f"{first.title()} {last.title()}"

    return name.title()


def count_elements(results):
    counter = Counter()
    for r in results:
        for e in r.entities:
            counter[e.__class__.__name__] += 1
    return counter


def flatten_results(results):
    entities = [e for r in results for e in r.entities]
    relationships = [rel for r in results for rel in r.relationships]
    return entities, relationships


def select_best_person_match(results, full_name):
    if not results:
        return None

    parts = full_name.strip().split()
    if len(parts) < 2:
        return None

    first, last = parts[0].lower(), parts[-1].lower()

    for person in results:
        if (
            person.get("first_name", "").lower().startswith(first)
            and person.get("last_name", "").lower() == last
        ):
            return person

    for person in results:
        if (
            person.get("last_name", "").lower() == first
            and person.get("first_name", "").lower().startswith(last)
        ):
            return person

    return None


def to_dataframe(items, expected_type):
    rows = [e.__dict__ for e in items if isinstance(e, expected_type)]
    return pd.DataFrame(rows) if rows else pd.DataFrame()


def ensure_dir(path):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)


def parse_year(date_str):
    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").year
    except Exception:
        return None


def titles_similar(title1, title2, threshold=0.7):
    if not title1 or not title2:
        return False
    ratio = SequenceMatcher(None, title1.lower(), title2.lower()).ratio()
    return ratio >= threshold


def years_overlap(start1, end1, start2, end2):
    if not start1 or not end1 or not start2 or not end2:
        return False
    return max(start1, start2) <= min(end1, end2)


def sanitize_label(label):
    return re.sub(r"[^A-Za-z0-9]", "_", label.title())


def sanitize_property_key(key):
    return re.sub(r"[^A-Za-z0-9_]", "_", key.lower())
