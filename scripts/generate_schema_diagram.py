#!/usr/bin/env python3
"""
SCOPE Schema Diagram — Figure Generation
=========================================
Generates the entity-relationship diagram for the SCOPE knowledge graph schema.

Output written to:
  master-thesis-dissertation/figures/03_SCOPE/03_schema_diagram.{pdf,png}

Usage:
    python scripts/generate_schema_diagram.py
"""

from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch

_REPO = Path(__file__).resolve().parents[2]
_FIGURES = _REPO / "master-thesis-dissertation" / "figures" / "03_SCOPE"
_FIGURES.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Colour palette (consistent with thesis figures)
# ---------------------------------------------------------------------------

NODE_BG    = "#EFF6FF"
NODE_BD    = "#3B5998"
DERIV_BG   = "#F5F3FF"
DERIV_BD   = "#7C3AED"
SOLID_CLR  = "#1F2937"
DASHED_CLR = "#7C3AED"
ATTR_CLR   = "#4B5563"

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.size":   10,
})

# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def _box_edge(cx, cy, w, h, tx, ty):
    """Return the point on the rectangle boundary closest to (tx, ty)."""
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (w / 2) / abs(dx) if dx != 0 else float("inf")
    sy = (h / 2) / abs(dy) if dy != 0 else float("inf")
    s  = min(sx, sy)
    return cx + dx * s, cy + dy * s


# ---------------------------------------------------------------------------
# Drawing primitives
# ---------------------------------------------------------------------------


def draw_entity(ax, cx, cy, name, attrs, w=2.4, h=1.55, derived=False):
    bg = DERIV_BG if derived else NODE_BG
    bd = DERIV_BD if derived else NODE_BD
    hdr_h = 0.44

    ax.add_patch(FancyBboxPatch(
        (cx - w / 2, cy - h / 2), w, h,
        boxstyle="round,pad=0.07",
        facecolor=bg, edgecolor=bd, linewidth=1.8, zorder=3,
    ))
    ax.add_patch(FancyBboxPatch(
        (cx - w / 2 + 0.02, cy + h / 2 - hdr_h), w - 0.04, hdr_h - 0.02,
        boxstyle="round,pad=0.04",
        facecolor=bd, edgecolor="none", zorder=4,
    ))
    ax.text(cx, cy + h / 2 - hdr_h / 2, name,
            ha="center", va="center", fontsize=9,
            fontweight="bold", color="white", zorder=5)
    for i, attr in enumerate(attrs):
        ax.text(cx, cy + h / 2 - hdr_h - 0.22 - i * 0.28, attr,
                ha="center", va="center",
                fontsize=7.5, color=ATTR_CLR, zorder=5)
    return dict(cx=cx, cy=cy, w=w, h=h)


def draw_edge(ax, b1, b2, label, dashed=False,
              lbl_off=(0, 0.26), conn="arc3,rad=0",
              card1="N", card2="M"):
    cx1, cy1, w1, h1 = b1["cx"], b1["cy"], b1["w"], b1["h"]
    cx2, cy2, w2, h2 = b2["cx"], b2["cy"], b2["w"], b2["h"]

    x1, y1 = _box_edge(cx1, cy1, w1, h1, cx2, cy2)
    x2, y2 = _box_edge(cx2, cy2, w2, h2, cx1, cy1)

    # tiny inset so arrowhead clears the box border
    d = ((cx2 - cx1) ** 2 + (cy2 - cy1) ** 2) ** 0.5
    if d:
        ux, uy = (cx2 - cx1) / d, (cy2 - cy1) / d
        x1 += ux * 0.05; y1 += uy * 0.05
        x2 -= ux * 0.05; y2 -= uy * 0.05

    clr = DASHED_CLR if dashed else SOLID_CLR
    ls  = (0, (5, 4)) if dashed else "solid"

    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="-|>", color=clr, lw=1.5,
                                linestyle=ls, connectionstyle=conn),
                zorder=2)

    mx = (x1 + x2) / 2 + lbl_off[0]
    my = (y1 + y2) / 2 + lbl_off[1]
    ax.text(mx, my, label, ha="center", va="center",
            fontsize=7.5, fontweight="bold", color=clr,
            bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.9),
            zorder=7)

    if card1:
        ax.text(x1 + (x2 - x1) * 0.13, y1 + (y2 - y1) * 0.13,
                card1, fontsize=7, color=clr,
                ha="center", va="center", zorder=7)
    if card2:
        ax.text(x1 + (x2 - x1) * 0.87, y1 + (y2 - y1) * 0.87,
                card2, fontsize=7, color=clr,
                ha="center", va="center", zorder=7)


