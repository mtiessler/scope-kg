#!/usr/bin/env bash
# Threshold sweep + ORCID-withheld evaluation for the person-resolution funnel
# (Chapter 3). Runs merging.pipeline.unify_persons via scripts/er_label_eval.py
# on a captured pre-merge population; at most 3 runs in parallel.
#
# Usage: scripts/run_er_sweep.sh <work_dir>
#   (run `python scripts/er_label_eval.py capture --work <work_dir>` first)
set -euo pipefail
W="${1:?work dir}"
PY="${PYTHON:-.venv/bin/python}"
cd "$(dirname "$0")/.."

jobs=()
# Aggressive: theta (cross-source name + ORCID post-pass) at the committed Phase-4 threshold 0.85
for t in 0.80 0.85 0.90 0.95 1.00; do
  jobs+=("--strategy aggressive --name-threshold $t --phase4-threshold 0.85 --tag agg_theta${t}_tau0.85")
done
# Aggressive: Phase-4 attachment threshold tau at the committed theta 0.90
for p in 0.80 0.90 0.95 1.00; do
  jobs+=("--strategy aggressive --name-threshold 0.90 --phase4-threshold $p --tag agg_theta0.90_tau${p}")
done
# Same configurations with ORCID withheld (scored against ORCID labels)
for t in 0.80 0.85 0.90 0.95 1.00; do
  jobs+=("--strategy aggressive --name-threshold $t --phase4-threshold 0.85 --withhold-orcid --tag noorcid_agg_theta${t}_tau0.85")
done
for p in 0.80 0.90 0.95 1.00; do
  jobs+=("--strategy aggressive --name-threshold 0.90 --phase4-threshold $p --withhold-orcid --tag noorcid_agg_theta0.90_tau${p}")
done
jobs+=("--strategy conservative --withhold-orcid --tag noorcid_conservative")
jobs+=("--strategy moderate --withhold-orcid --tag noorcid_moderate")

mkdir -p "$W/logs"
run_one() {
  local args="$1"
  local tag="${args##*--tag }"
  [ -f "$W/assignments/$tag.json" ] && return 0
  # shellcheck disable=SC2086
  $PY -u scripts/er_label_eval.py resolve --work "$W" $args > "$W/logs/$tag.log" 2>&1
}
export -f run_one
export W PY
printf '%s\n' "${jobs[@]}" | tr '\n' '\0' | xargs -0 -P 3 -n 1 bash -c 'run_one "$0"'
echo "sweep done"
