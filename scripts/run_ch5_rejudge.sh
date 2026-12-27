#!/usr/bin/env bash
#
# Chapter 5 re-adjudication with fair judge evidence (2026-10-11).
#
# Re-judges EVERY Jev person judgement of the 2026-10-08 evaluation with the
# v2 evidence (all typed publication / project / patent titles; see
# scripts/jev_judge.py) and recomputes statistics and figures.  Nothing else
# changes: the evaluation reports (system answers, LLM generations, latency)
# are the 2026-10-08 ones, the ablation and depth-sensitivity answer lists are
# reused from their 2026-10-08 artefacts (--answers-from), and topic selection
# is untouched.  The v1 artefacts (*_20261008*) and jev_cache.json are never
# written; v2 decisions go to a separate cache.
#
# Steps (skip with SKIP_<STEP>=1): ADJ SENS ABL AGR STATS FIGS

set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-./.venv/bin/python}"
ART="${ART:-../master-thesis-dissertation/artefacts}"
FIG="${FIG:-../master-thesis-dissertation/figures/05_Evaluation}"
SRC_DATE="${SRC_DATE:-20261008}"     # evaluation reports / answer lists
DATE="${DATE:-20261011}"             # new judge-dependent artefacts
EVIDENCE="${EVIDENCE:-v2}"
JEV_CACHE="${JEV_CACHE:-$ART/jev_cache_$DATE.json}"
SUITE="$ART/query_suite_26topics.json"

if [ -f .env ]; then set -a; . ./.env; set +a; fi

if [ -z "${SKIP_ADJ:-}" ]; then
  for v in defensive neutral; do
    "$PYTHON" scripts/adjudicate_ch5.py --evidence "$EVIDENCE" --cache "$JEV_CACHE" \
      --input  "$ART/ch5_eval_suite26_${v}_$SRC_DATE.json" \
      --output "$ART/ch5_adjudication_suite26_${v}_$DATE.json"
  done
fi

if [ -z "${SKIP_SENS:-}" ]; then
  "$PYTHON" scripts/baseline_sensitivity.py --evidence "$EVIDENCE" --cache "$JEV_CACHE" \
    --query-suite "$SUITE" --depths 50,100,200 \
    --scope-report "$ART/ch5_eval_suite26_defensive_$SRC_DATE.json" \
    --answers-from "$ART/ch5_baseline_depth_sensitivity_$SRC_DATE.json" \
    --output "$ART/ch5_baseline_depth_sensitivity_$DATE.json"
fi

if [ -z "${SKIP_ABL:-}" ]; then
  # The constraint ablation (ablate_constraints.py) uses no judge: not re-run.
  "$PYTHON" scripts/ablate_scope.py --evidence "$EVIDENCE" --cache "$JEV_CACHE" \
    --query-suite "$SUITE" \
    --answers-from "$ART/ch5_ablation_$SRC_DATE.json" \
    --output "$ART/ch5_ablation_$DATE.json"
fi

if [ -z "${SKIP_AGR:-}" ]; then
  "$PYTHON" scripts/build_agreement_sample.py --evidence "$EVIDENCE" --cache "$JEV_CACHE" \
    --rejudge-key "$ART/agreement/agreement_key.json" \
    --out-dir "$ART/agreement_$DATE"
fi

if [ -z "${SKIP_STATS:-}" ]; then
  "$PYTHON" scripts/analyse_ch5.py --art "$ART" --date "$SRC_DATE" --adj-date "$DATE" \
    --output "$ART/ch5_statistics_$DATE.json"
fi

if [ -z "${SKIP_FIGS:-}" ]; then
  "$PYTHON" scripts/generate_ch5_figures.py --art "$ART" --date "$SRC_DATE" --out "$FIG" \
    --stats "ch5_statistics_$DATE.json"
fi
