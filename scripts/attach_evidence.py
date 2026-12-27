#!/usr/bin/env python3
"""Attach documents to the names that a language model chose from SCOPE's graph.

A language model that reads documents from the graph returns names only. The
documents it read carry the person links of the graph, so SCOPE can add, for
every name, the documents that connect this person with the topic, and mark
names without any. Names and their order are not changed, no model is called.

    python scripts/attach_evidence.py --input rag_answers.json --output answers_with_evidence.json

The input is the output of ``rag_baseline.py generate``.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple


def name_key(name: str) -> Tuple[str, ...]:
    """Name as a sorted set of plain tokens: 'Müller, Eva' equals 'Eva Muller'."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name.lower()) if not unicodedata.combining(c))
    return tuple(sorted(re.findall(r"[^\W_]+", plain)))


def attach_evidence(names: Sequence[str], documents: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """For each name, the documents (in retrieval order) that list this person."""
    people = [{name_key(p) for p in d.get("people", [])} for d in documents]
    out = []
    for rank, name in enumerate(names, 1):
        key = name_key(name)
        docs = [{k: d.get(k) for k in ("doc_id", "type", "year", "title")} for d, keys in zip(documents, people) if key and key in keys]
        out.append({"rank": rank, "name": name, "supported": bool(docs), "document_count": len(docs), "documents": docs})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()
    results = []
    for q in json.loads(args.input.read_text(encoding="utf-8"))["query_results"]:
        answers = attach_evidence(q["llm"]["models"][0]["answers_full"], q["rag_context"]["docs"])
        results.append({"id": q["id"], "topic": q["topic"], "answers": answers})
    args.output.write_text(json.dumps({"results": results}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    every = [a for r in results for a in r["answers"]]
    print(f"{sum(a['supported'] for a in every)} of {len(every)} names have at least one supporting document")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
