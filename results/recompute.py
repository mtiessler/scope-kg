#!/usr/bin/env python3
"""Recompute the relevance results of the thesis from per-topic counts.

counts.csv holds, for every system, prompt condition and verification rule,
how many of the returned names were judged on each of the 26 topics and how
many of those were judged relevant. It contains no names and no identifiers of
people. From these counts the script recomputes

  * precision with 95% bootstrap intervals (micro and macro),
  * the 48 primary paired differences with Holm correction,
  * the 16 retrieval-augmented differences with Holm correction,

and compares every value with published.json, the values used in the thesis.
Requires only NumPy:  python results/recompute.py
"""
from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import ch5_stats as cs  # noqa: E402  (the statistics module of the evaluation)

TOL = 1e-9


def load():
    rows = defaultdict(list)
    with (HERE / "counts.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows[r["prompt"], f"{r['rule']}@{r['threshold']}", r["system"]].append((int(r["judged"]), int(r["relevant"])))
    return rows


def difference(a, b, scope: str, stat: str = "micro"):
    """Paired difference on all topics, or on those where both sides have judged names."""
    if scope == "matched":
        mask = [x[0] > 0 and y[0] > 0 for x, y in zip(a, b)]
        a, b = cs.subset(a, mask), cs.subset(b, mask)
    return cs.paired_diff_ci(a, b, stat)


def main() -> int:
    rows, want = load(), json.loads((HERE / "published.json").read_text(encoding="utf-8"))
    checked, bad = 0, []

    def check(label, got, expected):
        nonlocal checked
        checked += 1
        if not cs.is_close(got, expected, TOL):
            bad.append((label, got, expected))

    for p in want["precision"]:
        r = rows[p["prompt"], p["rule"], p["system"]]
        for stat in ("micro", "macro"):
            if f"{stat}_point" in p:
                ci = cs.precision_ci(r, stat)
                for k in ("point", "lo", "hi"):
                    check(f"{p['prompt']} {p['rule']} {p['system']} {stat} {k}", ci[k], p[f"{stat}_{k}"])

    for family in ("primary_family", "rag_family"):
        results = []
        for c in want[family]:
            name, scope = c["comparison"].rstrip(")").rsplit(" (", 1)
            if family == "primary_family":
                prompt, rule, pair = name.split("/")
                a, b = "SCOPE", pair.removeprefix("SCOPE-")
                # "both": the baselines do not depend on the prompt condition
                prompt_a = prompt_b = "defensive" if prompt == "both" else prompt
            else:
                pair, rule = name.split(" / ")
                a, b = pair.split(" - ")
                prompt_a, prompt_b = ("rag" if x.startswith("RAG") else "defensive" for x in (a, b))
            rule, _, stat = rule.partition(":")
            d = difference(rows[prompt_a, rule, a], rows[prompt_b, rule, b], scope, stat or "micro")
            for k in ("point", "lo", "hi", "n_topics"):
                check(f"{c['comparison']} {k}", d[k], c[k])
            check(f"{c['comparison']} p", d["p_two_sided"], c["p"])
            results.append(d["p_two_sided"])
        adjusted, reject = cs.holm(results)
        for c, p, rej in zip(want[family], adjusted, reject):
            check(f"{c['comparison']} p_holm", p, c["p_holm"])
            check(f"{c['comparison']} survives", float(rej), float(c["survives_holm_0.05"]))
        print(f"{family}: {len(results)} comparisons, {sum(reject)} survive Holm correction")

    print("\nPrecision, neutral prompt, strict rule, threshold 0.5")
    for (prompt, rule, system), r in rows.items():
        if rule == "strict@0.5" and prompt in ("neutral", "rag"):
            print(f"  {system:18s} {cs.fmt_ci(cs.precision_ci(r))}")
    print(f"\n{checked} values checked, {len(bad)} differences")
    for b in bad[:20]:
        print("  DIFFERENT", *b)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