def draw_self_loop(ax, box, label, side="right", dashed=False):
    cx, cy, w, h = box["cx"], box["cy"], box["w"], box["h"]
    clr = DASHED_CLR if dashed else SOLID_CLR
    ls  = (0, (5, 4)) if dashed else "solid"

    if side == "right":
        xe = cx + w / 2
        ax.annotate("", xy=(xe, cy + 0.28), xytext=(xe, cy - 0.28),
                    arrowprops=dict(arrowstyle="-|>", color=clr, lw=1.5,
                                    linestyle=ls,
                                    connectionstyle="arc3,rad=-1.4"),
                    zorder=2)
        ax.text(xe + 1.05, cy, label, ha="center", va="center",
                fontsize=7.5, fontweight="bold", color=clr,
                bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.9),
                zorder=7)
    elif side == "top":
        yt = cy + h / 2
        ax.annotate("", xy=(cx + 0.28, yt), xytext=(cx - 0.28, yt),
                    arrowprops=dict(arrowstyle="-|>", color=clr, lw=1.5,
                                    linestyle=ls,
                                    connectionstyle="arc3,rad=1.4"),
                    zorder=2)
        ax.text(cx, yt + 0.82, label, ha="center", va="center",
                fontsize=7.5, fontweight="bold", color=clr,
                bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.9),
                zorder=7)


# ---------------------------------------------------------------------------
# Figure
# ---------------------------------------------------------------------------


