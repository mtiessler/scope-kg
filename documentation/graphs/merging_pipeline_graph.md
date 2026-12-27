flowchart LR
    classDef input fill:#E3F2FD,stroke:#1565C0,stroke-width:2px,color:#0D47A1
    classDef process fill:#E8F5E9,stroke:#2E7D32,stroke-width:2px,color:#1B5E20
    classDef decision fill:#FFF9C4,stroke:#F9A825,stroke-width:2px,color:#F57F17
    classDef safeguard fill:#FFEBEE,stroke:#C62828,stroke-width:2px,color:#B71C1C
    classDef output fill:#ECEFF1,stroke:#455A64,stroke-width:2px,color:#263238
    classDef artifact fill:#F3E5F5,stroke:#7B1FA2,stroke-width:1px,color:#4A148C

    subgraph INPUTS["Raw inputs (data/raw)"]
      direction TB
      PP["projects_patents CSVs"]
      RT["repositum CSVs"]
      OS["org_sch CSVs"]
    end

    subgraph STRAT["Resolution strategy (--mode)"]
      direction TB
      C["conservative"]
      M["moderate"]
      A["aggressive"]
    end

    subgraph PREP["Pre-merge org_sch safeguard"]
      direction TB
      PRE["resolve_conflicting_org_person_ids(osch)"]
      ORGRES["logs/org_person_id_conflict_resolution.json"]
    end

    subgraph PERSON["Person resolution (unify_persons(...))"]
      direction TB
      NORM["Normalize IDs/names/ORCID/emails + derive has_tuwien_aff"]
      NMLOAD["Load person_no_merge_overrides.json"]
      P1["Phase 1: ORCID group merge"]
      P2["Phase 2: Email merge (non-ORCID)<br/>shared email + same last name/first initial"]
      P3ON{"Name phase enabled?<br/>(moderate/aggressive)"}
      P3W["Within-source exact-name merge"]
      P3X["Cross-source exact-name merge"]
      P3GUARD["Name guards:<br/>TU-only + no-merge rules + org_sch tiss checks"]
      P3BLOCK["Blocked exact-name cases -> keep standalone + to_revise"]
      POST["Post-pass (moderate/aggressive):<br/>merge EMAIL/NAME groups into ORCID groups"]
      P4["Phase 4: Attach remaining rows to existing persons<br/>(exact/similarity + affiliation/TU checks)"]
      MANREV["Write manual_review/person_merge_candidates.csv"]
      STAND["Add all still-unmerged as standalone UNMERGED* rows"]
      FMLOAD["Load person_merge_overrides.json"]
      FORCE["Apply explicit merge overrides"]
      PID["Assign integer Person.id via IDRegistry"]
    end

    subgraph NODES["Node export"]
      direction TB
      NPERSON["Write Person nodes"]
      NOTHER["Collect other node types (Project/Patent/Publication/Keyword/Org*)"]
      PUBLISH["Publication rules:<br/>keep DOI-backed rows + merge-by-DOI metadata"]
      KEYNORM["Keyword rules: lowercase + trim + union from relationship files"]
      NPROV["Add provenance fields (uid/source/source_id)"]
      NOUT["Write nodes/*.csv"]
    end

    subgraph RELS["Relationship export"]
      direction TB
      RBUILD["Collect rels: INVENTED, PARTICIPATED_IN, AUTHORED,<br/>PROJECT_HAS_KEYWORD, PUBLICATION_HAS_KEYWORD,<br/>AFFILIATED_WITH, PARENT_OF, LOCATED_IN, ROLE,<br/>DELEGATION, RESEARCH_PROFILE, ORG structure rels..."]
      RMAP["Map endpoints to integer IDs (map_relationship_endpoints_int)"]
      RDROP["Drop unmapped endpoints (warning logged)"]
      RMETA["Add rel metadata: uid, rel_type, source,<br/>start_kind/end_kind, rel_start_year/rel_end_year"]
      RDEDUP["Deduplicate by<br/>start_id|end_id|rel_type|start_kind|end_kind"]
      ROUT["Write relationships/*.csv"]
    end

    subgraph VALID["Validation + metrics"]
      direction TB
      AUTHVAL["validate_authorship_against_golden_truth(...)<br/>-> issues CSV + summary JSON"]
      MET["Write logs/funnel_metrics_[mode].json"]
      OPTVAL["Optional (main.py): relationship integrity + person summaries"]
    end

    subgraph ART["Artifacts (common_[mode]/)"]
      direction TB
      ARTN["nodes/*.csv"]
      ARTR["relationships/*.csv"]
      ARTM["manual_review/person_merge_candidates.csv"]
      ARTL["logs/*.json + authorship_validation_issues.csv"]
    end

    OS --> PRE --> NORM
    PRE --> ORGRES
    PP --> NORM
    RT --> NORM

    C --> P1
    M --> P1
    A --> P1

    NORM --> NMLOAD --> P1 --> P2 --> P3ON
    P3ON -->|"no (conservative)"| P4
    P3ON -->|"yes (moderate/aggressive)"| P3W
    P3W --> P3GUARD --> P3X --> P3BLOCK --> POST --> P4

    P4 --> MANREV
    P4 --> STAND --> FMLOAD --> FORCE --> PID

    PID --> NPERSON --> NOUT
    PID --> NOTHER --> PUBLISH --> KEYNORM --> NPROV --> NOUT

    PID --> RBUILD --> RMAP --> RDROP --> RMETA --> RDEDUP --> ROUT

    NOUT --> AUTHVAL
    ROUT --> AUTHVAL
    AUTHVAL --> MET
    MET --> ARTL
    AUTHVAL --> ARTL
    ORGRES --> ARTL
    MANREV --> ARTM
    NOUT --> ARTN
    ROUT --> ARTR
    MET -.-> OPTVAL

    class PP,RT,OS input
    class PRE,P3BLOCK,RDROP,MANREV safeguard
    class NORM,NMLOAD,P1,P2,P3W,P3X,P3GUARD,POST,P4,STAND,FMLOAD,FORCE,PID process
    class P3ON decision
    class NPERSON,NOTHER,PUBLISH,KEYNORM,NPROV,RBUILD,RMAP,RMETA,RDEDUP,AUTHVAL,OPTVAL process
    class NOUT,ROUT,MET,ORGRES,ARTN,ARTR,ARTM,ARTL artifact
    class C,M,A output
