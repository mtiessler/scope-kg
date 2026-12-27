#!/usr/bin/env python3
"""Build docs/index.html (and, on request, the LaTeX version of the guide).

    python docs/build_docs.py
    python docs/build_docs.py --latex guide.tex --graphics figures/guide
"""
from __future__ import annotations

import argparse
import re
import sys
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from guide_content import SCREENS  # noqa: E402

def ic(name: str) -> str:
    """Inline a Material Symbols icon (docs/icons, Apache 2.0), so the page needs no icon font."""
    svg = (HERE / "icons" / f"{name}.svg").read_text(encoding="utf-8")
    path = svg[svg.index("<path"):svg.index("</svg>")]
    return f'<svg class="ic" viewBox="0 -960 960 960" aria-hidden="true">{path}</svg>'


def icons(text: str) -> str:
    """Replace {{name}} by the icon."""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: ic(m.group(1)), text)


SCREEN_ICON = {"ask": "search", "results": "list_alt", "evidence": "handshake", "patents": "lightbulb", "nomatch": "search_off"}


def images(s: dict) -> list[str]:
    return [f"{s['id']}-1.png", f"{s['id']}-2.png"] if s.get("split") else [f"{s['id']}.png"]


def screen_html(s: dict) -> str:
    pics = "".join(f'<a href="img/{f}"><img loading="lazy" src="img/{f}" alt="{escape(s["caption"])} Numbered elements are explained below."></a>' for f in images(s))
    marks = "".join(f"<li><b>{escape(t)}</b> {escape(d)}</li>" for _, t, d in s["marks"])
    return (f'<section id="{s["id"]}"><h3>{ic(SCREEN_ICON[s["id"]])}{escape(s["title"])}</h3><p>{escape(s["intro"])}</p>'
            f'<figure class="{"pair" if s.get("split") else "one"}">{pics}</figure><ol class="marks">{marks}</ol></section>')


def tex(text: str) -> str:
    for a, b in (("\\", r"\textbackslash{}"), ("&", r"\&"), ("%", r"\%"), ("_", r"\_"), ("#", r"\#")):
        text = text.replace(a, b)
    return text


def latex(graphics: str) -> str:
    out = []
    for s in SCREENS:
        if s.get("split"):
            pics = "\\hfill\n".join(f"    \\begin{{minipage}}[t]{{0.42\\linewidth}}\\vspace{{0pt}}\\includegraphics[width=\\linewidth]{{{graphics}/{f}}}\\end{{minipage}}" for f in images(s))
        else:
            pics = f"    \\includegraphics[width=0.88\\linewidth]{{{graphics}/{images(s)[0]}}}"
        items = "\n".join(f"    \\item \\textbf{{{tex(t)}.}} {tex(d)}" for _, t, d in s["marks"])
        out.append(f"""\\section{{{tex(s['title'])}}}
\\label{{app:guide-{s['id']}}}

{tex(s['intro'])} The numbers refer to Figure~\\ref{{fig:guide-{s['id']}}}.

\\begin{{enumerate}}
\\setlength{{\\itemsep}}{{2pt}}\\setlength{{\\parskip}}{{0pt}}
{items}
\\end{{enumerate}}

\\begin{{figure}}[htbp]
    \\centering
{pics}
    \\caption{{{tex(s['caption'])} Synthetic data; all names are invented.}}
    \\label{{fig:guide-{s['id']}}}
\\end{{figure}}
""")
    return "\n".join(out)


