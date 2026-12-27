#!/usr/bin/env python3
"""
Like-for-like evaluation of the SCOPE person-resolution funnel and Splink
=========================================================================

This script supports the Chapter 3 analysis of the person-resolution funnel.
It never modifies ``merging/``; it imports ``merging.pipeline`` and calls the
production ``unify_persons`` on exactly the person population that ``funnel``
assembles.

Subcommands
-----------
capture
    Runs ``merging.pipeline.funnel`` up to the person-resolution call, stores
    the assembled per-source person tables (pickle) and the concatenated
    pre-merge population (CSV, the input format of ``splink_comparison.py``),
    then aborts before any graph export.

resolve
    Runs the production ``unify_persons`` on the captured population for one
    configuration and writes the resulting record -> unified-uid assignment
    plus the funnel metrics. Thresholds can be overridden to sweep them, and
    ORCID can be withheld (blanked) so that the funnel is scored on the same
    evidence that Splink sees.

score
    Scores every assignment file against the held-out ORCID partition with
    the record set used by ``splink_comparison.py`` (records with a first or
    last name), computes reach on records without ORCID for the funnel and
    for Splink, and writes one JSON artefact.

Pairwise metrics
----------------
A pair (i, j) is ORCID-labelled when both records carry a normalised ORCID.
It is positive when the ORCIDs are equal and negative otherwise. A method
predicts a pair as a match when both records end in the same unified person
(funnel) or when the pair is scored above the probability threshold
(Splink, pairwise, no transitive closure). Precision = TP / (TP + FP) over
labelled predicted pairs; recall = TP / all labelled positive pairs.

Usage
-----
    python scripts/er_label_eval.py capture --work <dir>
    python scripts/er_label_eval.py resolve --work <dir> --strategy aggressive \
        [--withhold-orcid] [--name-threshold 0.9] [--phase4-threshold 0.85] --tag <name>
    python scripts/er_label_eval.py score --work <dir> --splink <predictions.parquet> --out <json>
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import pickle
import re
import sys
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


class _Captured(Exception):
    pass


def _norm_orcid_label(value) -> str:
    """Same normalisation as splink_comparison.norm_orcid (16 chars or empty)."""
    if not isinstance(value, str):
        return ""
    digits = re.sub(r"[^0-9Xx]", "", value).upper()
    return digits if len(digits) == 16 else ""


def _norm(s) -> str:
    from merging.utils import norm_str
    return norm_str(s)


# --------------------------------------------------------------------------
# capture
# --------------------------------------------------------------------------

def cmd_capture(args) -> None:
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    os.environ["MERGING_OUT_ROOT_BASE"] = str(work / "funnel_scratch")
    os.environ.setdefault("MERGING_RAW_ROOT", str(REPO / "data" / "raw"))

    import pandas as pd
    import merging.pipeline as mp
    from merging.strategies import STRATEGIES

    def _capture(persons, out_manual_review, strategy, id_registry):
        with open(work / "person_dfs.pkl", "wb") as fh:
            pickle.dump(persons, fh)
        frames = []
        for source, df in persons:
            d = df.copy()
            d["__source"] = source
            frames.append(d)
        pd.concat(frames, ignore_index=True).to_csv(work / "premerge_persons.csv", index=False)
        raise _Captured()

    mp.unify_persons_original = mp.unify_persons
    mp.unify_persons = _capture
    try:
        mp.funnel(STRATEGIES["moderate"], "capture")
    except _Captured:
        pass
    print(f"[capture] wrote {work / 'person_dfs.pkl'} and premerge_persons.csv")


# --------------------------------------------------------------------------
# resolve
# --------------------------------------------------------------------------

def cmd_resolve(args) -> None:
    work = Path(args.work)
    os.environ["MERGING_OUT_ROOT_BASE"] = str(work / "funnel_scratch")
    os.environ.setdefault("MERGING_RAW_ROOT", str(REPO / "data" / "raw"))

    from merging.pipeline import unify_persons
    from merging.strategies import STRATEGIES
    from merging.structures import IDRegistry

    with open(work / "person_dfs.pkl", "rb") as fh:
        persons = pickle.load(fh)

    if args.withhold_orcid:
        persons = [(s, df.assign(orcid="")) for s, df in persons]

    strategy = copy.copy(STRATEGIES[args.strategy])
    if args.name_threshold is not None:
        strategy.name_threshold = args.name_threshold
        if strategy.post_orcid_name_threshold is not None:
            strategy.post_orcid_name_threshold = args.name_threshold
    if args.phase4_threshold is not None:
        strategy.manual_review_threshold = args.phase4_threshold

    out_dir = work / "assignments"
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    unified, _int_map, metrics = unify_persons(
        persons,
        out_manual_review=work / "funnel_scratch" / f"review_{args.tag}.csv",
        strategy=strategy,
        id_registry=IDRegistry(),
    )
    elapsed = time.time() - t0

    rows = []
    for uid, method, raw in unified[["uid", "merge_method", "source_ids"]].itertuples(index=False, name=None):
        try:
            entries = json.loads(raw) if isinstance(raw, str) else []
        except Exception:
            entries = []
        for e in entries:
            rows.append({
                "source": _norm(e.get("source", "")),
                "id": _norm(e.get("id", "")),
                "uid": uid,
                "merge_method": method,
            })
    import pandas as pd
    pd.DataFrame(rows).to_csv(out_dir / f"{args.tag}.csv", index=False)

    m = metrics.to_dict()
    meta = {
        "tag": args.tag,
        "strategy": args.strategy,
        "withhold_orcid": bool(args.withhold_orcid),
        "name_threshold": strategy.name_threshold,
        "post_orcid_name_threshold": strategy.post_orcid_name_threshold,
        "phase4_threshold": strategy.manual_review_threshold,
        "elapsed_s": round(elapsed, 1),
        "metrics": {k: v for k, v in m.items() if k.startswith("persons_") or k in ("merge_reduction_rate",)},
        "merge_method_counts": dict(Counter(unified["merge_method"].astype(str))),
    }
    (out_dir / f"{args.tag}.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta, indent=2))


# --------------------------------------------------------------------------
# score
# --------------------------------------------------------------------------

def _load_population(work: Path):
    import pandas as pd
    df = pd.read_csv(work / "premerge_persons.csv", dtype=str, low_memory=False)
    for c in ["first_name", "last_name", "emails", "scopus_id", "orcid", "id", "has_tuwien_aff", "h_index"]:
        if c not in df.columns:
            df[c] = pd.NA
    df["source_n"] = df["__source"].map(_norm)
    df["id_n"] = df["id"].map(_norm)
    df["orcid_label"] = df["orcid"].map(_norm_orcid_label)

    def present(col):
        return df[col].notna() & (df[col].astype(str).str.strip() != "")

    df["has_name"] = present("first_name") | present("last_name")
    df["has_scopus"] = present("scopus_id")
    df["has_email"] = present("emails")
    return df


def _pairs_from_clusters(cluster_of: dict, keys):
    by = defaultdict(list)
    for k in keys:
        c = cluster_of.get(k)
        if c is not None:
            by[c].append(k)
    for members in by.values():
        if len(members) > 1:
            for a, b in combinations(members, 2):
                yield a, b


def _score_assignment(assign_csv: Path, pop, splink_keys: set, label_of: dict, positives: int):
    import pandas as pd
    a = pd.read_csv(assign_csv, dtype=str, keep_default_na=False)
    a["key"] = list(zip(a["source"], a["id"]))
    cluster_of = dict(zip(a["key"], a["uid"]))

    tp = fp = 0
    pairs_with_unlabelled = 0
    nonorcid_linked = set()
    for x, y in _pairs_from_clusters(cluster_of, splink_keys):
        lx, ly = label_of.get(x, ""), label_of.get(y, "")
        if lx and ly:
            if lx == ly:
                tp += 1
            else:
                fp += 1
        else:
            pairs_with_unlabelled += 1
            if not lx:
                nonorcid_linked.add(x)
            if not ly:
                nonorcid_linked.add(y)
    pred = tp + fp
    return {
        "labelled_predicted_pairs": pred,
        "true_positives": tp,
        "false_positives": fp,
        "precision": round(tp / pred, 4) if pred else None,
        "recall": round(tp / positives, 4) if positives else None,
        "pairs_with_unlabelled_record": pairs_with_unlabelled,
        "unlabelled_records_linked": len(nonorcid_linked),
    }


def cmd_score(args) -> None:
    import pandas as pd

    work = Path(args.work)
    pop = _load_population(work)
    total = len(pop)

    # Record keys must be unique for the cluster mapping to be well defined.
    keys = list(zip(pop["source_n"], pop["id_n"]))
    dup = sum(c - 1 for c in Counter(keys).values() if c > 1)

    sp = pop[pop["has_name"]].copy()          # the Splink record set
    splink_keys = set(zip(sp["source_n"], sp["id_n"]))
    label_of = dict(zip(zip(sp["source_n"], sp["id_n"]), sp["orcid_label"]))
    g = sp[sp["orcid_label"] != ""].groupby("orcid_label").size()
    positives = int((g * (g - 1) // 2).sum())

    lab = sp["orcid_label"] != ""
    population = {
        "premerge_persons": total,
        "duplicate_source_id_keys": int(dup),
        "orcid_records_all": int((pop["orcid_label"] != "").sum()),
        "records_with_name": int(len(sp)),
        "records_without_name_dropped": int(total - len(sp)),
        "orcid_records_in_set": int(lab.sum()),
        "non_orcid_records_in_set": int((~lab).sum()),
        "orcid_positive_pairs": positives,
        "scopus_share_orcid": round(float(sp.loc[lab, "has_scopus"].mean()), 4),
        "scopus_share_non_orcid": round(float(sp.loc[~lab, "has_scopus"].mean()), 4),
        "email_share_orcid": round(float(sp.loc[lab, "has_email"].mean()), 4),
        "email_share_non_orcid": round(float(sp.loc[~lab, "has_email"].mean()), 4),
        "tu_flag_share_orcid": round(float((sp.loc[lab, "has_tuwien_aff"] == "True").mean()), 4),
        "tu_flag_share_non_orcid": round(float((sp.loc[~lab, "has_tuwien_aff"] == "True").mean()), 4),
        "median_h_index_orcid": float(pd.to_numeric(sp.loc[lab, "h_index"], errors="coerce").median()),
        "median_h_index_non_orcid": float(pd.to_numeric(sp.loc[~lab, "h_index"], errors="coerce").median()),
        "source_mix_orcid": dict(Counter(sp.loc[lab, "source_n"])),
        "source_mix_non_orcid": dict(Counter(sp.loc[~lab, "source_n"])),
    }

    funnel_results = []
    for meta_path in sorted((work / "assignments").glob("*.json")):
        meta = json.loads(meta_path.read_text())
        res = _score_assignment(meta_path.with_suffix(".csv"), pop, splink_keys, label_of, positives)
        funnel_results.append({**{k: meta[k] for k in (
            "tag", "strategy", "withhold_orcid", "name_threshold",
            "post_orcid_name_threshold", "phase4_threshold")},
            "persons_after_merge": meta["metrics"]["persons_after_merge"],
            "removed": {k: v for k, v in meta["metrics"].items() if k.startswith("persons_removed")},
            **res})

    splink_results = []
    if args.splink:
        pred = pd.read_parquet(args.splink)
        # splink_comparison.py assigns unique_id = row index of its filtered frame,
        # which is exactly ``sp`` in the same order.
        sp_idx = sp.reset_index(drop=True)
        uid_to_key = {str(i): (s, j) for i, (s, j) in enumerate(zip(sp_idx["source_n"], sp_idx["id_n"]))}
        uid_to_scopus = {str(i): (str(v).strip() if isinstance(v, str) else "") for i, v in enumerate(sp_idx["scopus_id"])}
        pred["kl"] = pred["unique_id_l"].astype(str).map(uid_to_key)
        pred["kr"] = pred["unique_id_r"].astype(str).map(uid_to_key)
        pred["ll"] = pred["kl"].map(label_of).fillna("")
        pred["lr"] = pred["kr"].map(label_of).fillna("")
        sl = pred["unique_id_l"].astype(str).map(uid_to_scopus)
        sr = pred["unique_id_r"].astype(str).map(uid_to_scopus)
        pred["same_scopus"] = (sl != "") & (sl == sr)

        # Agreement between Splink pairs and the production funnel (with ORCID).
        default_clusters = {}
        for tag in ("default_conservative", "default_moderate", "default_aggressive"):
            path = work / "assignments" / f"{tag}.csv"
            if path.exists():
                a = pd.read_csv(path, dtype=str, keep_default_na=False)
                default_clusters[tag] = dict(zip(zip(a["source"], a["id"]), a["uid"]))

        for thr in [0.5, 0.9, 0.95, 0.99, 0.999]:
            s = pred[pred["match_probability"] >= thr]
            both = (s["ll"] != "") & (s["lr"] != "")
            tpm = both & (s["ll"] == s["lr"])
            tp, n = int(tpm.sum()), int(both.sum())
            unl = s[~both]
            linked = set(unl.loc[unl["ll"] == "", "kl"]) | set(unl.loc[unl["lr"] == "", "kr"])
            agreement = {}
            for tag, cl in default_clusters.items():
                same = [cl.get(x) is not None and cl.get(x) == cl.get(y) for x, y in zip(unl["kl"], unl["kr"])]
                agreement[tag] = int(sum(same))
            splink_results.append({
                "unlabelled_pairs_also_merged_by_funnel": agreement,
                "threshold": thr,
                "labelled_predicted_pairs": n,
                "true_positives": tp,
                "false_positives": n - tp,
                "precision": round(tp / n, 4) if n else None,
                "recall": round(tp / positives, 4) if positives else None,
                "tp_with_same_scopus_id": int((tpm & s["same_scopus"]).sum()),
                "pairs_with_unlabelled_record": int(len(unl)),
                "pairs_both_unlabelled": int(((s["ll"] == "") & (s["lr"] == "")).sum()),
                "unlabelled_pairs_with_same_scopus_id": int(unl["same_scopus"].sum()),
                "unlabelled_records_linked": len(linked),
            })

    out = {
        "experiment": "funnel vs Splink against held-out ORCID labels (like-for-like record set)",
        "generated": time.strftime("%Y-%m-%d"),
        "script": "SCOPE/scripts/er_label_eval.py",
        "definitions": {
            "record_set": "pre-merge persons with a first or last name (identical to splink_comparison.py)",
            "labelled_pair": "both records carry a normalised 16-character ORCID",
            "funnel_prediction": "both records end in the same unified person",
            "splink_prediction": "pair scored at or above the match-probability threshold (pairwise, no closure)",
            "unlabelled_records_linked": "records without ORCID that are linked to at least one other record",
            "withhold_orcid": "ORCID blanked in the funnel input; the funnel then uses only email and name evidence, as Splink does",
        },
        "population": population,
        "funnel": funnel_results,
        "splink": splink_results,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("capture")
    c.add_argument("--work", required=True)

    r = sub.add_parser("resolve")
    r.add_argument("--work", required=True)
    r.add_argument("--strategy", required=True, choices=["conservative", "moderate", "aggressive"])
    r.add_argument("--withhold-orcid", action="store_true")
    r.add_argument("--name-threshold", type=float, default=None)
    r.add_argument("--phase4-threshold", type=float, default=None)
    r.add_argument("--tag", required=True)

    s = sub.add_parser("score")
    s.add_argument("--work", required=True)
    s.add_argument("--splink", default=None)
    s.add_argument("--out", required=True)

    args = ap.parse_args()
    {"capture": cmd_capture, "resolve": cmd_resolve, "score": cmd_score}[args.cmd](args)


if __name__ == "__main__":
    main()
