import os
import pandas as pd
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm
from difflib import SequenceMatcher

from services import tiss_api
from utils.utils import select_best_person_match

# ----------------------------------------------------
# CONFIG
# ----------------------------------------------------
INPUT_FILE = "data_to_fix/Person_nodes.csv"
OUTPUT_DIR = "data_fixed"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "008_Person_nodes.csv")

MAX_WORKERS = 8
CHECKPOINT_EVERY = 500
CACHE_FORCE_SAVE_EVERY = 2000
MIN_SIMILARITY = 0.92  # fuzzy threshold for confident matches

# ----------------------------------------------------
# LOGGER
# ----------------------------------------------------
logger = logging.getLogger("rkg_engine")
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setLevel(logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s - %(levelname)s - %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)

# ----------------------------------------------------
# HELPERS
# ----------------------------------------------------
def _norm(s: str) -> str:
    return " ".join(str(s).strip().lower().split())


def _join_first_last(d: dict) -> str:
    first = str(d.get("first_name", "") or d.get("firstname", "")).strip()
    last = str(d.get("last_name", "") or d.get("lastname", "")).strip()
    if first or last:
        return f"{first} {last}".strip()
    return str(d.get("name", "")).strip()


def _is_confident_match(query_fullname: str, candidate: dict) -> bool:
    qn = _norm(query_fullname)
    cn = _norm(_join_first_last(candidate))
    if not qn or not cn:
        return False
    if qn == cn:
        return True
    sim = SequenceMatcher(None, qn, cn).ratio()
    return sim >= MIN_SIMILARITY


def get_person_oid_tiss(first_name: str, last_name: str):
    """Query TISS, return (oid, tiss_id, candidates_list)."""
    first_name = (first_name or "").strip()
    last_name = (last_name or "").strip()
    if not first_name or not last_name:
        return None, None, []

    full_name = f"{first_name} {last_name}"

    url = tiss_api.get_api_url_person_psuche()
    params = {"q": full_name, "intern": "true"}
    data = tiss_api.fetch_data_from_api(url, params=params)

    candidates = []
    if not data or "results" not in data:
        return None, None, candidates

    for r in data["results"]:
        candidates.append(_join_first_last(r))

    if not data["results"]:
        return None, None, candidates

    match = select_best_person_match(data["results"], full_name)
    if not match or not _is_confident_match(full_name, match):
        return None, None, candidates

    oid = match.get("oid")
    tiss_id = str(match.get("tiss_id")) if match.get("tiss_id") else None
    return oid, tiss_id, candidates


def _needs_enrichment(current_id: str) -> bool:
    """
    Decide if a row needs enrichment or new fallback ID.

    Rules:
    - Empty / 'nan' / 'none'        -> needs enrichment
    - Starts with 'UNRESOLVED_'     -> needs enrichment (old style)
    - Starts with '0'               -> already new-style unresolved, keep
    - Numeric >= 10_000_000         -> considered unresolved, needs new 0xxxxx
    - Anything else                 -> treat as valid, keep
    """
    cid = (current_id or "").strip()
    if not cid:
        return True

    low = cid.lower()
    if low in ("none", "nan"):
        return True

    if low.startswith("unresolved_"):
        return True

    if cid.startswith("0"):
        # already a new-style unresolved ID → keep as is
        return False

    # numeric check
    try:
        num = int(cid)
        if num >= 10_000_000:
            # old unresolved scheme
            return True
        # valid TISS-like ID
        return False
    except ValueError:
        # non-numeric → treat as valid external ID, keep
        return False


def _make_fallback_id(idx: int) -> str:
    """
    Create a new unresolved ID in the format 0###### (e.g. 000001, 000002).
    idx is the row index from the original dataframe.
    """
    return f"0{idx + 1:06d}"


