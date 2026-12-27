#!/usr/bin/env python3
"""
Retrieval-augmented generation (RAG) baseline for the Chapter 5 evaluation.

WHAT IT TESTS
-------------
The zero-shot language models of RQ1c answer from training data alone.  A RAG
system is the obvious stronger alternative: retrieve institutional documents
first, then let a language model name the experts from them.  This script runs
that design on the same 26-topic suite, unit-free ``expert_finding``, and
judges it exactly like every other arm.

    retrieval   B-text+kw BM25 (``bm25_baseline.bm25_search`` on field
                ``text_kw`` of the full-corpus index ``scope_bm25_docs``),
                depth N = 100 as in the BM25 baselines, of which the top
                ``--context-docs`` (default 30) documents form the context.
    context     per document: type, year, title and the people linked to it
                in Neo4j (AUTHORED | PARTICIPATED_IN, the same links the
                baselines use), names as stored in the graph.  Documents with
                very large collaborations list the first ``--max-people``
                (default 20) names by person id plus "(+n more)".
    generation  one user message (RAG_PROMPT below, written to
                ``rag_prompt_<date>.json``), temperature 0, max_tokens 512,
                k = the number of answers requested from the zero-shot models
                on that topic (k = SCOPE's answer count, at most 10).
    variants    api    OpenRouter, every request with
                       provider = {"zdr": true, "data_collection": "deny"}
                local  Ollama on localhost:11434 (llama3.1:8b), num_ctx 8192

Outputs (``--art``, date stamp ``--date``):
    generate  -> ch5_rag_suite26_<variant>_<date>.json  (responses, contexts,
                 response classes, graph grounding; evaluation-report format,
                 so ``adjudicate_ch5.py`` judges it unchanged; the SCOPE and
                 B-text+kw answers are copied from the stored 2026-10-08
                 evaluation report so the judge sees identical lists)
              -> rag_prompt_<date>.json
              -> rag_response_cache_<date>.json (generation cache, replayed)
    adjudicate: run ``adjudicate_ch5.py --evidence v2 --zdr --seed-cache
                jev_cache_20261011.json --cache jev_cache_rag_<date>.json``
    stats     -> ch5_rag_statistics_<date>.json (ch5_stats.py: paired
                 bootstrap B = 10,000, seed 20261008, Holm)

Usage (from SCOPE/):
    ./.venv/bin/python scripts/rag_baseline.py generate --variant api
    ./.venv/bin/python scripts/rag_baseline.py generate --variant local
    ./.venv/bin/python scripts/adjudicate_ch5.py --evidence v2 --zdr \\
        --seed-cache $ART/jev_cache_20261011.json --cache $ART/jev_cache_rag_20261217.json \\
        --input $ART/ch5_rag_suite26_api_20261217.json \\
        --output $ART/ch5_rag_adjudication_api_20261217.json
    ./.venv/bin/python scripts/rag_baseline.py stats
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bm25_baseline as bm25  # noqa: E402
import ch5_stats as cs  # noqa: E402
from llm_cache import ResponseCache  # noqa: E402
from llm_response_class import classify_llm_response  # noqa: E402

DEFAULT_ART = "../master-thesis-dissertation/artefacts"
DEFAULT_DATE = "20261217"
SRC_EVAL = "ch5_eval_suite26_defensive_20261008.json"
ADJ_DATE = "20261011"
ZDR_PROVIDER = {"zdr": True, "data_collection": "deny"}
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_MODELS = {"api": "anthropic/claude-sonnet-4.5", "local": "llama3.1:8b"}
MAX_TOKENS = 512
OLLAMA_NUM_CTX = 8192

# Neutral expert_finding prompt of the zero-shot comparison (opening lines and
# output instruction unchanged), adapted to RAG: the retrieved documents are
# inserted, the model must use ONLY them, and an empty array is allowed
# because the documents may not identify any expert.
RAG_PROMPT = """\
You are a knowledgeable assistant about TU Wien (Vienna University of Technology) researchers.
A user asks: "{question}"

The following {n} documents (publications and projects) were retrieved from the TU Wien \
research record for this question. Each lists its type, year, title and the people \
recorded for it in that record.

{documents}

