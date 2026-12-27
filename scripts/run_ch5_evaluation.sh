#!/usr/bin/env bash
#
# Chapter 5 evaluation — pinned, reproducible entry point.
#
# The model roster lives HERE rather than in shell history so the run that
# produced the thesis numbers can be repeated exactly.  Re-running with the
# response cache populated replays the recorded generations instead of
# re-sampling, so the analysis can change while the sampled data stays fixed.
#
# Usage:
#   ./scripts/run_ch5_evaluation.sh                 # cached replay where possible
#   ./scripts/run_ch5_evaluation.sh --no-llm-cache  # force fresh generations
#
# Requires OPENROUTER_API_KEY (SCOPE/.env is sourced if present).  A fully
# populated cache makes the key unnecessary for replay.

set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-./.venv/bin/python}"

# Pinned roster: two tiers across four vendors.
MODELS="openai/gpt-4o-mini,\
openai/gpt-4o,\
anthropic/claude-sonnet-4.5,\
google/gemini-2.5-flash,\
meta-llama/llama-3.3-70b-instruct,\
deepseek/deepseek-chat"

RUNS="${RUNS:-15}"
CACHE="${CACHE:-artefacts/llm_response_cache.json}"
OUTPUT="${OUTPUT:-../master-thesis-dissertation/artefacts/rectorkg_threeway_$(date +%Y%m%d).json}"

if [ -f .env ]; then
  set -a; . ./.env; set +a
fi

if [ -z "${OPENROUTER_API_KEY:-}" ] && [ ! -f "$CACHE" ]; then
  echo "ERROR: no OPENROUTER_API_KEY and no cache at $CACHE — nothing to run or replay." >&2
  exit 1
fi

echo "models : ${MODELS//,/ }"
echo "runs   : $RUNS   cache: $CACHE"
echo "output : $OUTPUT"
echo

exec "$PYTHON" scripts/evaluate_rectorkg_current.py \
  --llm-provider openrouter \
  --llm-model "$MODELS" \
  --runs "$RUNS" \
  --llm-cache "$CACHE" \
  --output "$OUTPUT" \
  "$@"
