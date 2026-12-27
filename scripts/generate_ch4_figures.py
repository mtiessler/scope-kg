#!/usr/bin/env python3
"""
Chapter 4 Architecture — Figure Generation

Clean thesis-quality pipeline diagram.
Output:
  master-thesis-dissertation/figures/04_Architecture/01_pipeline_architecture.{pdf,png}
"""

from __future__ import annotations
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch

_REPO    = Path(__file__).resolve().parents[2]
_FIGURES = _REPO / "master-thesis-dissertation" / "figures" / "04_Architecture"
_FIGURES.mkdir(parents=True, exist_ok=True)

CF = "#4F46E5"   # frontend  (indigo)
CB = "#0891B2"   # backend   (cyan)
CN = "#16A34A"   # neo4j     (green)
CS = "#EA580C"   # opensearch(orange)
CE = "#7C3AED"   # engine    (purple)
CG = "#64748B"   # neutral

plt.rcParams.update({"font.family": "sans-serif"})


def rbox(ax, cx, cy, w, h, fc, t1, t2=None, fs=10):
    ax.add_patch(FancyBboxPatch(
        (cx-w/2, cy-h/2), w, h,
        boxstyle="round,pad=0.03",
        facecolor=fc, edgecolor="white", linewidth=2.2, zorder=3))
    if t2:
        ax.text(cx, cy+h*0.15, t1, ha="center", va="center",
                fontsize=fs, fontweight="bold", color="white", zorder=4)
        ax.text(cx, cy-h*0.20, t2, ha="center", va="center",
                fontsize=fs-1.5, color="white", alpha=0.88, style="italic", zorder=4)
    else:
        ax.text(cx, cy, t1, ha="center", va="center",
                fontsize=fs, fontweight="bold", color="white", zorder=4)


def side_chip(ax, cx, cy, label, fc, ec):
    w, h = 1.40, 0.44
    ax.add_patch(FancyBboxPatch(
        (cx-w/2, cy-h/2), w, h,
        boxstyle="round,pad=0.025",
        facecolor=fc, edgecolor=ec, linewidth=1.2, zorder=3))
    ax.text(cx, cy, label, ha="center", va="center",
            fontsize=7.5, fontweight="bold", color=ec, zorder=4)


def down_arrow(ax, cx, y1, y2):
    ax.annotate("", xy=(cx, y2), xytext=(cx, y1),
                arrowprops=dict(arrowstyle="-|>", color=CG, lw=1.8,
                                connectionstyle="arc3,rad=0.0"), zorder=2)


def side_arrow(ax, x1, x2, y, color, dashed=False):
    ax.annotate("", xy=(x2, y), xytext=(x1, y),
                arrowprops=dict(arrowstyle="-|>", color=color, lw=1.3,
                                linestyle="dashed" if dashed else "solid",
                                connectionstyle="arc3,rad=0.0"), zorder=2)


