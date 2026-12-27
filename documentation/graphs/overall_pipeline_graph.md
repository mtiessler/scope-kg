flowchart LR
    classDef source fill:#E3F2FD,stroke:#1565C0,stroke-width:2px,color:#0D47A1
    classDef process fill:#E8F5E9,stroke:#2E7D32,stroke-width:2px,color:#1B5E20
    classDef optional fill:#FFF3E0,stroke:#EF6C00,stroke-width:2px,stroke-dasharray:5 5,color:#E65100
    classDef external fill:#F3E5F5,stroke:#7B1FA2,stroke-width:2px,color:#4A148C
    classDef output fill:#ECEFF1,stroke:#455A64,stroke-width:2px,color:#263238
    classDef artifact fill:#FFFDE7,stroke:#F9A825,stroke-width:1px,color:#F57F17

    subgraph SOURCES["Data sources"]
        direction TB
        PP[("Projects/Patents inputs<br/><i>engine source files</i>")]
        RPT[("reposiTUm export<br/><i>Excel</i>")]
        ORGSCH[("org_sch source dirs<br/><i>org/ + sch/</i>")]
        VAD_SRC[("data/vadalog/<br/><i>manual drop (optional)</i>")]
    end

    subgraph STAGE01["Stage 01: Raw pipelines"]
        direction TB
        ENG["engine-ignitor.py<br/><small>extract + enrich + serialize</small>"]
        REPO["scripts/repositum_pipeline.py<br/><small>DOI filter + person enrichment + CSV export</small>"]
        REBUILD["merging/rebuild_org_sch_from_subdirs.py<br/><small>rebuild numbered org_sch CSVs</small>"]

        RAW_OUT1[/"data/raw/projects_patents/*.csv"/]
        RAW_OUT2[/"data/raw/repositum/*.csv"/]
        RAW_OUT3[/"data/raw/org_sch/*.csv"/]
    end

    subgraph STAGE02["Stage 02: Merging"]
        direction TB
        MERGE["merging/main.py<br/><small>--mode conservative|moderate|aggressive</small>"]
        MERGE_ART[/"02_merging/common_[mode]/<br/>nodes + relationships + logs"/]
    end

    subgraph STAGE03["Stage 03: Clustering"]
        direction TB
        CLUST["clustering_berttopic/run_clustering.py<br/><small>--merged-root + --results-dir</small>"]
        CLUST_ART[/"03_clustering/[mode]/<br/>nodes + relationships + reports"/]
    end

    subgraph STAGE04["Stage 04: Vadalog archive (manual)"]
        direction TB
        VADA["Archive data/vadalog into run folder<br/><small>(or write placeholder README)</small>"]
        VADA_ART[/"04_vadalog/manual_drop or README"/]
    end

    subgraph OPTIONAL["Optional stages"]
        direction TB
        NEO_IMP["Stage 05: Neo4j import<br/><small>--with-neo4j-import</small>"]
        RESET{{"--reset-neo4j-before-import"}}
        EVAL["Stage 06: Evaluation bundle<br/><small>--with-eval</small>"]
        EVAL_ART[/"06_evaluation/<br/>tables + charts + summary"/]
    end

    subgraph EXTERNAL["External systems"]
        direction TB
        TISS[["TISS API"]]
        OSEARCH[["OpenSearch"]]
        NEO4J[["Neo4j"]]
    end

    subgraph OUTPUTS["Run outputs + links"]
        direction TB
        RUNS[("data/pipeline_runs/<br/>&lt;RUN_ID&gt;/")]
        LATEST["data/latest/*<br/><small>symlinks</small>"]
        CANONICAL["data/raw/*<br/><small>canonical raw sync</small>"]
    end

    PP --> ENG --> RAW_OUT1
    RPT --> REPO --> RAW_OUT2
    ORGSCH --> REBUILD --> RAW_OUT3

    RAW_OUT1 --> CANONICAL
    RAW_OUT2 --> CANONICAL
    RAW_OUT3 --> CANONICAL

    CANONICAL --> MERGE --> MERGE_ART --> CLUST --> CLUST_ART
    VAD_SRC -.-> VADA --> VADA_ART

    ENG <-.->|"enrichment"| TISS
    REPO <-.->|"person enrichment"| TISS
    CLUST <-.->|"embedding/classification"| OSEARCH

    RAW_OUT1 --> RUNS
    RAW_OUT2 --> RUNS
    RAW_OUT3 --> RUNS
    MERGE_ART --> RUNS
    CLUST_ART --> RUNS
    VADA_ART --> RUNS
    RUNS --> LATEST

    MERGE_ART -.->|"stage merged CSVs"| NEO_IMP
    CLUST_ART -.->|"stage topic CSVs"| NEO_IMP
    NEO_IMP -.->|"neo4jImporter"| NEO4J
    RESET -.->|"include drop cypher"| NEO4J
    NEO_IMP -.-> RUNS

    RAW_OUT1 -.-> EVAL
    RAW_OUT2 -.-> EVAL
    RAW_OUT3 -.-> EVAL
    MERGE_ART -.-> EVAL
    CLUST_ART -.-> EVAL
    EVAL -.-> EVAL_ART -.-> RUNS

    class PP,RPT,ORGSCH,VAD_SRC source
    class ENG,REPO,REBUILD,MERGE,CLUST,VADA process
    class NEO_IMP,RESET,EVAL optional
    class TISS,OSEARCH,NEO4J external
    class RUNS,LATEST,CANONICAL output
    class RAW_OUT1,RAW_OUT2,RAW_OUT3,MERGE_ART,CLUST_ART,VADA_ART,EVAL_ART artifact