def fig_schema():
    """Schema of the deployed graph (Neo4j build of the March Moderate run).

    Node and relationship names and counts are the live values returned by
    db.labels()/db.relationshipTypes(); the 14 TISS organisational-unit labels
    are drawn as one box.
    """
    fig, ax = plt.subplots(figsize=(15, 10))
    ax.set_xlim(0, 15.2)
    ax.set_ylim(-0.9, 10.4)
    ax.axis("off")

    B = {}
    B["Keyword"] = draw_entity(ax, 2.0, 8.6, "Keyword", ["keyword", "114,642 nodes"], w=2.4, h=1.2)
    B["Publication"] = draw_entity(ax, 6.6, 8.6, "Publication", ["id (DOI / repository id)", "title, year", "24,289 nodes"], w=2.8, h=1.5)
    B["Patent"] = draw_entity(ax, 11.2, 8.6, "Patent", ["id, title", "year_application", "206 nodes"], w=2.6, h=1.5)
    B["Project"] = draw_entity(ax, 2.0, 5.5, "Project", ["id, title", "start/end year", "10,230 nodes"], w=2.4, h=1.5)
    B["Person"] = draw_entity(ax, 6.6, 5.5, "Person", ["uid, name, orcid", "merge_method, sources", "64,386 nodes"], w=2.8, h=1.5)
    B["Affiliation"] = draw_entity(ax, 11.2, 5.5, "Affiliation", ["id, name", "20,847 nodes"], w=2.6, h=1.2)
    B["Country"] = draw_entity(ax, 14.1, 5.5, "Country", ["148 nodes"], w=1.8, h=1.0)
    B["AQP"] = draw_entity(ax, 2.0, 2.3, "AcademicQualif.Profile", ["532 nodes"], w=2.8, h=1.0)
    B["Function"] = draw_entity(ax, 6.6, 2.3, "Function", ["role in a unit", "2,752 nodes"], w=2.4, h=1.2)
    B["OrgUnit"] = draw_entity(ax, 11.2, 2.3, "TISS unit (14 labels)", ["Faculty, Institute, ...", "674 nodes"], w=2.9, h=1.2)

    draw_edge(ax, B["Person"], B["Publication"], "AUTHORED (931,505)", lbl_off=(0.0, 0.0))
    draw_edge(ax, B["Publication"], B["Keyword"], "PUBLICATION_HAS_KEYWORD (285,967)", lbl_off=(0.0, 0.30))
    draw_edge(ax, B["Project"], B["Keyword"], "PROJECT_HAS_KEYWORD (4,343)", lbl_off=(0.0, 0.0))
    draw_edge(ax, B["Person"], B["Project"], "PARTICIPATED_IN (9,913)", lbl_off=(0.0, 0.30))
    draw_edge(ax, B["Person"], B["Keyword"], "RESEARCH_PROFILE (5,435)", lbl_off=(0.2, -0.25))
    draw_edge(ax, B["Person"], B["Patent"], "INVENTED (114)", lbl_off=(0.25, -0.25))
    draw_edge(ax, B["Person"], B["Affiliation"], "AFFILIATED_WITH (64,693)", lbl_off=(0.0, 0.30))
    yt = B["Affiliation"]["cy"] + B["Affiliation"]["h"] / 2
    ax.annotate("", xy=(11.2 - 0.7, yt + 0.02), xytext=(11.2 + 0.7, yt + 0.02),
                arrowprops=dict(arrowstyle="-|>", color=SOLID_CLR, lw=1.5,
                                connectionstyle="arc3,rad=0.9"), zorder=2)
    ax.text(11.2, yt + 0.85, "PARENT_OF (11,166)", ha="center", va="center",
            fontsize=7.5, fontweight="bold", color=SOLID_CLR,
            bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.9), zorder=7)
    draw_edge(ax, B["Affiliation"], B["Country"], "LOCATED_IN\n(9,609)", lbl_off=(0.0, 0.85), card1="N", card2="1")
    draw_edge(ax, B["Function"], B["Person"], "ROLE (11,292)", lbl_off=(0.75, 0.0))
    draw_edge(ax, B["OrgUnit"], B["Function"], "DELEGATION (2,752)", lbl_off=(0.0, 0.30), card1="1", card2="N")
    draw_edge(ax, B["Person"], B["AQP"], "HAS_ACADEMIC_PROFILE (493)", lbl_off=(-0.6, 0.15))
    draw_edge(ax, B["AQP"], B["OrgUnit"], "BELONGS_TO (532)", conn="arc3,rad=0.42",
              lbl_off=(0.0, -1.45), card1="N", card2="1")
    ax.text(14.35, 2.3,
            "unit hierarchy:\nRESEARCH (52)\nBRANCH (323)\nCOMPONENT (149)\nSUPPORT (253)\n"
            "SUPPORT_BRANCH (19)\nDEANERY (8)",
            ha="center", va="center", fontsize=7.5, fontweight="bold", color=SOLID_CLR,
            bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#D1D5DB"), zorder=7)
    xe = B["OrgUnit"]["cx"] + B["OrgUnit"]["w"] / 2
    ax.annotate("", xy=(xe + 0.02, 2.0), xytext=(xe + 0.02, 2.6),
                arrowprops=dict(arrowstyle="-|>", color=SOLID_CLR, lw=1.5,
                                connectionstyle="arc3,rad=-1.2"), zorder=2)

    ax.text(7.6, -0.75,
            "Live graph: 238,706 nodes, 1,338,618 relationships, 23 node labels, 19 relationship types. "
            "Provenance properties (source, file) omitted.",
            ha="center", va="bottom", fontsize=8, color="#6B7280", style="italic")

    fig.tight_layout()

    for ext in ("pdf", "png"):
        out = _FIGURES / f"03_schema_diagram.{ext}"
        fig.savefig(out, bbox_inches="tight", dpi=220)
        print(f"  saved {out.name}")
    plt.close(fig)


def main():
    print(f"Writing figure to: {_FIGURES}\n")
    fig_schema()
    print("\nDone.")


if __name__ == "__main__":
    main()
