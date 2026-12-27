import csv
import json
import glob
import logging
import os
from pathlib import Path
import requests
from collections import defaultdict
from openalex_taxonomy import load_openalex_taxonomy, get_default_categories
from config_loader import apply_clustering_config, resolve_merged_root

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# --- CONFIGURATION ---
apply_clustering_config(override=True)

OLLAMA_URL = os.getenv("CLUSTERING_OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("CLUSTERING_MAP_MODEL", os.getenv("CLUSTERING_CLASSIFY_MODEL", "llama3.2:3b"))
OLLAMA_API = os.getenv("CLUSTERING_OLLAMA_API", "").strip().lower()
LOG_EVERY = int(os.getenv("CLUSTERING_MAP_LOG_EVERY", "50"))
LOG_ALL = os.getenv("CLUSTERING_MAP_LOG_ALL", "0").strip() == "1"

_results_env = os.getenv("CLUSTERING_RESULTS_DIR", "").strip()
RESULTS_DIR = Path(_results_env).expanduser() if _results_env else (Path(__file__).resolve().parents[1] / "data" / "clustering_results")
if not RESULTS_DIR.is_absolute():
    RESULTS_DIR = (Path(__file__).resolve().parents[1] / RESULTS_DIR).resolve()
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

TOPIC_SUMMARY_FILE = str(RESULTS_DIR / "topic_summary_by_title.csv")
OPENALEX_CLASSIFICATION_FILE = str(RESULTS_DIR / "openalex_classification_results.csv")

_output_env = os.getenv("CLUSTERING_OUTPUT_ROOT", "").strip()
OUTPUT_ROOT = Path(_output_env).expanduser() if _output_env else RESULTS_DIR
if not OUTPUT_ROOT.is_absolute():
    OUTPUT_ROOT = (Path(__file__).resolve().parents[1] / OUTPUT_ROOT).resolve()

RELS_DIR = OUTPUT_ROOT / "relationships"
RELS_DIR.mkdir(parents=True, exist_ok=True)
MERGED_ROOT = resolve_merged_root()
MERGED_RELS_DIR = MERGED_ROOT / "relationships"


def _next_prefix(dir_path, suffix, start, extra_dirs=None):
    search_dirs = [Path(dir_path)]
    for extra in extra_dirs or []:
        if extra:
            search_dirs.append(Path(extra))
    prefixes = []
    for d in search_dirs:
        pattern = str(Path(d) / f"*_{suffix}.csv")
        for f in glob.glob(pattern):
            base = os.path.basename(f)
            if len(base) >= 4 and base[:3].isdigit() and base[3] == "_":
                prefixes.append(int(base[:3]))
    if prefixes:
        return max(max(prefixes) + 1, start)
    return start


def _rel_path(rel_label, idx):
    return str(Path(RELS_DIR) / f"{idx:03d}_{rel_label}_relationships.csv")


def load_categories():
    """Load OpenAlex categories."""
    categories, _ = load_openalex_taxonomy()
    if not categories:
        logger.info("Using default OpenAlex categories")
        categories = get_default_categories()
    return categories


def _load_id_map(filename):
    path = Path(RESULTS_DIR) / filename
    if path.exists():
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except Exception as e:
            logger.warning(f'Failed to read {path}: {e}')
    return {}


def load_openalex_categories_from_results():
    """Load unique OpenAlex categories from classification results."""
    categories = set()
    try:
        with open(OPENALEX_CLASSIFICATION_FILE, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                categories.add(row['openalex_category'])
        logger.info(f"Loaded {len(categories)} OpenAlex categories")
        return sorted(categories)
    except FileNotFoundError:
        logger.error(f"File not found: {OPENALEX_CLASSIFICATION_FILE}")
        raise


def load_topic_info():
    """Load BERTopic information."""
    topics = {}
    try:
        with open(TOPIC_SUMMARY_FILE, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                topic_id = int(row['topic_id'])
                topics[topic_id] = {
                    'label': row['topic_label'],
                    'count': int(row['count']),
                    'sample_titles': row['titles'].split('; ')[:5]
                }
        logger.info(f"Loaded {len(topics)} topics")
        return topics
    except FileNotFoundError:
        logger.error(f"File not found: {TOPIC_SUMMARY_FILE}")
        raise


def _post_json(url, payload, timeout):
    response = requests.post(url, json=payload, timeout=timeout)
    if response.status_code == 404:
        return None, "not_found"
    response.raise_for_status()
    return response.json(), None


def _call_ollama_generate(prompt):
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": 150},
    }
    data, err = _post_json(f"{OLLAMA_URL}/api/generate", payload, timeout=120)
    if err:
        return None, err
    return (data or {}).get("response", "").strip(), None


def _call_ollama_chat(prompt):
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": 150},
    }
    data, err = _post_json(f"{OLLAMA_URL}/api/chat", payload, timeout=120)
    if err:
        return None, err
    message = (data or {}).get("message") or {}
    return (message.get("content") or "").strip(), None


def _call_ollama_openai(prompt):
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 150,
    }
    data, err = _post_json(f"{OLLAMA_URL}/chat/completions", payload, timeout=120)
    if err:
        return None, err
    choices = (data or {}).get("choices") or []
    if not choices:
        return "", None
    message = (choices[0] or {}).get("message") or {}
    return (message.get("content") or "").strip(), None