CSS = """
:root{color-scheme:light dark;--bg:light-dark(#fdfdfe,#0f1215);--soft:light-dark(#e3eef5,#16293a);--ink:light-dark(#12161b,#e8ecf0);--dim:light-dark(#3c444e,#bec6cf);--line:light-dark(#d9dde2,#2c333b);--blue:light-dark(#0b5a8a,#6fb2dc);--deep:light-dark(#0b3f61,#0b2436);--mark:light-dark(#c2410c,#c2410c);--code:light-dark(#eceef1,#1e242a)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}html{scroll-padding-top:64px}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.6 'IBM Plex Sans',system-ui,sans-serif;overflow-x:clip}
.wrap{max-width:1160px;margin:auto;padding-inline:max(16px,4vw)}
h1,h2,h3{line-height:1.12;text-wrap:balance}h1{font-size:clamp(34px,5vw,52px);margin:0 0 18px}h2{font-size:clamp(27px,3.4vw,36px);margin:72px 0 14px}h3{font-size:22px;margin:48px 0 8px}
p,li{max-width:68ch}a{color:var(--blue)}:focus-visible{outline:3px solid var(--mark);outline-offset:3px}
img{max-width:100%;height:auto;display:block}
.ic{width:1.25em;height:1.25em;fill:currentColor;flex:none;vertical-align:-.27em;margin-right:.45em}h2 .ic,h3 .ic{fill:var(--blue)}
pre{overflow-x:auto;background:var(--code);padding:16px 18px;border-radius:6px;font:15px/1.6 'IBM Plex Mono',monospace}code{font-family:'IBM Plex Mono',monospace;font-size:.92em;overflow-wrap:anywhere}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
"""

TOP = """
<style>.top{background:var(--deep);color:#f4f8fb;padding-block:clamp(36px,6vw,72px) 0}.top p{color:#d5e3ec;font-size:19px;max-width:60ch;margin:0 0 26px}.top a.go{display:inline-block;background:#f4f8fb;color:#0b3f61;padding:12px 20px;border-radius:6px;font-weight:600;text-decoration:none;margin:0 10px 30px 0}.top a.alt{background:none;color:#f4f8fb;box-shadow:inset 0 0 0 2px #7fa9c4}.top figure{margin:0;height:clamp(230px,40vw,470px);overflow:hidden;border-radius:10px 10px 0 0}
nav{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);z-index:2}nav div{display:flex;gap:26px;overflow-x:auto;padding-block:13px}nav a{flex:none;text-decoration:none;font-weight:500;font-size:16px}</style>
<header class="top"><div class="wrap"><h1>SCOPE finds experts and shows its evidence</h1>
<p>SCOPE links a university's publications, projects, patents and staff records in one knowledge graph. It answers three kinds of question and shows the documents behind every answer.</p>
<a class="go" href="demo/index.html">{{play_circle}}Try it in your browser</a><a class="go alt" href="#guide">{{menu_book}}Learn the interface</a>
<figure><img src="img/results.png" alt="Result page of SCOPE with ten numbered elements"></figure></div></header>
<nav aria-label="Sections"><div class="wrap"><a href="#start">{{play_circle}}Try it</a><a href="#guide">{{menu_book}}User guide</a><a href="#works">{{account_tree}}How it works</a><a href="#results">{{bar_chart}}Reproduce the results</a><a href="#own">{{folder_open}}Use your own data</a><a href="#limits">{{shield}}Limits</a></div></nav>
"""

BODY = """
<style>.ask{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:28px 44px;margin:48px 0 0;padding:0;list-style:none}.ask .ic{display:block;width:44px;height:44px;margin:0 0 10px;fill:var(--blue)}.ask b{display:block;font-size:21px;line-height:1.25;margin-bottom:6px}</style>
<ul class="ask"><li>{{person_search}}<b>Who works on this topic?</b>Expert finding ranks people by their matching publications and projects.</li><li>{{handshake}}<b>Who could work together for the first time?</b>Latent collaboration pairs experts who have no joint publication in the graph.</li><li>{{lightbulb}}<b>Which publication came before a patent?</b>Technology transfer links both through a person who is author and inventor.</li></ul>
<h2 id="start">{{play_circle}}Try it without installing anything</h2>
<p>The <a href="demo/index.html">browser demo</a> runs the real interface and the real query code inside the page, on an invented university. Nothing is sent to a server. The first visit loads up to 15 MB and takes a few seconds.</p>
<h3>{{terminal}}Run it on your computer</h3>
<p>The local demo needs Python 3.10 or newer and Node 20 or newer. It needs no database, no API key and no real data. A generator invents a small university with 260 people, 1,100 publications, 220 projects and 40 patents. The person-resolution funnel and the query system then run on it unchanged.</p>
<pre>git clone https://github.com/mtiessler/scope-kg && cd scope-kg
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-demo.txt
python demo/run.py --serve</pre>
<pre>cd scope-kg/frontend && npm ci
VITE_INSTITUTION="Example University" npm run dev</pre>
<p>Then open <code>http://localhost:3000</code>. Every person and title in the demo and in the screenshots below is invented.</p>
<h2 id="guide">{{menu_book}}User guide</h2>
<p>The numbers in each picture match the list under it. Click a picture to see it in full size.</p>
<style>figure.one,figure.pair{margin:22px 0;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:#f4f5f6}figure.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:8px;padding:8px;align-items:start}
.marks{list-style:none;counter-reset:m;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr));gap:18px 40px}.marks li{counter-increment:m;position:relative;padding-left:44px;font-size:16px;line-height:1.5}.marks li::before{content:counter(m);position:absolute;left:0;top:0;width:30px;height:30px;border-radius:50%;background:var(--mark);color:#fff;font-weight:700;display:grid;place-items:center}.marks b{display:block}</style>
"""

