#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python)"
  else
    echo "[PIPELINE] ERROR: No Python interpreter found."
    exit 1
  fi
fi

MERGE_MODE="moderate"
RUN_ID="$(date +%Y%m%d_%H%M%S)"
SKIP_ENGINE=0
SKIP_REPOSITUM=0
SKIP_ORG_SCH_REBUILD=0
SKIP_MERGE=0
SKIP_CLUSTERING=0
WITH_NEO4J_IMPORT=0
RESET_NEO4J_BEFORE_IMPORT=0
WITH_EVAL=0

usage() {
  cat <<'EOF'
Usage: ./run_full_pipeline.sh [options]

Options:
  --mode <conservative|moderate|aggressive>  Merge strategy (default: moderate)
  --run-id <id>                              Custom run id (default: timestamp)
  --skip-engine                               Skip engine-ignitor.py (projects/patents generation)
  --skip-repositum                            Skip scripts/repositum_pipeline.py
  --skip-org-sch-rebuild                      Skip rebuilding data/raw/org_sch from org/ and sch/
  --skip-merge                                Skip merging/main.py
  --skip-clustering                           Skip clustering_berttopic/run_clustering.py
  --with-neo4j-import                         Stage CSVs and run neo4jImporter at the end
  --reset-neo4j-before-import                 Include drop-db cypher before import (default: preserve DB)
  --with-eval                                 Build evaluation bundle (tables/charts) for this run
  -h, --help                                  Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      if [[ $# -lt 2 ]]; then
        echo "[PIPELINE] ERROR: --mode requires a value."
        exit 1
      fi
      MERGE_MODE="$2"
      shift 2
      ;;
    --run-id)
      if [[ $# -lt 2 ]]; then
        echo "[PIPELINE] ERROR: --run-id requires a value."
        exit 1
      fi
      RUN_ID="$2"
      shift 2
      ;;
    --skip-engine)
      SKIP_ENGINE=1
      shift
      ;;
    --skip-repositum)
      SKIP_REPOSITUM=1
      shift
      ;;
    --skip-org-sch-rebuild)
      SKIP_ORG_SCH_REBUILD=1
      shift
      ;;
    --skip-merge)
      SKIP_MERGE=1
      shift
      ;;
    --skip-clustering)
      SKIP_CLUSTERING=1
      shift
      ;;
    --with-neo4j-import)
      WITH_NEO4J_IMPORT=1
      shift
      ;;
    --reset-neo4j-before-import)
      RESET_NEO4J_BEFORE_IMPORT=1
      shift
      ;;
    --with-eval)
      WITH_EVAL=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[PIPELINE] ERROR: Unknown argument '$1'"
      usage
      exit 1
      ;;
  esac
done

case "$MERGE_MODE" in
  conservative|moderate|aggressive) ;;
  *)
    echo "[PIPELINE] ERROR: Invalid --mode '$MERGE_MODE'."
    exit 1
    ;;
esac

RUNS_ROOT="$ROOT_DIR/data/pipeline_runs"
RUN_ROOT="$RUNS_ROOT/$RUN_ID"
RAW_STEP_ROOT="$RUN_ROOT/01_raw_pipelines"
RAW_PP_STEP="$RAW_STEP_ROOT/projects_patents"
RAW_REPO_STEP="$RAW_STEP_ROOT/repositum"
RAW_ORGSCH_STEP="$RAW_STEP_ROOT/org_sch"
MERGE_STEP_ROOT="$RUN_ROOT/02_merging"
MERGED_ROOT="$MERGE_STEP_ROOT/common_${MERGE_MODE}"
CLUSTER_STEP_ROOT="$RUN_ROOT/03_clustering/$MERGE_MODE"
NEO4J_STEP_ROOT="$RUN_ROOT/04_neo4j"
EVAL_STEP_ROOT="$RUN_ROOT/05_evaluation"

CANONICAL_RAW_ROOT="$ROOT_DIR/data/raw"
CANONICAL_PP_RAW="$CANONICAL_RAW_ROOT/projects_patents"
CANONICAL_REPO_RAW="$CANONICAL_RAW_ROOT/repositum"
CANONICAL_ORGSCH_RAW="$CANONICAL_RAW_ROOT/org_sch"
LATEST_ROOT="$ROOT_DIR/data/latest"

