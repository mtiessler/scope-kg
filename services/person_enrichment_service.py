import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import fields
from logging import getLogger
from tqdm import tqdm

from services.models.person import Person
from services import tiss_api
from utils.utils import canonicalize_name, select_best_person_match

logger = getLogger("rkg_engine")


def get_person_fields():
    return {f.name for f in fields(Person)}


def consolidate_field(main_value, other_values, separator="; "):
    all_values = []
    if main_value:
        all_values.append(str(main_value))
    if isinstance(other_values, list):
        all_values.extend([str(v) for v in other_values if v])
    return separator.join(all_values) if all_values else None


def map_api_response_to_person(data):
    enriched = {}
    person_fields = get_person_fields()

    field_mappings = {
        "tiss_id": "tiss_id",
        "oid": "oid",
        "old_tiss_ids": "old_tiss_ids",
        "first_name": "first_name",
        "last_name": "last_name",
        "preceding_titles": "preceding_titles",
        "postpositioned_titles": "postpositioned_titles",
        "pseudoperson": "pseudoperson",
        "orcid": "orcid",
        "card_uri": "card_uri",
        "picture_uri": "picture_uri",
        "status": "status",
    }

    for api_field, person_field in field_mappings.items():
        if person_field in person_fields and api_field in data:
            value = data.get(api_field)
            if value is not None:
                enriched[person_field] = str(value) if api_field == "tiss_id" else value

    if ("first_name" in person_fields or "last_name" in person_fields) and (
            data.get("first_name") or data.get("last_name")):
        enriched["full_name"] = f"{data.get('first_name', '')} {data.get('last_name', '')}".strip()

    if "emails" in person_fields:
        enriched["emails"] = consolidate_field(
            data.get("main_email"),
            data.get("other_emails", [])
        )

    if "phone_numbers" in person_fields:
        enriched["phone_numbers"] = consolidate_field(
            data.get("main_phone_number"),
            data.get("other_phone_numbers", [])
        )

    if "addresses" in person_fields:
        main_addresses = data.get("main_addresses", [])
        if isinstance(main_addresses, list):
            enriched["addresses"] = "; ".join(
                [str(addr) for addr in main_addresses if addr]) if main_addresses else None
        elif main_addresses:
            enriched["addresses"] = str(main_addresses)

    if "websites" in person_fields:
        enriched["websites"] = None

    return enriched


def enrich_person_by_id(person_id):
    url = tiss_api.get_api_url_person_id(person_id)
    data = tiss_api.fetch_data_from_api(url)
    if not data:
        logger.debug(f"[ENRICH] No data found for person ID {person_id}")
        return None

    return map_api_response_to_person(data)


def enrich_person_by_name(full_name):
    url = tiss_api.get_api_url_person_psuche()
    params = {"q": full_name, "intern": "true"}
    data = tiss_api.fetch_data_from_api(url, params=params)

    if not data or "results" not in data or not data["results"]:
        logger.debug(f"[ENRICH] No candidates found for name '{full_name}'")
        return None

    results = data["results"]
    match = select_best_person_match(results, full_name)
    if not match:
        return None

    person_id = str(match.get("tiss_id"))
    if not person_id:
        logger.debug(f"[ENRICH] Candidate found for '{full_name}' but no tiss_id")
        return None

    return enrich_person_by_id(person_id)


def enrich_single_person(person_dict):
    person_id = str(person_dict.get("id", "")).strip()
    raw_name = str(person_dict.get("full_name") or person_dict.get("name") or "").strip()

    person_dict["original_name"] = raw_name
    canonical_name = canonicalize_name(raw_name)
    person_dict["name"] = canonical_name

    enriched_data = None
    if person_id and person_id.isdigit():
        enriched_data = enrich_person_by_id(person_id)
    if not enriched_data and canonical_name:
        enriched_data = enrich_person_by_name(canonical_name)

    if not enriched_data:
        person_dict["enriched"] = False
        return person_dict

    for k, v in enriched_data.items():
        person_dict[k] = v

    person_dict["enriched"] = True
    return person_dict


def enrich_persons(persons_df, max_workers=8, batch_size=50):
    if persons_df.empty:
        logger.info("[ENRICH] No persons to enrich.")
        return persons_df

    logger.info(
        f"[ENRICH] Starting enrichment for {len(persons_df)} persons "
        f"(workers={max_workers}, batch_size={batch_size})"
    )

    enriched_persons = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(enrich_single_person, row.to_dict()): idx
            for idx, row in persons_df.iterrows()
        }

        for future in tqdm(as_completed(futures), total=len(futures),
                           desc="Enriching persons", unit="person"):
            try:
                enriched_persons.append(future.result())
            except Exception as e:
                logger.error(f"[ENRICH] Error enriching person: {e}")

    enriched_df = pd.DataFrame(enriched_persons)
    enriched_count = enriched_df["enriched"].sum()
    skipped_count = len(enriched_df) - enriched_count

    logger.info(
        f"[ENRICH PEOPLE] Enrichment Successful!: {enriched_count} enriched, "
        f"{skipped_count} skipped"
    )

    return enriched_df
