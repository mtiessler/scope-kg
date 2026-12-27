"""Shared style for the thesis data charts (Chapters 3 and 5).

The charts follow the diagram design system in
master-thesis-dissertation/notes/FIGURES.md: white paper, ink #1f2430,
muted #4a5568, soft #5c6675, TU Wien blue #006699 as the SCOPE colour,
Latin Modern Sans, 0.75 pt hairlines.

Every chart is drawn at its final printed width (the thesis \\linewidth is
418.25 pt), so a font size here is the printed size: axis labels and ticks
8 pt, direct labels and annotations 7.5 pt (never below 7 pt).

Fonts: the Latin Modern OTF files (CFF outlines) in
figures/_tools/fonts are converted once to TrueType in a temporary cache,
because matplotlib embeds CFF-flavoured OTF as a mismatched CID font. The
PDFs then embed CID TrueType subsets (pdf.fonttype 42). Latin Modern Math is
the fallback for glyphs the sans face lacks (tau, >=).
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

THESIS = Path(__file__).resolve().parents[2] / "master-thesis-dissertation"
FONT_DIR = Path(os.environ.get("THESIS_FONTS", THESIS / "figures" / "_tools" / "fonts"))

# Printed widths (pt -> in). \linewidth of vutinfth = 418.25 pt.
LINEWIDTH_PT = 418.25
FULL_W = LINEWIDTH_PT / 72.0          # include width=\linewidth
CH3_W = 0.85 * LINEWIDTH_PT / 72.0    # include width=0.85\linewidth

# Text colours (diagram skin)
INK = "#1f2430"
MUTED = "#4a5568"
SOFT = "#5c6675"
GUIDE = "#e3e6ea"     # faint guides only

# System colour map, shared by Ch3 and Ch5 (all >= 3:1 on white; audited with
# .claude/skills/scientific-visualization/scripts/palette_audit.py)
SCOPE = "#006699"     # TU Wien blue: SCOPE, also the ER funnel
SPLINK = "#868C96"    # neutral grey: Splink
BTEXT = "#C2600E"     # B-text
BTEXT_KW = "#71380F"  # B-text+kw
LLM_DEF = "#3A1F66"   # language model, defensive prompt (triangle)
LLM_NEU = "#A085CE"   # language model, neutral prompt (circle)

LW = 0.75             # hairline, = 1px in the diagrams
FS = 8.0              # axis labels, ticks
FS_SMALL = 7.5        # direct labels, annotations

_FACES = ("lmsans10-regular", "lmsans10-bold", "latinmodern-math")


def _otf_to_ttf(src: Path, dst: Path) -> None:
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont, newTable

    font = TTFont(str(src))
    order = font.getGlyphOrder()
    font["loca"] = newTable("loca")
    font["glyf"] = glyf = newTable("glyf")
    glyf.glyphOrder = order
    glyf.glyphs = {}
    gs = font.getGlyphSet()
    for name in order:
        pen = TTGlyphPen(gs)
        gs[name].draw(Cu2QuPen(pen, 1.0, reverse_direction=True))
        glyf[name] = pen.glyph()
    font["head"].glyphDataFormat = 0
    font["maxp"] = maxp = newTable("maxp")
    maxp.tableVersion = 0x00010000
    for k in ("maxZones", "maxTwilightPoints", "maxStorage", "maxFunctionDefs",
              "maxInstructionDefs", "maxStackElements", "maxSizeOfInstructions",
              "maxComponentElements"):
        setattr(maxp, k, 0)
    maxp.maxZones = 1
    post = font["post"]
    post.formatType = 2.0
    post.extraNames = []
    post.mapping = {}
    post.glyphOrder = order
    del font["CFF "]
    if "VORG" in font:
        del font["VORG"]
    font.sfntVersion = "\000\001\000\000"
    font.save(str(dst))


def _register_fonts() -> None:
    cache = Path(tempfile.gettempdir()) / "thesis_chart_fonts"
    cache.mkdir(exist_ok=True)
    for face in _FACES:
        src = FONT_DIR / f"{face}.otf"
        if not src.exists():
            raise SystemExit(f"font not found: {src} (set THESIS_FONTS)")
        tag = hashlib.sha1(src.read_bytes()).hexdigest()[:10]
        dst = cache / f"{face}-{tag}.ttf"
        if not dst.exists():
            _otf_to_ttf(src, dst)
        font_manager.fontManager.addfont(str(dst))


def apply() -> None:
    """Register the fonts and set the shared rcParams."""
    _register_fonts()
    plt.rcParams.update({
        "font.family": ["Latin Modern Sans", "Latin Modern Math"],
        "font.size": FS,
        "axes.titlesize": FS,
        "axes.labelsize": FS,
        "xtick.labelsize": FS,
        "ytick.labelsize": FS,
        "legend.fontsize": FS_SMALL,
        "text.color": INK,
        "axes.labelcolor": INK,
        "axes.edgecolor": MUTED,
        "axes.linewidth": LW,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": False,
        "axes.axisbelow": True,
        "axes.unicode_minus": True,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "xtick.labelcolor": INK,
        "ytick.labelcolor": INK,
        "xtick.major.width": LW,
        "ytick.major.width": LW,
        "xtick.major.size": 3,
        "ytick.major.size": 3,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "lines.linewidth": 1.0,
        "lines.markersize": 4.5,
        "legend.frameon": False,
        "legend.handletextpad": 0.4,
        "legend.borderaxespad": 0.0,
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
        "pdf.fonttype": 42,
        "figure.dpi": 100,
    })


def guides(ax, axis: str = "y") -> None:
    """Faint guides on one axis only, behind the data."""
    ax.grid(axis=axis, color=GUIDE, linewidth=0.5)
    ax.set_axisbelow(True)


def thousands(ax, axis: str = "y") -> None:
    fmt = plt.FuncFormatter(lambda v, _: f"{int(round(v)):,}")
    (ax.yaxis if axis == "y" else ax.xaxis).set_major_formatter(fmt)


def save(fig, path: Path) -> None:
    """Vector PDF at the exact figure size (no tight bbox, so print scale = 1)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, metadata={"CreationDate": None, "Creator": "SCOPE thesis_chart_style"})
    plt.close(fig)
    print(f"  saved {path}")
