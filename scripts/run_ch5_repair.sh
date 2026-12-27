#!/usr/bin/env bash
#
# Chapter 5 repaired evaluation (2026-10-08) -- pinned entry point.
#
# Steps (each can be skipped by setting SKIP_<STEP>=1):
#   INDEX   build the full-corpus BM25 index scope_bm25_docs from Neo4j
#   EVAL    run SCOPE + both BM25 baselines + the six LLMs on
#           the 26-topic suite (defensive and neutral prompts) and on the
#           7-query core suite (defensive and neutral prompts).
#           LLM generations are REPLAYED from the cache; only calls that
#           failed with a transport error in the earlier run are re-issued
#           live (same settings: temperature 0, max_tokens 512).
#   ADJ     adjudicate every arm with Jev (strict and lenient verification),
#           v1 judge evidence (25 alphabetical titles).  Superseded by the
#           v2-evidence re-adjudication in scripts/run_ch5_rejudge.sh
#           (artefacts *_20261011); the --evidence v1 flags below keep this
#           script reproducing the 2026-10-08 artefacts from jev_cache.json.
#   SENS    baseline depth sensitivity N in {50,100,200}
#   LAT     interleaved latency measurement (SCOPE vs both baselines)
#   BERTOPIC  recompute topic-quality numbers from the stored BERTopic run
#   ABL     component ablation (shared setup, fixed document retrieval)
#   STATS   bootstrap statistics
#   FIGS    regenerate the Chapter 5 figures from the artefacts
#
# Runs are sequential on purpose: latency is measured inside EVAL and must not
# compete with other jobs.

set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-./.venv/bin/python}"
ART="${ART:-../master-thesis-dissertation/artefacts}"
FIG="${FIG:-../master-thesis-dissertation/figures/05_Evaluation}"
DATE="${DATE:-20261008}"
RUNS="${RUNS:-15}"
LLM_CACHE="$ART/llm_response_cache.json"
JEV_CACHE="$ART/jev_cache.json"
SUITE="$ART/query_suite_26topics.json"
MODELS="openai/gpt-4o-mini,openai/gpt-4o,anthropic/claude-sonnet-4.5,google/gemini-2.5-flash,meta-llama/llama-3.3-70b-instruct,deepseek/deepseek-chat"

if [ -f .env ]; then set -a; . ./.env; set +a; fi

if [ -z "${SKIP_INDEX:-}" ]; then
  "$PYTHON" scripts/build_bm25_index.py --manifest "$ART/bm25_index_manifest_$DATE.json"
fi

eval_run () {   # $1 suite-arg  $2 variant  $3 output  $4 reissue-from  $5 replay(1/0)
  local extra=()
  [ -n "$1" ] && extra+=(--query-suite "$1")
  [ -n "$4" ] && extra+=(--llm-reissue-from "$4")
  [ "$5" = "1" ] && extra+=(--llm-replay-only)
  "$PYTHON" scripts/evaluate_rectorkg_current.py \
    --baseline bm25 --baseline-depth 100 --baseline-variants bm25_text,bm25_text_kw \
    --llm-provider openrouter --llm-model "$MODELS" --llm-cache "$LLM_CACHE" \
    --prompt-variant "$2" --runs "$RUNS" --output "$3" ${extra[@]+"${extra[@]}"}
}

if [ -z "${SKIP_EVAL:-}" ]; then
  eval_run "$SUITE" defensive "$ART/ch5_eval_suite26_defensive_$DATE.json" \
           "$ART/rectorkg_expanded_20261007.json" 1
  eval_run "$SUITE" neutral   "$ART/ch5_eval_suite26_neutral_$DATE.json" \
           "$ART/rectorkg_neutral_20261008.json" 1
  eval_run ""      defensive "$ART/ch5_eval_core7_defensive_$DATE.json" \
           "$ART/rectorkg_threeway_20261007.json" 1
  # The core suite was never run under the neutral prompt: these are new
  # generations (same settings), cached on first use.
  eval_run ""      neutral   "$ART/ch5_eval_core7_neutral_$DATE.json" "" 0
  # Second pass: replay, re-issuing only calls that failed with a transport
  # error in the first pass (one deepseek 429 on Q7 in the 2026-10-08 run).
  cp "$ART/ch5_eval_core7_neutral_$DATE.json" "${TMPDIR:-/tmp}/core7_neutral_firstpass.json"
  eval_run ""      neutral   "$ART/ch5_eval_core7_neutral_$DATE.json" \
           "${TMPDIR:-/tmp}/core7_neutral_firstpass.json" 1
fi

if [ -z "${SKIP_LAT:-}" ]; then
  # Interleaved latency (SCOPE / B-text / B-text+kw rotated per round).
  "$PYTHON" scripts/measure_ch5_latency.py --runs "$RUNS" \
    --output "$ART/ch5_latency_$DATE.json"
fi

if [ -z "${SKIP_BERTOPIC:-}" ]; then
  "$PYTHON" scripts/bertopic_quality.py \
    --run data/pipeline_runs/20260227_123328/03_clustering/moderate \
    --output "$ART/bertopic_quality_$DATE.json"
fi

if [ -z "${SKIP_ADJ:-}" ]; then
  for v in defensive neutral; do
    "$PYTHON" scripts/adjudicate_ch5.py --evidence v1 --cache "$JEV_CACHE" \
      --input  "$ART/ch5_eval_suite26_${v}_$DATE.json" \
      --output "$ART/ch5_adjudication_suite26_${v}_$DATE.json"
  done
fi

if [ -z "${SKIP_SENS:-}" ]; then
  "$PYTHON" scripts/baseline_sensitivity.py --evidence v1 --query-suite "$SUITE" --cache "$JEV_CACHE" \
    --depths 50,100,200 --scope-report "$ART/ch5_eval_suite26_defensive_$DATE.json" \
    --output "$ART/ch5_baseline_depth_sensitivity_$DATE.json"
fi

if [ -z "${SKIP_ABL:-}" ]; then
  "$PYTHON" scripts/ablate_scope.py --evidence v1 --query-suite "$SUITE" --cache "$JEV_CACHE" \
    --output "$ART/ch5_ablation_$DATE.json"
  "$PYTHON" scripts/ablate_constraints.py --output "$ART/ch5_constraint_ablation_$DATE.json"
fi

if [ -z "${SKIP_STATS:-}" ]; then
  "$PYTHON" scripts/analyse_ch5.py --art "$ART" --date "$DATE" \
    --output "$ART/ch5_statistics_${DATE}b.json"
fi

if [ -z "${SKIP_FIGS:-}" ]; then
  "$PYTHON" scripts/generate_ch5_figures.py --art "$ART" --date "$DATE" --out "$FIG" \
    --stats "ch5_statistics_${DATE}b.json"
fi