def map_topic_to_openalex(topic_id, topic_info, openalex_categories):
    """Map BERTopic topic to OpenAlex categories using Ollama."""
    label = topic_info['label']
    sample_titles = topic_info['sample_titles'][:3]

    titles_text = "\n".join([f"- {title}" for title in sample_titles])
    categories_text = "\n".join([f"- {cat}" for cat in openalex_categories])

    prompt = f"""Map this research topic to OpenAlex field categories.

TOPIC: {label}
SAMPLE TITLES:
{titles_text}

OPENALEX CATEGORIES:
{categories_text}

Select PRIMARY (1) and up to 2 SECONDARY categories.

Format:
PRIMARY: [category]
SECONDARY: [category1], [category2]
CONFIDENCE: [high/medium/low]"""

    try:
        if OLLAMA_API == "generate":
            text, err = _call_ollama_generate(prompt)
            if err:
                logger.error(f"Ollama error for topic {topic_id}: {err}")
                return ""
            return text
        if OLLAMA_API == "chat":
            text, err = _call_ollama_chat(prompt)
            if err:
                logger.error(f"Ollama error for topic {topic_id}: {err}")
                return ""
            return text
        if OLLAMA_API in ("openai", "openai_chat", "openai-compatible"):
            text, err = _call_ollama_openai(prompt)
            if err:
                logger.error(f"Ollama error for topic {topic_id}: {err}")
                return ""
            return text

        text, err = _call_ollama_generate(prompt)
        if err == "not_found":
            logger.warning("Ollama /api/generate not found; trying /api/chat.")
            text, err = _call_ollama_chat(prompt)
        if err == "not_found":
            logger.warning("Ollama /api/chat not found; trying OpenAI-compatible /chat/completions.")
            text, err = _call_ollama_openai(prompt)
        if err:
            logger.error(f"Ollama error for topic {topic_id}: {err}")
            return ""
        return text
    except Exception as e:
        logger.error(f"Ollama error for topic {topic_id}: {e}")
        return ""


def parse_mapping(response_text, valid_categories):
    """Parse mapping response."""
    result = {'primary': None, 'secondary': [], 'confidence': 'medium'}

    for line in response_text.split('\n'):
        line = line.strip()
        if line.startswith('PRIMARY:'):
            category = line.replace('PRIMARY:', '').strip()
            if category in valid_categories:
                result['primary'] = category
        elif line.startswith('SECONDARY:'):
            secondary = line.replace('SECONDARY:', '').strip()
            cats = [c.strip() for c in secondary.split(',')]
            result['secondary'] = [c for c in cats if c in valid_categories]
        elif line.startswith('CONFIDENCE:'):
            conf = line.replace('CONFIDENCE:', '').strip().lower()
            if conf in ['high', 'medium', 'low']:
                result['confidence'] = conf

    if not result['primary'] and valid_categories:
        result['primary'] = valid_categories[0]

    return result


