#!/usr/bin/env python3
"""
Recompute verifiable topic-quality numbers from a stored BERTopic run.

Chapter 5 quoted 13 topics, average size 153.38 / median 26 and coherence 0.62.
The first three come from a reports/table_metrics.csv whose topic count was
read from a stale Topic-node file; no coherence was ever computed by the
pipeline.  This script recomputes, from the run's own assignment file and
pickled model:

  * number of non-outlier topics, outlier count and share
  * mean / median non-outlier topic size
  * NPMI coherence of each topic's top-10 c-TF-IDF terms, measured by boolean
    document co-occurrence over the SAME corpus the model was fitted on
    (text_to_embed in bulk_data.json), tokenised with the model's own
    CountVectorizer analyser.  gensim is not installed, so NPMI is
    implemented directly (Bouma 2009; as in Roeder et al. 2015, C_NPMI with
    boolean-document probabilities, epsilon 1e-12).

Usage:
    ./.venv/bin/python scripts/bertopic_quality.py \
        --run data/pipeline_runs/20260227_123328/03_clustering/moderate \
        --output ../master-thesis-dissertation/artefacts/bertopic_quality_20261008.json
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import statistics
from pathlib import Path

EPS = 1e-12


def npmi(top_words, doc_sets, n_docs):
    vals = []
    for a, b in itertools.combinations(top_words, 2):
        da, db = doc_sets.get(a, set()), doc_sets.get(b, set())
        pa, pb = len(da) / n_docs, len(db) / n_docs
        pab = len(da & db) / n_docs
        if pa == 0 or pb == 0:
            continue
        if pab == 0:
            vals.append(-1.0)
            continue
        pmi = math.log((pab + EPS) / (pa * pb))
        vals.append(pmi / -math.log(pab + EPS))
    return sum(vals) / len(vals) if vals else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--top-n", type=int, default=10)
    args = ap.parse_args(argv)
    run = Path(args.run)

    assign = list(csv.DictReader(open(run / "topic_results.csv", encoding="utf-8")))
    legacy = [int(r["legacy_topic_id"]) for r in assign]
    sizes = {}
    for t in legacy:
        sizes[t] = sizes.get(t, 0) + 1
    non_out = {t: c for t, c in sizes.items() if t != -1}

    texts = {}
    with open(run / "bulk_data.json", encoding="utf-8") as fh:
        for line in fh:
            o = json.loads(line)
            if "doc_id" in o:
                texts[str(o["doc_id"])] = o.get("text_to_embed", "")
    docs = [texts.get(r["doc_id"], "") for r in assign]

    from bertopic import BERTopic
    model = BERTopic.load(str(run / "bertopic_model"))
    analyzer = model.vectorizer_model.build_analyzer()
    doc_sets = {}
    for i, d in enumerate(docs):
        for tok in set(analyzer(d)):
            doc_sets.setdefault(tok, set()).add(i)

    topics = []
    for t in sorted(non_out):
        words = [w for w, _ in (model.get_topic(t) or [])][: args.top_n]
        topics.append({"topic": t, "size": non_out[t], "top_words": words,
                       "npmi": npmi(words, doc_sets, len(docs))})
    vals = [x["npmi"] for x in topics if x["npmi"] is not None]
    out = {
        "run": str(run),
        "method": __doc__.split("\n\n")[1].strip(),
        "documents": len(assign),
        "documents_with_text": sum(1 for d in docs if d),
        "non_outlier_topics": len(non_out),
        "outlier_docs": sizes.get(-1, 0),
        "outlier_share": round(sizes.get(-1, 0) / len(assign), 4),
        "assigned_docs": sum(non_out.values()),
        "mean_topic_size": round(statistics.mean(non_out.values()), 2),
        "median_topic_size": statistics.median(non_out.values()),
        "npmi_mean": round(statistics.mean(vals), 4) if vals else None,
        "npmi_median": round(statistics.median(vals), 4) if vals else None,
        "npmi_top_n": args.top_n,
        "table_metrics_csv_claims": open(run / "reports" / "table_metrics.csv").read(),
        "topics": topics,
    }
    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(json.dumps({k: v for k, v in out.items() if k not in ("topics", "method")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
