<p align="center">
  <img src="docs/brand/hero.svg" alt="SCOPE. Traceable expert finding with an institutional knowledge graph. An orange trail runs from the topic machine learning through two documents inside the letter O to the invented expert Alma Kesselbrook." width="100%">
</p>

<p align="center">
  <a href="https://github.com/mtiessler/scope-kg/actions/workflows/ci.yml"><img src="https://github.com/mtiessler/scope-kg/actions/workflows/ci.yml/badge.svg" alt="Test status"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-0b5a8a" alt="Python 3.10 or newer">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-0b5a8a" alt="Apache License 2.0"></a>
  <img src="https://img.shields.io/badge/data-invented%20only-c2410c" alt="Contains only invented data">
</p>

<p align="center">
  <a href="#run-the-demo-on-your-computer"><b>Run the demo</b></a> &nbsp;&nbsp;
  <a href="#what-the-evaluation-showed"><b>Results</b></a> &nbsp;&nbsp;
  <a href="#how-it-works"><b>How it works</b></a> &nbsp;&nbsp;
  <a href="#use-your-own-data"><b>Use your own data</b></a> &nbsp;&nbsp;
  <a href="#cite-scope"><b>Cite</b></a>
</p>

Universities hold the records that show who works on what, but in separate systems. SCOPE links publications, projects, patents, units and people in one graph, answers questions from it, and shows the documents behind every name.

## Three questions it answers

<table>
  <tr>
    <td width="33%"><img src="docs/brand/q-expert.svg" alt="Several documents connect a topic with one person."></td>
    <td width="33%"><img src="docs/brand/q-latent.svg" alt="Two people work on the same topic and have no joint publication."></td>
    <td width="33%"><img src="docs/brand/q-transfer.svg" alt="A publication precedes a patent by the same person."></td>
  </tr>
  <tr>
    <td valign="top"><b>Expert finding</b><br>Who has worked repeatedly on a topic?</td>
    <td valign="top"><b>Latent collaboration</b><br>Which experts on a topic have never published together?</td>
    <td valign="top"><b>Technology transfer</b><br>Which publications preceded a patent by the same person?</td>
  </tr>
</table>

Every answer comes with its documents, graph paths, sources and the conditions that were checked. No language model takes part in answering.

![SCOPE shows ten experts in machine learning at an invented university, with the matching documents of the first one](docs/brand/app.png)

<p align="center"><sub>The interface with the demo data. All names and titles are invented.</sub></p>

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

## What the evaluation showed

Precision over 26 topics, up to ten names each, rated by a model judge:

<img src="docs/brand/results.svg" alt="SCOPE + Sonnet 4.5 0.722; SCOPE + Llama 3.1 8B 0.713; SCOPE alone 0.647; BM25 on text and keywords 0.639; BM25 on text 0.588; Sonnet 4.5 alone 0.476; Llama 3.3 70B alone 0.422. SCOPE with either model gives documents per name. SCOPE alone also checks conditions and needs no AI model." width="100%">

- **The graph makes language models better.** Reading documents from SCOPE's graph adds 0.245 [0.149, 0.343] to the precision of Sonnet 4.5. A small open model on a laptop reaches 0.713 with it.
- **The evidence comes with it.** The models return names only. [`scripts/attach_evidence.py`](scripts/attach_evidence.py) then adds the documents that connect each person with the topic: for all 255 names from Sonnet 4.5 and 240 of 241 from Llama 3.1 8B. The names and the precision stay the same.
- **SCOPE alone checks the conditions.** It is the only system here that tests co-authorship and dates, and it needs no language model.
- **What we do not claim.** The differences between SCOPE alone and the four systems that read the same documents are not detectable after correction. No human has validated the judge yet. A linked document shows that a person worked on the topic, not why the model chose the name. BM25 could be extended with documents in the same way.

### Reproduce these numbers

```bash
python results/recompute.py
```

This recomputes the precision values, bootstrap intervals and Holm-corrected comparisons of the thesis from counts per topic and compares all 928 values with the published ones. The counts contain no names.

What this repository cannot reproduce:

- **The real graph.** Its sources (TU Wien systems, Scopus, SciVal and Dimensions exports) are not public.
- **The answers and judgments per person.** They are personal data and are not published here.
- **Response times.** They depend on the machine.

`documentation/REPRODUCING_THESIS.md` maps every reported number to its script, command and seed.

## How it works

<img src="docs/brand/flow.svg" alt="Records from several systems are merged per person, connected in a graph and checked before an answer is returned with its documents and sources." width="100%">

1. **Merge.** The funnel joins records of the same person by ORCID, then e-mail, then name. Every merge keeps its method, so it can be reviewed.
2. **Match.** A topic is compared with the keywords in the graph. Full-text search is only the marked fallback.
3. **Check.** Co-authorship and the order of years are tested before an answer is returned.
4. **Explain.** Each answer carries its documents, paths, sources and the conditions checked.

A language model is optional. It can read documents from the same graph, as in the results above.

The user guide in [`docs/index.html`](docs/index.html) explains every element of the interface with numbered screenshots. Download the repository and open the file in a browser.

### The stack

<img src="docs/brand/stack.svg" alt="Interface: React, TypeScript, Tailwind CSS, Vite. Query API: FastAPI, Pydantic, Sentence Transformers. Storage: Neo4j, OpenSearch. Pipeline: Python, pandas, RapidFuzz. Interface, API and storage run in Docker on one server." width="100%">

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

## Data protection

This repository contains no institutional or personal data. The demo invents its university, and the evaluation results are counts per topic without names. If you load real records, keep them on your own servers and do not send them to external services.

<details>
<summary><b>What is in each folder</b></summary>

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

</details>

<details>
<summary><b>Build the demo as a static web page</b></summary>

`demo/browser/` packs the real interface and the real query code into a static page. Python runs inside the browser (Pyodide), on an invented university. There is no server and no personal data, so any static host can serve it. The workflow `pages.yml` publishes it with the documentation on GitHub Pages. To build it yourself:

```bash
pip install -r requirements-demo.txt && (cd frontend && npm ci)
python demo/browser/build.py --out docs/demo
python -m http.server -d docs 8080      # open http://localhost:8080
```

</details>

<details>
<summary><b>What is not included</b></summary>

The scripts that extract the organizational and scholarly domains (TISS and Scopus) were written mainly by other contributors and are not part of this release. The pipeline expects their output as CSV files in `data/raw/org_sch/`, in the format that the demo generator writes. The k-means clustering and the analysis of professorships are not part of the thesis and are left out as well.

</details>

## Cite SCOPE

```bibtex
@mastersthesis{tiessler2026scope,
  author = {Tiessler, Max},
  title  = {{SCOPE}: Traceable Expert Finding with an Institutional Knowledge Graph},
  school = {TU Wien},
  year   = {2026}
}
```

## People

| | Role |
|---|---|
| **Max Tiessler** ([@mtiessler](https://github.com/mtiessler)) | Creator. Design, implementation and evaluation, as a master's thesis at TU Wien |
| **Emanuel Sallinger** | Supervision, head of the [Knowledge Graph Lab](https://kg.dbai.tuwien.ac.at/) at TU Wien |
| **Eleonora Laurenza** | Co-supervision, Knowledge Graph Lab |
| **Alessandro Pesare** ([@AlessandroPesare](https://github.com/AlessandroPesare)) | Collaboration on the original data extraction, which is not part of this release |
| **Roxana Dogaru** | Collaboration on the original data extraction, and changes to the project extraction, the TISS client and the graph importer |

## License

Apache License 2.0, see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE). SCOPE is not an official TU Wien service.