REST = """
<h2 id="works">{{account_tree}}How it works</h2>
<p>Two programs share one graph. The first builds it, the second answers questions from it.</p>
<style>.steps{list-style:none;padding:0;margin:26px 0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:4px}.steps li{background:var(--soft);padding:18px 18px 22px;font-size:16px;line-height:1.5}.steps .ic{display:block;width:34px;height:34px;margin:0 0 10px;fill:var(--blue)}.steps b{display:block;font-size:18px;margin-bottom:6px}</style>
<ol class="steps"><li>{{download}}<b>Collect</b>Publications, projects, patents, units and people arrive as CSV files from several systems.</li><li>{{merge}}<b>Merge people</b>The funnel joins records of the same person by ORCID, then e-mail, then name. Every merge keeps its method, so it can be reviewed.</li><li>{{database}}<b>Load</b>Nodes and relationships go into Neo4j with their source file.</li><li>{{search}}<b>Match</b>A topic is compared with the graph's keywords. Full-text search is only the marked fallback.</li><li>{{fact_check}}<b>Check</b>Co-authorship and the order of years are tested before an answer is returned.</li><li>{{description}}<b>Explain</b>Each answer carries its documents, paths, sources and the conditions checked.</li></ol>
<p>No language model takes part in answering. The code is in <code>merging/</code> (funnel), <code>neo4jImporter/</code> (import), <code>api/</code> (queries), <code>reasoning/</code> (reference rules) and <code>frontend/</code>.</p>
<h2 id="results">{{bar_chart}}Reproduce the results of the thesis</h2>
<p>The evaluation compared SCOPE with two BM25 baselines and with language models on 26 topics. The folder <code>results/</code> holds the counts per topic, without names. One command recomputes every precision, interval and corrected comparison and checks it against the published value.</p>
<pre>python results/recompute.py
928 values checked, 0 differences</pre>
<style>.bars{margin:26px 0;display:grid;grid-template-columns:auto minmax(0,1fr);gap:9px 16px;align-items:center;font-size:16px}.bars i{display:block;height:26px;background:var(--line);position:relative}.bars i.s{background:var(--blue)}.bars span{position:absolute;left:calc(100% + 9px);top:0;line-height:26px;font-style:normal;font-weight:600}.bars div{padding-right:58px}@media(max-width:600px){.bars{grid-template-columns:minmax(0,1fr);gap:4px}.bars div{margin-bottom:10px}}</style>
<div class="bars" role="img" aria-label="Precision at ten names: SCOPE + Sonnet 4.5 0.722, SCOPE + Llama 3.1 8B 0.713, SCOPE alone 0.647, BM25 on text and keywords 0.639, BM25 on text 0.588, GPT-4o mini alone 0.526, Sonnet 4.5 alone 0.476.">%BARS%</div>
<p>Share of returned names that a model judge rated relevant, out of up to ten names per topic. "SCOPE + model" means that the language model reads documents from SCOPE's graph before it answers. This raises Sonnet 4.5 from 0.476 to 0.722, and Llama 3.1 8B, a small open model on a laptop, reaches 0.713. SCOPE itself needs no language model and is the only system here that checks conditions and shows its evidence. The differences between SCOPE and the four systems with access to the documents are not statistically detectable after correction. * GPT-4o mini gave checkable names on only 7 of the 26 topics. No human has validated the judge.</p>
<p>Two parts cannot be reproduced from this repository: building the real graph, which needs data that is not public, and the response times, which depend on the machine. <code>documentation/REPRODUCING_THESIS.md</code> lists the script behind every reported number.</p>
<h2 id="own">{{folder_open}}Use your own data</h2>
<p><code>demo/generate_university.py</code> writes the exact input format, so its output is the reference for your exports. Put your files in <code>data/raw/</code> in the same layout and set your institution:</p>
<pre>export SCOPE_ROOT_AFFILIATION_ID=60000000   # your Scopus affiliation
export SCOPE_EMAIL_DOMAIN=example.edu
python -m merging.rebuild_org_sch_from_subdirs
python -m merging.main --mode moderate</pre>
<p>Choose <code>conservative</code> for the fewest name-based merges and <code>aggressive</code> to accept similar names as well. <code>DEPLOYMENT.md</code> describes the full installation with Neo4j and OpenSearch in Docker.</p>
<h2 id="limits">{{shield}}Limits and data protection</h2>
<ul class="lim"><li>{{leaderboard}}SCOPE describes what the data records. It does not measure how good a researcher is, and it must not be used alone for decisions about people.</li><li>{{format_list_numbered}}A rank counts matching documents. Large co-author lists and duplicate records affect it.</li><li>{{manage_search}}"Never published together" means that no joint publication is in the graph.</li><li>{{link}}A patent link shows a shared person and the order of years, not a transfer of knowledge.</li><li>{{privacy_tip}}Staff and publication records are personal data. Clarify the legal basis with your data protection officer before you load real records.</li></ul>
<style>.lim{list-style:none;padding:0}.lim li{position:relative;padding-left:40px;margin:14px 0}.lim .ic{position:absolute;left:0;top:.1em;width:26px;height:26px;fill:var(--blue)}</style>
<style>footer{margin-top:80px;background:var(--deep);color:#d5e3ec;padding-block:30px}footer p{margin:4px 0;font-size:15px}footer a{color:#fff}</style>
"""

