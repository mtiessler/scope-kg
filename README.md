# SCOPE

SCOPE links a university's publications, projects, patents, units and people in one knowledge graph and answers three kinds of question from it:

- **Expert finding:** who has worked repeatedly on a topic?
- **Latent collaboration:** which experts on a topic have never published together?
- **Technology transfer:** which publications preceded a patent by the same person?

Every answer comes with its documents, graph paths, sources and the conditions that were checked. No language model takes part in answering.

![Result page of SCOPE with numbered elements](docs/img/results.png)

The [documentation](docs/index.html) explains every numbered element of the interface. All names and titles in the pictures are invented.

## Try it in the browser

`demo/browser/` packs the real interface and the real query code into a static page. Python runs inside the browser (Pyodide), on an invented university. There is no server and no personal data, so any static host can serve it. The workflow `pages.yml` publishes it with the documentation on GitHub Pages. To build it yourself:

```bash
pip install -r requirements-demo.txt && (cd frontend && npm ci)
python demo/browser/build.py --out docs/demo
python -m http.server -d docs 8080      # open http://localhost:8080
```

## Run the demo on your computer

You need Python 3.10 or newer and Node 20 or newer. The demo needs no database, API key or real data.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-demo.txt
python demo/run.py --serve
```

In a second terminal:

```bash
cd frontend && npm ci
VITE_INSTITUTION="Example University" npm run dev
```

Open <http://localhost:3000>. `demo/run.py` invents a small university, runs the person-resolution funnel on it, scores the merges against the known identities and serves the query API. The funnel and the query code are the real ones. Only Neo4j and OpenSearch are replaced by in-memory classes (`demo/memory_graph.py`), so rankings of the full-text fallback differ from a full installation.

## Reproduce the thesis results

```bash
python results/recompute.py
```

This recomputes the precision values, bootstrap intervals and Holm-corrected comparisons of the thesis from counts per topic and compares all 928 values with the published ones. The counts contain no names.

What this repository cannot reproduce:

- **The real graph.** Its sources (TU Wien systems, Scopus, SciVal and Dimensions exports) are not public.
- **The answers and judgments per person.** They are personal data and are not published here.
- **Response times.** They depend on the machine.

`documentation/REPRODUCING_THESIS.md` maps every reported number to its script, command and seed.

## What the evaluation showed

Precision over 26 topics, up to ten names each, rated by a model judge:

| System | Precision |
|---|---|
| SCOPE + Sonnet 4.5 | **0.722** |
| SCOPE + Llama 3.1 8B, on a laptop | 0.713 |
| SCOPE alone, no language model | 0.647 |
| BM25 on text and keywords | 0.639 |
| BM25 on text | 0.588 |
| Sonnet 4.5 alone | 0.476 |

The graph adds 0.245 [0.149, 0.343] to the precision of Sonnet 4.5. "SCOPE + model" means that the language model reads documents from SCOPE's graph before it answers. The differences between SCOPE's query system and the four systems that read the same documents are not detectable after correction. The query system is the only one that checks co-authorship and dates and returns the evidence for each answer. No human has validated the judge yet.

## Use your own data

Write your exports in the layout that `demo/generate_university.py` produces under `demo/data/raw/`, put them in `data/raw/` and set your institution:

```bash
export SCOPE_ROOT_AFFILIATION_ID=...   # Scopus affiliation ID
export SCOPE_EMAIL_DOMAIN=example.edu
python -m merging.rebuild_org_sch_from_subdirs
python -m merging.main --mode moderate   # conservative | moderate | aggressive
```

`run_full_pipeline.sh` runs all stages including the import into Neo4j. `DEPLOYMENT.md` describes the installation with Docker. Install `requirements.txt` for the full pipeline.

Staff and publication records are personal data. Clarify the legal basis before you load real records.

## Contents

| Folder | Content |
|---|---|
| `merging/` | Person-resolution funnel and merge of all domains |
| `services/`, `engine-ignitor.py` | Extraction and TISS enrichment of projects and patents |
| `neo4jImporter/` | Import of the merged CSV files into Neo4j |
| `api/`, `reasoning/` | Query pipeline (FastAPI) and reference rule engine |
| `frontend/` | Web interface (React) |
| `clustering_berttopic/` | Topic clustering; experimental, not used in the evaluated system |
| `scripts/` | Evaluation scripts of the thesis |
| `demo/` | Synthetic university, in-memory backends and the browser demo |
| `results/` | Counts per topic and published values |
| `docs/` | User guide and the scripts that build it |
| `tests/` | Tests; those that need a live Neo4j are skipped without one |

`RectorKG` in file names and result keys is the former name of SCOPE.

## Not included

The scripts that extract the organizational and scholarly domains (TISS and Scopus) were written mainly by other contributors and are not part of this release. The pipeline expects their output as CSV files in `data/raw/org_sch/`, in the format that the demo generator writes. The k-means clustering and the analysis of professorships are not part of the thesis and are left out as well.

## License and credits

Code: Apache License 2.0, see `LICENSE` and `NOTICE`. SCOPE was developed for the master's thesis of Max Tiessler at TU Wien. Roxana Dogaru contributed changes to the project extraction, the TISS client and the graph importer. SCOPE is not an official TU Wien service.
