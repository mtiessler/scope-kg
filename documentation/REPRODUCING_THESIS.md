# Reproducing the thesis evaluation

> This page documents how the numbers were produced with the real graph. The
> artefacts it names are not part of this repository, because they contain
> names of researchers and data under licence. `python results/recompute.py`
> reproduces the relevance statistics from counts per topic. The commit and tag
> names refer to the private development repository; this release is based on
> commit `f5e402d`.

This page maps every evaluation artefact used in Chapter 5 (and the Chapter 3
resolution and graph numbers) to the script and command that produces it.
Artefacts live in `../master-thesis-dissertation/artefacts/` (called `$ART`
below). Where no script in this repository generates an artefact, it is listed
under [Gaps](#gaps) and not papered over.

## Code version

The final Chapter 5 numbers (artefacts dated `20261011`) were produced with the
scripts as of commit `484dd94` ("re-adjudicate chapter 5 with full typed-title
judge evidence"), on top of release `1.0.2` (`92cf826`). That commit is tagged:

```bash
git checkout thesis-eval-20261011
```

Evidence for the tag: `484dd94` is the only commit that touches the v2 judge
and every `20261011` script (`jev_judge.py`, `adjudicate_ch5.py`,
`analyse_ch5.py`, `ch5_stats.py`, `ablate_scope.py`, `baseline_sensitivity.py`,
`build_agreement_sample.py`, `generate_ch5_figures.py`, `run_ch5_rejudge.sh`);
none of them changed in a way that affects the reported results. After the tag,
`adjudicate_ch5.py`, `jev_judge.py` and `llm_cache.py` gained opt-in flags for the
RAG baseline (`--zdr`, `--seed-cache`, read-only fallback caches); their defaults are
unchanged, so the `20261011` commands reproduce the same output. The `20261011` artefacts were written within
hours before that commit was made (the scripts were committed once finished).

## Environment

- Python venv `SCOPE/.venv` (the scripts default to `./.venv/bin/python`), run
  from the repository root `SCOPE/`.
- Live Neo4j (`bolt://localhost:7687`) and OpenSearch (`localhost:9200`) holding
  the thesis graph build, for the steps that query the graph.
- `OPENROUTER_API_KEY` in `SCOPE/.env` only for fresh LLM generations. The LLM
  generations and Jev decisions are replayed from caches
  (`llm_response_cache.json`, `jev_cache.json`, `jev_cache_20261011.json`), so
  the judge-dependent artefacts can be recomputed without any API key as long as
  the caches are present.

## Determinism and seeds

| Component | Seed / determinism |
|---|---|
| Topic sampler (`select_query_topics.py`) | `--seed 42` (default), strata 14 / 18 / 12 = 44 candidates (default since this release) |
| Bootstrap statistics (`ch5_stats.py`, `analyse_ch5.py`) | `RandomState(20261008)`, B = 10000, resampling over topics; bit-for-bit reproducible |
| Agreement sample (`build_agreement_sample.py`) | `SEED = 7`; `--rejudge-key` keeps the same 50 items |
| LLM generations | temperature 0, `max_tokens` 512, 15 runs; replayed from `llm_response_cache.json` |
| Jev judge | schema-constrained, cached; decisions replayed from the cache |
| Splink (`splink_comparison.py`) | **not seeded**: u-estimation samples randomly, so reruns differ slightly (78,866 vs 78,902 pairs above 0.5); the stored artefact is the reference |
| Latency | wall-clock, machine dependent; not reproducible bit-for-bit |

## Query suite (inputs to every Chapter 5 artefact)

| Artefact | Script and command |
|---|---|
| `ch5_provenance_20261007/suite_keywords_input.json` | `python scripts/extract_keywords.py --output <file>` (Cypher keyword frequency; needs the live graph) |
| `ch5_provenance_20261007/suite_candidates_44.json` | `python scripts/select_query_topics.py --keywords <suite_keywords_input.json> --output <file>` (defaults: seed 42, 14/18/12). Verified: reproduces the stored file topic for topic and counts |
| `query_suite_26topics.json` | `python scripts/filter_topics_jev.py --input <suite_candidates_44.json> --output <file> --cache <jev cache> --n-head 9 --n-mid 10 --n-tail 7` (Jev topicality filter: 31 of 44 candidates accepted; the per-stratum caps 9/10/7 reproduce the thesis's manual removal of five accepted terms, giving 26. With the default caps all 31 accepted topics are kept) |

## Chapter 5 artefacts

Master entry points: `scripts/run_ch5_repair.sh` (2026-10-08 evaluation, v1
judge evidence) and `scripts/run_ch5_rejudge.sh` (2026-10-11 re-adjudication,
v2 evidence). The `ch5_*_20261011` files come from the second one, which reuses
the 2026-10-08 system answers.

| Artefact | Script and command |
|---|---|
| `bm25_index_manifest_20261008.json` | `python scripts/build_bm25_index.py --manifest $ART/bm25_index_manifest_20261008.json` (step `INDEX` of `run_ch5_repair.sh`; needs Neo4j + OpenSearch) |
| `ch5_eval_{suite26,core7}_{defensive,neutral}_20261008.json` | step `EVAL` of `run_ch5_repair.sh` (`scripts/evaluate_rectorkg_current.py`, BM25 depth 100, six pinned LLMs, `--runs 15`, LLM replay) |
| `ch5_latency_20261008.json` | `python scripts/measure_ch5_latency.py --runs 15 --output $ART/ch5_latency_20261008.json` (needs the running API + BM25 index) |
| `ch5_constraint_ablation_20261008.json` | `python scripts/ablate_constraints.py --output <file>` (no judge) |
| `bertopic_quality_20261008.json` | `python scripts/bertopic_quality.py --run data/pipeline_runs/20260227_123328/03_clustering/moderate --output <file>` |
| `bertopic_runs_20261008.json` | `python scripts/summarise_bertopic_runs.py --out <file>` |
| `rule_engine_live_check_20261008.json` | `python scripts/check_rule_engine_live.py --out <file>` |
| `ch5_adjudication_suite26_{defensive,neutral}_20261011.json` | `python scripts/adjudicate_ch5.py --evidence v2 --cache $ART/jev_cache_20261011.json --input $ART/ch5_eval_suite26_<v>_20261008.json --output <file>` (step `ADJ` of `run_ch5_rejudge.sh`) |
| `ch5_baseline_depth_sensitivity_20261011.json` | `python scripts/baseline_sensitivity.py --evidence v2 --cache $ART/jev_cache_20261011.json --query-suite $ART/query_suite_26topics.json --depths 50,100,200 --scope-report $ART/ch5_eval_suite26_defensive_20261008.json --answers-from $ART/ch5_baseline_depth_sensitivity_20261008.json --output <file>` |
| `ch5_ablation_20261011.json` | `python scripts/ablate_scope.py --evidence v2 --cache $ART/jev_cache_20261011.json --query-suite $ART/query_suite_26topics.json --answers-from $ART/ch5_ablation_20261008.json --output <file>` |
| `agreement_20261011/{agreement_sample.csv,agreement_key.json}` | `python scripts/build_agreement_sample.py --evidence v2 --cache $ART/jev_cache_20261011.json --rejudge-key $ART/agreement/agreement_key.json --out-dir $ART/agreement_20261011`; human labels scored with `python scripts/score_agreement.py --labelled <csv> --key <key.json>` |
| `ch5_statistics_20261011.json` | `python scripts/analyse_ch5.py --art $ART --date 20261008 --adj-date 20261011 --output $ART/ch5_statistics_20261011.json` |
| `ch5_rag_suite26_{api,local}_20261217.json`, `rag_prompt_20261217.json`, `ch5_rag_adjudication_{api,local}_20261217.json`, `ch5_rag_statistics_20261217.json` | RAG baseline (B-text+kw top 30 of N=100 documents as context; `anthropic/claude-sonnet-4.5` via OpenRouter with `provider={zdr:true,data_collection:deny}`, and local `llama3.1:8b` via Ollama): `python scripts/rag_baseline.py generate --variant {api,local}` (generations cached in `rag_response_cache_20261217.json`), then `python scripts/adjudicate_ch5.py --evidence v2 --zdr --seed-cache $ART/jev_cache_20261011.json --cache $ART/jev_cache_rag_20261217.json --input $ART/ch5_rag_suite26_<v>_20261217.json --output $ART/ch5_rag_adjudication_<v>_20261217.json`, then `python scripts/rag_baseline.py stats` |
| Chapter 5 figures | `python scripts/generate_ch5_figures.py --art $ART --date 20261008 --out ../master-thesis-dissertation/figures/05_Evaluation --stats ch5_statistics_20261011.json` |

Whole re-adjudication in one go: `scripts/run_ch5_rejudge.sh` (steps `ADJ SENS
ABL AGR STATS FIGS`, each skippable with `SKIP_<STEP>=1`).

The `20261008` judge-dependent files (`ch5_adjudication_*`, `ch5_ablation`,
`ch5_baseline_depth_sensitivity`, `ch5_statistics_20261008*.json`) are the v1
evidence results and are reproduced by `run_ch5_repair.sh` (`--evidence v1`);
they are superseded by the `20261011` ones in the thesis.

## Chapter 3 artefacts (resolution, graph, index)

| Artefact | Script and command |
|---|---|
| `er_label_eval_20261008.json` | `python scripts/er_label_eval.py capture --work <dir>`, then `scripts/run_er_sweep.sh <dir>`, then `python scripts/splink_comparison.py --persons <dir>/premerge_persons.csv --out <dir>/splink`, then `python scripts/er_label_eval.py score --work <dir> --splink <dir>/splink/splink_predictions.parquet --out <json>`. F1 was added by hand as 2PR/(P+R) (see the artefact's `provenance`) |
| `splink_linkage_eval_20261004.json` | `scripts/splink_comparison.py` (writes `splink_eval_summary.json`); superseded by the Splink part of `er_label_eval_20261008.json` (unseeded; see above) |
| `merge_strategy_runs_20261008.json` | `MERGING_OUT_ROOT_BASE=<isolated> MERGING_RAW_ROOT=data/raw python -m merging.main --mode <strategy>` for each strategy; the counts were then collected into the JSON (command recorded in the artefact) |

## Gaps

No script in this repository generates the following; they were produced inline
or by hand and are recorded only through the `method` / `command` text inside
the artefact itself.

- `graph_schema_counts_20261008.json`: inline Python with the neo4j driver
  (`count(n)` per `db.labels()` label, `count(r)` per `db.relationshipTypes()`
  type). No script.
- `opensearch_live_index_20261008.json`: inline Python with `opensearch-py`
  (terms aggregation on `entity_type`). No script.
- `bertopic_coverage_20261008.json`: inline Python over the stored BERTopic run
  files. No script.
- `reference_audit_20261011.json`: a manual bibliography audit, not an
  evaluation computation. No script.
- `splink_linkage_eval_20261004.json`: script exists, but the stored numbers
  cannot be regenerated exactly (unseeded Splink).
- `agreement_*` human labels: the `your_verdict` column was filled in by a
  person; only the sample construction and scoring are scripted.
- Figures other than Chapter 5 (e.g. `generate_ch4_figures.py`,
  `generate_splink_figures.py`, `generate_schema_diagram.py`) have scripts but
  are out of scope for this page.

The `.venv` package versions are not pinned in a lockfile for the evaluation
scripts, so a fresh environment may differ in minor numeric detail (Splink,
BERTopic, sentence-transformers).
