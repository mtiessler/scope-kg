import logging
import os
import pandas as pd
import uuid
from dataclasses import fields

from services.models.patent import Patent
from services.models.project import Project
from services.models.person import Person
from services.models.keyword import Keyword
from utils.utils import ensure_dir
from pathlib import Path

logger = logging.getLogger("rkg_engine")

REPO_ROOT = Path(__file__).resolve().parents[1]
_engine_output_env = os.getenv("ENGINE_OUTPUT_DIR", "").strip()
if _engine_output_env:
    _engine_out_path = Path(_engine_output_env)
    if not _engine_out_path.is_absolute():
        _engine_out_path = (REPO_ROOT / _engine_out_path).resolve()
else:
    _engine_out_path = REPO_ROOT / "data" / "engine_output"
ENGINE_OUTPUT_DIR = str(_engine_out_path)
os.makedirs(ENGINE_OUTPUT_DIR, exist_ok=True)


def get_all_dataclass_fields(dataclass_type):
    return {f.name for f in fields(dataclass_type)}


def ensure_all_dataclass_columns(df, dataclass_type):
    all_fields = get_all_dataclass_fields(dataclass_type)

    for field_name in all_fields:
        if field_name not in df.columns:
            df[field_name] = None
            logger.debug(f"[SERIALIZE] Added missing column '{field_name}' to DataFrame")

    return df


def filter_to_dataclass_fields(df, dataclass_type):
    valid_fields = get_all_dataclass_fields(dataclass_type)
    existing_cols = [c for c in df.columns if c in valid_fields]
    return df[existing_cols]


def generate_missing_ids(df, id_col):
    if id_col not in df.columns:
        df[id_col] = ""

    df[id_col] = df[id_col].astype(str)

    missing = (df[id_col] == "") | (df[id_col] == "nan") | (df[id_col] == "None") | df[id_col].isna()

    if missing.sum() > 0:
        df.loc[missing, id_col] = [str(uuid.uuid4()) for _ in range(missing.sum())]
        logger.debug(f"[SERIALIZE] Generated {missing.sum()} UUIDs for missing '{id_col}' values")

    return df


def clean_id_column(series):
    # Convert to string
    series = series.astype(str)
    # Remove .0 suffix (from floats like 12345678.0)
    series = series.str.replace(r'\.0$', '', regex=True)
    # Clean up common issues
    series = series.replace('nan', '').replace('None', '').str.strip()
    return series


def normalize_project_volume(series):
    def normalize(value):
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return ""
        if isinstance(value, str):
            value = value.strip()
            if value == "" or value.lower() in ("none", "nan"):
                return ""
        try:
            return str(int(float(value)))
        except (TypeError, ValueError):
            return ""

    return series.map(normalize)


def dedup_and_export(df, subset_cols, output_path, entity_label):
    if df.empty:
        logger.info(f"[SERIALIZE] No {entity_label} to export.")
        return

    before = len(df)
    df = df.drop_duplicates(subset=subset_cols, keep="first")
    dropped = before - len(df)
    if dropped > 0:
        logger.info(f"[SERIALIZE] Deduplicated {dropped} {entity_label} rows")

    ensure_dir(output_path)
    df.to_csv(output_path, index=False)
    logger.info(f"[SERIALIZE] Saved {len(df)} {entity_label} rows → {output_path}")


def add_numeric_prefix(filename, prefix):
    basename = os.path.basename(filename)
    dirname = os.path.dirname(filename)
    new_basename = f"{prefix:03d}_{basename}"
    return os.path.join(dirname, new_basename)