def build():
    # ── canvas ──────────────────────────────────────────────────────────
    FW, FH = 11, 9
    fig, ax = plt.subplots(figsize=(FW, FH))
    ax.set_xlim(0, FW)
    ax.set_ylim(0, FH)
    ax.axis("off")

    # ── layout constants ────────────────────────────────────────────────
    CX  = 5.5    # centre x of main pipeline column
    BW  = 5.4    # main box width
    BH  = 0.74   # main box height
    RX  = 9.2    # right column x (data stores)
    RW  = 1.50   # right chip width

    # stage y-centres (top → bottom)
    Y = [7.90, 6.52, 5.14, 3.76, 2.38]

    # ── stage bands & number badges ─────────────────────────────────────
    stage_meta = [
        ("Structured Query Input",     CF),
        ("Scope Resolution",           CB),
        ("Template-Specific Execution",CB),
        ("Fallback Rule Evaluation",   CE),
        ("Response Assembly & Display",CB),
    ]
    for i, (yc, (title, bc)) in enumerate(zip(Y, stage_meta)):
        # band
        ax.add_patch(FancyBboxPatch(
            (0.30, yc-0.56), FW-0.60, 1.12,
            boxstyle="round,pad=0.04",
            facecolor="#F8FAFC", edgecolor="#E2E8F0",
            linewidth=0.7, zorder=0))
        # number badge
        ax.add_patch(FancyBboxPatch(
            (0.34, yc-0.26), 0.52, 0.52,
            boxstyle="round,pad=0.02",
            facecolor=bc, edgecolor="white", linewidth=0, zorder=1))
        ax.text(0.60, yc, str(i+1), ha="center", va="center",
                fontsize=11, fontweight="bold", color="white", zorder=2)
        # title
        ax.text(1.04, yc, title, ha="left", va="center",
                fontsize=7.5, fontweight="bold", color="#1E3A5F", zorder=2)

    # ── Stage 1: React Frontend ──────────────────────────────────────────
    rbox(ax, CX, Y[0], BW, BH, CF, "React Frontend",
         "template selector  ·  topic field  ·  org-unit hierarchical selector")

    # ── 1 → 2 ────────────────────────────────────────────────────────────
    down_arrow(ax, CX, Y[0]-BH/2, Y[1]+BH/2)

    # ── Stage 2: Scope Resolution ─────────────────────────────────────────
    rbox(ax, CX, Y[1], BW, BH, CB, "FastAPI Backend — Scope Resolution",
         "resolves org unit  in Neo4j  ·  normalises topic string for Keyword matching")
    side_chip(ax, RX, Y[1], "Neo4j\norg hierarchy", "#F0FDF4", CN)
    side_arrow(ax, CX+BW/2, RX-RW/2, Y[1], CN)
    side_arrow(ax, RX-RW/2, CX+BW/2, Y[1]-0.16, CN, dashed=True)

    # ── 2 → 3 ────────────────────────────────────────────────────────────
    down_arrow(ax, CX, Y[1]-BH/2, Y[2]+BH/2)

    # ── Stage 3: Template-Specific Execution ─────────────────────────────
    rbox(ax, CX, Y[2], BW, BH, CB, "FastAPI Backend — Template Execution",
         "KG-grounded via Neo4j Keyword nodes  ·  OpenSearch fallback for retrieval")
    side_chip(ax, RX, Y[2]+0.25, "Neo4j KG\nKeyword nodes", "#F0FDF4", CN)
    side_arrow(ax, CX+BW/2, RX-RW/2, Y[2]+0.25, CN)
    side_chip(ax, RX, Y[2]-0.19, "OpenSearch\nBM25 · vector", "#FFF7ED", CS)
    side_arrow(ax, CX+BW/2, RX-RW/2, Y[2]-0.19, CS, dashed=True)

    # ── 3 → 5 direct (all live templates) ───────────────────────────────
    xb, yb_top, yb_bot, xr = 7.6, Y[2]-0.49, Y[4]+0.49, 10.40
    ax.plot([xb, xb, xr, xr, xb], [Y[2]-BH/2, yb_top, yb_top, yb_bot, yb_bot],
            color=CB, lw=1.8, zorder=2, solid_capstyle="round")
    ax.annotate("", xy=(xb, Y[4]+BH/2), xytext=(xb, yb_bot),
                arrowprops=dict(arrowstyle="-|>", color=CB, lw=1.8), zorder=2)
    ax.text(xr+0.12, (yb_top+yb_bot)/2, "response of the template path", rotation=90,
            ha="left", va="center", fontsize=7.5, color=CB, fontweight="bold")

    # ── 3 → 4 (only if the template path returns no response) ───────────
    ax.annotate("", xy=(CX, Y[3]+BH/2), xytext=(CX, Y[2]-BH/2),
                arrowprops=dict(arrowstyle="-|>", color=CG, lw=1.6, linestyle="dashed"), zorder=2)
    ax.text(CX+0.12, (Y[2]+Y[3])/2, "only if no response", ha="left", va="center",
            fontsize=7.5, color=CG, style="italic")

    # ── Stage 4: Rule-Based Reasoning ────────────────────────────────────
    rbox(ax, CX, Y[3], BW, BH, CE, "Python Rule Engine  (reference implementation)",
         "2-hop Neo4j subgraph as facts  ·  five rules, one pass  ·  derivation trees")
    side_chip(ax, RX, Y[3], "Neo4j KG\nsubgraph", "#F0FDF4", CN)
    side_arrow(ax, CX+BW/2, RX-RW/2, Y[3], CN)

    # ── 4 → 5 ────────────────────────────────────────────────────────────
    ax.annotate("", xy=(CX, Y[4]+BH/2), xytext=(CX, Y[3]-BH/2),
                arrowprops=dict(arrowstyle="-|>", color=CG, lw=1.6, linestyle="dashed"), zorder=2)

    # ── Stage 5: Response Assembly ────────────────────────────────────────
    rbox(ax, CX, Y[4], BW, BH, CB, "Response Assembly & Display",
         "answer facts  ·  derivations & paths  ·  source domains  ·  negative constraint checks")

    # output chips row below stage 5
    yc5 = Y[4] - BH/2 - 0.55
    down_arrow(ax, CX, Y[4]-BH/2, yc5+0.22)

    chips = [
        ("Answer\nfacts",        2.80),
        ("Derivations\n& paths", 4.60),
        ("Source\ndomains",  6.40),
        ("Neg.\nchecks",         8.20),
    ]
    for lbl, cx_c in chips:
        ax.add_patch(FancyBboxPatch(
            (cx_c-0.76, yc5-0.26), 1.52, 0.52,
            boxstyle="round,pad=0.025",
            facecolor="#F0FDF4", edgecolor=CN, linewidth=1.1, zorder=3))
        ax.text(cx_c, yc5, lbl, ha="center", va="center",
                fontsize=8, fontweight="bold", color="#166534", zorder=4)

    # final display: React frontend renders output
    yfin = yc5 - 0.68
    down_arrow(ax, CX, yc5-0.26, yfin+BH/2-0.08)
    rbox(ax, CX, yfin, BW, BH-0.12, CF, "React Frontend — Display",
         "renders answer list  ·  expandable derivation tree  ·  source-domain list")

    # ── Legend ───────────────────────────────────────────────────────────
    leg = [
        mpatches.Patch(color=CF, label="React Frontend"),
        mpatches.Patch(color=CB, label="FastAPI Backend"),
        mpatches.Patch(color=CN, label="Neo4j"),
        mpatches.Patch(color=CS, label="OpenSearch"),
        mpatches.Patch(color=CE, label="Python Rule Engine"),
    ]
    ax.legend(handles=leg, loc="lower right", fontsize=8,
              framealpha=0.97, edgecolor="#E2E8F0",
              handlelength=0.9, handleheight=0.85,
              bbox_to_anchor=(10.85, 0.70), bbox_transform=ax.transData)


    fig.tight_layout(pad=0.3)
    for ext in ("pdf", "png"):
        out = _FIGURES / f"01_pipeline_architecture.{ext}"
        fig.savefig(out, bbox_inches="tight", dpi=220)
        print(f"  saved {out.name}")
    plt.close(fig)


if __name__ == "__main__":
    print(f"Writing to: {_FIGURES}")
    build()
    print("Done.")
