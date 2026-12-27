import os
import re
import logging
import pandas as pd

# ---------------------------------------------
# CONFIG
# ---------------------------------------------
FOLDER = "."
KEYWORD_COL = "id"
REL_KEYWORD_SUFFIX = "has_keyword_relationships"
LOG_FILE = "normalize_keywords.log"
# ---------------------------------------------


def setup_logger():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler()  # console: avoid unicode arrows
        ]
    )


def normalize(text: str) -> str:
    if not isinstance(text, str):
        return text
    text = text.strip()
    text = re.sub(r"[_\-]+", " ", text)
    return " ".join(word.capitalize() for word in text.split())


def process_keyword_node_files(folder: str, keyword_col: str):
    keyword_map = {}

    logging.info("Normalizing keyword node files...")

    for file in os.listdir(folder):
        if file.endswith("_Keyword_nodes.csv"):
            path = os.path.join(folder, file)
            logging.info(f"Processing keyword nodes: {file}")

            df = pd.read_csv(path)

            if keyword_col not in df.columns:
                logging.warning(f"Column '{keyword_col}' not found in {file}. Skipping.")
                continue

            df["normalized"] = df[keyword_col].apply(normalize)

            for old, new in zip(df[keyword_col], df["normalized"]):
                keyword_map[old] = new

            df[keyword_col] = df["normalized"]
            df.drop(columns=["normalized"], inplace=True)
            df.to_csv(path, index=False)

            logging.info(f"Normalized {len(df)} rows in {file}")

    logging.info(f"Total keyword mappings collected: {len(keyword_map)}")
    return keyword_map


def process_relationship_files(folder: str, keyword_map: dict, rel_keyword_suffix: str):
    """Normalize end_id values inside relationship files."""
    logging.info("Normalizing relationship files (end_id)...")

    for file in os.listdir(folder):
        if not file.endswith(".csv"):
            continue
        if rel_keyword_suffix not in file:
            continue

        path = os.path.join(folder, file)
        logging.info(f"Processing relationships: {file}")

        df = pd.read_csv(path)

        if "end_id" not in df.columns:
            logging.warning(f"'end_id' not found in {file}. Skipping.")
            continue

        before = df["end_id"].nunique()

        df["end_id"] = df["end_id"].apply(lambda x: keyword_map.get(x, x))

        after = df["end_id"].nunique()

        df.to_csv(path, index=False)

        logging.info(f"Updated end_id in {file}: {before} -> {after} unique values")

    logging.info("Finished updating relationship files.")


def main():
    setup_logger()
    logging.info("=== Keyword Normalization Pipeline Started ===")

    keyword_map = process_keyword_node_files(
        folder=FOLDER,
        keyword_col=KEYWORD_COL
    )

    process_relationship_files(
        folder=FOLDER,
        keyword_map=keyword_map,
        rel_keyword_suffix=REL_KEYWORD_SUFFIX
    )

    logging.info("=== Keyword Normalization Pipeline Completed ===")


if __name__ == "__main__":
    main()
