#!/usr/bin/env python3
"""
Chapter 5 analysis: every number the relevance, prompt-condition, strata,
LLM-behaviour, overlap, violation and latency tables need, with paired
bootstrap CIs over topics (ch5_stats.py).

Reads ONLY artefacts (evaluation reports, adjudications, query suite), so it
runs offline and deterministically.

Usage:
    ./.venv/bin/python scripts/analyse_ch5.py \
        --art ../master-thesis-dissertation/artefacts --date 20261008 \
        --output ../master-thesis-dissertation/artefacts/ch5_statistics_20261008.json

    # 2026-10-11 v2-evidence re-adjudication: evaluation reports from
    # --date, adjudications and ablation from --adj-date
    ./.venv/bin/python scripts/analyse_ch5.py --art <art> --date 20261008 \
        --adj-date 20261011 --output <art>/ch5_statistics_20261011.json

Since 2026-10-11 the output also carries ``multiple_comparisons`` (Holm-
adjusted bootstrap p-values over two declared families of paired differences)
and ``latency_facts`` (single-run maxima from the interleaved latency file).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ch5_stats as cs  # noqa: E402
from llm_grounding import _tokens  # noqa: E402
from jev_judge import identity_key  # noqa: E402

CONDITIONS = ("defensive", "neutral")
THRESHOLDS = (0.5, 0.8)
SCOPE = "scope"
B_TEXT = "baseline:bm25_text"
B_KW = "baseline:bm25_text_kw"
SHORT = {
    SCOPE: "SCOPE",
    B_TEXT: "B-text",
    B_KW: "B-text+kw",
    "baseline": "legacy baseline",
    "llm:openai/gpt-4o-mini": "gpt-4o-mini",
    "llm:openai/gpt-4o": "gpt-4o",
    "llm:anthropic/claude-sonnet-4.5": "claude-sonnet-4.5",
    "llm:google/gemini-2.5-flash": "gemini-2.5-flash",
    "llm:meta-llama/llama-3.3-70b-instruct": "llama-3.3-70b",
    "llm:deepseek/deepseek-chat": "deepseek-chat",
}
LLMS = [k for k in SHORT if k.startswith("llm:")]


def load(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Per-topic extraction
# ---------------------------------------------------------------------------

def verdict_lists(adj: Dict[str, Any], arm: str, rule: str, topics: List[str]
                  ) -> List[List[dict]]:
    key = "verdicts" if rule == "strict" else "verdicts_lenient"
    by_topic = {r["topic"]: r for r in adj["query_results"]}
    out = []
    for t in topics:
        a = by_topic[t]["arms"].get(arm)
        out.append(list(a.get(key, [])) if a else [])
    return out


def rows_of(vlists: List[List[dict]], thr: float) -> List[cs.Row]:
    return [cs.counts_from_verdicts(vl, thr) for vl in vlists]


def ident(v: dict, rule: str) -> Optional[str]:
    if rule == "lenient":
        return v.get("identity")
    return identity_key(_tokens(v["name"]))


def resolution_shares(vlists: List[List[dict]]) -> Dict[str, Any]:
    c = Counter()
    tiers = Counter()
    for vl in vlists:
        for v in vl:
            st = v.get("resolution", "verified" if v.get("verifiable") else "absent")
            if st == "verified" and not v.get("verifiable"):
                st = "no_evidence"
            c[st] += 1
            if st == "verified":
                tiers[v.get("tier")] += 1
    n = sum(c.values())
    return {"names": n, **{k: c.get(k, 0) for k in ("verified", "ambiguous", "absent",
                                                    "no_evidence", "judge_error")},
            "share_pct": {k: (round(100 * c.get(k, 0) / n, 1) if n else None)
                          for k in ("verified", "ambiguous", "absent", "no_evidence")},
            "verified_by_tier": dict(tiers)}


def strict_shares(vlists: List[List[dict]]) -> Dict[str, Any]:
    n = sum(len(vl) for vl in vlists)
    ver = sum(1 for vl in vlists for v in vl if v.get("verifiable"))
    return {"names": n, "verified": ver, "unverifiable": n - ver,
            "unverifiable_pct": round(100 * (n - ver) / n, 1) if n else None}


def pooled_recall(arms_vlists: Dict[str, List[List[dict]]], rule: str, thr: float,
                  n_topics: int) -> Tuple[Dict[str, List[cs.Row]], List[int]]:
    pools: List[set] = [set() for _ in range(n_topics)]
    found: Dict[str, List[set]] = {}
    for arm, vls in arms_vlists.items():
        found[arm] = []
        for t, vl in enumerate(vls):
            f = {ident(v, rule) for v in vl
                 if v.get("verifiable") and v.get("noul") is not None and v["noul"] >= thr}
            f.discard(None)
            found[arm].append(f)
            pools[t] |= f
    rows = {arm: [(len(pools[t]), len(found[arm][t] & pools[t])) for t in range(n_topics)]
            for arm in arms_vlists}
    return rows, [len(p) for p in pools]


# ---------------------------------------------------------------------------
# Duplicates (same human twice in one ranking)
# ---------------------------------------------------------------------------

def _core_tokens(name: str) -> frozenset:
    return frozenset(t for t in _tokens(name) if len(t) > 1)


def duplicate_slots(names: Sequence[str]) -> List[int]:
    """Indices of names that repeat an EARLIER name in the same list: same
    token set, or one name's tokens (initials dropped) contained in the
    other's ("Eklund Tomas" / "Tomas S. Eklund")."""
    dups = []
    for j in range(len(names)):
        tj = _core_tokens(names[j])
        for i in range(j):
            ti = _core_tokens(names[i])
            if tj and ti and (ti <= tj or tj <= ti):
                dups.append(j)
                break
    return dups


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--art", required=True)
    ap.add_argument("--date", default="20261008",
                    help="date of the evaluation reports, core suite and latency")
    ap.add_argument("--adj-date", default=None,
                    help="date of the adjudications and ablation (default: --date)")
    ap.add_argument("--output", required=True)
    ap.add_argument("--B", type=int, default=cs.DEFAULT_B)
    ap.add_argument("--seed", type=int, default=cs.DEFAULT_SEED)
    args = ap.parse_args(argv)
    art, D = Path(args.art), args.date
    AD = args.adj_date or D
    B, seed = args.B, args.seed

    suite = load(art / "query_suite_26topics.json")["queries"]
    topics = [q["topic"] for q in suite]
    strata = [q["_stratum"] for q in suite]
    n = len(topics)
    adj = {c: load(art / f"ch5_adjudication_suite26_{c}_{AD}.json") for c in CONDITIONS}
    ev = {c: load(art / f"ch5_eval_suite26_{c}_{D}.json") for c in CONDITIONS}
    out: Dict[str, Any] = {"bootstrap": {"B": B, "seed": seed, "unit": "topic",
                                         "interval": "percentile 95%"},
                           "sources": {"eval_date": D, "adjudication_date": AD,
                                       "evidence_version": {
                                           c: adj[c].get("evidence_version", "v1")
                                           for c in CONDITIONS}},
                           "topics": topics, "strata": strata}

    def pci(rows, stat="micro"):
        return cs.precision_ci(rows, stat, B, seed)

    def pdiff(a, b, stat="micro"):
        return cs.paired_diff_ci(a, b, stat, B, seed)

    # ---- response classes (4-way) ----
    rc_out: Dict[str, Any] = {}
    for c in CONDITIONS:
        for suite_name, rep in (("suite26", ev[c]),
                                ("core7", _maybe(art / f"ch5_eval_core7_{c}_{D}.json"))):
            if rep is None:
                continue
            tab: Dict[str, Counter] = defaultdict(Counter)
            sub: Dict[str, Counter] = defaultdict(Counter)
            reissued = []
            for q in rep["query_results"]:
                for m in q["llm"].get("models", []):
                    rc = m.get("response_class") or {}
                    tab[m["model"]][rc.get("class")] += 1
                    if rc.get("subtype"):
                        sub[m["model"]][f"{rc['class']}:{rc['subtype']}"] += 1
                    if m.get("reissued_after_transport_error"):
                        reissued.append({"model": m["model"], "id": q["id"],
                                         "class_after_reissue": rc.get("class")})
            rc_out[f"{suite_name}/{c}"] = {
                "counts": {m: dict(v) for m, v in tab.items()},
                "subtypes": {m: dict(v) for m, v in sub.items()},
                "reissued": reissued}
    out["llm_response_classes"] = rc_out

    answered_mask: Dict[str, Dict[str, List[bool]]] = {c: {} for c in CONDITIONS}
    for c in CONDITIONS:
        by_id = {q["topic"]: q for q in ev[c]["query_results"]}
        for arm in LLMS:
            model = arm[4:]
            mask = []
            for t in topics:
                ms = [m for m in by_id[t]["llm"]["models"] if m["model"] == model]
                mask.append(bool(ms) and (ms[0].get("response_class") or {}).get("class")
                            == "answered")
            answered_mask[c][arm] = mask

    # ---- relevance tables ----
    rel: Dict[str, Any] = {}
    vl_cache: Dict[Tuple[str, str, str], List[List[dict]]] = {}
    for c in CONDITIONS:
        arms = [SCOPE, B_TEXT, B_KW] + LLMS
        for rule in ("strict", "lenient"):
            for arm in arms:
                vl_cache[(c, arm, rule)] = verdict_lists(adj[c], arm, rule, topics)
        cond: Dict[str, Any] = {}
        for rule in ("strict", "lenient"):
            for thr in THRESHOLDS:
                key = f"{rule}@{thr}"
                arms_v = {a: vl_cache[(c, a, rule)] for a in arms}
                rec_rows, pool_sizes = pooled_recall(arms_v, rule, thr, n)
                tab = {}
                for a in arms:
                    rows = rows_of(arms_v[a], thr)
                    P = pci(rows)
                    R = pci(rec_rows[a])
                    f1 = (2 * P["point"] * R["point"] / (P["point"] + R["point"])
                          if P["point"] and R["point"] else None)
                    tab[a] = {"micro": P, "macro": pci(rows, "macro"), "recall": R,
                              "f1": f1, "rows": rows,
                              "topics_with_verified": sum(1 for r in rows if r[0] > 0)}
                cond[key] = {"systems": tab, "pool_total": sum(pool_sizes),
                             "ranking_micro": _rank(tab, "micro"),
                             "ranking_macro": _rank(tab, "macro")}
        # coverage
        cov = {}
        for a in [SCOPE, B_TEXT, B_KW] + LLMS:
            cov[a] = {
                "answered": (sum(answered_mask[c][a]) if a in LLMS else
                             sum(1 for vl in vl_cache[(c, a, "strict")] if vl)),
                "strict": strict_shares(vl_cache[(c, a, "strict")]),
                "lenient": resolution_shares(vl_cache[(c, a, "lenient")]),
            }
        cond["coverage"] = cov
        rel[c] = cond
    out["relevance"] = rel

    # ---- paired differences SCOPE - X ----
    diffs: Dict[str, Any] = {}
    for c in CONDITIONS:
        for rule in ("strict", "lenient"):
            for thr in THRESHOLDS:
                s_rows = rows_of(vl_cache[(c, SCOPE, rule)], thr)
                for a in [B_TEXT, B_KW] + LLMS:
                    x_rows = rows_of(vl_cache[(c, a, rule)], thr)
                    d = {"all_topics": pdiff(s_rows, x_rows),
                         "all_topics_macro": pdiff(s_rows, x_rows, "macro")}
                    mask = [r[0] > 0 for r in x_rows]
                    if 0 < sum(mask) < n:
                        ss, xs = cs.subset(s_rows, mask), cs.subset(x_rows, mask)
                        d["matched_subset"] = {
                            "n_topics": sum(mask),
                            "scope": pci(ss), "other": pci(xs),
                            "diff": pdiff(ss, xs),
                            "diff_macro": pdiff(ss, xs, "macro")}
                    diffs[f"{c}/{rule}@{thr}/{SHORT[a]}"] = d
        # B-text+kw vs B-text
        for rule in ("strict", "lenient"):
            diffs[f"{c}/{rule}@0.5/B-text+kw_minus_B-text"] = pdiff(
                rows_of(vl_cache[(c, B_KW, rule)], 0.5), rows_of(vl_cache[(c, B_TEXT, rule)], 0.5))
    out["paired_differences"] = diffs

    # ---- matched-subset SCOPE precision per LLM (lenient, 0.5) ----
    out["scope_on_llm_answered_topics"] = {
        f"{c}/{SHORT[a]}": diffs[f"{c}/lenient@0.5/{SHORT[a]}"].get("matched_subset")
        for c in CONDITIONS for a in LLMS}

    # ---- prompt-condition effect within topics ----
    pc: Dict[str, Any] = {}
    for rule in ("strict", "lenient"):
        s_rows = rows_of(vl_cache[("defensive", SCOPE, rule)], 0.5)
        for a in LLMS:
            dr = rows_of(vl_cache[("defensive", a, rule)], 0.5)
            nr = rows_of(vl_cache[("neutral", a, rule)], 0.5)
            both = [d[0] > 0 and m[0] > 0 for d, m in zip(dr, nr)]
            only_n = [d[0] == 0 and m[0] > 0 for d, m in zip(dr, nr)]
            entry = {"n_both": sum(both), "n_only_neutral": sum(only_n),
                     "defensive_all": pci(dr), "neutral_all": pci(nr)}
            if sum(both) >= 2:
                entry["within_topic"] = {
                    "defensive": pci(cs.subset(dr, both)),
                    "neutral": pci(cs.subset(nr, both)),
                    "neutral_minus_defensive": pdiff(cs.subset(nr, both), cs.subset(dr, both)),
                }
            if sum(only_n) >= 1:
                entry["newly_answered_topics"] = {
                    "neutral_precision": pci(cs.subset(nr, only_n)),
                    "scope_precision_same_topics": pci(cs.subset(s_rows, only_n)),
                }
                if sum(both) >= 1:
                    entry["scope_precision_on_both_topics"] = pci(cs.subset(s_rows, both))
            pc[f"{rule}/{SHORT[a]}"] = entry
    out["prompt_condition"] = pc

    # ---- strata ----
    st_out: Dict[str, Any] = {}
    for c in CONDITIONS:
        for rule in ("strict", "lenient"):
            for a in [SCOPE, B_TEXT, B_KW] + LLMS:
                rows = rows_of(vl_cache[(c, a, rule)], 0.5)
                for s in ("head", "mid", "tail"):
                    mask = [x == s for x in strata]
                    st_out[f"{c}/{rule}/{SHORT[a]}/{s}"] = pci(cs.subset(rows, mask))
            s_rows = rows_of(vl_cache[(c, SCOPE, rule)], 0.5)
            for a in [B_TEXT, B_KW]:
                x_rows = rows_of(vl_cache[(c, a, rule)], 0.5)
                for s in ("head", "mid", "tail"):
                    mask = [x == s for x in strata]
                    st_out[f"{c}/{rule}/SCOPE_minus_{SHORT[a]}/{s}"] = pdiff(
                        cs.subset(s_rows, mask), cs.subset(x_rows, mask))
    out["strata"] = st_out

    # ---- duplicates ----
    dup: Dict[str, Any] = {}
    for a in [SCOPE, B_TEXT, B_KW]:
        vls = vl_cache[("defensive", a, "strict")]
        slots, total, examples = 0, 0, []
        dedup_rows = []
        for t, vl in enumerate(vls):
            names = [v["name"] for v in vl]
            d = duplicate_slots(names)
            slots += len(d)
            total += len(names)
            for j in d:
                examples.append({"topic": topics[t], "name": names[j]})
            keep = [v for i, v in enumerate(vl) if i not in set(d)]
            dedup_rows.append(cs.counts_from_verdicts(keep, 0.5))
        dup[SHORT[a]] = {"duplicate_slots": slots, "slots": total,
                         "topics_affected": len({e["topic"] for e in examples}),
                         "examples": examples,
                         "precision_strict": pci(rows_of(vls, 0.5)),
                         "precision_dedup_strict": pci(dedup_rows)}
    out["duplicates"] = dup

    # ---- LLM grounding (not in graph) under the neutral and defensive prompts ----
    gr: Dict[str, Any] = {}
    for c in CONDITIONS:
        for q in ev[c]["query_results"]:
            for m in q["llm"].get("models", []):
                g = m.get("grounding")
                if not g:
                    continue
                e = gr.setdefault(f"{c}/{m['model']}", {"named": 0, "not_in_graph": 0})
                e["named"] += g["entities_named"]
                e["not_in_graph"] += g["not_in_graph"]
        for k, e in gr.items():
            e["pct"] = round(100 * e["not_in_graph"] / e["named"], 1) if e["named"] else None
    out["llm_grounding"] = gr

    # ---- legacy baseline (for the record) ----
    old = _maybe(art / "rectorkg_adjudication_20261007.json")
    if old:
        lv = verdict_lists(old, "baseline", "strict", topics)
        out["legacy_baseline_defensive_strict"] = pci(rows_of(lv, 0.5))

    # ---- component ablation with CIs ----
    abl = _maybe(art / f"ch5_ablation_{AD}.json")
    if abl:
        by_t = {r["topic"]: r for r in abl["query_results"]}
        ab_out: Dict[str, Any] = {}
        variants = list(abl["summary"].keys())
        vrows = {}
        for vname in variants:
            rows = []
            for t in topics:
                pr = by_t[t]["variants"].get(vname, {}).get("precision")
                rows.append((pr["verifiable"], pr["relevant"]) if pr else (0, 0))
            vrows[vname] = rows
            mean_ans = statistics.mean(
                len(by_t[t]["variants"].get(vname, {}).get("answers", [])) for t in topics)
            ab_out[vname] = {"precision": pci(rows), "mean_answers": round(mean_ans, 2),
                             "strata": {st: pci(cs.subset(rows, [x == st for x in strata]))
                                        for st in ("head", "mid", "tail")}}
        if "A0_full" in vrows:
            s_rows = rows_of(vl_cache[("defensive", SCOPE, "strict")], 0.5)
            ab_out["A0_reproduces_scope"] = vrows["A0_full"] == s_rows
            for vname in variants:
                if vname != "A0_full":
                    ab_out[vname]["diff_vs_full"] = pdiff(vrows["A0_full"], vrows[vname])
            for vname in ("A2_no_keyword_grounding", "A2b_no_keyword_grounding_fullcorpus"):
                if vname in vrows:
                    for a in (B_TEXT, B_KW):
                        ab_out[vname][f"diff_vs_{SHORT[a]}"] = pdiff(
                            vrows[vname], rows_of(vl_cache[("defensive", a, "strict")], 0.5))
        out["ablation"] = ab_out

    # ---- core suite: overlap, violations, latency ----
    core: Dict[str, Any] = {}
    for c in CONDITIONS:
        rep = _maybe(art / f"ch5_eval_core7_{c}_{D}.json")
        if rep is None:
            continue
        rows = []
        for q in rep["query_results"]:
            r = {"id": q["id"], "template": q["template"],
                 "scope_answers": q["rectorkg"]["answer_count"],
                 "scope_latency": (q["rectorkg"]["latency_mean_s"], q["rectorkg"]["latency_std_s"]),
                 "footprint": (q["rectorkg"]["subgraph_nodes"], q["rectorkg"]["subgraph_rels"]),
                 "evidence": q["rectorkg"]["evidence_coverage"], "baselines": {}, "llm": {}}
            for bn, bv in q["baselines"].items():
                r["baselines"][bn] = {
                    "answers": bv["answer_count"], "pool": bv["candidate_pool_size"],
                    "violations_pool": bv["constraint_violations_in_pool"],
                    "violations_returned": bv["constraint_violations_returned"],
                    "shared": bv["overlap_with_rectorkg"]["shared"],
                    "overlap_pct": bv["overlap_with_rectorkg"]["overlap_pct"],
                    "latency": (bv["latency_mean_s"], bv["latency_std_s"]),
                    "meta": bv.get("meta", {})}
            for m in q["llm"].get("models", []):
                r["llm"][m["model"]] = {
                    "answers": m.get("answer_count", 0),
                    "class": (m.get("response_class") or {}).get("class"),
                    "shared_with_scope": (m.get("overlap_with_rectorkg") or {}).get("shared")}
            rows.append(r)
        core[c] = rows
    out["core7"] = core

    # suite-wide overlap and latency for the two baselines
    ov = {}
    for c in ("defensive",):
        for bn in ("bm25_text", "bm25_text_kw"):
            sh = tot = 0
            lat_b, lat_s = [], []
            for q in ev[c]["query_results"]:
                o = q["baselines"][bn]["overlap_with_rectorkg"]
                sh += o["shared"]
                tot += o["rectorkg_k"]
                lat_b.append(q["baselines"][bn]["latency_mean_s"])
                lat_s.append(q["rectorkg"]["latency_mean_s"])
            ov[bn] = {"shared": sh, "scope_answers": tot,
                      "overlap_pct": round(100 * sh / tot, 1) if tot else None,
                      "mean_latency_s": round(statistics.mean(lat_b), 4),
                      "scope_mean_latency_s": round(statistics.mean(lat_s), 4)}
    out["suite26_overlap_latency"] = ov

    # ---- latency facts (single runs, interleaved file) ----
    lat = _maybe(art / f"ch5_latency_{D}.json")
    if lat:
        lf: Dict[str, Any] = {"source": f"ch5_latency_{D}.json", "per_query": {}}
        for sysname in ("scope", "bm25_text", "bm25_text_kw"):
            means, maxes = [], []
            for q in lat["query_results"]:
                r = q[sysname]
                lf["per_query"].setdefault(q["id"], {})[sysname] = {
                    "mean_s": r["mean_s"], "max_single_run_s": max(r["runs_s"]),
                    "min_single_run_s": min(r["runs_s"])}
                means.append(r["mean_s"])
                maxes.append((max(r["runs_s"]), q["id"]))
            lf[sysname] = {"max_query_mean_s": max(means),
                           "max_single_run_s": max(maxes)[0],
                           "max_single_run_query": max(maxes)[1],
                           "all_query_means_below_0.3s": all(m < 0.3 for m in means),
                           "all_single_runs_below_0.3s": all(m < 0.3 for m, _ in maxes)}
        lf["suite26_scope_mean_latency_s_sequential"] = ov["bm25_text"]["scope_mean_latency_s"]
        out["latency_facts"] = lf

    out["multiple_comparisons"] = _holm_families(diffs, pc, st_out, out.get("ablation"))

    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False, default=list),
                                 encoding="utf-8")
    _print_summary(out)
    print("\nwritten to", args.output)
    return 0