def create_category_id(category_name):
    """Create ID from category name."""
    return category_name.lower().replace(", ", "_").replace(" ", "_").replace("&", "and")


def main():
    logger.info("=" * 70)
    logger.info("MAPPING BERTOPIC TOPICS TO OPENALEX CATEGORIES")
    logger.info("=" * 70)

    # Check Ollama
    logger.info("Checking Ollama")
    try:
        requests.get(f"{OLLAMA_URL}/api/tags", timeout=5).raise_for_status()
        logger.info(f"Connected using {OLLAMA_MODEL}")
    except Exception as e:
        logger.error(f"Cannot connect to Ollama: {e}")
        return

    # Load data
    logger.info("Loading data")
    try:
        openalex_categories = load_openalex_categories_from_results()
        topics = load_topic_info()
        topic_id_map = _load_id_map('topic_id_map.json')
        openalex_id_map = _load_id_map('openalex_id_map.json')
    except Exception:
        return

    # Map topics
    logger.info(f"Mapping {len(topics)} topics to OpenAlex")
    mappings = []

    for i, (topic_id, topic_info) in enumerate(sorted(topics.items()), 1):
        logger.info(f"[{i}/{len(topics)}] Topic {topic_id}: {topic_info['label']}")

        response = map_topic_to_openalex(topic_id, topic_info, openalex_categories)
        mapping = parse_mapping(response, openalex_categories)
        if LOG_ALL or i <= 3 or (LOG_EVERY > 0 and i % LOG_EVERY == 0):
            logger.info(
                f"[{i}/{len(topics)}] Mapping -> primary={mapping['primary']}, "
                f"secondary={mapping['secondary']}, confidence={mapping['confidence']}"
            )

        mappings.append({
            'topic_id': topic_id,
            'topic_label': topic_info['label'],
            'primary_openalex': mapping['primary'],
            'secondary_openalex': mapping['secondary'],
            'confidence': mapping['confidence']
        })

        logger.info(f"  → {mapping['primary']} ({mapping['confidence']})")

    # Export relationships
    rel_idx = _next_prefix(RELS_DIR, "relationships", 100, extra_dirs=[MERGED_RELS_DIR])
    topic_maps_path = _rel_path("topic_maps_to_openalex", rel_idx)
    logger.info(f"Exporting to {topic_maps_path}")
    try:
        rows = []
        for m in mappings:
            topic_id = m['topic_id']
            if topic_id_map:
                topic_id = topic_id_map.get(str(topic_id), topic_id)

            if m['primary_openalex']:
                legacy_cat = create_category_id(m['primary_openalex'])
                mapped_cat = openalex_id_map.get(str(legacy_cat), legacy_cat)
                rows.append([topic_id, mapped_cat, 'maps_to_openalex_primary'])

            for sec_cat in m['secondary_openalex']:
                legacy_cat = create_category_id(sec_cat)
                mapped_cat = openalex_id_map.get(str(legacy_cat), legacy_cat)
                rows.append([topic_id, mapped_cat, 'maps_to_openalex_secondary'])

        if rows:
            with open(topic_maps_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['start_id', 'end_id', 'type'])
                writer.writerows(rows)
            logger.info(f"Created {len(rows)} relationships")
        else:
            if Path(topic_maps_path).exists():
                Path(topic_maps_path).unlink()
            logger.info("No topic mappings to write; skipped file creation.")
    except Exception as e:
        logger.error(f"Error exporting: {e}")
        return

    # Statistics
    logger.info("=" * 70)
    confidence_counts = defaultdict(int)
    primary_counts = defaultdict(int)

    for m in mappings:
        confidence_counts[m['confidence']] += 1
        primary_counts[m['primary_openalex']] += 1

    logger.info(f"Mapped {len(mappings)} topics")
    logger.info(f"Confidence: {dict(confidence_counts)}")
    logger.info("Top 10 OpenAlex categories:")
    for i, (cat, count) in enumerate(sorted(primary_counts.items(), key=lambda x: x[1], reverse=True)[:10], 1):
        logger.info(f"  {i}. {cat}: {count}")
    logger.info("=" * 70)


if __name__ == "__main__":
    main()
