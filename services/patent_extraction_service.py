from services.models.file_result import FileResult
from services.models.patent import Patent
from services.models.person import Person
from services.models.relationship import Relationship
import pandas as pd


def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def extract_patent(row, patent_map, file_path):
    return Patent(
        id=str(row.get(patent_map["id"], "")),
        application_nr=row.get(patent_map["application_nr"]),
        family_id=row.get(patent_map["family_id"]),
        title=row.get(patent_map["title"]),
        year_patented=_safe_int(row.get(patent_map["year_patented"])),
        year_application=_safe_int(row.get(patent_map["year_application"])),
        abstract=row.get(patent_map["abstract"]),
        fields_of_research=row.get(patent_map["fields_of_research"]),
        file=file_path,
    )


def extract_persons(row, person_map, file_path):
    persons_str = row.get(person_map["name"])
    if pd.isna(persons_str):
        return []
    return [Person(name=p.strip(), file=file_path) for p in str(persons_str).split(";") if p.strip()]


def extract_relationships(persons, patent, mapping, file_path):
    relationships = []
    if "Relationships" not in mapping or not patent.id:
        return relationships

    for rel_name, (src_type, tgt_type) in mapping["Relationships"].items():
        if rel_name == "INVENTED":
            for person in persons:
                relationships.append(
                    Relationship(
                        type=rel_name,
                        source=person.name,
                        target=patent.id,
                        file=file_path,
                    )
                )
    return relationships


def process_patents(df, file_path, mapping):
    result = FileResult(file=file_path)

    if "Patent" not in mapping:
        return result

    patent_map = mapping["Patent"]
    person_map = mapping.get("Person")

    for _, row in df.iterrows():
        # Extract patent
        patent = extract_patent(row, patent_map, file_path)
        result.entities.append(patent)

        # Extract persons
        persons = extract_persons(row, person_map, file_path) if person_map else []
        result.entities.extend(persons)

        # Extract relationships
        rels = extract_relationships(persons, patent, mapping, file_path)
        result.relationships.extend(rels)

    return result
