#!/usr/bin/env python3
"""
Component ablation of the SCOPE expert-finding pipeline.

WHY
---
The expanded evaluation shows SCOPE scoring 0.81 on well-represented topics and
0.45 on sparse ones.  That raises the obvious question the headline numbers
cannot answer: WHICH part of the pipeline produces the advantage, and why does
it decay?  An ablation answers it by removing one component at a time and
re-measuring precision with the same judge.

HOW
---
Variants are produced by monkey-patching the REAL pipeline object, not by
reimplementing it.  A reimplementation would only establish that some
reconstruction of the method behaves a certain way; patching the shipped code
establishes it about the system actually being evaluated.

Variants (expert_finding, unit=None):
  A0_full                  the system as evaluated — must reproduce the headline
  A1_no_topic_refinement   accept any keyword whose text merely contains the
                           topic substring, bypassing the token-level match
  A2_no_keyword_grounding  skip keyword grounding entirely, forcing the
                           deployed fallback (hybrid search over tuwien_index,
                           which holds only 1,988 of 24,289 publications)
  A2b_..._fullcorpus       as A2, but the fallback retrieves from the full-corpus
                           BM25 index (scope_bm25_docs); everything else equal
  A3_threshold_1           accept anyone with a single matching document
  A4_threshold_5           require five matching documents

Each variant is judged by the same Jev adjudicator on the same evidence, so
differences are attributable to the component and not to the scoring.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jev_judge import (  # noqa: E402
    DEFAULT_EVIDENCE, EVIDENCE_VERSIONS, EvidenceProvider, JevClient, JevError,
    judge_expertise, precision_at_k,
)
from llm_cache import ResponseCache  # noqa: E402
from evaluate_rectorkg_current import extract_api_answers  # noqa: E402
import bm25_baseline as bm25  # noqa: E402


def build_variants(pipeline):
    """Return {name: (apply_patch, undo_patch, expert_threshold)}."""
    orig_matches = pipeline.__class__._keyword_matches_topic
    orig_grounded = pipeline._keyword_grounded_topic_query

    def patch_no_refinement():
        pipeline.__class__._keyword_matches_topic = classmethod(
            lambda cls, keyword, topic: True)

    def undo_no_refinement():
        pipeline.__class__._keyword_matches_topic = orig_matches

    def patch_no_grounding():
        pipeline._keyword_grounded_topic_query = lambda **kw: None

    def undo_no_grounding():
        pipeline._keyword_grounded_topic_query = orig_grounded

    # A2 as deployed falls back to pipeline._retrieve_entities, i.e. hybrid
    # BM25+kNN over the live ``tuwien_index``, which holds only 1,988 of the
    # graph's publications and no projects.  A2b keeps EVERYTHING else of the
    # deployed fallback (search text, depth 75, doc-count ranking, threshold)
    # and swaps only the document source for the full-corpus BM25 index, so
    # the variant measures "no keyword grounding" rather than "retrieval over
    # 6% of the documents".
    orig_retrieve = pipeline._retrieve_entities

    def fullcorpus_retrieve(question, topic, unit, top_k=None, entity_types=None):
        from api.models import EntityHit
        text = question + (f" {topic}" if topic else "") + (f" {unit}" if unit else "")
        hits = bm25.bm25_search(pipeline._os._client, text, "text",
                                top_k or pipeline._settings.entity_search_top_k)
        return [EntityHit(id=d, label=d, entity_type="document", score=sc)
                for d, sc in hits]

    def patch_no_grounding_full():
        pipeline._keyword_grounded_topic_query = lambda **kw: None
        pipeline._retrieve_entities = fullcorpus_retrieve

    def undo_no_grounding_full():
        pipeline._keyword_grounded_topic_query = orig_grounded
        pipeline._retrieve_entities = orig_retrieve

    noop = lambda: None
    return {
        "A0_full":                 (noop, noop, None),
        "A1_no_topic_refinement":  (patch_no_refinement, undo_no_refinement, None),
        "A2_no_keyword_grounding": (patch_no_grounding, undo_no_grounding, None),
        "A2b_no_keyword_grounding_fullcorpus":
                                   (patch_no_grounding_full, undo_no_grounding_full, None),
        "A3_threshold_1":          (noop, noop, 1),
        "A4_threshold_5":          (noop, noop, 5),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--query-suite", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--cache", default="artefacts/jev_cache.json")
    ap.add_argument("--evidence", choices=EVIDENCE_VERSIONS, default=DEFAULT_EVIDENCE,
                    help="judge evidence version (jev_judge.py); separate cache per version")
    ap.add_argument("--answers-from", default=None,
                    help="re-judge the variant answer lists stored in an earlier "
                         "ablation artefact instead of re-running the pipeline")
    args = ap.parse_args(argv)

    api_key = os.getenv("OPENROUTER_API_KEY")
    cache = ResponseCache(args.cache)
    if not api_key and not Path(args.cache).exists():
        print("ERROR: no OPENROUTER_API_KEY and no cache", file=sys.stderr)
        return 1

    from api.config import Settings
    settings = Settings()
    stored = None
    if args.answers_from:
        prev = json.loads(Path(args.answers_from).read_text(encoding="utf-8"))
        stored = {r["topic"]: r["variants"] for r in prev["query_results"]}
        pipeline = None
    else:
        from api.pipeline import QueryPipeline
        pipeline = QueryPipeline(settings)

    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password))
    print("Building evidence index …")
    evidence = EvidenceProvider(driver, settings.neo4j_database, evidence=args.evidence)
    client = JevClient(api_key or "", cache=cache)
    judge_errors: List[Dict[str, Any]] = []

    suite = json.loads(Path(args.query_suite).read_text(encoding="utf-8"))
    queries = suite["queries"] if isinstance(suite, dict) else suite
    strata = {q["topic"]: q.get("_stratum", "?") for q in queries}

    verdicts: Dict[tuple, Dict[str, Any]] = {}

    def verdict_for(name: str, topic: str):
        k = (name.strip().lower(), topic)
        if k not in verdicts:
            verdicts[k] = judge_expertise(client, evidence, name, topic)
        return verdicts[k]

    if stored is None:
        variants = build_variants(pipeline)
    else:
        noop = lambda: None
        names = list(next(iter(stored.values())).keys())
        variants = {v: (noop, noop, None) for v in names}
    results: List[Dict[str, Any]] = []

    for q in queries:
        topic = q["topic"]
        print(f"\n{q['id']}  {topic!r}  [{strata.get(topic)}]")
        per_variant: Dict[str, Any] = {}

        for vname, (apply_p, undo_p, threshold) in variants.items():
            if stored is not None:
                prev_v = stored[topic].get(vname, {})
                if "answers" not in prev_v:
                    per_variant[vname] = {"error": prev_v.get("error", "missing")}
                    continue
                answers = prev_v["answers"]
            else:
                apply_p()
                try:
                    resp = pipeline.run(
                        template="expert_finding", question=q["question"],
                        topic=topic, unit=q.get("unit"),
                        expert_threshold=threshold,
                    )
                    payload = (resp.model_dump() if hasattr(resp, "model_dump")
                               else resp.dict())
                    answers = extract_api_answers("expert_finding", payload)
                except Exception as exc:
                    print(f"    {vname}: PIPELINE ERROR: {exc}")
                    per_variant[vname] = {"error": str(exc)}
                    continue
                finally:
                    undo_p()

            vs = []
            for name in answers:
                try:
                    vs.append(verdict_for(str(name), topic))
                except JevError as exc:
                    judge_errors.append({"topic": topic, "variant": vname,
                                         "name": str(name), "error": str(exc)})
                    vs.append({"name": str(name), "verifiable": False,
                               "reason": f"judge error: {exc}"})
            p = precision_at_k(vs)
            per_variant[vname] = {"answers": [str(a) for a in answers],
                                  "precision": p}
            print("    %-26s k=%-3d P=%-6s verifiable=%d" % (
                vname, p["k"],
                p["precision"] if p["precision"] is not None else "n/a",
                p["verifiable"]))

        results.append({"id": q["id"], "topic": topic,
                        "stratum": strata.get(topic), "variants": per_variant})
        cache.save()

    # ---- Aggregate, overall and per stratum ----
    agg = defaultdict(lambda: {"relevant": 0, "verifiable": 0, "k": 0, "answered": 0})
    by_stratum = defaultdict(lambda: defaultdict(lambda: {"relevant": 0, "verifiable": 0}))
    for r in results:
        for vname, data in r["variants"].items():
            if "precision" not in data:
                continue
            p = data["precision"]
            agg[vname]["relevant"]   += p["relevant"]
            agg[vname]["verifiable"] += p["verifiable"]
            agg[vname]["k"]          += p["k"]
            if p["k"] > 0:
                agg[vname]["answered"] += 1
            st = r["stratum"]
            by_stratum[vname][st]["relevant"]   += p["relevant"]
            by_stratum[vname][st]["verifiable"] += p["verifiable"]
    for vname, a in agg.items():
        a["precision"] = round(a["relevant"] / a["verifiable"], 3) if a["verifiable"] else None
        a["mean_answers"] = round(a["k"] / len(results), 1) if results else None
    strat_out = {}
    for vname, sts in by_stratum.items():
        strat_out[vname] = {
            st: (round(d["relevant"] / d["verifiable"], 3) if d["verifiable"] else None)
            for st, d in sts.items()
        }

    print("\n" + "=" * 72)
    print("  ABLATION — SCOPE expert_finding")
    print("=" * 72)
    print("  %-26s %8s %8s %9s %7s %7s %7s" % (
        "variant", "P", "answers", "answered", "head", "mid", "tail"))
    for vname in variants:
        a = agg.get(vname)
        if not a:
            continue
        s = strat_out.get(vname, {})
        print("  %-26s %8s %8s %6d/%-2d %7s %7s %7s" % (
            vname,
            a["precision"] if a["precision"] is not None else "n/a",
            a["mean_answers"], a["answered"], len(results),
            s.get("head", "-"), s.get("mid", "-"), s.get("tail", "-")))

    out = {
        "experiment": "component ablation of SCOPE expert_finding",
        "method": (
            "Variants are produced by monkey-patching the real QueryPipeline, "
            "so results describe the shipped system rather than a "
            "reimplementation. All variants are scored by the same Jev "
            "adjudicator on identical evidence."
        ),
        "variants_described": {
            "A0_full": "system as evaluated",
            "A1_no_topic_refinement": "accept any substring keyword match",
            "A2_no_keyword_grounding": "skip keyword grounding, force the deployed "
                                       "fallback (hybrid search over tuwien_index, "
                                       "1,988 publications)",
            "A2b_no_keyword_grounding_fullcorpus": "skip keyword grounding; deployed "
                                       "fallback with the document source replaced by "
                                       "BM25 over the full-corpus index scope_bm25_docs",
            "A3_threshold_1": "expert threshold lowered to 1 document",
            "A4_threshold_5": "expert threshold raised to 5 documents",
        },
        "evidence_version": args.evidence,
        "answers_from": args.answers_from,
        "jev_run": {"calls": client.calls, "cost_usd": round(client.cost, 6)},
        "judge_errors": judge_errors,
        "summary": dict(agg),
        "by_stratum": strat_out,
        "query_results": results,
    }
    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False),
                                 encoding="utf-8")
    cache.save()
    print(f"\n  jev calls={client.calls} cost=${client.cost:.6f} "
          f"judge errors={len(judge_errors)}")
    print(f"Ablation written to {args.output}")
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