def serialize_nodes(merged_entities, output_dir, node_mappings):
    type_map = {
        "Project": Project,
        "Patent": Patent,
        "Person": Person,
        "Keyword": Keyword,
    }

    written_files = set()
    node_counter = 0

    sorted_node_mappings = sorted(node_mappings.items())

    for node_label, spec in sorted_node_mappings:
        original_filename = spec["file"]
        filename_parts = original_filename.split('_', 1)
        if len(filename_parts) > 1:
            capitalized_filename = filename_parts[0].capitalize() + '_' + filename_parts[1]
        else:
            capitalized_filename = original_filename.capitalize()

        original_file_path = os.path.join(output_dir, capitalized_filename)
        file_path = add_numeric_prefix(original_file_path, node_counter)
        node_counter += 1

        if file_path in written_files:
            continue
        written_files.add(file_path)

        cls = type_map.get(node_label)
        if not cls:
            logger.warning(f"[SERIALIZE] Unknown node type '{node_label}', skipping")
            continue

        df = merged_entities.get(node_label, pd.DataFrame()).copy()
        if df.empty:
            logger.info(f"[SERIALIZE] No {node_label} entities to export.")
            continue

        df = ensure_all_dataclass_columns(df, cls)
        df = filter_to_dataclass_fields(df, cls)

        # -----------------------------
        # ID COLUMN SELECTION (FIXED)
        # -----------------------------
        if node_label == "Person":
            id_col = "oid"

        elif node_label == "Project":
            # Relationships use project_nr as the project identifier,
            # so Project node id must be project_nr (NOT UUID).
            if "project_nr" not in df.columns:
                df["project_nr"] = None
            df["project_nr"] = clean_id_column(df["project_nr"])
            id_col = "project_nr"

        else:
            id_field = spec.get("id", "")
            id_col = id_field.split(":")[0] if id_field else f"{node_label.lower()}_id"

        # Only generate missing ids for non-person AND non-project
        # (Projects must keep project_nr to match relationship end_id/start_id)
        if node_label not in ("Person", "Project"):
            df = generate_missing_ids(df, id_col)

        properties = spec.get("properties", [])
        keep_cols = [id_col]

        all_dataclass_fields = get_all_dataclass_fields(cls)
        for prop in properties:
            if prop in all_dataclass_fields and prop not in keep_cols:
                keep_cols.append(prop)

        df = df[[col for col in keep_cols if col in df.columns]]

        df[id_col] = clean_id_column(df[id_col])

        if node_label == "Project" and "project_volume" in df.columns:
            df["project_volume"] = normalize_project_volume(df["project_volume"])

        if node_label == "Keyword" and "term" in df.columns:
            df["term"] = df["term"].astype(str).str.title()
            logger.debug(f"[SERIALIZE] Applied title case formatting to {len(df)} keywords")

        # Export schema uses column name 'id'
        df = df.rename(columns={id_col: "id"})

        df = df.apply(
            lambda col: col.astype(str).str.replace(r"\.0$", "", regex=True)
            if col.dtype == object else col
        )

        dedup_and_export(df, subset_cols=["id"], output_path=file_path, entity_label=node_label)

def serialize_relationships(merged_relationships, output_dir, rel_mappings):
    if merged_relationships.empty:
        logger.info("[SERIALIZE] No relationships to export.")
        return

    accumulated_by_file = {}

    for rel_type, spec in rel_mappings.items():
        subset = merged_relationships[merged_relationships["type"] == rel_type].copy()
        if subset.empty:
            continue

        file_path = os.path.join(output_dir, spec["file"])

        if file_path not in accumulated_by_file:
            accumulated_by_file[file_path] = {"subset": pd.DataFrame(), "spec": spec, "rel_type": rel_type}

        accumulated_by_file[file_path]["subset"] = pd.concat(
            [accumulated_by_file[file_path]["subset"], subset],
            ignore_index=True
        )

    rel_counter = 100  # Start relationships at 100 (i like migrations like this)

    for file_path, data in sorted(accumulated_by_file.items()):
        combined_df = data["subset"].copy()
        spec = data["spec"]
        rel_type = data["rel_type"]

        # Add numeric prefix for relationships (100+ range)
        numbered_file_path = add_numeric_prefix(file_path, rel_counter)
        rel_counter += 1

        start_id_full = spec["start_id"]
        end_id_full = spec["end_id"]

        start_col = start_id_full.split(":")[0]
        end_col = end_id_full.split(":")[0]

        # Clean up source and target columns
        for col in ["source", "target"]:
            if col in combined_df.columns:
                combined_df[col] = clean_id_column(combined_df[col])

        # Filter out invalid relationships
        combined_df = combined_df[
            (combined_df["source"] != "") &
            (combined_df["source"] != "None") &
            (combined_df["target"] != "") &
            (combined_df["target"] != "None")
            ]

        if combined_df.empty:
            logger.warning(f"[SERIALIZE] All {rel_type} relationships had invalid IDs. Skipping.")
            continue

        combined_df = combined_df.rename(columns={
            "source": "start_id",
            "target": "end_id"
        })

        props = spec.get("properties", [])
        keep_cols = ["start_id", "end_id"] + [p for p in props if p in combined_df.columns]
        if "type" not in combined_df.columns:
            combined_df["type"] = rel_type
        if "file" not in combined_df.columns:
            combined_df["file"] = os.path.basename(file_path)
        combined_df = combined_df[[c for c in keep_cols if c in combined_df.columns]]

        dedup_and_export(combined_df, subset_cols=["start_id", "end_id"], output_path=numbered_file_path,
                         entity_label=rel_type)


def serialize_all(merged_entities, merged_relationships, output_mappers=None):
    logger.info(f"[SERIALIZE] Starting serialization to: {os.path.abspath(ENGINE_OUTPUT_DIR)}")
    ensure_dir(ENGINE_OUTPUT_DIR)

    if not output_mappers:
        logger.warning("[SERIALIZE] No output mappings provided. Nothing exported.")
        return

    all_node_mappings = {}
    all_rel_mappings = {}

    for mapper in output_mappers:
        node_mappings = mapper.get("Nodes", {})
        rel_mappings = mapper.get("Relationships", {})
        all_node_mappings.update(node_mappings)
        all_rel_mappings.update(rel_mappings)

    serialize_nodes(merged_entities, ENGINE_OUTPUT_DIR, all_node_mappings)
    serialize_relationships(merged_relationships, ENGINE_OUTPUT_DIR, all_rel_mappings)

    logger.info(f"[SERIALIZE] Serialization complete. Files saved to: {os.path.abspath(ENGINE_OUTPUT_DIR)}")
