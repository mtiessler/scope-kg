import requests
import time
import xml.etree.ElementTree as ET
import logging
import json
import os
import threading
import atexit

api_base_url = "https://tiss.tuwien.ac.at/api"
logger = logging.getLogger("tiss_api")

# Cache file
API_CACHE_FILE = "api_cache.json"

# Thread lock for cache operations
cache_lock = threading.Lock()

# Batch writing configuration
CACHE_WRITE_BATCH_SIZE = 500
cache_modifications = 0
cache_dirty = False

# Load existing cache
with cache_lock:
    if os.path.exists(API_CACHE_FILE):
        with open(API_CACHE_FILE, "r", encoding="utf-8") as f:
            api_cache = json.load(f)
    else:
        api_cache = {}


def save_api_cache_to_disk():
    """Save the current cache to disk. Should be called within cache_lock context."""
    global cache_dirty
    try:
        with open(API_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(api_cache, f, ensure_ascii=False, indent=2)
        cache_dirty = False
        logger.debug(f"[TISS API] Cache saved to disk ({len(api_cache)} entries)")
    except Exception as e:
        logger.error(f"[TISS API] Failed to save cache: {e}")


def save_api_cache():
    """Save the current cache to disk."""
    global cache_modifications, cache_dirty
    cache_modifications += 1
    cache_dirty = True

    if cache_modifications >= CACHE_WRITE_BATCH_SIZE:
        save_api_cache_to_disk()
        cache_modifications = 0


def force_save_cache():
    with cache_lock:
        if cache_dirty:
            save_api_cache_to_disk()
            global cache_modifications
            cache_modifications = 0


# Register cleanup function to save cache on exit
atexit.register(force_save_cache)

# -----------------------------
# Orgunit endpoints
# -----------------------------
api_url_organigram = api_base_url + "/orgunit/v23/organigramm"


def get_api_url_organigram(with_changes=False, include_inactive=False):
    return f"{api_url_organigram}?with_changes={str(with_changes).lower()}&include_inactive={str(include_inactive).lower()}"


api_url_orgunit_code_template = api_base_url + "/orgunit/v23/code/{orgunit_code}"


def get_api_url_orgunit_code(orgunit_code, persons=False, recursive=False, intern=True,
                             fallback_picture=False, preview_picture_uri=False):
    return (
        f"{api_url_orgunit_code_template.format(orgunit_code=orgunit_code)}"
        f"?persons={str(persons).lower()}&recursive={str(recursive).lower()}"
        f"&intern={str(intern).lower()}&fallback_picture={str(fallback_picture).lower()}"
        f"&preview_picture_uri={str(preview_picture_uri).lower()}"
    )


api_url_orgunit_id_template = api_base_url + "/orgunit/v23/id/{orgunit_id}"


def get_api_url_orgunit_id(orgunit_id, persons=False, recursive=False, intern=True,
                           fallback_picture=False, preview_picture_uri=False):
    return (
        f"{api_url_orgunit_id_template.format(orgunit_id=orgunit_id)}"
        f"?persons={str(persons).lower()}&recursive={str(recursive).lower()}"
        f"&intern={str(intern).lower()}&fallback_picture={str(fallback_picture).lower()}"
        f"&preview_picture_uri={str(preview_picture_uri).lower()}"
    )


api_url_orgunit_oid_template = api_base_url + "/orgunit/v23/oid/{orgunit_oid}"


def get_api_url_orgunit_oid(orgunit_oid, persons=False, recursive=False, intern=True,
                            fallback_picture=False, preview_picture_uri=False, locale="en"):
    return (
        f"{api_url_orgunit_oid_template.format(orgunit_oid=orgunit_oid)}"
        f"?persons={str(persons).lower()}&recursive={str(recursive).lower()}"
        f"&intern={str(intern).lower()}&fallback_picture={str(fallback_picture).lower()}"
        f"&preview_picture_uri={str(preview_picture_uri).lower()}&locale={locale}"
    )


api_url_orgunit_number_template = api_base_url + "/orgunit/v23/number/{orgunit_number}"


def get_api_url_orgunit_number(orgunit_number, persons=False, recursive=False, intern=True,
                               fallback_picture=False, preview_picture_uri=False):
    return (
        f"{api_url_orgunit_number_template.format(orgunit_number=orgunit_number)}"
        f"?persons={str(persons).lower()}&recursive={str(recursive).lower()}"
        f"&intern={str(intern).lower()}&fallback_picture={str(fallback_picture).lower()}"
        f"&preview_picture_uri={str(preview_picture_uri).lower()}"
    )


# -----------------------------
# Person endpoints
# -----------------------------
api_url_person_id_template = api_base_url + "/person/v23/id/{person_id}"


def get_api_url_person_id(person_id, intern=True, fallback_picture=False, preview_picture_uri=False):
    return (
        f"{api_url_person_id_template.format(person_id=person_id)}"
        f"?intern={str(intern).lower()}&fallback_picture={str(fallback_picture).lower()}"
        f"&preview_picture_uri={str(preview_picture_uri).lower()}"
    )


api_url_person_oid_template = api_base_url + "/person/v23/oid/{person_oid}"


def get_api_url_person_oid(person_oid, intern=True, fallback_picture=False, preview_picture_uri=False):
    return (
        f"{api_url_person_oid_template.format(person_oid=person_oid)}"
        f"?intern={str(intern).lower()}&fallback_picture={str(fallback_picture).lower()}"
        f"&preview_picture_uri={str(preview_picture_uri).lower()}"
    )


api_url_person_orcid_template = api_base_url + "/person/v23/orcid/{orcid}"


def get_api_url_person_orcid(orcid, intern=True, fallback_picture=False, preview_picture_uri=False):
    return (
        f"{api_url_person_orcid_template.format(orcid=orcid)}"
        f"?intern={str(intern).lower()}&fallback_picture={str(fallback_picture).lower()}"
        f"&preview_picture_uri={str(preview_picture_uri).lower()}"
    )


api_url_person_psuche = api_base_url + "/person/v23/psuche"


def get_api_url_person_psuche():
    return api_url_person_psuche


def get_api_url_person_search(query):
    return f"{api_url_person_psuche}?q={query}"


# -----------------------------
# Project endpoints (XML)
# -----------------------------
api_url_project_id_template = api_base_url + "/pdb/rest/project/v3/{project_id}"


def get_api_url_project_id(project_id: str):
    """Return API URL for project by ID (ProjektDB)."""
    return api_url_project_id_template.format(project_id=project_id)


# -----------------------------
# Project search by name
# -----------------------------
api_url_projects_by_person_name = (
        api_base_url + "/pdb/rest/projectFullSearch/v1.0/projects"
)


def get_api_url_projects_by_person_name(person_name: str) -> str:
    """Return API URL for all projects of a given person name (free-text search)."""
    return f"{api_url_projects_by_person_name}?searchterm={person_name.replace(' ', '%20')}"

# -----------------------------
# Person research profile endpoint
# -----------------------------
api_url_person_research_profile_template = api_base_url + "/fpf/rest/research_person/profileByTid/{tiss_id}"


def get_api_url_person_research_profile(tiss_id: str):
    """
    Return TISS API URL for fetching the research profile of a person by their TISS ID.
    """
    return api_url_person_research_profile_template.format(tiss_id=tiss_id)



# -----------------------------
# Generic fetch functions
# -----------------------------
def fetch_data_from_api(api_url, params=None, max_retries=3, initial_delay=1):
    """
    Fetches JSON data from the given REST API URL with retry logic and caching.
    """
    cache_key = api_url if not params else f"{api_url}?{json.dumps(params, sort_keys=True)}"

    with cache_lock:
        cached_value = api_cache.get(cache_key)

    if cached_value is not None:
        logger.debug(f"[TISS API] Cache hit for {api_url}")
        return cached_value

    retry_count = 0
    delay = initial_delay

    while retry_count <= max_retries:
        try:
            response = requests.get(api_url, params=params)
            response.raise_for_status()
            data = response.json()

            with cache_lock:
                api_cache[cache_key] = data
                save_api_cache()

            return data

        except requests.exceptions.HTTPError as e:
            status = e.response.status_code
            if 500 <= status < 600 and retry_count < max_retries:
                retry_count += 1
                logger.warning(
                    f"[TISS API] Server error ({status}) when fetching JSON from {response.url}. "
                    f"Retrying ({retry_count}/{max_retries}) after {delay} seconds..."
                )
                time.sleep(delay)
                delay *= 2
            elif status == 404:
                logger.debug(f"[TISS API] No results (404) for {api_url}, params={params}")
                with cache_lock:
                    api_cache[cache_key] = None
                    save_api_cache()
                return None
            else:
                logger.error(f"[TISS API] Error fetching JSON from {response.url}: {e}, params={params}")
                return None

        except requests.exceptions.RequestException as e:
            logger.error(f"[TISS API] Request failed for {api_url}: {e}, params={params}")
            return None

    logger.error(f"[TISS API] Max retries ({max_retries}) exceeded for {api_url}")
    return None


def fetch_xml_from_api(api_url, params=None, max_retries=3, initial_delay=1):
    """
    Fetches XML data from the given REST API URL with retry logic and caching.
    Note: XML is cached as a string and re-parsed on retrieval.
    """
    cache_key = api_url if not params else f"{api_url}?{json.dumps(params, sort_keys=True)}"

    with cache_lock:
        cached_value = api_cache.get(cache_key)

    if cached_value is not None:
        logger.debug(f"[TISS API] Cache hit for XML {api_url}")
        if cached_value is None:
            return None
        return ET.fromstring(cached_value)

    retry_count = 0
    delay = initial_delay

    while retry_count <= max_retries:
        try:
            response = requests.get(api_url, params=params)
            if response.status_code == 404:
                logger.debug(f"No results (404) from {response.url}, params={params}")
                with cache_lock:
                    api_cache[cache_key] = None
                    save_api_cache()
                return None

            response.raise_for_status()
            xml_tree = ET.fromstring(response.content)

            with cache_lock:
                api_cache[cache_key] = response.content.decode('utf-8')
                save_api_cache()

            return xml_tree

        except requests.exceptions.HTTPError as e:
            if 500 <= e.response.status_code < 600 and retry_count < max_retries:
                retry_count += 1
                logger.warning(
                    f"Server error ({e.response.status_code}) when fetching XML from {response.url}. "
                    f"Retrying ({retry_count}/{max_retries}) after {delay} seconds..."
                )
                time.sleep(delay)
                delay *= 2
            else:
                logger.error(f"HTTP error fetching XML from {response.url}: {e}, params={params}")
                return None
        except requests.exceptions.RequestException as e:
            logger.error(f"Request error fetching XML from {api_url}: {e}, params={params}")
            return None

    logger.error(f"Max retries ({max_retries}) exceeded for {api_url}")
    return None