def enrich_single_person(row_dict, idx):
    try:
        current_id = str(row_dict.get("id", "")).strip()

        # If id looks valid, don't touch it
        if not _needs_enrichment(current_id):
            row_dict["enriched"] = False
            return row_dict

        first_name = str(row_dict.get("first_name", "")).strip()
        last_name = str(row_dict.get("last_name", "")).strip()

        # Missing name → cannot query TISS, assign fallback unresolved id
        if not first_name or not last_name:
            fallback_id = _make_fallback_id(idx)
            row_dict["id"] = fallback_id
            row_dict["tiss_id"] = ""
            row_dict["enriched"] = False
            logger.warning(
                f"[OIDS] Missing name fields "
                f"({first_name} {last_name}) → assigned unresolved ID {fallback_id}"
            )
            return row_dict

        oid, tiss_id, _ = get_person_oid_tiss(first_name, last_name)

        if oid:
            # Valid TISS hit
            row_dict["id"] = str(oid)
            if tiss_id:
                row_dict["tiss_id"] = tiss_id
            row_dict["enriched"] = True
            logger.info(
                f"[OIDS] Matched {first_name} {last_name} → oid={oid}, tiss_id={tiss_id}"
            )
        else:
            # No confident TISS match → assign unresolved ID
            fallback_id = _make_fallback_id(idx)
            row_dict["id"] = fallback_id
            row_dict["tiss_id"] = ""
            row_dict["enriched"] = False
            logger.info(
                f"[OIDS] No TISS match for {first_name} {last_name} → "
                f"assigned unresolved ID {fallback_id}"
            )

        return row_dict

    except Exception as e:
        fallback_id = _make_fallback_id(idx)
        row_dict["id"] = fallback_id
        row_dict["tiss_id"] = ""
        row_dict["enriched"] = False
        logger.error(
            f"[OIDS] Error enriching "
            f"{row_dict.get('first_name','')} {row_dict.get('last_name','')}: {e} "
            f"→ assigned unresolved ID {fallback_id}"
        )
        return row_dict


def _save_checkpoint(rows):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    temp_df = pd.DataFrame(rows)
    temp_df.to_csv(OUTPUT_FILE, index=False)


# ----------------------------------------------------
# MAIN
# ----------------------------------------------------
def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    logger.info(f"[OIDS] Loading CSV from {INPUT_FILE}...")
    df = pd.read_csv(INPUT_FILE, dtype=str).fillna("")

    # Normalize column names coming from other formats
    if "oid:ID" in df.columns:
        df = df.rename(columns={"oid:ID": "id"})
    if "oid" in df.columns and "id" not in df.columns:
        df = df.rename(columns={"oid": "id"})

    if "id" not in df.columns:
        df["id"] = ""

    if "tiss_id" not in df.columns:
        df["tiss_id"] = ""

    df["tiss_id"] = df["tiss_id"].astype(str)
    df["id"] = df["id"].astype(str)

    total = len(df)
    logger.info(
        f"[OIDS] Starting parallel enrichment for {total} persons "
        f"(workers={MAX_WORKERS})"
    )

    enriched_results = []
    processed = 0
    enriched_count = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {
            executor.submit(enrich_single_person, row.to_dict(), idx): idx
            for idx, row in df.iterrows()
        }

        for future in tqdm(
            as_completed(futures),
            total=total,
            desc="Enriching OIDs",
            unit="person",
        ):
            try:
                result = future.result()
                enriched_results.append(result)
                processed += 1
                if result.get("enriched"):
                    enriched_count += 1

                if processed % CHECKPOINT_EVERY == 0:
                    _save_checkpoint(enriched_results)
                    logger.info(
                        f"[OIDS] Checkpoint saved at {processed}/{total}"
                    )

                if processed % CACHE_FORCE_SAVE_EVERY == 0:
                    tiss_api.force_save_cache()
                    logger.info(
                        f"[OIDS] Cache force-saved at {processed}/{total}"
                    )

            except Exception as e:
                logger.error(f"[OIDS] Unexpected thread failure: {e}")

    _save_checkpoint(enriched_results)
    tiss_api.force_save_cache()

    logger.info(f"[OIDS] Enrichment complete → saved to {OUTPUT_FILE}")
    logger.info(
        f"[OIDS] Persons enriched with valid TISS OIDs: "
        f"{enriched_count}/{total}"
    )
    logger.info("[OIDS] Cache saved to disk")


if __name__ == "__main__":
    main()
