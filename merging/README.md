# Merging Module

This module performs multi‑strategy entity resolution and merges raw data into unified nodes and relationships. It produces cleaned, deduplicated outputs used by downstream steps (e.g., clustering).

## How to run
```
python3 merging/main.py
```

## Strategies
The pipeline runs one or more strategies:
- **conservative**, **moderate**, **aggressive**: trade off precision vs recall.
- **all** (default): runs all three and produces a comparison report.

## Pipeline steps and rationale
1. **Load raw data** (`loaders.py`)
   - Reads source files from `data/raw/` (or `merging/data/raw/` fallback).
   - 4th person source: `data/raw/professorships/` (`.csv`, `.xlsx`, `.xls`).
   - standardizes input for merging.
2. **Entity resolution** (`pipeline.py`)
   - Groups and merges records by ORCID, email, and name rules.
   - reduce duplicates and assign stable identities.
3. **ID assignment** (`structures.py`, `utils.py`)
   - Generates stable `uid` values and assigns unique numeric `id`s.
   - consistent identifiers across merged outputs and downstream modules.
4. **Outputs + reports** (`reports.py`)
   - Writes merged nodes/relationships and optional comparison charts.
   - provide reusable datasets and explain trade‑offs between strategies.

## Outputs
All outputs are under `data/`:
- `data/common_conservative/`  
- `data/common_moderate/`  
- `data/common_aggressive/`  
Each contains `nodes/` and `relationships/` CSVs.

When running `all`, additional reports are written:
- `data/strategy_comparison.csv`
- `data/charts/` (PNG charts)

## Configuration
Paths and defaults are in `merging/config.py`:
- `RAW_ROOT` (raw inputs)
- `OUT_ROOT_BASE` (merged outputs)

## Relationship files schema
Relationship CSVs produced by merging include `start_id` and `end_id` columns (plus relationship‑specific fields).

## Using outputs in clustering
Point clustering to a merged output directory via `clustering/config.yaml`:
```
clustering:
  merged_root: "data/common_aggressive"
```