BARS = [("SCOPE + Sonnet 4.5", .722, "s"), ("SCOPE + Llama 3.1 8B", .713, "s"), ("SCOPE alone", .647, "s"), ("BM25, text and keywords", .639, ""), ("BM25, text", .588, ""), ("GPT-4o mini alone*", .526, ""), ("Sonnet 4.5 alone", .476, "")]


def html() -> str:
    bars = "".join(f'<b>{n}</b><div><i class="{c}" style="width:{v * 100:.1f}%"><span>{v:.3f}</span></i></div>' for n, v, c in BARS)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>SCOPE documentation</title>
<meta name="claude:search" content="Documentation of SCOPE, an open-source expert-finding system over a university knowledge graph. It has a user guide with numbered screenshots, setup steps for a demo with invented data, an explanation of how the system works and a command that reproduces the evaluation results. Blue header with an annotated screenshot.">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="User guide and documentation of SCOPE, evidence-backed expert finding over an institutional knowledge graph.">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap">
<style>{CSS}</style></head><body>{icons(TOP)}<main class="wrap">{icons(BODY)}{''.join(screen_html(s) for s in SCREENS)}{icons(REST).replace('%BARS%', bars)}</main>
<footer><div class="wrap"><p>{ic("school")}SCOPE was developed for the master's thesis of Max Tiessler at TU Wien. It is not an official TU Wien service.</p><p>{ic("code")}Code under the Apache License 2.0. The repository contains no institutional data. Icons: Material Symbols by Google, Apache License 2.0.</p></div></footer></body></html>
"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--latex", type=Path)
    ap.add_argument("--graphics", default="figures/guide")
    args = ap.parse_args()
    (HERE / "index.html").write_text(html(), encoding="utf-8")
    if args.latex:
        args.latex.write_text(latex(args.graphics), encoding="utf-8")
