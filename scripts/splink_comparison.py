#!/usr/bin/env python3
"""
Probabilistic record linkage vs. the SCOPE resolution funnel
============================================================

Research question
-----------------
19,309 of the 70,280 pre-merge person records (27.5%) carry an ORCID; of the
69,768 records with a name that this script links, 27.7% do. For the rest the
SCOPE funnel relies on email and name rules. Can a probabilistic
(Fellegi-Sunter) linker recover the merges that ORCID provides, using only the
evidence that is available when ORCID is absent? The like-for-like comparison
with the funnel (same labels, same record set) is in scripts/er_label_eval.py.

Design
------
ORCID is held out as a LABEL and never given to the model.

  POSITIVE  two pre-merge records carrying the same normalised ORCID. The
            funnel merges these deterministically, so they are the same
            person by construction.
  NEGATIVE  two records carrying different ORCIDs. Provably distinct people.

Both labels are only defined on the ORCID-bearing subset, which is exactly
where ground truth exists. The model is trained on names and contact/identifier
evidence excluding ORCID, then scored against these labels. Performance on the
labelled subset is only an indication for the unlabelled records: ORCID
holders are not a random sample (their median h-index is about twice that of
the other records; see er_label_eval.py), so precision outside the labelled
subset is not measured.

Usage
-----
    python scripts/splink_comparison.py --persons <premerge_persons.csv> --out <dir>
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from pathlib import Path

import pandas as pd

logging.getLogger("splink").setLevel(logging.ERROR)


def norm_orcid(value: object) -> object:
    if not isinstance(value, str):
        return pd.NA
    digits = re.sub(r"[^0-9Xx]", "", value).upper()
    return digits if len(digits) == 16 else pd.NA


def load(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, low_memory=False)
    for c in ["first_name", "last_name", "emails", "scopus_id", "tiss_id", "orcid"]:
        if c not in df.columns:
            df[c] = pd.NA
        df[c] = df[c].where(df[c].notna() & (df[c].astype(str).str.strip() != ""), pd.NA)

    # One email per record keeps ExactMatch meaningful; the source field is a
    # semicolon-separated list.
    df["email"] = df["emails"].str.split(";").str[0].str.strip().str.lower()
    df["orcid_label"] = df["orcid"].map(norm_orcid)

    df = df[df["first_name"].notna() | df["last_name"].notna()].copy()
    df = df.reset_index(drop=True)
    df["unique_id"] = df.index.astype(str)
    return df


def build_linker(df: pd.DataFrame):
    import splink.comparison_library as cl
    from splink import DuckDBAPI, Linker, SettingsCreator, block_on

    # NOTE: orcid is deliberately absent. It is the evaluation label.
    settings = SettingsCreator(
        link_type="dedupe_only",
        comparisons=[
            cl.NameComparison("first_name").configure(term_frequency_adjustments=True),
            cl.NameComparison("last_name").configure(term_frequency_adjustments=True),
            cl.EmailComparison("email"),
            cl.ExactMatch("scopus_id"),
        ],
        blocking_rules_to_generate_predictions=[
            block_on("last_name"),
            block_on("first_name"),
            block_on("email"),
        ],
        retain_intermediate_calculation_columns=True,
    )
    cols = ["unique_id", "first_name", "last_name", "email", "scopus_id"]
    return Linker(df[cols].copy(), settings, DuckDBAPI()), block_on


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--persons", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-pairs", type=float, default=2e6)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    df = load(Path(args.persons))
    labelled = df["orcid_label"].notna()
    print(f"[splink] {len(df):,} pre-merge persons; {labelled.sum():,} carry a usable ORCID")

    linker, block_on = build_linker(df)

    print("[splink] estimating u by random sampling ...")
    linker.training.estimate_u_using_random_sampling(max_pairs=args.max_pairs)
    print("[splink] estimating m via EM (blocked on last_name) ...")
    linker.training.estimate_parameters_using_expectation_maximisation(block_on("last_name"))
    print("[splink] estimating m via EM (blocked on first_name) ...")
    linker.training.estimate_parameters_using_expectation_maximisation(block_on("first_name"))

    print("[splink] predicting ...")
    preds = linker.inference.predict(threshold_match_probability=0.5)
    pdf = preds.as_pandas_dataframe()
    print(f"[splink] {len(pdf):,} pairs scored above probability 0.5")

    lab = df.set_index("unique_id")["orcid_label"]
    ol = pdf["unique_id_l"].map(lab)
    orr = pdf["unique_id_r"].map(lab)
    both = ol.notna() & orr.notna()
    pdf["evaluable"] = both
    pdf["is_true_match"] = both & (ol == orr)

    # Total positives in the ground truth, independent of what Splink proposed.
    g = df.loc[labelled].groupby("orcid_label").size()
    total_positive_pairs = int((g * (g - 1) // 2).sum())

    rows = []
    for thr in [0.5, 0.9, 0.95, 0.99, 0.999]:
        sel = pdf[(pdf["match_probability"] >= thr) & pdf["evaluable"]]
        tp = int(sel["is_true_match"].sum())
        fp = int(len(sel) - tp)
        prec = tp / len(sel) if len(sel) else None
        rec = tp / total_positive_pairs if total_positive_pairs else None
        f1 = (2 * prec * rec / (prec + rec)) if (prec and rec) else None
        # Pairs that are NOT both ORCID-labelled: this includes ORCID/non-ORCID
        # pairs, not only pairs among records without ORCID.
        above = pdf["match_probability"] >= thr
        unlab = int((above & ~pdf["evaluable"]).sum())
        both_unlab = int((above & ol.isna() & orr.isna()).sum())
        rows.append({
            "threshold": thr,
            "evaluable_pairs": int(len(sel)),
            "true_positives": tp,
            "false_positives": fp,
            "precision": round(prec, 4) if prec is not None else None,
            "recall": round(rec, 4) if rec is not None else None,
            "f1": round(f1, 4) if f1 is not None else None,
            "unlabelled_pairs_proposed": unlab,  # not both labelled (kept for compatibility)
            "pairs_not_both_labelled": unlab,
            "pairs_both_unlabelled": both_unlab,
        })
        print(f"  p>={thr:<6} n={len(sel):<6} TP={tp:<5} FP={fp:<6} "
              f"P={prec if prec is None else round(prec,3)} "
              f"R={rec if rec is None else round(rec,3)}")

    summary = {
        "premerge_persons": int(len(df)),
        "orcid_labelled": int(labelled.sum()),
        "orcid_coverage": round(float(labelled.mean()), 4),
        "ground_truth_positive_pairs": total_positive_pairs,
        "pairs_scored_above_0.5": int(len(pdf)),
        "operating_points": rows,
        "note": "ORCID held out of the model and used only as the label.",
    }
    (out / "splink_eval_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    pdf.to_parquet(out / "splink_predictions.parquet", index=False)
    print(json.dumps(summary["operating_points"], indent=2))
    print(f"[splink] wrote {out}")


if __name__ == "__main__":
    main()
