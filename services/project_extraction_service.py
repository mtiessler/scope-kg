import re
import html
import pandas as pd
from bs4 import BeautifulSoup

from services.models.file_result import FileResult
from services.models.project import Project
from services.models.person import Person
from services.models.relationship import Relationship
from services.models.keyword import Keyword

from utils.utils import safe_int, canonicalize_name


def clean_text(value):
    if pd.isna(value):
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


def parse_project_volume(value):
    if value is None or pd.isna(value):
        return None
    s = str(value).strip()
    if not s:
        return None
    # Keep digits, separators, and a leading minus.
    s = re.sub(r"[^\d,.\-]", "", s)
    if not s:
        return None
    sign = "-" if s.startswith("-") else ""
    s = s.lstrip("-")
    if not s:
        return None
    if "," in s and "." in s:
        # Use the last separator as decimal, truncate, then drop remaining separators.
        last_sep = max(s.rfind(","), s.rfind("."))
        s = s[:last_sep].replace(",", "").replace(".", "")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        parts = s.split(sep)
        if len(parts) == 2 and len(parts[1]) <= 2:
            # Single separator with short fractional part: truncate.
            s = parts[0]
        else:
            # Treat as thousands separators.
            s = "".join(parts)
    s = f"{sign}{s}"
    return safe_int(s)


def load_and_clean_csv(file_path):
    if file_path.endswith('.csv'):
        df = pd.read_csv(file_path, dtype=str)
    elif file_path.endswith(('.xlsx', '.xls')):
        df = pd.read_excel(file_path, dtype=str)
    else:
        raise ValueError(f"Unsupported file format: {file_path}")

    for col in df.columns:
        df[col] = df[col].apply(clean_text)

    return df


def split_keywords(raw):
    if pd.isna(raw) or not raw:
        return []
    s = str(raw).strip()
    s = (
        s.replace(""", ",")
         .replace(";", ",")
         .replace(""", ",")
        .replace("|", ",")
        .replace("/", ",")
    )
    parts = re.split(r"[;,]", s)
    cleaned = []
    for p in parts:
        tok = p.strip().strip('"').strip("'")
        if tok:
            cleaned.append(tok)
    return list(dict.fromkeys(cleaned))


def extract_keywords(row, project_map):
    all_keywords = []
    for key in ["keywords", "keywords_en"]:
        col = project_map.get(key)
        if col:
            all_keywords.extend(split_keywords(row.get(col)))
    return list(dict.fromkeys(all_keywords))

def parse_project_volume(value):
    if value is None:
        return None
    return int(str(value).replace(".", ""))

def extract_project(row, file_path, project_map, all_keywords):
    return Project(
        start_year=safe_int(row.get(project_map.get("start_year"))),
        end_year=safe_int(row.get(project_map.get("end_year"))),
        project_nr=row.get(project_map.get("project_nr")),
        title_original=row.get(project_map.get("title_original")),
        title_en=row.get(project_map.get("title_en")),
        project_volume=parse_project_volume(row.get(project_map.get("project_volume"))),
        currency=row.get(project_map.get("currency")) or "EUR",
        fields_of_research=row.get(project_map.get("fields_of_research")),
        fields_of_research_code=row.get(project_map.get("fields_of_research_code")),
        research_area=row.get(project_map.get("research_area")),
        research_area_code=row.get(project_map.get("research_area_code")),
        abstract_original=row.get(project_map.get("abstract_original")),
        abstract_en=row.get(project_map.get("abstract_en")),
        keywords=all_keywords,
        person=row.get(project_map.get("person")),
        file=file_path,
    )


def extract_people(row, file_path, mapping, project_nr, result):
    if "Person" not in mapping:
        return
    person_map = mapping["Person"]
    persons_str = row.get(person_map.get("name"))
    if pd.notna(persons_str) and persons_str:
        normalized = str(persons_str).replace(",", ";")
        persons = [p.strip() for p in normalized.split(";") if p.strip()]
        for raw_name in persons:
            canonical = canonicalize_name(raw_name)
            person = Person(
                name=canonical,
                original_name=raw_name,
                file=file_path
            )
            result.entities.append(person)
            if "Relationships" in mapping:
                for rel_name, (src_type, tgt_type) in mapping["Relationships"].items():
                    if rel_name == "PARTICIPATED_IN" and project_nr:
                        result.relationships.append(
                            Relationship(
                                type=rel_name,
                                source=canonical,
                                target=str(project_nr),
                                file=file_path,
                            )
                        )


def extract_keyword_entities(all_keywords, project_nr, file_path, result):
    for kw in all_keywords:
        keyword_entity = Keyword(term=kw, file=file_path)
        result.entities.append(keyword_entity)
        result.relationships.append(
            Relationship(
                type="HAS_KEYWORD",
                source=str(project_nr),
                target=kw,
                file=file_path,
            )
        )


def process_projects(df, file_path, mapping):
    result = FileResult(file=file_path)
    if "Project" not in mapping:
        return result
    project_map = mapping["Project"]
    for _, row in df.iterrows():
        all_keywords = extract_keywords(row, project_map)
        project = extract_project(row, file_path, project_map, all_keywords)
        result.entities.append(project)
        extract_people(row, file_path, mapping, project.project_nr, result)
        extract_keyword_entities(all_keywords, project.project_nr, file_path, result)
    return result
