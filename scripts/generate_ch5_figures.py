#!/usr/bin/env python3
"""
Chapter 5 Evaluation -- data charts (artefact-driven)
=====================================================
Every number drawn here is READ from the statistics artefact in
master-thesis-dissertation/artefacts/; no data array is hardcoded.

Figures (the three data charts the thesis includes, PDF only):
  07_ablation                precision of each ablated variant, 95% bootstrap
                             interval, baselines as reference lines
  08_coverage_verifiability  topics answered vs share of named people that
                             could not be verified (lenient rule)
  09_precision_forest        precision with 95% bootstrap intervals, every
                             system, both prompt conditions (strict, tau 0.5)

The charts are drawn at their printed width (\\linewidth = 418.25 pt) with the
shared style in thesis_chart_style.py, so all text prints at 7.5-8 pt.

The earlier figures 01-06 (answer counts, latency, violations, evidence matrix,
constraint funnel, BERTopic) were removed from the thesis and from this script;
git history keeps them.

Usage:
    ./.venv/bin/python scripts/generate_ch5_figures.py            # defaults below
    ./.venv/bin/python scripts/generate_ch5_figures.py \\
        --art ../master-thesis-dissertation/artefacts \\
        --stats ch5_statistics_20261011.json \\
        --out ../master-thesis-dissertation/figures/05_Evaluation \\
        [--dump plotted_values.json]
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
import matplotlib.patheffects as pe  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

BASELINES = [("bm25_text", "B-text", ts.BTEXT), ("bm25_text_kw", "B-text+kw", ts.BTEXT_KW)]
LLM_ORDER = ["openai/gpt-4o-mini", "openai/gpt-4o", "anthropic/claude-sonnet-4.5",
             "google/gemini-2.5-flash", "meta-llama/llama-3.3-70b-instruct",
             "deepseek/deepseek-chat"]
SHORT = {"openai/gpt-4o-mini": "gpt-4o-mini", "openai/gpt-4o": "gpt-4o",
         "anthropic/claude-sonnet-4.5": "claude-sonnet-4.5",
         "google/gemini-2.5-flash": "gemini-2.5-flash",
         "meta-llama/llama-3.3-70b-instruct": "llama-3.3-70b",
         "deepseek/deepseek-chat": "deepseek-chat"}
PROMPT = {"defensive": ("^", ts.LLM_DEF, "LLM, defensive prompt"),
          "neutral": ("o", ts.LLM_NEU, "LLM, neutral prompt")}
HALO = [pe.withStroke(linewidth=2.2, foreground="white")]

ART: Path
OUT: Path
STATS: str
DUMP: dict = {}


def _load(name: str):
    with open(ART / name, encoding="utf-8") as fh:
        return json.load(fh)


def _prompt_legend(fig, ax) -> None:
    """Legend for the two prompt conditions, above the plot area, no frame."""
    handles = [Line2D([], [], ls="none", marker=mk, color=col, ms=5, label=lab)
               for mk, col, lab in PROMPT.values()]
    ax.legend(handles=handles, loc="lower right", bbox_to_anchor=(1.0, 1.02), ncol=2,
              columnspacing=1.2, handlelength=1.0)


# ---------------------------------------------------------------------------
# 07 ablation (dot and whisker)
# ---------------------------------------------------------------------------

def fig07_ablation() -> None:
    st = _load(STATS)
    ab = st["ablation"]
    labels = {
        "A0_full": "Full system",
        "A4_threshold_5": "evidence threshold 2 → 5",
        "A1_no_topic_refinement": "no topic-match refinement",
        "A3_threshold_1": "evidence threshold 2 → 1",
        "A2b_no_keyword_grounding_fullcorpus": "no keyword grounding\n(full-corpus fallback)",
        "A2_no_keyword_grounding": "no keyword grounding\n(deployed-index fallback)",
    }
    order = [k for k in labels if k in ab]
    vals = np.array([ab[k]["precision"]["point"] for k in order])
    lo = np.array([ab[k]["precision"]["lo"] for k in order])
    hi = np.array([ab[k]["precision"]["hi"] for k in order])
    rel = st["relevance"]["defensive"]["strict@0.5"]["systems"]
    base = {lab: rel["baseline:" + b]["micro"]["point"] for b, lab, _ in BASELINES}
    DUMP["07_ablation"] = {"variants": {labels[k].replace("\n", " "): [v, l, h]
                                        for k, v, l, h in zip(order, vals, lo, hi)},
                           "reference_lines": base}

    fig, ax = plt.subplots(figsize=(ts.FULL_W, 2.75), layout="constrained")
    y = np.arange(len(order))
    ts.guides(ax, "x")
    # reference lines first (behind every mark)
    for b, lab, col in BASELINES:
        p = base[lab]
        ax.axvline(p, color=col, linestyle=(0, (3, 2)), linewidth=ts.LW, zorder=1)
        right = lab == "B-text+kw"
        ax.annotate(f"{lab} {p:.3f}", xy=(p, 1.0), xycoords=("data", "axes fraction"),
                    xytext=(2 if right else -2, 3), textcoords="offset points",
                    ha="left" if right else "right", va="bottom",
                    fontsize=ts.FS_SMALL, color=col)
    ax.hlines(y, lo, hi, color=ts.SCOPE, linewidth=1.1, zorder=3, path_effects=HALO)
    ax.vlines(np.r_[lo, hi], np.r_[y, y] - 0.12, np.r_[y, y] + 0.12, color=ts.SCOPE,
              linewidth=1.0, zorder=3)
    ax.plot(vals, y, "o", color=ts.SCOPE, ms=5, mec="white", mew=0.8, zorder=4)
    # value column in the right margin
    for yi, v, l, h in zip(y, vals, lo, hi):
        ax.annotate(f"{v:.3f} [{l:.3f}, {h:.3f}]", xy=(1.0, yi),
                    xycoords=("axes fraction", "data"), xytext=(6, 0),
                    textcoords="offset points", va="center", ha="left",
                    fontsize=ts.FS_SMALL, color=ts.INK)
    ax.set_yticks(y)
    ax.set_yticklabels([labels[k] for k in order])
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_ylim(len(order) - 0.5, -0.6)
    ax.set_xlim(0, 1.0)
    ax.set_xlabel("Precision (95% bootstrap interval)")
    ts.save(fig, OUT / "07_ablation.pdf")


# ---------------------------------------------------------------------------
# 08 coverage vs verifiability
# ---------------------------------------------------------------------------

# label placement per (model, condition): (dx, dy) offset in points, ha.
# Points that share a label (claude, both prompts) are labelled once.
_LBL08 = {
    ("openai/gpt-4o-mini", "neutral"): (6, 0, "left"),
    ("openai/gpt-4o", "neutral"): (6, 0, "left"),
    ("deepseek/deepseek-chat", "defensive"): (6, 0, "left"),
    ("google/gemini-2.5-flash", "defensive"): (0, 7, "center"),
    ("google/gemini-2.5-flash", "neutral"): (-6, 0, "right"),
    ("deepseek/deepseek-chat", "neutral"): (-6, -12, "right"),
}
_LEADER08 = {("deepseek/deepseek-chat", "neutral")}


def fig08_coverage_verifiability() -> None:
    st = _load(STATS)
    pts = []          # (model, cond, x, y)
    for cond in PROMPT:
        cov = st["relevance"][cond]["coverage"]
        for m in LLM_ORDER:
            c = cov["llm:" + m]
            if not c["lenient"]["names"]:
                continue
            pts.append((m, cond, c["answered"], 100 - c["lenient"]["share_pct"]["verified"]))
    nonllm = []
    for key, lab in (("scope", "SCOPE"),) + tuple(("baseline:" + b, lab) for b, lab, _ in BASELINES):
        c = st["relevance"]["defensive"]["coverage"][key]
        nonllm.append((lab, c["answered"], 100 - c["lenient"]["share_pct"]["verified"]))
    DUMP["08_coverage_verifiability"] = {
        "llm": {f"{SHORT[m]} ({cond})": [x, round(yv, 4)] for m, cond, x, yv in pts},
        "non_llm": {lab: [x, round(yv, 4)] for lab, x, yv in nonllm}}
    # the three non-LLM systems must coincide to be drawn as one marker
    assert len({(x, yv) for _, x, yv in nonllm}) == 1, nonllm

    fig, ax = plt.subplots(figsize=(ts.FULL_W, 3.05), layout="constrained")
    ts.guides(ax, "y")
    for m, cond, x, yv in pts:
        mk, col, _ = PROMPT[cond]
        ax.plot(x, yv, ls="none", marker=mk, color=col, ms=5.5, mec="white", mew=0.6, zorder=3)
    gx, gy = nonllm[0][1], nonllm[0][2]
    ax.plot(gx, gy, "o", color=ts.SCOPE, ms=6.5, mec="white", mew=0.8, zorder=4)

    def lab(text, xy, dx, dy, ha, leader=False):
        ax.annotate(text, xy=xy, xytext=(dx, dy), textcoords="offset points", ha=ha,
                    va="center", fontsize=ts.FS_SMALL, color=ts.INK, annotation_clip=False,
                    arrowprops=(dict(arrowstyle="-", color=ts.SOFT, lw=0.5,
                                     shrinkA=1, shrinkB=3) if leader else None))

    by = {(m, c): (x, yv) for m, c, x, yv in pts}
    for (m, c), (dx, dy, ha) in _LBL08.items():
        if (m, c) in by:
            lab(SHORT[m], by[(m, c)], dx, dy, ha, leader=(m, c) in _LEADER08)
    # right-hand label column for the points at x = 25-26
    xr = 26
    llama = [by[k] for k in (("meta-llama/llama-3.3-70b-instruct", "defensive"),
                             ("meta-llama/llama-3.3-70b-instruct", "neutral")) if k in by]
    if llama:
        lab("llama-3.3-70b", (xr, np.mean([p[1] for p in llama])), 9, 0, "left")
    claude = [by[k] for k in (("anthropic/claude-sonnet-4.5", "defensive"),
                              ("anthropic/claude-sonnet-4.5", "neutral")) if k in by]
    if claude:
        lab("claude-sonnet-4.5", (xr, np.mean([p[1] for p in claude])), 9, 0, "left")
    lab("SCOPE, B-text, B-text+kw", (gx, gy), 9, 0, "left")

    ax.set_xlim(-0.5, 26.8)
    ax.set_xticks(range(0, 26, 5))
    ax.set_ylim(-4, 72)
    ax.set_yticks(range(0, 71, 10))
    ax.set_xlabel("Topics answered (of 26)")
    ax.set_ylabel("Unverifiable names (%)")
    _prompt_legend(fig, ax)
    ts.save(fig, OUT / "08_coverage_verifiability.pdf")


# ---------------------------------------------------------------------------
# 09 forest plot
# ---------------------------------------------------------------------------

def fig09_precision_forest() -> None:
    # Strict verification at tau = 0.5: the same rule as the main precision
    # table, so figure and table agree.
    st = _load(STATS)
    key = "strict@0.5"
    nonllm = [("scope", "SCOPE", ts.SCOPE)] + [("baseline:" + b, lab, col) for b, lab, col in BASELINES]
    rows = [lab for _, lab, _ in nonllm] + [SHORT[m] for m in LLM_ORDER]
    DUMP["09_precision_forest"] = {}

    fig, ax = plt.subplots(figsize=(ts.FULL_W, 3.45), layout="constrained")
    ts.guides(ax, "x")
    ref = st["relevance"]["defensive"][key]["systems"]["scope"]["micro"]["point"]
    ax.axvline(ref, color=ts.SCOPE, linestyle=(0, (1, 1.5)), linewidth=ts.LW, zorder=1)

    def draw(p, yi, mk, col, ms=5):
        ax.hlines(yi, p["lo"], p["hi"], color=col, linewidth=1.1, zorder=3, path_effects=HALO)
        ax.vlines([p["lo"], p["hi"]], yi - 0.12, yi + 0.12, color=col, linewidth=1.0, zorder=3)
        ax.plot(p["point"], yi, ls="none", marker=mk, color=col, ms=ms, mec="white", mew=0.7,
                zorder=4)

    # prompt-independent systems: one marker each (identical under both prompts)
    for yi, (s, lab, col) in enumerate(nonllm):
        pd = st["relevance"]["defensive"][key]["systems"][s]["micro"]
        pn = st["relevance"]["neutral"][key]["systems"][s]["micro"]
        assert (pd["point"], pd["lo"], pd["hi"]) == (pn["point"], pn["lo"], pn["hi"]), s
        draw(pd, yi, "s" if s != "scope" else "o", col, ms=5 if s != "scope" else 5.5)
        DUMP["09_precision_forest"][lab] = [pd["point"], pd["lo"], pd["hi"]]
    for i, m in enumerate(LLM_ORDER):
        yi = len(nonllm) + i
        for cond, dy in (("defensive", -0.19), ("neutral", 0.19)):
            mk, col, _ = PROMPT[cond]
            p = st["relevance"][cond][key]["systems"]["llm:" + m]["micro"]
            DUMP["09_precision_forest"][f"{SHORT[m]} ({cond})"] = (
                None if p["point"] is None else [p["point"], p["lo"], p["hi"]])
            if p["point"] is None:
                ax.text(0.012, yi + dy, "no names", va="center", ha="left",
                        fontsize=ts.FS_SMALL, color=ts.MUTED)
                continue
            draw(p, yi + dy, mk, col)
    ax.axhline(len(nonllm) - 0.5, color=ts.GUIDE, linewidth=ts.LW, zorder=0)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(rows)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_ylim(len(rows) - 0.45, -0.6)
    ax.set_xlim(-0.015, 1.015)
    ax.set_xticks(np.arange(0, 1.01, 0.2))
    ax.set_xlabel("Precision (95% bootstrap interval)")
    _prompt_legend(fig, ax)
    ts.save(fig, OUT / "09_precision_forest.pdf")


def main(argv=None) -> None:
    global ART, OUT, STATS
    ap = argparse.ArgumentParser()
    root = ts.THESIS
    ap.add_argument("--art", default=str(root / "artefacts"))
    ap.add_argument("--out", default=str(root / "figures" / "05_Evaluation"))
    ap.add_argument("--stats", default="ch5_statistics_20261011.json",
                    help="statistics artefact file name inside --art (final adjudication)")
    ap.add_argument("--dump", default=None, help="write the plotted values to this JSON file")
    args = ap.parse_args(argv)
    ART, OUT, STATS = Path(args.art), Path(args.out), args.stats
    print("statistics source:", ART / STATS)
    ts.apply()
    for f in (fig07_ablation, fig08_coverage_verifiability, fig09_precision_forest):
        print(f.__name__)
        f()
    if args.dump:
        Path(args.dump).write_text(json.dumps(DUMP, indent=1))


if __name__ == "__main__":
    main()
