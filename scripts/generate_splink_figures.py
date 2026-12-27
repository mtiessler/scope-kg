#!/usr/bin/env python3
"""Figures for the Splink / funnel record-linkage comparison (Chapter 3).

Reads the artefact written by ``scripts/er_label_eval.py score`` and draws

  07_splink_precision_recall  precision/recall against held-out ORCID labels:
                              Splink per threshold, funnel strategies with ORCID
                              withheld as points.
  08_splink_reach             records without ORCID linked to at least one other
                              record: production funnel strategies vs Splink,
                              each bar annotated with its precision on the
                              ORCID-labelled pairs (ORCID withheld).

This script is the source of truth for both PDFs; it draws them at their
printed width (0.85\\linewidth = 355.5 pt) with the shared style in
thesis_chart_style.py.

Usage:
    python scripts/generate_splink_figures.py \\
        --eval ../master-thesis-dissertation/artefacts/er_label_eval_20261008.json \\
        --outdir ../master-thesis-dissertation/figures/03_SCOPE [--dump values.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import thesis_chart_style as ts  # noqa: E402

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.legend_handler import HandlerTuple  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

# funnel strategies: ORCID-withheld tag, production tag, label, marker
STRATEGIES = [("noorcid_conservative", "default_conservative", "Conservative", "s"),
              ("noorcid_moderate", "default_moderate", "Moderate", "D"),
              ("noorcid_agg_theta0.90_tau0.85", "default_aggressive", "Aggressive", "^")]

# label offsets (points) for the Splink thresholds and the funnel strategies
_P_OFF = {0.5: (6, 0, "left", "center"), 0.9: (-6, 0, "right", "center"),
          0.95: (6, 2, "left", "center"), 0.99: (0, -8, "center", "top"),
          0.999: (0, -8, "center", "top")}
_F_OFF = {"Moderate": (-8, 0, "right", "center", False),
          "Conservative": (0, -22, "center", "center", True),
          "Aggressive": (22, -12, "left", "center", True)}


def _fmt_p(t: float) -> str:
    return f"p ≥ {t:g}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--dump", default=None, help="write the plotted values to this JSON file")
    args = ap.parse_args()

    d = json.loads(Path(args.eval).read_text())
    outdir = Path(args.outdir)
    sp = [p for p in d["splink"] if p["precision"] is not None]
    fun = {f["tag"]: f for f in d["funnel"]}
    dump: dict = {"07_splink_precision_recall": {}, "08_splink_reach": {}}
    ts.apply()

    # ---- 07: precision / recall against held-out ORCID labels ----
    fig, ax = plt.subplots(figsize=(ts.CH3_W, 3.0), layout="constrained")
    ts.guides(ax, "y")
    rx = [p["recall"] for p in sp]
    ry = [p["precision"] for p in sp]
    ax.plot(rx, ry, "-o", color=ts.SPLINK, lw=1.2, ms=4.5, mec="white", mew=0.6, zorder=2)
    for p in sp:
        dx, dy, ha, va = _P_OFF.get(p["threshold"], (6, 0, "left", "center"))
        ax.annotate(_fmt_p(p["threshold"]), xy=(p["recall"], p["precision"]),
                    xytext=(dx, dy), textcoords="offset points", ha=ha, va=va,
                    fontsize=ts.FS_SMALL, color=ts.MUTED)
        dump["07_splink_precision_recall"][f"Splink p>={p['threshold']}"] = [p["recall"], p["precision"]]
    fun_handles = []
    for tag, _, lab, mk in STRATEGIES:
        f = fun.get(tag)
        if not f or f["precision"] is None:
            continue
        h, = ax.plot(f["recall"], f["precision"], ls="none", marker=mk, color=ts.SCOPE,
                     ms=5.5 if mk != "D" else 4.8, mec="white", mew=0.6, zorder=3)
        fun_handles.append(h)
        dx, dy, ha, va, leader = _F_OFF[lab]
        ax.annotate(lab, xy=(f["recall"], f["precision"]), xytext=(dx, dy),
                    textcoords="offset points", ha=ha, va=va, fontsize=ts.FS_SMALL,
                    color=ts.INK,
                    arrowprops=(dict(arrowstyle="-", color=ts.SOFT, lw=0.5, shrinkA=1,
                                     shrinkB=3) if leader else None))
        dump["07_splink_precision_recall"][f"Funnel {lab} (ORCID withheld)"] = [f["recall"], f["precision"]]
    spl_handle = Line2D([], [], color=ts.SPLINK, lw=1.2, marker="o", ms=4.5, mec="white", mew=0.6)
    ax.legend([spl_handle, tuple(fun_handles)],
              ["Splink (threshold p)",
               "SCOPE funnel (ORCID withheld)"],
              handler_map={tuple: HandlerTuple(ndivide=None, pad=0.3)},
              loc="lower left", handlelength=3.2)
    ax.set_xlabel("Recall (ORCID-labeled pairs)")
    ax.set_ylabel("Precision (ORCID-labeled pairs)")
    ax.set_xlim(0.2, 1.0)
    ax.set_ylim(0.3, 1.03)
    ax.set_yticks(np.arange(0.3, 1.01, 0.1))
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.1f}"))
    ts.save(fig, outdir / "07_splink_precision_recall.pdf")

    # ---- 08: reach among records without ORCID, with precision context ----
    rows = []   # (label, records linked, precision on labelled pairs, colour)
    for tag_no, tag_prod, lab, _ in STRATEGIES:
        if tag_prod in fun:
            rows.append((f"Funnel, {lab}", fun[tag_prod]["unlabelled_records_linked"],
                         fun[tag_no]["precision"] if tag_no in fun else None, ts.SCOPE))
    for p in sp:
        if p["threshold"] >= 0.9:
            rows.append((f"Splink, {_fmt_p(p['threshold'])}", p["unlabelled_records_linked"],
                         p["precision"], ts.SPLINK))
    dump["08_splink_reach"] = {lab: [v, prec] for lab, v, prec, _ in rows}

    fig, ax = plt.subplots(figsize=(ts.CH3_W, 2.55), layout="constrained")
    ts.guides(ax, "x")
    n_f = sum(1 for r in rows if r[3] == ts.SCOPE)
    y = np.array([i if i < n_f else i + 0.6 for i in range(len(rows))])
    ax.barh(y, [r[1] for r in rows], height=0.62, color=[r[3] for r in rows], zorder=2)
    for yi, (_, v, prec, _) in zip(y, rows):
        ax.annotate(f"{v:,}", xy=(v, yi), xytext=(3, 0), textcoords="offset points",
                    va="center", ha="left", fontsize=ts.FS_SMALL, color=ts.INK)
        if prec is not None:
            ax.annotate(f"{prec:.3f}", xy=(1.0, yi), xycoords=("axes fraction", "data"),
                        xytext=(10, 0), textcoords="offset points", va="center", ha="left",
                        fontsize=ts.FS_SMALL, color=ts.INK)
    ax.annotate("Precision", xy=(1.0, 1.0), xycoords="axes fraction", xytext=(10, 2),
                textcoords="offset points", va="bottom", ha="left", fontsize=ts.FS_SMALL,
                color=ts.MUTED)
    ax.set_yticks(y)
    ax.set_yticklabels([r[0] for r in rows])
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_ylim(y[-1] + 0.55, -0.55)
    vmax = max(r[1] for r in rows)
    ax.set_xlim(0, vmax * 1.12)
    ts.thousands(ax, "x")
    ax.set_xlabel("Linked records without ORCID")
    ts.save(fig, outdir / "08_splink_reach.pdf")

    if args.dump:
        Path(args.dump).write_text(json.dumps(dump, indent=1))


if __name__ == "__main__":
    main()
