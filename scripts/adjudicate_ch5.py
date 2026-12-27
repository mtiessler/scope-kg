#!/usr/bin/env python3
"""
Adjudicate the Chapter 5 evaluation: precision@k for every arm.

Reads an evaluation report produced by evaluate_rectorkg_current.py, judges
every answer from every arm with Jev, and writes precision@k per arm per query.

Scope: expert_finding and latent_collab queries, i.e. those whose answers are
PEOPLE and can therefore be judged against publication evidence.  tech_transfer
answers are publication/patent title pairs and need a different protocol; they
are skipped here and the skip is recorded in the output rather than passed over
in silence.

Usage:
    ./.venv/bin/python scripts/adjudicate_ch5.py \
        --input  <evaluation.json> \
        --output <adjudication.json>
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

from jev_judge import (  # noqa: E402
    DEFAULT_EVIDENCE, EVIDENCE_V1, EVIDENCE_VERSIONS, EvidenceProvider,
    JevClient, JevError, PersonResolver, judge_expertise, judge_resolved,
    precision_at_k,
)
from llm_cache import ResponseCache  # noqa: E402
from llm_grounding import _tokens    # noqa: E402

JUDGEABLE_TEMPLATES = ("expert_finding", "latent_collab")


def _people_from_answer(answer: Any) -> List[str]:
    """Flatten one answer into the person names it mentions."""
    if isinstance(answer, (list, tuple, set, frozenset)):
        return [str(a) for a in answer]
    return [str(answer)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Jev adjudication of the Ch5 evaluation")
    ap.add_argument("--input",  required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--cache",  default="artefacts/jev_cache.json")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--neo4j-uri",      default="bolt://localhost:7687")
    ap.add_argument("--neo4j-user",     default="neo4j")
    ap.add_argument("--neo4j-password", default="12345678")
    ap.add_argument("--neo4j-db",       default="neo4j")
    ap.add_argument("--evidence", choices=EVIDENCE_VERSIONS, default=DEFAULT_EVIDENCE,
                    help="judge evidence version (see jev_judge.py): v1 reproduces the "
                         "2026-10-08 artefacts (25 alphabetical titles); v2 = all typed "
                         "titles. Use a separate --cache per version.")
    ap.add_argument("--seed-cache", action="append", default=[],
                    help="read-only judge cache(s) consulted after --cache "
                         "(reuse earlier verdicts without rewriting that file)")
    ap.add_argument("--zdr", action="store_true",
                    help="send OpenRouter provider routing {zdr: true, "
                         "data_collection: deny} with every live judge request")
    args = ap.parse_args(argv)

    api_key = os.getenv("OPENROUTER_API_KEY")
    cache = ResponseCache(args.cache, enabled=not args.no_cache,
                          fallback_paths=args.seed_cache)
    if not api_key and not (cache.enabled and Path(args.cache).exists()):
        print("ERROR: no OPENROUTER_API_KEY and no cache to replay from", file=sys.stderr)
        return 1

    report = json.loads(Path(args.input).read_text(encoding="utf-8"))

    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(
        args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password))
    driver.verify_connectivity()
    print("Building evidence index …")
    evidence = EvidenceProvider(driver, args.neo4j_db, evidence=args.evidence)
    resolver = PersonResolver.from_driver(driver, args.neo4j_db)

    client = JevClient(api_key or "", cache=cache, request_extra=(
        {"provider": {"zdr": True, "data_collection": "deny"}} if args.zdr else None))

    # name+topic -> verdict, so a person proposed by several arms is judged
    # once on identical evidence.  Without this the arms would not be
    # comparable, and the cost would multiply for no gain.
    verdicts: Dict[tuple, Dict[str, Any]] = {}

    def verdict_for(name: str, topic: str) -> Dict[str, Any]:
        k = (name.strip().lower(), topic)
        if k not in verdicts:
            verdicts[k] = judge_expertise(client, evidence, name, topic)
        return verdicts[k]

    # Lenient rule: memoised on (resolved identity, topic), so every spelling
    # of one person shares one verdict.  Unresolved names memoise on the name.
    lenient: Dict[tuple, Dict[str, Any]] = {}

    def lenient_for(name: str, topic: str) -> Dict[str, Any]:
        res = resolver.resolve(name)
        k = (res.get("identity") or "name:" + name.strip().lower(), topic)
        if k not in lenient:
            lenient[k] = judge_resolved(client, evidence, res, topic)
        v = dict(lenient[k])
        # verdict is shared per identity; the resolution path is per spelling
        v["name"] = name
        v["tier"] = res.get("tier")
        v["candidates"] = res.get("candidates")
        if v.get("resolution") not in ("no_evidence",):
            v["resolution"] = res["status"]
        v["resolution_no_surname_only"] = resolver.resolve(
            name, allow_surname_only=False)["status"]
        return v

    results: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    judge_errors: List[Dict[str, str]] = []

    for q in report["query_results"]:
        template = q["template"]
        topic    = q.get("topic")
        if template not in JUDGEABLE_TEMPLATES or not topic:
            skipped.append({"id": q["id"], "template": template,
                            "reason": "answers are not people, or no topic"})
            continue

        print(f"\n{q['id']}  {template}  topic={topic!r}")

        arms: Dict[str, List[Any]] = {
            "scope":    q["rectorkg"].get("answers_full", []),
        }
        if q.get("baselines"):
            for bn, bv in q["baselines"].items():
                arms[f"baseline:{bn}"] = bv.get("answers_full", [])
        else:
            arms["baseline"] = q["baseline"].get("answers_full", [])
        response_classes: Dict[str, Any] = {}
        for m in q.get("llm", {}).get("models", []):
            response_classes[f"llm:{m['model']}"] = m.get("response_class")
            if "answers_full" in m:
                arms[f"llm:{m['model']}"] = m["answers_full"]

        per_arm: Dict[str, Any] = {}
        for arm, answers in arms.items():
            names: List[str] = []
            for a in answers:
                names.extend(_people_from_answer(a))
            vs = []
            for n in names:
                try:
                    vs.append(verdict_for(n, topic))
                except JevError as exc:
                    print(f"    JEV ERROR on {n!r}: {exc}")
                    judge_errors.append({"id": q["id"], "arm": arm, "name": n,
                                         "rule": "strict", "error": str(exc)})
                    vs.append({"name": n, "topic": topic, "verifiable": False,
                               "reason": f"judge error: {exc}", "in_graph": None,
                               "noul": None})
            vl = []
            for n in names:
                try:
                    vl.append(lenient_for(n, topic))
                except JevError as exc:
                    print(f"    JEV ERROR (lenient) on {n!r}: {exc}")
                    judge_errors.append({"id": q["id"], "arm": arm, "name": n,
                                         "rule": "lenient", "error": str(exc)})
                    vl.append({"name": n, "topic": topic, "verifiable": False,
                               "resolution": "judge_error", "noul": None})
            p  = precision_at_k(vs)
            ps = precision_at_k(vs, strict=True)
            per_arm[arm] = {
                "precision": p, "precision_strict": ps,
                "verdicts": vs,
                "precision_lenient": precision_at_k(vl),
                "verdicts_lenient": vl,
            }
            print("    %-38s P@k=%-6s strict=%-6s verifiable=%d/%d" % (
                arm[:38],
                p["precision"] if p["precision"] is not None else "n/a",
                ps["precision"] if ps["precision"] is not None else "n/a",
                p["verifiable"], p["k"]))

        # ---- Pooled relative recall (TREC-style pooling) ----
        #
        # No exhaustive relevance set exists for these topics, so recall is
        # measured against the POOL: the union of everything any arm proposed
        # that was judged relevant.  This is relative recall, not absolute —
        # a person no arm proposed is invisible to it, so the figure is an
        # upper bound on every arm equally and is only valid for comparing
        # arms against each other, never as an absolute coverage claim.
        pool_relevant = set()
        for arm, data in per_arm.items():
            for vd in data["verdicts"]:
                if vd.get("verifiable") and vd.get("relevant"):
                    pool_relevant.add(_tokens(vd["name"]))

        for arm, data in per_arm.items():
            found = {
                _tokens(vd["name"]) for vd in data["verdicts"]
                if vd.get("verifiable") and vd.get("relevant")
            }
            data["recall"] = {
                "pool_size": len(pool_relevant),
                "found": len(found),
                "recall": (round(len(found) / len(pool_relevant), 3)
                           if pool_relevant else None),
            }

        results.append({"id": q["id"], "template": template,
                        "topic": topic,
                        "llm_response_classes": response_classes,
                        "pool_relevant_size": len(pool_relevant),
                        "arms": per_arm})

        # Persist after each query so an interrupted adjudication keeps the
        # judgements it already paid for and resumes from them.
        cache.save()

    # ---- Aggregate per arm ----
    agg: Dict[str, Dict[str, int]] = defaultdict(
        lambda: {"relevant": 0, "verifiable": 0, "k": 0, "unverifiable": 0,
                 "pool_found": 0, "pool_total": 0, "queries_answered": 0})
    for r in results:
        for arm, data in r["arms"].items():
            p = data["precision"]
            a = agg[arm]
            a["relevant"]     += p["relevant"]
            a["verifiable"]   += p["verifiable"]
            a["k"]            += p["k"]
            a["unverifiable"] += p["unverifiable"]
            a["pool_found"]   += data["recall"]["found"]
            a["pool_total"]   += data["recall"]["pool_size"]
            if p["k"] > 0:
                a["queries_answered"] += 1
    for arm, a in agg.items():
        a["precision"] = round(a["relevant"] / a["verifiable"], 3) if a["verifiable"] else None
        a["recall"] = round(a["pool_found"] / a["pool_total"], 3) if a["pool_total"] else None
        if a["precision"] and a["recall"]:
            a["f1"] = round(2 * a["precision"] * a["recall"] /
                            (a["precision"] + a["recall"]), 3)
        else:
            a["f1"] = None
        a["unverifiable_pct"] = round(a["unverifiable"] / a["k"] * 100, 1) if a["k"] else None

    print("\n" + "=" * 70)
    print("  PRECISION BY ARM (judged on publication evidence, judge blind to arm)")
    print("=" * 70)
    print("  %-38s %7s %7s %7s %9s %7s" % (
        "arm", "P", "R", "F1", "answered", "unver%"))
    for arm, a in sorted(agg.items(), key=lambda kv: -(kv[1]["f1"] or -1)):
        print("  %-38s %7s %7s %7s %6d/%-2d %7s" % (
            arm[:38],
            a["precision"] if a["precision"] is not None else "n/a",
            a["recall"]    if a["recall"]    is not None else "n/a",
            a["f1"]        if a["f1"]        is not None else "n/a",
            a["queries_answered"], len(results),
            a["unverifiable_pct"] if a["unverifiable_pct"] is not None else "n/a"))
    print("\n  R is POOLED RELATIVE recall: the denominator is the union of "
          "relevant\n  answers any arm produced, so it compares arms and is NOT "
          "absolute coverage.")

    if skipped:
        print("\n  SKIPPED (not silently — recorded in the output):")
        for s in skipped:
            print(f"    {s['id']} ({s['template']}): {s['reason']}")

    cache.save()
    print(f"\n  Jev calls: {client.calls}   cost: ${client.cost:.6f}   "
          f"input tokens: {client.input_tokens}   retries: {client.retries} "
          f"(429: {client.rate_limited})   judge errors: {len(judge_errors)}   "
          f"cache: {cache.stats()}")

    out = {
        "adjudicator": "typesafe/jev-1.13 via openrouter /api/alpha/decisions",
        "evidence_version": args.evidence,
        "evidence": (
            "v1: at most 25 titles per person, alphabetical (publications and "
            "patents; projects lack a title property)" if args.evidence == EVIDENCE_V1 else
            "v2: all distinct publication, project and patent titles of the person, "
            "labelled by type; seeded type-stratified sample only if over the input "
            "budget (see jev_judge.py)"),
        "jev_request_extra": client.request_extra,
        "jev_run": {"calls": client.calls, "cost_usd": round(client.cost, 6),
                    "input_tokens": client.input_tokens, "retries": client.retries,
                    "rate_limited_429": client.rate_limited},
        "judge_errors": judge_errors,
        "source_report": str(args.input),
        "method": (
            "Each answer is judged blind to the arm that produced it, from the "
            "named person's titles in the graph (see evidence). Answers with no "
            "evidence in the graph are UNVERIFIABLE and are excluded from the "
            "precision denominator, not scored as wrong. Since 2026-10-08 every "
            "arm is ALSO judged under a lenient rule (verdicts_lenient): names are "
            "resolved with the grounding tiers (exact token set, surname+initial, "
            "surname-only); a name resolving to exactly one identity is judged on "
            "that identity's titles under its canonical graph name; a name "
            "matching several identities is 'ambiguous' and not judged."
        ),
        "known_bias": (
            "Evidence is drawn from the same graph SCOPE ranks over, which "
            "favours SCOPE. Judgement uses raw titles only — not SCOPE's "
            "ranking, scores or keyword normalisation — but a residual "
            "advantage remains and must be disclosed."
        ),
        "recall_caveat": (
            "Recall is POOLED RELATIVE recall. No exhaustive relevance set "
            "exists for these topics, so the denominator is the union of "
            "relevant answers produced by any arm. A relevant person no arm "
            "proposed is invisible to it. Valid for comparing arms with one "
            "another; NOT an absolute coverage claim."
        ),
        "summary_by_arm": dict(agg),
        "skipped_queries": skipped,
        "query_results": results,
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False),
                                 encoding="utf-8")
    print(f"\nAdjudication written to {args.output}")
    driver.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
