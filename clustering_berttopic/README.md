# Clustering Pipeline

This folder contains the end‑to‑end clustering workflow for publications and projects. It exports text, generates embeddings, clusters with BERTopic, classifies documents into OpenAlex categories, maps topics to categories, and produces a report. All configuration is read from `clustering/config.yaml`

## How to run
```
python3 clustering/run_clustering.py
```

## Services used
- **OpenSearch**: optional vector store and embedding pipeline.
  - If `embed.source = opensearch`, documents are indexed in OpenSearch and embeddings are generated there (or locally, depending on `embed.opensearch_embed_source`).
  - BERTopic can then read embeddings back from OpenSearch to train topics.
- **Ollama**: LLM used for categorization.
  - Classifies each document into an OpenAlex category.
  - Maps each BERTopic topic to primary/secondary OpenAlex categories.

## Pipeline steps and rationale
1. **Export** (`01_export_for_opensearch.py`)
   - Builds `bulk_data.json` from merged nodes/relationships.
   - creates a consistent, text‑only dataset for embedding and clustering.
2. **Index + Embed + Cluster** (`02_opensearch_workflow.py` → `train_export.py`)
   - Creates/updates the OpenSearch index, embeds documents, bulk uploads.
   - Trains BERTopic and writes topic outputs.
   - embeddings give semantic similarity; BERTopic groups documents into coherent topics.
3. **OpenAlex Classification** (`03_taxonomy_classifier.py`)
   - Uses Ollama to assign an OpenAlex category to each document.
   - provides a standardized taxonomy per document for comparison and reporting.
4. **Topic → OpenAlex Mapping** (`04_topic_mapper.py`)
   - Uses Ollama to map each topic to primary/secondary OpenAlex categories.
   - links unsupervised topics to a known taxonomy.
5. **Evaluation Report** (`eval_report.py`)
   - Produces tables and charts (topic sizes, category distribution, agreement heatmap).
   - summarizes results and checks alignment between document and topic labels.

## Outputs
All outputs are under `data/clustering_results/`:
- `bulk_data.json`
- `topic_results.csv`
- `topic_summary_by_title.csv`
- `openalex_classification_results.csv`
- `bertopic_model/`
- `nodes/*.csv`
- `relationships/*.csv`
- `reports/` (tables + charts)

## Relationship files schema
All relationship CSVs use the same header and lowercase types:
```
start_id,end_id,type
```

Examples of `type` values:
- `has_topic`
- `has_openalex_category`
- `maps_to_openalex_primary`
- `maps_to_openalex_secondary`

Empty relationship files are not created.

## Configuration
Edit `clustering/config.yaml` to control:
- sampling size
- OpenSearch settings and index policy
- embedding source/model
- classification settings
- mapping settings
 - Ollama endpoint/model