def _holm_families(diffs, pc, st_out, ab) -> Dict[str, Any]:
    """Holm-adjusted bootstrap p-values over two declared families.

    PRIMARY: every SCOPE - X comparison of the headline tables, like-for-like
    (matched subset where X skipped topics), at strict@0.5, lenient@0.5 and
    lenient@0.8 (micro) and strict@0.5 (macro); the BM25 baselines are counted
    once (they are the same measurement under both prompts); comparators with
    no verified names are not tests and are not counted.
    ALL: PRIMARY + strata SCOPE - baseline (defensive strict) + within-topic
    prompt effects + B-text+kw - B-text + every ablation difference.
    """
    prim: List[Tuple[str, dict]] = []
    for c in CONDITIONS:
        for key in ("strict@0.5", "lenient@0.5", "lenient@0.8", "strict@0.5:macro"):
            rk = key.split(":")[0]
            macro = key.endswith("macro")
            for a in [B_TEXT, B_KW] + LLMS:
                if a in (B_TEXT, B_KW) and c != "defensive":
                    continue
                d = diffs.get(f"{c}/{rk}/{SHORT[a]}")
                if not d:
                    continue
                if "matched_subset" in d:
                    dd = d["matched_subset"]["diff_macro" if macro else "diff"]
                    tag = "matched"
                else:
                    dd = d["all_topics_macro" if macro else "all_topics"]
                    tag = "all"
                if dd.get("point") is None or dd.get("p_two_sided") is None:
                    continue
                prim.append((f"{c if a.startswith('llm:') else 'both'}/{key}/SCOPE-{SHORT[a]} ({tag})", dd))
    extra: List[Tuple[str, dict]] = []
    for k, v in st_out.items():
        if k.startswith("defensive/strict/SCOPE_minus_"):
            extra.append((f"strata/{k}", v))
    for k, v in pc.items():
        if "within_topic" in v:
            extra.append((f"prompt/{k}/neutral-defensive", v["within_topic"]["neutral_minus_defensive"]))
    for rule in ("strict", "lenient"):
        k = f"defensive/{rule}@0.5/B-text+kw_minus_B-text"
        if k in diffs:
            extra.append((k, diffs[k]))
    if ab:
        for vname, v in ab.items():
            if not isinstance(v, dict):
                continue
            for dk in ("diff_vs_full", "diff_vs_B-text", "diff_vs_B-text+kw"):
                if dk in v:
                    extra.append((f"ablation/{vname}/{dk}", v[dk]))
    extra = [(k, v) for k, v in extra if v.get("point") is not None and v.get("p_two_sided") is not None]

    def fam(items):
        ps = [v["p_two_sided"] for _, v in items]
        adj, rej = cs.holm(ps)
        rows = [{"comparison": k, "point": v["point"], "lo": v["lo"], "hi": v["hi"],
                 "n_topics": v.get("n_topics"), "p": v["p_two_sided"], "p_holm": a,
                 "ci_excludes_zero": v.get("excludes_zero"), "survives_holm_0.05": r}
                for (k, v), a, r in zip(items, adj, rej)]
        return {"m": len(items),
                "n_ci_excludes_zero": sum(1 for r in rows if r["ci_excludes_zero"]),
                "n_survive_holm": sum(1 for r in rows if r["survives_holm_0.05"]),
                "comparisons": sorted(rows, key=lambda r: r["p"])}

    return {"method": "two-sided paired bootstrap p (same resamples as the CIs), "
                      "Holm step-down, FWER alpha = 0.05",
            "primary": fam(prim), "all": fam(prim + extra)}


def _maybe(p: Path):
    return load(p) if p.exists() else None


def _rank(tab, stat):
    vals = [(a, tab[a][stat]["point"]) for a in tab if tab[a][stat]["point"] is not None]
    return [SHORT[a] for a, _ in sorted(vals, key=lambda kv: -kv[1])]


def _print_summary(out):
    for c in CONDITIONS:
        print(f"\n=== {c} ===")
        for key in ("strict@0.5", "lenient@0.5", "lenient@0.8"):
            print(f"  -- {key}")
            tab = out["relevance"][c][key]["systems"]
            for a, d in tab.items():
                print("    %-18s P=%-24s macro=%-24s R=%-24s" % (
                    SHORT[a], cs.fmt_ci(d["micro"]), cs.fmt_ci(d["macro"]),
                    cs.fmt_ci(d["recall"])))
            print("    ranking micro:", out["relevance"][c][key]["ranking_micro"])


if __name__ == "__main__":
    raise SystemExit(main())