Using ONLY the documents above, return ONLY a JSON array of up to {k} researcher full names \
from these documents who are experts on this topic, ranked from most to least expert, \
e.g. ["Greta Halvorsen", "Another Name"].
If the documents do not identify any expert on this topic, return an empty array [].
Do NOT invent names. Do NOT add explanation — JSON array only."""


# ---------------------------------------------------------------------------
# Context construction
# ---------------------------------------------------------------------------

def fetch_doc_meta(session, doc_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    rows = session.run(
        """
        MATCH (d) WHERE d.id IN $ids AND (d:Publication OR d:Project)
        RETURN d.id AS doc_id,
               CASE WHEN d:Publication THEN 'publication' ELSE 'project' END AS type,
               coalesce(d.title, d.title_en, d.title_original) AS title,
               d.year AS year, d.start_year AS start_year, d.end_year AS end_year
        """, ids=doc_ids)
    out = {}
    for r in rows:
        if r["type"] == "publication":
            year = str(r["year"]).strip() if r["year"] not in (None, "") else "n.d."
        else:
            sy = str(r["start_year"]).strip() if r["start_year"] not in (None, "") else ""
            ey = str(r["end_year"]).strip() if r["end_year"] not in (None, "") else ""
            year = f"{sy}-{ey}" if sy and ey and sy != ey else (sy or ey or "n.d.")
        out[str(r["doc_id"])] = {"type": r["type"], "title": (r["title"] or "").strip(),
                                 "year": year}
    return out


def build_context(session, os_client, topic: str, depth: int, n_ctx: int,
                  max_people: int) -> List[Dict[str, Any]]:
    hits = bm25.bm25_search(os_client, topic, "text_kw", depth)
    top = hits[:n_ctx]
    ids = [d for d, _ in top]
    doc_people, names = bm25.fetch_doc_people(session, ids)
    meta = fetch_doc_meta(session, ids)
    docs = []
    for rank, (did, score) in enumerate(top, 1):
        pids = doc_people.get(did, [])
        shown = [names[p] for p in pids[:max_people]]
        m = meta.get(did, {"type": "?", "title": "", "year": "n.d."})
        docs.append({"rank": rank, "doc_id": did, "bm25": round(score, 6), **m,
                     "people": shown, "people_total": len(pids),
                     "people_truncated": len(pids) > max_people})
    return docs


def format_documents(docs: Sequence[Dict[str, Any]]) -> str:
    lines = []
    for d in docs:
        ppl = "; ".join(d["people"]) if d["people"] else "(none recorded)"
        if d["people_truncated"]:
            ppl += f" (+{d['people_total'] - len(d['people'])} more)"
        lines.append(f"[{d['rank']}] ({d['type']}, {d['year']}) {d['title']}\n    People: {ppl}")
    return "\n".join(lines)


def parse_names(text: str) -> List[str]:
    """Same parser as the zero-shot leg (evaluate_rectorkg_current._parse_llm_json)."""
    text = text.strip()
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [str(x) for x in data if isinstance(x, str)]


# ---------------------------------------------------------------------------
# Generation backends
# ---------------------------------------------------------------------------

def call_openrouter(model: str, prompt: str, api_key: str) -> Dict[str, Any]:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": MAX_TOKENS,
            "provider": ZDR_PROVIDER, "usage": {"include": True}}
    last = None
    for attempt in range(4):
        req = urllib.request.Request(
            OPENROUTER_URL, data=json.dumps(body).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                r = json.loads(resp.read())
            return {"text": r["choices"][0]["message"].get("content") or "",
                    "served_by": r.get("provider"), "model_returned": r.get("model"),
                    "usage": r.get("usage", {}), "request_provider": ZDR_PROVIDER}
        except urllib.error.HTTPError as exc:
            last = RuntimeError(f"{exc.code}: {exc.read()[:300]!r}")
            if exc.code not in (408, 429, 500, 502, 503, 529):
                raise last          # e.g. 404 no ZDR endpoint: never re-routed
        except Exception as exc:  # transport
            last = exc
        time.sleep(5 * (attempt + 1))
    raise last


def call_ollama(model: str, prompt: str) -> Dict[str, Any]:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {"temperature": 0, "num_predict": MAX_TOKENS,
                        "num_ctx": OLLAMA_NUM_CTX, "seed": 0}}
    req = urllib.request.Request(OLLAMA_URL, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as resp:
        r = json.loads(resp.read())
    return {"text": r.get("message", {}).get("content", ""), "served_by": "ollama-local",
            "model_returned": r.get("model"),
            "usage": {"prompt_tokens": r.get("prompt_eval_count"),
                      "completion_tokens": r.get("eval_count"), "cost": 0.0},
            "done_reason": r.get("done_reason")}


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------

def cmd_generate(args) -> int:
    art = Path(args.art)
    model = args.model or DEFAULT_MODELS[args.variant]
    backend = "openrouter-zdr" if args.variant == "api" else "ollama"
    api_key = os.getenv("OPENROUTER_API_KEY", "")
    if args.variant == "api" and not api_key:
        print("ERROR: OPENROUTER_API_KEY missing", file=sys.stderr)
        return 1
    suite = json.loads((art / "query_suite_26topics.json").read_text())["queries"]
    src = json.loads((art / SRC_EVAL).read_text())
    src_by_topic = {q["topic"]: q for q in src["query_results"]}
    cache = ResponseCache(str(art / f"rag_response_cache_{args.date}.json"))
    meta_cache = {}
    meta_path = art / f"rag_response_meta_{args.date}.json"
    if meta_path.exists():
        meta_cache = json.loads(meta_path.read_text())

    from neo4j import GraphDatabase
    from opensearchpy import OpenSearch
    from llm_grounding import GraphGrounder, ground_answers
    driver = GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password))
    os_client = OpenSearch([{"host": "localhost", "port": 9200}])
    grounder = GraphGrounder(driver, "neo4j")

    prompt_art = {
        "prompt_template": RAG_PROMPT,
        "document_line_format": "[rank] (type, year) title\\n    People: name; name; ... (+n more)",
        "retriever": "B-text+kw BM25 (field text_kw, index scope_bm25_docs, English analyser, no fuzziness)",
        "retrieval_depth": args.depth, "context_docs": args.context_docs,
        "max_people_per_doc": args.max_people,
        "people_order": "person id ascending (bm25_baseline.fetch_doc_people)",
        "k": "number of answers requested from the zero-shot models on the topic "
             "(= SCOPE's answer count, at most 10)",
        "settings": {"temperature": 0, "max_tokens": MAX_TOKENS,
                     "openrouter_provider": ZDR_PROVIDER,
                     "ollama_options": {"num_ctx": OLLAMA_NUM_CTX, "seed": 0}},
        "wording_family": "neutral expert_finding prompt of evaluate_rectorkg_current.py, "
                          "adapted to RAG (documents inserted, ONLY-the-documents "
                          "instruction, empty array allowed)",
    }
    (art / f"rag_prompt_{args.date}.json").write_text(
        json.dumps(prompt_art, indent=2, ensure_ascii=False), encoding="utf-8")

    results = []
    cost = 0.0
    live = 0
    t_start = time.perf_counter()
    for q in suite:
        topic, question = q["topic"], q["question"]
        sq = src_by_topic[topic]
        k = len(sq["rectorkg"]["answers_full"]) or 10
        with driver.session() as s:
            docs = build_context(s, os_client, topic, args.depth, args.context_docs,
                                 args.max_people)
        prompt = RAG_PROMPT.format(question=question, n=len(docs), k=k,
                                   documents=format_documents(docs))
        key = ResponseCache.key(backend, model, prompt)
        hit = cache.get(backend, model, prompt)
        error = None
        if hit is not None:
            text, lat = hit
            info = meta_cache.get(key, {})
            from_cache = True
        else:
            t0 = time.perf_counter()
            try:
                info = (call_openrouter(model, prompt, api_key) if args.variant == "api"
                        else call_ollama(model, prompt))
                text = info.pop("text")
                lat = time.perf_counter() - t0
                cache.put(backend, model, prompt, text, lat)
                meta_cache[key] = info
                cache.save()
                meta_path.write_text(json.dumps(meta_cache, indent=2, ensure_ascii=False))
                live += 1
                cost += float((info.get("usage") or {}).get("cost") or 0.0)
            except Exception as exc:
                error, text, lat, info = str(exc), None, 0.0, {}
            from_cache = False
        if error:
            print(f"  {q['id']:4s} ERROR {error}")
            rc = classify_llm_response(None, "expert_finding", error=error)
            parsed = []
        else:
            parsed = parse_names(text)
            rc = classify_llm_response(text, "expert_finding")
        g = ground_answers(grounder, "expert_finding", parsed)
        in_ctx = {n.lower() for d in docs for n in d["people"]}
        print(f"  {q['id']:4s} {topic[:32]:32s} k={k:2d} class={rc['class']:15s} "
              f"answers={len(parsed):2d} not_in_graph={g['not_in_graph']} "
              f"{'(cache)' if from_cache else f'{lat:.1f}s'}")
        mentry = {"provider": backend, "model": f"rag/{model}",
                  "answer_count": len(parsed), "response_class": rc,
                  "latency_s": round(lat, 3), "from_cache": from_cache,
                  "raw_response": text, "answers_full": parsed,
                  "answers_in_context": sum(1 for n in parsed if n.lower() in in_ctx),
                  "grounding": g, "generation_meta": info}
        if error:
            mentry["error"] = error
        results.append({
            "id": q["id"], "template": "expert_finding", "topic": topic,
            "unit": None, "question": question, "_stratum": q.get("_stratum"), "k": k,
            "rag_context": {"docs": docs, "prompt_chars": len(prompt)},
            "rectorkg": {"answers_full": sq["rectorkg"]["answers_full"]},
            "baselines": {"bm25_text_kw": {
                "answers_full": sq["baselines"]["bm25_text_kw"]["answers_full"]}},
            "llm": {"enabled": True, "models": [mentry]},
        })
    cache.save()
    entry_costs = [float(((r["llm"]["models"][0].get("generation_meta") or {}).get("usage") or {}).get("cost") or 0.0) for r in results]
    out = {
        "generated_by": "scripts/rag_baseline.py generate",
        "variant": args.variant, "backend": backend, "model": model,
        "prompt_artefact": f"rag_prompt_{args.date}.json",
        "settings": prompt_art,
        "source_answers": f"SCOPE and B-text+kw answers copied from {SRC_EVAL}",
        "served_by": sorted({str((r["llm"]["models"][0].get("generation_meta") or {}).get("served_by")) for r in results}),
        "run": {"live_calls_this_run": live, "cost_usd_this_run": round(cost, 6),
                "cost_usd_all_generations": round(sum(entry_costs), 6),
                "wall_s_this_run": round(time.perf_counter() - t_start, 1),
                "generation_latency_s_sum": round(sum(r["llm"]["models"][0]["latency_s"] for r in results), 1)},
        "query_results": results,
    }
    path = art / f"ch5_rag_suite26_{args.variant}_{args.date}.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=list), encoding="utf-8")
    print(f"\nlive calls {live}, cost ${cost:.4f}; written {path}")
    driver.close()
    return 0


# ---------------------------------------------------------------------------
# stats
# ---------------------------------------------------------------------------

THRS = (0.5, 0.8)
RULES = ("strict", "lenient")


def _vlists(adj: Dict[str, Any], arm: str, rule: str, topics: List[str]) -> List[List[dict]]:
    key = "verdicts" if rule == "strict" else "verdicts_lenient"
    by_t = {r["topic"]: r for r in adj["query_results"]}
    return [list((by_t[t]["arms"].get(arm) or {}).get(key, [])) for t in topics]


def _rows(vls, thr):
    return [cs.counts_from_verdicts(vl, thr) for vl in vls]


def cmd_stats(args) -> int:
    art = Path(args.art)
    B, seed = cs.DEFAULT_B, cs.DEFAULT_SEED
    suite = json.loads((art / "query_suite_26topics.json").read_text())["queries"]
    topics = [q["topic"] for q in suite]
    n = len(topics)
    base = json.loads((art / f"ch5_adjudication_suite26_defensive_{ADJ_DATE}.json").read_text())
    neut = json.loads((art / f"ch5_adjudication_suite26_neutral_{ADJ_DATE}.json").read_text())
    variants = {}
    for v in ("api", "local"):
        p = art / f"ch5_rag_adjudication_{v}_{args.date}.json"
        g = art / f"ch5_rag_suite26_{v}_{args.date}.json"
        if p.exists():
            adj = json.loads(p.read_text())
            gen = json.loads(g.read_text())
            variants[v] = (adj, gen, f"llm:rag/{gen['model']}")

    arms: Dict[str, Tuple[Dict[str, Any], str]] = {
        "SCOPE": (base, "scope"), "B-text+kw": (base, "baseline:bm25_text_kw"),
        "zero-shot claude-sonnet-4.5 (neutral)": (neut, "llm:anthropic/claude-sonnet-4.5"),
        "zero-shot llama-3.3-70b (neutral)": (neut, "llm:meta-llama/llama-3.3-70b-instruct"),
    }
    for v, (adj, gen, arm) in variants.items():
        arms[f"RAG-{v}"] = (adj, arm)

    def pci(rows, stat="micro"):
        return cs.precision_ci(rows, stat, B, seed)

    def pdiff(a, b, stat="micro"):
        return cs.paired_diff_ci(a, b, stat, B, seed)

    vl = {(a, r): _vlists(src, arm, r, topics) for a, (src, arm) in arms.items() for r in RULES}

    # sanity: SCOPE / B-text+kw verdicts re-judged inside the RAG adjudication
    # (all cache hits) must equal the stored ones.
    sanity = {}
    for v, (adj, gen, arm) in variants.items():
        for a, sarm in (("SCOPE", "scope"), ("B-text+kw", "baseline:bm25_text_kw")):
            for r in RULES:
                sanity[f"{v}/{a}/{r}"] = (_rows(_vlists(adj, sarm, r, topics), 0.5)
                                          == _rows(vl[(a, r)], 0.5))

    precision: Dict[str, Any] = {}
    for a in arms:
        for r in RULES:
            for thr in THRS:
                rows = _rows(vl[(a, r)], thr)
                precision[f"{a}/{r}@{thr}"] = {
                    "micro": pci(rows), "macro": pci(rows, "macro"),
                    "topics_with_verified": sum(1 for x in rows if x[0] > 0), "rows": rows}

    coverage: Dict[str, Any] = {}
    for a in arms:
        s = vl[(a, "strict")]
        l = vl[(a, "lenient")]
        names = sum(len(x) for x in s)
        ver_s = sum(1 for x in s for v in x if v.get("verifiable"))
        ver_l = sum(1 for x in l for v in x if v.get("verifiable"))
        amb = sum(1 for x in l for v in x if v.get("resolution") == "ambiguous")
        coverage[a] = {"topics_with_names": sum(1 for x in s if x), "names": names,
                       "verifiable_strict": ver_s, "verifiable_lenient": ver_l,
                       "ambiguous_lenient": amb,
                       "verifiable_strict_pct": round(100 * ver_s / names, 1) if names else None,
                       "verifiable_lenient_pct": round(100 * ver_l / names, 1) if names else None}
    for v, (adj, gen, arm) in variants.items():
        rcs = [r["llm"]["models"][0]["response_class"]["class"] for r in gen["query_results"]]
        g_named = sum(r["llm"]["models"][0]["grounding"]["entities_named"] for r in gen["query_results"])
        g_abs = sum(r["llm"]["models"][0]["grounding"]["not_in_graph"] for r in gen["query_results"])
        in_ctx = sum(r["llm"]["models"][0].get("answers_in_context", 0) for r in gen["query_results"])
        coverage[f"RAG-{v}"].update({
            "response_classes": {c: rcs.count(c) for c in sorted(set(rcs))},
            "topics_answered": rcs.count("answered"),
            "not_in_graph": g_abs, "not_in_graph_pct": round(100 * g_abs / g_named, 1) if g_named else None,
            "names_copied_verbatim_from_context": in_ctx,
            "names_copied_verbatim_pct": round(100 * in_ctx / g_named, 1) if g_named else None})

    def compare(a: str, b: str, r: str, thr: float, stat: str = "micro") -> Dict[str, Any]:
        ra, rb = _rows(vl[(a, r)], thr), _rows(vl[(b, r)], thr)
        d = {"all_topics": pdiff(ra, rb, stat)}
        mask = [x[0] > 0 and y[0] > 0 for x, y in zip(ra, rb)]
        if 0 < sum(mask) < n:
            sa, sb = cs.subset(ra, mask), cs.subset(rb, mask)
            d["matched_subset"] = {"n_topics": sum(mask), "first": pci(sa, stat),
                                   "second": pci(sb, stat), "diff": pdiff(sa, sb, stat)}
        d["headline"] = d.get("matched_subset", {}).get("diff") or d["all_topics"]
        d["headline_basis"] = "matched" if "matched_subset" in d else "all"
        return d

    keys = [("strict", 0.5, "micro"), ("lenient", 0.5, "micro"),
            ("lenient", 0.8, "micro"), ("strict", 0.5, "macro"),
            ("strict", 0.8, "micro")]
    diffs: Dict[str, Any] = {}
    family: List[Tuple[str, dict]] = []
    for v in variants:
        ra = f"RAG-{v}"
        pairs = [("SCOPE", ra), (ra, "B-text+kw")]
        desc = [(ra, "zero-shot claude-sonnet-4.5 (neutral)"),
                (ra, "zero-shot llama-3.3-70b (neutral)")]
        for a, b in pairs + desc:
            for r, thr, stat in keys:
                name = f"{a} - {b} / {r}@{thr}" + (":macro" if stat == "macro" else "")
                d = compare(a, b, r, thr, stat)
                diffs[name] = d
                # Holm family mirrors the thesis primary family keys
                # (strict@0.5, lenient@0.5, lenient@0.8 micro; strict@0.5 macro)
                if (a, b) in pairs and (r, thr) != ("strict", 0.8) and \
                        d["headline"].get("p_two_sided") is not None:
                    family.append((f"{name} ({d['headline_basis']})", d["headline"]))
    ps = [x["p_two_sided"] for _, x in family]
    adj_p, rej = cs.holm(ps) if ps else ([], [])
    holm_rows = [{"comparison": k, "point": x["point"], "lo": x["lo"], "hi": x["hi"],
                  "n_topics": x.get("n_topics"), "p": x["p_two_sided"], "p_holm": ap_,
                  "ci_excludes_zero": x.get("excludes_zero"), "survives_holm_0.05": rj}
                 for (k, x), ap_, rj in zip(family, adj_p, rej)]

    out = {
        "generated_by": "scripts/rag_baseline.py stats",
        "bootstrap": {"B": B, "seed": seed, "unit": "topic", "interval": "percentile 95%"},
        "sources": {"scope_and_baselines": f"ch5_adjudication_suite26_defensive_{ADJ_DATE}.json",
                    "zero_shot": f"ch5_adjudication_suite26_neutral_{ADJ_DATE}.json",
                    "rag": {v: f"ch5_rag_adjudication_{v}_{args.date}.json" for v in variants}},
        "sanity_scope_bkw_rows_reproduced": sanity,
        "models": {v: gen["model"] for v, (_, gen, _) in variants.items()},
        "generation_run": {v: gen["run"] for v, (_, gen, _) in variants.items()},
        "judge_run": {v: adj.get("jev_run") for v, (adj, _, _) in variants.items()},
        "judge_request_extra": {v: adj.get("jev_request_extra") for v, (adj, _, _) in variants.items()},
        "precision": precision, "coverage": coverage, "paired_differences": diffs,
        "multiple_comparisons": {
            "method": "two-sided paired bootstrap p, Holm step-down, FWER 0.05, over the "
                      "new comparisons SCOPE - RAG and RAG - B-text+kw per variant at "
                      "strict@0.5, lenient@0.5, lenient@0.8 (micro) and strict@0.5 (macro); "
                      "matched subset where one side has topics without verified names. "
                      "RAG vs zero-shot comparisons are descriptive (not in the family).",
            "m": len(holm_rows),
            "n_ci_excludes_zero": sum(1 for x in holm_rows if x["ci_excludes_zero"]),
            "n_survive_holm": sum(1 for x in holm_rows if x["survives_holm_0.05"]),
            "comparisons": sorted(holm_rows, key=lambda x: x["p"])},
    }
    path = art / f"ch5_rag_statistics_{args.date}.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    print("sanity:", sanity)
    for a in arms:
        for key in ("strict@0.5", "lenient@0.5", "lenient@0.8"):
            p = precision[f"{a}/{key}"]
            print(f"  {a:40s} {key:12s} {cs.fmt_ci(p['micro'])}  topics={p['topics_with_verified']}")
    print(json.dumps(coverage, indent=1))
    for k, d in diffs.items():
        print(f"  {k:75s} {d['headline_basis']:7s} n={d['headline']['n_topics']} {cs.fmt_ci(d['headline'])} p={d['headline']['p_two_sided']}")
    print(f"Holm: m={len(holm_rows)} survive={out['multiple_comparisons']['n_survive_holm']}")
    for x in holm_rows:
        print(f"   {x['comparison']:80s} p={x['p']:.4f} holm={x['p_holm']:.4f} {x['survives_holm_0.05']}")
    print("written", path)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--variant", choices=("api", "local"), required=True)
    g.add_argument("--model", default=None)
    g.add_argument("--depth", type=int, default=bm25.DEFAULT_DEPTH)
    g.add_argument("--context-docs", type=int, default=30)
    g.add_argument("--max-people", type=int, default=20)
    g.add_argument("--neo4j-uri", default="bolt://localhost:7687")
    g.add_argument("--neo4j-user", default="neo4j")
    g.add_argument("--neo4j-password", default=os.getenv("NEO4J_PASSWORD", "12345678"))
    for p in (g, sub.add_parser("stats")):
        p.add_argument("--art", default=DEFAULT_ART)
        p.add_argument("--date", default=DEFAULT_DATE)
    args = ap.parse_args(argv)
    return cmd_generate(args) if args.cmd == "generate" else cmd_stats(args)


if __name__ == "__main__":
    raise SystemExit(main())