mkdir -p \
  "$RUN_ROOT" \
  "$RAW_PP_STEP/output" \
  "$RAW_REPO_STEP/output" \
  "$RAW_ORGSCH_STEP/combined" \
  "$MERGE_STEP_ROOT" \
  "$CLUSTER_STEP_ROOT" \
  "$NEO4J_STEP_ROOT" \
  "$EVAL_STEP_ROOT"

run_step() {
  local label="$1"
  shift
  echo "[PIPELINE] >>> ${label}"
  "$@"
}

sync_csv_dir() {
  local src="$1"
  local dst="$2"

  mkdir -p "$dst"
  find "$dst" -maxdepth 1 -type f -name '*.csv' -delete

  if compgen -G "${src}/*.csv" >/dev/null; then
    cp "${src}"/*.csv "$dst"/
  else
    echo "[PIPELINE] ERROR: No CSV files found in $src"
    exit 1
  fi
}

archive_csv_dir() {
  local src="$1"
  local dst="$2"

  mkdir -p "$dst"
  find "$dst" -maxdepth 1 -type f -name '*.csv' -delete

  if compgen -G "${src}/*.csv" >/dev/null; then
    cp "${src}"/*.csv "$dst"/
  fi
}

archive_cypher_dir() {
  local src="$1"
  local dst="$2"

  mkdir -p "$dst"
  find "$dst" -maxdepth 1 -type f -name '*.cypher' -delete

  if compgen -G "${src}/*.cypher" >/dev/null; then
    cp "${src}"/*.cypher "$dst"/
  fi
}

set_latest_link() {
  local name="$1"
  local target="$2"
  mkdir -p "$LATEST_ROOT"
  ln -sfn "$target" "$LATEST_ROOT/$name"
}

stage_for_neo4j_import() {
  local merged_root="$1"
  local clustering_root="$2"
  local import_dir="$3"

  mkdir -p "$import_dir"
  find "$import_dir" -maxdepth 1 -type f -name '*.csv' -delete

  if ! compgen -G "${merged_root}/nodes/*.csv" >/dev/null || ! compgen -G "${merged_root}/relationships/*.csv" >/dev/null; then
    echo "[PIPELINE] ERROR: Merged CSVs missing under ${merged_root}/nodes or ${merged_root}/relationships"
    exit 1
  fi

  cp "${merged_root}"/nodes/*.csv "$import_dir"/
  cp "${merged_root}"/relationships/*.csv "$import_dir"/

  if compgen -G "${clustering_root}/nodes/*.csv" >/dev/null; then
    cp "${clustering_root}"/nodes/*.csv "$import_dir"/
  fi
  if compgen -G "${clustering_root}/relationships/*.csv" >/dev/null; then
    cp "${clustering_root}"/relationships/*.csv "$import_dir"/
  fi
}

stage_neo4j_cypher_dir() {
  local src_dir="$1"
  local dst_dir="$2"
  local include_drop="$3"
  mkdir -p "$dst_dir"
  find "$dst_dir" -maxdepth 1 -type f -name '*.cypher' -delete

  if [[ "$include_drop" -eq 1 ]]; then
    if compgen -G "${src_dir}/*.cypher" >/dev/null; then
      cp "${src_dir}"/*.cypher "$dst_dir"/
    fi
    return
  fi

  local copied=0
  for p in "$src_dir"/*.cypher; do
    [[ -e "$p" ]] || continue
    local base
    base="$(basename "$p")"
    if [[ "$base" == "000_drop_db.cypher" ]]; then
      continue
    fi
    cp "$p" "$dst_dir"/
    copied=1
  done
  if [[ "$copied" -eq 0 ]]; then
    echo "[PIPELINE] WARNING: no non-drop cypher scripts found in $src_dir"
  fi
}

write_manifest() {
  local status="$1"
  local finished_at
  finished_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  cat > "$RUN_ROOT/run_manifest.env" <<EOF
RUN_ID=$RUN_ID
STATUS=$status
MERGE_MODE=$MERGE_MODE
STARTED_AT=$STARTED_AT
FINISHED_AT=$finished_at
RUN_ROOT=$RUN_ROOT
RAW_STEP_ROOT=$RAW_STEP_ROOT
MERGE_STEP_ROOT=$MERGE_STEP_ROOT
MERGED_ROOT=$MERGED_ROOT
CLUSTER_STEP_ROOT=$CLUSTER_STEP_ROOT
VADALOG_STEP_ROOT=$VADALOG_STEP_ROOT
NEO4J_STEP_ROOT=$NEO4J_STEP_ROOT
EVAL_STEP_ROOT=$EVAL_STEP_ROOT
EOF
}

STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "[PIPELINE] Root: $ROOT_DIR"
echo "[PIPELINE] Python: $PYTHON_BIN"
echo "[PIPELINE] Run id: $RUN_ID"
echo "[PIPELINE] Run root: $RUN_ROOT"
echo "[PIPELINE] Merge mode: $MERGE_MODE"

if [[ "$SKIP_ENGINE" -eq 0 ]]; then
  run_step \
    "Generate projects/patents (engine-ignitor.py)" \
    env ENGINE_OUTPUT_DIR="$RAW_PP_STEP/output" "$PYTHON_BIN" "$ROOT_DIR/engine-ignitor.py"
  run_step "Sync projects/patents output -> data/raw/projects_patents" sync_csv_dir "$RAW_PP_STEP/output" "$CANONICAL_PP_RAW"
else
  echo "[PIPELINE] Skipping engine step."
fi

if [[ "$SKIP_REPOSITUM" -eq 0 ]]; then
  run_step \
    "Generate repositum files (scripts/repositum_pipeline.py)" \
    env PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}" REPOSITUM_OUTPUT_DIR="$RAW_REPO_STEP/output" "$PYTHON_BIN" "$ROOT_DIR/scripts/repositum_pipeline.py"
  run_step "Sync repositum output -> data/raw/repositum" sync_csv_dir "$RAW_REPO_STEP/output" "$CANONICAL_REPO_RAW"
else
  echo "[PIPELINE] Skipping repositum step."
fi

if [[ "$SKIP_ORG_SCH_REBUILD" -eq 0 ]]; then
  run_step "Rebuild org_sch combined CSVs" "$PYTHON_BIN" "$ROOT_DIR/merging/rebuild_org_sch_from_subdirs.py"
else
  echo "[PIPELINE] Skipping org_sch rebuild step."
fi
run_step "Archive org_sch combined CSV snapshot" archive_csv_dir "$CANONICAL_ORGSCH_RAW" "$RAW_ORGSCH_STEP/combined"
if [[ -d "$CANONICAL_ORGSCH_RAW/org" ]]; then
  mkdir -p "$RAW_ORGSCH_STEP/source_org"
  cp -R "$CANONICAL_ORGSCH_RAW/org/." "$RAW_ORGSCH_STEP/source_org/"
fi
if [[ -d "$CANONICAL_ORGSCH_RAW/sch" ]]; then
  mkdir -p "$RAW_ORGSCH_STEP/source_sch"
  cp -R "$CANONICAL_ORGSCH_RAW/sch/." "$RAW_ORGSCH_STEP/source_sch/"
fi

if [[ "$SKIP_MERGE" -eq 0 ]]; then
  run_step \
    "Run merge strategy '${MERGE_MODE}'" \
    env MERGING_RAW_ROOT="$CANONICAL_RAW_ROOT" MERGING_OUT_ROOT_BASE="$MERGE_STEP_ROOT" "$PYTHON_BIN" "$ROOT_DIR/merging/main.py" --mode "$MERGE_MODE"
else
  echo "[PIPELINE] Skipping merge step."
fi

if [[ "$SKIP_CLUSTERING" -eq 0 ]]; then
  run_step \
    "Run clustering pipeline" \
    "$PYTHON_BIN" "$ROOT_DIR/clustering_berttopic/run_clustering.py" \
      --merged-root "$MERGED_ROOT" \
      --results-dir "$CLUSTER_STEP_ROOT"
else
  echo "[PIPELINE] Skipping clustering step."
fi

if [[ "$WITH_NEO4J_IMPORT" -eq 1 ]]; then
  IMPORT_DIR="$ROOT_DIR/neo4jImporter/import"
  LOG_DIR="$ROOT_DIR/neo4jImporter/logs"
  CYPHER_SRC_DIR="$ROOT_DIR/neo4jImporter/cypher"
  CYPHER_EFFECTIVE_DIR="$NEO4J_STEP_ROOT/cypher_effective"
  run_step "Stage CSVs for Neo4j importer" stage_for_neo4j_import "$MERGED_ROOT" "$CLUSTER_STEP_ROOT" "$IMPORT_DIR"
  run_step "Stage cypher scripts for Neo4j importer" stage_neo4j_cypher_dir "$CYPHER_SRC_DIR" "$CYPHER_EFFECTIVE_DIR" "$RESET_NEO4J_BEFORE_IMPORT"
  if [[ "$RESET_NEO4J_BEFORE_IMPORT" -eq 1 ]]; then
    echo "[PIPELINE] Neo4j import mode: RESET database before import."
  else
    echo "[PIPELINE] Neo4j import mode: PRESERVE existing database."
  fi
  run_step \
    "Run neo4j importer" \
    bash -lc "cd \"$ROOT_DIR/neo4jImporter\" && IMPORT_DIR=\"$IMPORT_DIR\" CYPHER_DIR=\"$CYPHER_EFFECTIVE_DIR\" LOG_DIR=\"$LOG_DIR\" NEO4J_URI=\"${NEO4J_URI:-bolt://localhost:7687}\" NEO4J_USER=\"${NEO4J_USER:-neo4j}\" NEO4J_PASSWORD=\"${NEO4J_PASSWORD:-12345678}\" NEO4J_DATABASE=\"${NEO4J_DATABASE:-neo4j}\" \"$PYTHON_BIN\" -m neo4j_importer.runner"

  mkdir -p "$NEO4J_STEP_ROOT/import_staging" "$NEO4J_STEP_ROOT/import_logs"
  archive_csv_dir "$IMPORT_DIR" "$NEO4J_STEP_ROOT/import_staging"
  archive_cypher_dir "$CYPHER_EFFECTIVE_DIR" "$NEO4J_STEP_ROOT/cypher_used"
  if [[ -d "$LOG_DIR" ]]; then
    cp -R "$LOG_DIR/." "$NEO4J_STEP_ROOT/import_logs/"
  fi
else
  echo "[PIPELINE] Skipping Neo4j import step."
fi

if [[ "$WITH_EVAL" -eq 1 ]]; then
  run_step \
    "Build evaluation bundle (tables/charts)" \
    "$PYTHON_BIN" "$ROOT_DIR/scripts/build_pipeline_evaluation.py" \
      --mode "$MERGE_MODE" \
      --run-root "$RUN_ROOT" \
      --out-dir "$EVAL_STEP_ROOT"
else
  echo "[PIPELINE] Skipping evaluation step."
fi

write_manifest "ok"

set_latest_link "run" "$RUN_ROOT"
set_latest_link "raw" "$RAW_STEP_ROOT"
set_latest_link "merged" "$MERGED_ROOT"
set_latest_link "clustering" "$CLUSTER_STEP_ROOT"
if [[ "$WITH_NEO4J_IMPORT" -eq 1 ]]; then
  set_latest_link "neo4j" "$NEO4J_STEP_ROOT"
fi
if [[ "$WITH_EVAL" -eq 1 ]]; then
  set_latest_link "evaluation" "$EVAL_STEP_ROOT"
fi

echo "[PIPELINE] Done."
echo "[PIPELINE] Run root: $RUN_ROOT"
echo "[PIPELINE] Raw step: $RAW_STEP_ROOT"
echo "[PIPELINE] Merged output: $MERGED_ROOT"
echo "[PIPELINE] Clustering output: $CLUSTER_STEP_ROOT"
if [[ "$WITH_EVAL" -eq 1 ]]; then
  echo "[PIPELINE] Evaluation output: $EVAL_STEP_ROOT"
fi
echo "[PIPELINE] Latest links: $LATEST_ROOT"
