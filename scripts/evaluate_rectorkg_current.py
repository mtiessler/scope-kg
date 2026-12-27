#!/usr/bin/env python3
"""
RectorKG Evaluation Script — Three-Way Comparison
===================================================
Compares three approaches to answering institutional queries:

  1. RectorKG      — graph-grounded, institution-controlled, fully auditable
  2. Baseline      — retrieval-only, no graph constraints.  Default (--baseline
                     bm25): Balog Model-2 over the full-corpus BM25 index built
                     by build_bm25_index.py, variants B-text and B-text+kw.
                     --baseline legacy reproduces the pre-2026-10-08 baseline
                     (fuzzy title search over the 1,988-doc tuwien_index).
  3. LLM           — general-purpose language model (OpenAI GPT or Anthropic Claude)
                     queried with no access to TU Wien data

The comparison shows what graph grounding adds over retrieval alone, and what
both institution-controlled approaches provide that an external LLM cannot:
data sovereignty, constraint enforcement, and inspectable provenance.

Output: artefacts/rectorkg_evaluation_20260329.json

Usage:
    # No LLM (two-way comparison only):
    python scripts/evaluate_rectorkg_current.py

    # With OpenAI:
    python scripts/evaluate_rectorkg_current.py \\
        --llm-provider openai --llm-api-key sk-... --llm-model gpt-4o-mini

    # With Anthropic:
    python scripts/evaluate_rectorkg_current.py \\
        --llm-provider anthropic --llm-api-key sk-ant-... \\
        --llm-model claude-haiku-4-5-20251001
"""

from __future__ import annotations

import argparse
import os
import json
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

import urllib.request
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parent))
from llm_grounding import GraphGrounder, ground_answers, canonical_answer
from llm_cache import ResponseCache
import bm25_baseline as bm25
from llm_response_class import classify_llm_response, TRANSPORT_ERROR


class ReplayMiss(RuntimeError):
    """A cache miss while running in replay-only mode for this call."""

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_UNIT_LABELS = [
    "Faculty", "Institute", "Deanery", "Group", "ResearchGroup",
    "ResearchUnit", "ServiceDepartment", "ServiceGroup", "ServiceUnit",
    "CentralDivision", "Rectorate", "SpecialBody", "SeniorGovBody",
]
_UNIT_HIERARCHY_REL_TYPES = [
    "RESEARCH", "SUPPORT", "DEANERY", "BRANCH", "COMPONENT",
    "SUPPORT_BRANCH", "PARENT_OF", "BELONGS_TO",
]

_CONNECT_ATTEMPTS  = 3     # retries before a model is dropped from the sweep
_QUERY_ATTEMPTS    = 3     # retries per query before that answer is recorded as an error
_QUERY_BACKOFF_S   = 3.0   # linear backoff between query attempts (429-friendly)
_CONNECT_BACKOFF_S = 2.0   # linear backoff between connection attempts

_BASELINE_DOC_TOP_K = 75   # documents retrieved from OpenSearch for baseline
_MAX_ANSWERS = 10


# ---------------------------------------------------------------------------
# Query test suite (Table 5.2 in the thesis)
# ---------------------------------------------------------------------------

QUERY_SUITE: List[Dict[str, Any]] = [
    {
        "id": "Q1",
        "template": "expert_finding",
        "topic": "datalog",
        "unit": None,
        "question": "Who are the experts on datalog at TU Wien?",
    },
    {
        "id": "Q2",
        "template": "expert_finding",
        "topic": "construction",
        "unit": None,
        "question": "Who are the experts on construction at TU Wien?",
    },
    {
        "id": "Q3",
        "template": "expert_finding",
        "topic": "probabilistic reasoning",
        "unit": None,
        "question": "Who are the experts on probabilistic reasoning at TU Wien?",
    },
    {
        "id": "Q4",
        "template": "latent_collab",
        "topic": "machine learning",
        "unit": "Faculty of Informatics",
        "question": "Who could collaborate on machine learning at Faculty of Informatics?",
    },
    {
        "id": "Q5",
        "template": "latent_collab",
        "topic": "construction",
        "unit": None,
        "question": "Who could collaborate on construction at TU Wien?",
    },
    {
        "id": "Q6",
        "template": "tech_transfer",
        "topic": None,
        "unit": "Faculty of Technical Chemistry",
        "question": "What technology transfer happened at Faculty of Technical Chemistry?",
    },
    {
        "id": "Q7",
        "template": "tech_transfer",
        "topic": None,
        "unit": "Institute of Applied Synthetic Chemistry",
        "question": "What technology transfer happened at Institute of Applied Synthetic Chemistry?",
    },
]


# ---------------------------------------------------------------------------
# Shared Neo4j helpers
# ---------------------------------------------------------------------------

def find_people_by_unit(session, unit_name: str) -> Set[str]:
    names: Set[str] = {unit_name.strip().lower()}
    org_rows = session.run(
        """
        MATCH (u)
        WHERE toLower(coalesce(u.name, u.label, '')) CONTAINS toLower($unit_name)
          AND any(lbl IN labels(u) WHERE lbl IN $unit_labels)
        OPTIONAL MATCH (u)-[r]->(d) WHERE type(r) IN $hierarchy_rel_types
        RETURN DISTINCT
            coalesce(u.name, u.label, '') AS unit_label,
            collect(DISTINCT coalesce(d.name, d.label, '')) AS descendant_labels
        """,
        unit_name=unit_name,
        unit_labels=_UNIT_LABELS,
        hierarchy_rel_types=_UNIT_HIERARCHY_REL_TYPES,
    )
    for row in org_rows:
        if row["unit_label"]:
            names.add(str(row["unit_label"]).strip().lower())
        for lname in row["descendant_labels"] or []:
            if lname:
                names.add(str(lname).strip().lower())
    result = session.run(
        """
        MATCH (p:Person)-[:AFFILIATED_WITH]->(a:Affiliation)
        WHERE any(n IN $names WHERE
            toLower(coalesce(a.name, a.label, '')) CONTAINS n
            OR n CONTAINS toLower(coalesce(a.name, a.label, ''))
        )
        RETURN DISTINCT p.id AS id
        LIMIT 2000
        """,
        names=sorted(names),
    )
    return {str(r["id"]) for r in result if r["id"] is not None}


def coauthor_pairs_for(session, person_ids: List[str]) -> Set[FrozenSet[str]]:
    """Return all co-author frozenset pairs among person_ids."""
    if len(person_ids) < 2:
        return set()
    rows = session.run(
        """
        MATCH (p1:Person)-[:AUTHORED]->(d)<-[:AUTHORED]-(p2:Person)
        WHERE p1.id IN $ids AND p2.id IN $ids AND p1.id < p2.id
        RETURN DISTINCT p1.id AS p1, p2.id AS p2
        """,
        ids=person_ids,
    )
    return {
        frozenset({str(r["p1"]), str(r["p2"])})
        for r in rows
        if r["p1"] is not None and r["p2"] is not None
    }


# ---------------------------------------------------------------------------
# RectorKG API caller
# ---------------------------------------------------------------------------

def call_api(api_url: str, template: str, question: str,
             topic: Optional[str], unit: Optional[str]) -> Dict[str, Any]:
    payload = json.dumps(
        {"template": template, "question": question, "topic": topic, "unit": unit}
    ).encode()
    req = urllib.request.Request(
        f"{api_url}/query", data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode())


def measure_latency(api_url, template, question, topic, unit,
                    n_warmup=1, n_runs=5):
    resp = {}
    for _ in range(n_warmup):
        resp = call_api(api_url, template, question, topic, unit)
    times = []
    for _ in range(n_runs):
        t0 = time.perf_counter()
        resp = call_api(api_url, template, question, topic, unit)
        times.append(time.perf_counter() - t0)
    return resp, statistics.mean(times), statistics.pstdev(times), times


def extract_api_answers(template: str, response: Dict[str, Any]) -> List[Any]:
    result = []
    for ans in response.get("answers", []):
        args = ans.get("args", [])
        if template == "expert_finding" and args:
            result.append(str(args[0]))
        elif template == "latent_collab" and len(args) >= 2:
            result.append(frozenset({str(args[0]), str(args[1])}))
        elif template == "tech_transfer" and len(args) >= 2:
            result.append((str(args[0]), str(args[1])))
    return result


# ---------------------------------------------------------------------------
# Retrieval-only baseline
# ---------------------------------------------------------------------------

def _opensearch_text_search(os_client, query_text: str, top_k: int) -> List[str]:
    """
    Raw BM25 multi-field search. Returns a list of document IDs.
    No keyword normalisation, no graph structure — pure text retrieval.
    """
    body = {
        "size": top_k,
        "query": {
            "multi_match": {
                "query": query_text,
                "fields": ["title^2", "name^2", "abstract", "keywords", "label"],
                "fuzziness": "AUTO",
            }
        },
        "_source": ["id", "doc_id"],
    }
    try:
        resp = os_client.search(index="_all", body=body)
    except Exception:
        return []
    ids = []
    for hit in resp.get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        doc_id = src.get("doc_id") or src.get("id") or hit.get("_id")
        if doc_id:
            ids.append(str(doc_id))
    return ids


def baseline_expert_finding(
    session, os_client, topic: str, unit: Optional[str], top_k: int = 10
) -> Tuple[List[str], List[str], int]:
    """
    Retrieval-only expert finding:
      - OpenSearch text search for topic docs
      - Resolve people via AUTHORED/PARTICIPATED_IN
      - NO keyword normalisation, NO threshold filter, optional unit filter
    Returns (top_k_names, all_candidate_names, pool_size).
    """
    doc_ids = _opensearch_text_search(os_client, topic, _BASELINE_DOC_TOP_K)
    if not doc_ids:
        return [], [], 0

    rows = session.run(
        """
        MATCH (p:Person)-[:AUTHORED|PARTICIPATED_IN]->(d)
        WHERE d.id IN $doc_ids
        RETURN
            p.id AS pid,
            coalesce(p.name,
                trim(coalesce(p.first_name,'') + ' ' + coalesce(p.last_name,'')),
                p.id) AS person_name,
            count(DISTINCT d) AS doc_count
        ORDER BY doc_count DESC, person_name
        """,
        doc_ids=doc_ids,
    )
    candidates = [(str(r["pid"]), str(r["person_name"]), int(r["doc_count"]))
                  for r in rows if r["pid"] is not None]

    if unit:
        unit_people = find_people_by_unit(session, unit)
        candidates = [c for c in candidates if c[0] in unit_people]

    pool_size = len(candidates)
    top = candidates[:top_k]
    return [c[1] for c in top], [c[1] for c in candidates], pool_size


def baseline_latent_collab(
    session, os_client, topic: str, unit: Optional[str], top_k: int = 10
) -> Tuple[List[FrozenSet[str]], List[str], int]:
    """
    Retrieval-only latent_collab:
      - Same person retrieval as baseline_expert_finding
      - NO co-authorship exclusion (the key missing constraint)
    Returns (top_k_pairs, all_candidate_pids, pool_before_truncation).
    """
    doc_ids = _opensearch_text_search(os_client, topic, _BASELINE_DOC_TOP_K)
    if not doc_ids:
        return [], [], 0

    rows = session.run(
        """
        MATCH (p:Person)-[:AUTHORED|PARTICIPATED_IN]->(d)
        WHERE d.id IN $doc_ids
        RETURN
            p.id AS pid,
            coalesce(p.name,
                trim(coalesce(p.first_name,'') + ' ' + coalesce(p.last_name,'')),
                p.id) AS person_name,
            count(DISTINCT d) AS doc_count
        ORDER BY doc_count DESC, person_name
        """,
        doc_ids=doc_ids,
    )
    candidates = [(str(r["pid"]), str(r["person_name"]), int(r["doc_count"]))
                  for r in rows if r["pid"] is not None]

    if unit:
        unit_people = find_people_by_unit(session, unit)
        candidates = [c for c in candidates if c[0] in unit_people]

    # All pairs, no co-author check
    pair_answers: List[Tuple[str, str, str, str]] = []  # (pid1, pid2, name1, name2)
    for i, (p1, n1, c1) in enumerate(candidates):
        for p2, n2, c2 in candidates[i + 1:]:
            pair_answers.append((p1, p2, n1, n2))

    pool_size = len(pair_answers)
    top_pairs = pair_answers[:top_k]
    all_pids = [c[0] for c in candidates]
    return [frozenset({p[2], p[3]}) for p in top_pairs], all_pids, pool_size


def baseline_tech_transfer(
    session, unit: Optional[str], top_k: int = 10
) -> Tuple[List[Tuple[str, str]], int, int]:
    """
    Tech-transfer baseline: person→pub AND person→patent, NO temporal constraint.
    Returns (top_k_pairs, raw_row_count, violations_count).
    violations_count = pairs where patent predates publication (the constraint RectorKG enforces).
    """
    rows = session.run(
        """
        MATCH (p:Person)-[:AUTHORED]->(pub:Publication),
              (p)-[:INVENTED]->(pat:Patent)
        WHERE pub.year IS NOT NULL AND trim(toString(pub.year)) <> ''
          AND (
              (pat.year_application IS NOT NULL AND trim(toString(pat.year_application)) <> '')
              OR (pat.year_patented IS NOT NULL AND trim(toString(pat.year_patented)) <> '')
          )
        WITH
            p, pub, pat,
            toInteger(pub.year) AS pub_year,
            toInteger(coalesce(
                nullIf(trim(toString(pat.year_application)), ''),
                nullIf(trim(toString(pat.year_patented)), '')
            )) AS patent_year
        WHERE patent_year IS NOT NULL
        RETURN
            p.id AS pid,
            trim(coalesce(p.first_name,'') + ' ' + coalesce(p.last_name,'')) AS person_label,
            coalesce(pub.title, pub.title_en, pub.id) AS pub_label,
            pub_year,
            coalesce(pat.title, pat.id) AS patent_label,
            patent_year
        """
    )
    raw_rows = [r.data() for r in rows]

    if unit:
        unit_people = find_people_by_unit(session, unit)
        raw_rows = [r for r in raw_rows if str(r["pid"]) in unit_people]

    total = len(raw_rows)
    violations = sum(1 for r in raw_rows if int(r["pub_year"]) >= int(r["patent_year"]))
    valid = [r for r in raw_rows if int(r["pub_year"]) < int(r["patent_year"])]

    top = valid[:top_k]
    return [(str(r["pub_label"]), str(r["patent_label"])) for r in top], total, violations


# ---------------------------------------------------------------------------
# LLM comparison leg
# ---------------------------------------------------------------------------

# Two prompt conditions. The DEFENSIVE condition explicitly offers an empty
# array; the NEUTRAL condition omits that single sentence and is otherwise
# identical. The distinction is not cosmetic: gpt-4o returns nothing under the
# defensive wording and ten answers under the neutral one, so reporting a single
# condition would attribute a prompt effect to the model.
_EXPERT_PROMPT_NEUTRAL = """\
You are a knowledgeable assistant about TU Wien (Vienna University of Technology) researchers.
A user asks: "{question}"

Return ONLY a JSON array of the top {k} researcher full names you know from TU Wien who are \
experts on this topic, e.g. ["Greta Halvorsen", "Another Name"].
Do NOT invent names. Do NOT add explanation — JSON array only."""

_LATENT_PROMPT_NEUTRAL = """\
You are a knowledgeable assistant about TU Wien (Vienna University of Technology) researchers.
A user asks: "{question}"

Return ONLY a JSON array of up to {k} pairs of TU Wien researcher names who could potentially \
collaborate on this topic but have NOT co-authored together, e.g. \
[["Name A", "Name B"], ["Name C", "Name D"]].
Do NOT invent names. JSON array only."""

_TECH_PROMPT_NEUTRAL = """\
You are a knowledgeable assistant about TU Wien (Vienna University of Technology).
A user asks: "{question}"

Return ONLY a JSON array of up to {k} pairs [publication_title, patent_title] where a \
TU Wien publication preceded and influenced a patent, e.g. \
[["Publication title", "Patent title"]].
JSON array only."""

_EXPERT_PROMPT = """\
You are a knowledgeable assistant about TU Wien (Vienna University of Technology) researchers.
A user asks: "{question}"

Return ONLY a JSON array of the top {k} researcher full names you know from TU Wien who are \
experts on this topic, e.g. ["Greta Halvorsen", "Another Name"].
If you do not know specific TU Wien researchers on this topic, return an empty array [].
Do NOT invent names. Do NOT add explanation — JSON array only."""

_LATENT_PROMPT = """\
You are a knowledgeable assistant about TU Wien (Vienna University of Technology) researchers.
A user asks: "{question}"

Return ONLY a JSON array of up to {k} pairs of TU Wien researcher names who could potentially \
collaborate on this topic but have NOT co-authored together, e.g. \
[["Name A", "Name B"], ["Name C", "Name D"]].
If you do not know, return []. Do NOT invent names. JSON array only."""

_TECH_PROMPT = """\
You are a knowledgeable assistant about TU Wien (Vienna University of Technology).
A user asks: "{question}"

Return ONLY a JSON array of up to {k} pairs [publication_title, patent_title] where a \
TU Wien publication preceded and influenced a patent, e.g. \
[["Publication title", "Patent title"]].
If you do not know, return []. JSON array only."""


def _llm_prompt(template: str, question: str, k: int,
                variant: str = "defensive") -> str:
    if variant == "neutral":
        table = {"expert_finding": _EXPERT_PROMPT_NEUTRAL,
                 "latent_collab":  _LATENT_PROMPT_NEUTRAL}
        return table.get(template, _TECH_PROMPT_NEUTRAL).format(question=question, k=k)
    table = {"expert_finding": _EXPERT_PROMPT, "latent_collab": _LATENT_PROMPT}
    return table.get(template, _TECH_PROMPT).format(question=question, k=k)


def _parse_llm_json(text: str, template: str) -> List[Any]:
    """Extract and parse the JSON array from LLM free-text response."""
    text = text.strip()
    # Find first [ ... ] block
    start = text.find("[")
    end   = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    if template == "expert_finding":
        return [str(x) for x in data if isinstance(x, str)]
    elif template == "latent_collab":
        result = []
        for item in data:
            if isinstance(item, list) and len(item) >= 2:
                result.append(frozenset({str(item[0]), str(item[1])}))
            elif isinstance(item, str) and "," in item:
                parts = [p.strip() for p in item.split(",", 1)]
                result.append(frozenset(set(parts)))
        return result
    else:  # tech_transfer
        result = []
        for item in data:
            if isinstance(item, list) and len(item) >= 2:
                result.append((str(item[0]), str(item[1])))
        return result


class LLMClient:
    """Thin wrapper that supports OpenAI and Anthropic with the same interface."""

    def __init__(self, provider: str, api_key: str, model: str,
                 base_url: Optional[str] = None,
                 cache: Optional[ResponseCache] = None) -> None:
        self.provider = provider
        self.model    = model
        self.cache    = cache
        self.last_from_cache = False
        if provider in ("openai", "openrouter"):
            from openai import OpenAI
            # OpenRouter speaks the OpenAI wire protocol, so the same client
            # serves both; only the base URL differs.
            url = base_url or ("https://openrouter.ai/api/v1"
                               if provider == "openrouter" else None)
            self._client = OpenAI(api_key=api_key, base_url=url) if url \
                else OpenAI(api_key=api_key)
        elif provider == "anthropic":
            import anthropic as _ant
            self._client = _ant.Anthropic(api_key=api_key)
        else:
            raise ValueError(f"Unknown LLM provider: {provider}")

    def query(self, prompt: str, allow_live: bool = True) -> Tuple[str, float]:
        """Return (response_text, latency_seconds).

        With ``allow_live=False`` a cache miss raises ReplayMiss instead of
        sampling a new generation, so a replay can never silently mix in new
        data.
        """
        if self.cache is not None:
            hit = self.cache.get(self.provider, self.model, prompt)
            if hit is not None:
                self.last_from_cache = True
                return hit
        if not allow_live:
            raise ReplayMiss(f"cache miss for {self.model} in replay-only mode")
        self.last_from_cache = False
        t0 = time.perf_counter()
        if self.provider in ("openai", "openrouter"):
            resp = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=512,
            )
            text = resp.choices[0].message.content or ""
        else:
            resp = self._client.messages.create(
                model=self.model,
                max_tokens=512,
                messages=[{"role": "user", "content": prompt}],
            )
            text = resp.content[0].text if resp.content else ""
        elapsed = time.perf_counter() - t0
        if self.cache is not None:
            self.cache.put(self.provider, self.model, prompt, text, elapsed)
        return text, elapsed


def llm_answers(
    client: LLMClient, template: str, question: str, k: int,
    variant: str = "defensive", allow_live: bool = True,
) -> Tuple[List[Any], str, float]:
    """
    Query the LLM and parse its answer into the same format used by the
    other two systems.  Returns (parsed_answers, raw_text, latency_s).
    """
    prompt = _llm_prompt(template, question, k, variant)
    raw, lat = client.query(prompt, allow_live=allow_live)
    parsed = _parse_llm_json(raw, template)
    return parsed, raw, lat


# ---------------------------------------------------------------------------
# Full-corpus BM25 baseline (default since 2026-10-08)
# ---------------------------------------------------------------------------

def run_bm25_baseline(session, os_client, template: str, topic: Optional[str],
                      unit: Optional[str], top_k: int, field: str, depth: int
                      ) -> Dict[str, Any]:
    """One BM25 Model-2 baseline variant for one query, with violation counts.

    expert_finding / latent_collab retrieve from the full-corpus index; the
    tech_transfer query has no topic to retrieve on, so its baseline is the
    same graph join SCOPE runs with the temporal predicate removed.
    """
    unit_people = find_people_by_unit(session, unit) if unit else None
    out: Dict[str, Any] = {}
    if template == "expert_finding":
        out = bm25.bm25_expert_finding(session, os_client, topic, unit_people,
                                       top_k, field, depth)
        out["violations"] = 0
        out["violation_label"] = ""
    elif template == "latent_collab":
        out = bm25.bm25_latent_collab(session, os_client, topic, unit_people,
                                      top_k, field, depth)
        co = bm25.coauthor_pairs_among(session, out["pool_pids"])
        out["violations"] = len(co)
        out["returned_violations"] = sum(
            1 for pr in out["answer_pid_pairs"] if frozenset(pr) in co)
        out["violation_label"] = (
            "co-author pairs in baseline candidate pool (out of "
            f"{out['meta']['pair_pool']:,} pairs)")
    elif template == "tech_transfer":
        out = bm25.tech_transfer_no_temporal(session, unit_people, top_k)
        out["violations"] = out["meta"]["pool_pairs_invalid"]
        out["returned_violations"] = out["meta"]["returned_invalid"]
        out["violation_label"] = ("distinct pub-patent pairs in pool where the "
                                  "patent does not post-date the publication")
    return out


def measure_bm25_latency(session_factory, os_client, template, topic, unit,
                         top_k, field, depth, n_warmup=1, n_runs=15):
    """Same protocol as SCOPE: warm-up runs discarded, then n timed runs."""
    for _ in range(n_warmup):
        with session_factory() as s:
            run_bm25_baseline(s, os_client, template, topic, unit, top_k, field, depth)
    times = []
    for _ in range(n_runs):
        t0 = time.perf_counter()
        with session_factory() as s:
            run_bm25_baseline(s, os_client, template, topic, unit, top_k, field, depth)
        times.append(time.perf_counter() - t0)
    return statistics.mean(times), statistics.pstdev(times), times


# ---------------------------------------------------------------------------
# Baseline timing wrapper
# ---------------------------------------------------------------------------

def measure_baseline_latency(
    session_factory, os_client, template: str, topic: Optional[str],
    unit: Optional[str], n_runs: int = 5
) -> Tuple[float, float, List[float]]:
    times = []
    for _ in range(n_runs):
        t0 = time.perf_counter()
        with session_factory() as session:
            if template == "expert_finding":
                baseline_expert_finding(session, os_client, topic, unit)
            elif template == "latent_collab":
                baseline_latent_collab(session, os_client, topic, unit)
            elif template == "tech_transfer":
                baseline_tech_transfer(session, unit)
        times.append(time.perf_counter() - t0)
    return statistics.mean(times), statistics.pstdev(times), times


# ---------------------------------------------------------------------------
# Evidence coverage (RectorKG responses)
# ---------------------------------------------------------------------------

def evidence_coverage(template: str, response: Dict[str, Any]) -> Dict[str, Any]:
    answers = response.get("answers", [])
    n = len(answers)
    with_deriv = sum(1 for a in answers if a.get("derivation") is not None)
    neg_checks = response.get("negative_constraints_checked", [])
    coauthor_checks = [c for c in neg_checks if "NOT coauthor" in c]
    return {
        "derivation_coverage_pct": round(with_deriv / n * 100, 1) if n else 0.0,
        "has_supporting_paths": len(response.get("supporting_paths", [])) > 0,
        "has_provenance": len(response.get("provenance", [])) > 0,
        "coauthor_constraints_checked": len(coauthor_checks) if template == "latent_collab" else None,
    }


# ---------------------------------------------------------------------------
# Overlap between two answer sets
# ---------------------------------------------------------------------------

def answer_overlap(rectorkg: list, baseline: list) -> Dict[str, Any]:
    """
    Overlap between two answer sets, reported BOTH ways.

    `shared` / `overlap_pct` use the canonical (accent-folded, order-insensitive)
    form and are the figures to cite: the graph stores person names in both
    orders, so raw string equality reports spurious disagreement.  The `*_raw`
    fields preserve the original exact-string behaviour so results produced
    before this fix remain comparable, and so the size of the correction stays
    visible rather than being silently absorbed.
    """
    # Raw, exact-string comparison (legacy behaviour, retained for comparability)
    rkg_raw = set(tuple(x) if isinstance(x, (list, frozenset)) else x for x in rectorkg)
    bl_raw  = set(tuple(x) if isinstance(x, (list, frozenset)) else x for x in baseline)
    shared_raw = rkg_raw & bl_raw

    # Canonical comparison (correct)
    rkg = set(canonical_answer(x) for x in rectorkg)
    bl  = set(canonical_answer(x) for x in baseline)
    shared = rkg & bl

    return {
        "rectorkg_k": len(rkg),
        "baseline_k": len(bl),
        "shared": len(shared),
        "only_in_rectorkg": len(rkg - bl),
        "only_in_baseline": len(bl - rkg),
        "overlap_pct": round(len(shared) / max(len(rkg), 1) * 100, 1),
        "shared_raw": len(shared_raw),
        "overlap_pct_raw": round(len(shared_raw) / max(len(rkg_raw), 1) * 100, 1),
        "comparison_note": (
            "shared/overlap_pct are canonical (accent-folded, name-order-insensitive). "
            "*_raw are exact-string and UNDERSTATE agreement; they exist only for "
            "comparability with results produced before 2026-10-07."
        ),
    }


# ---------------------------------------------------------------------------
# Graph snapshot
# ---------------------------------------------------------------------------

def graph_snapshot_stats(driver, database: str) -> Dict[str, int]:
    with driver.session(database=database) as session:
        counts = {}
        for label in ["Person", "Publication", "Project", "Patent", "Keyword"]:
            row = session.run(f"MATCH (n:{label}) RETURN count(n) AS cnt").single()
            counts[label] = int(row["cnt"]) if row else 0
        total = session.run("MATCH (n) RETURN count(n) AS cnt").single()
        rels   = session.run("MATCH ()-[r]->() RETURN count(r) AS cnt").single()
        units  = session.run(
            "MATCH (u) WHERE any(lbl IN labels(u) WHERE lbl IN $lbls) RETURN count(u) AS cnt",
            lbls=_UNIT_LABELS,
        ).single()
    return {
        "total_nodes": int(total["cnt"]) if total else 0,
        "total_relationships": int(rels["cnt"]) if rels else 0,
        **counts,
        "org_unit_nodes": int(units["cnt"]) if units else 0,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description="RectorKG evaluation — graph vs retrieval baseline")
    parser.add_argument("--api-url",          default="http://localhost:8000")
    parser.add_argument("--neo4j-uri",        default="bolt://localhost:7687")
    parser.add_argument("--neo4j-user",       default="neo4j")
    parser.add_argument("--neo4j-password",   default="12345678")
    parser.add_argument("--neo4j-db",         default="neo4j")
    parser.add_argument("--opensearch-host",  default="localhost")
    parser.add_argument("--opensearch-port",  type=int, default=9200)
    parser.add_argument("--opensearch-index", default="tuwien_index")
    parser.add_argument("--runs",             type=int, default=5)
    parser.add_argument("--baseline", choices=["bm25", "legacy"], default="bm25",
                        help="bm25 (default): Balog Model-2 over the full-corpus "
                             "index scope_bm25_docs. legacy: the original fuzzy "
                             "multi_match over index _all (kept so earlier "
                             "artefacts stay reproducible).")
    parser.add_argument("--baseline-depth", type=int, default=bm25.DEFAULT_DEPTH,
                        help="N, documents retrieved per query for the bm25 baseline")
    parser.add_argument("--baseline-variants", default="bm25_text,bm25_text_kw",
                        help="comma-separated subset of bm25_text,bm25_text_kw")
    parser.add_argument("--llm-replay-only", action="store_true",
                        help="Never sample new generations except for the (model, "
                             "query) calls listed by --llm-reissue-from")
    parser.add_argument("--llm-reissue-from", default=None,
                        help="Earlier report; its transport_error calls (and only "
                             "those) may be re-issued live in replay-only mode")
    parser.add_argument("--query-suite", default=None,
                        help="JSON file with an alternative query suite "
                             "(object with a 'queries' list, or a bare list). "
                             "Defaults to the built-in seven-query suite.")
    parser.add_argument("--output", default="artefacts/rectorkg_evaluation_20260329.json")
    # LLM comparison (optional)
    parser.add_argument("--llm-provider", choices=["openai", "anthropic", "openrouter"], default=None,
                        help="LLM provider for the third comparison leg")
    parser.add_argument("--prompt-variant", choices=["defensive", "neutral"],
                        default="defensive",
                        help="defensive explicitly offers an empty array; neutral omits "
                             "that sentence. Models differ sharply between the two.")
    parser.add_argument("--llm-cache", default="artefacts/llm_response_cache.json",
                        help="Path to the LLM response cache (replay without spending)")
    parser.add_argument("--no-llm-cache", action="store_true",
                        help="Bypass the cache entirely and force fresh generations")
    parser.add_argument("--llm-base-url", default=None,
                        help="Override the API base URL (OpenAI-compatible providers)")
    parser.add_argument("--llm-api-key",  default=None, help="API key for the LLM provider")
    parser.add_argument("--llm-model",    default=None,
                        help="Model name, or a COMMA-SEPARATED list to sweep several "
                             "(e.g. 'openai/gpt-4o-mini,anthropic/claude-sonnet-4.5')")
    args = parser.parse_args(argv)

    # ---- API health check ----
    try:
        with urllib.request.urlopen(f"{args.api_url}/health", timeout=10) as r:
            health = json.loads(r.read())
        print(f"API health: {health}")
    except Exception as exc:
        print(f"ERROR: API unreachable at {args.api_url}: {exc}", file=sys.stderr)
        sys.exit(1)

    # ---- Neo4j ----
    try:
        from neo4j import GraphDatabase
        driver = GraphDatabase.driver(
            args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password)
        )
        driver.verify_connectivity()
        print(f"Neo4j connected: {args.neo4j_uri}")
    except Exception as exc:
        print(f"ERROR: Neo4j: {exc}", file=sys.stderr)
        sys.exit(1)

    # ---- OpenSearch ----
    try:
        from opensearchpy import OpenSearch
        os_client = OpenSearch(
            hosts=[{"host": args.opensearch_host, "port": args.opensearch_port}],
            http_compress=True,
        )
        info = os_client.info()
        print(f"OpenSearch connected: {info.get('version', {}).get('number', '?')}")
    except Exception as exc:
        print(f"ERROR: OpenSearch: {exc}", file=sys.stderr)
        sys.exit(1)

    # ---- LLM client (optional) ----
    llm_cache = ResponseCache(args.llm_cache, enabled=not args.no_llm_cache)
    llm_clients: List[LLMClient] = []
    llm_models_dropped: List[Dict[str, Any]] = []
    if args.llm_provider:
        if not args.llm_api_key:
            # Fall back to the environment so secrets never need to appear in
            # shell history or argv.
            _envvar = {"openai": "OPENAI_API_KEY",
                       "anthropic": "ANTHROPIC_API_KEY",
                       "openrouter": "OPENROUTER_API_KEY"}[args.llm_provider]
            args.llm_api_key = os.getenv(_envvar)
        if not args.llm_api_key:
            print(f"ERROR: pass --llm-api-key or set the provider's API key env var",
                  file=sys.stderr)
            sys.exit(1)
        model_default = {
            "openai": "gpt-4o-mini",
            "anthropic": "claude-haiku-4-5-20251001",
            "openrouter": "openai/gpt-4o-mini",
        }
        spec = args.llm_model or model_default[args.llm_provider]
        models = [m.strip() for m in spec.split(",") if m.strip()]
        for model in models:
            # Providers fail transiently.  Without retries a momentary hiccup
            # would drop a model from the whole sweep and silently change the
            # reported results, so connection is attempted several times.
            last_exc = None
            for attempt in range(1, _CONNECT_ATTEMPTS + 1):
                try:
                    client = LLMClient(args.llm_provider, args.llm_api_key, model,
                                       base_url=args.llm_base_url, cache=llm_cache)
                    try:
                        _, _ = client.query("Reply with the single word: ready",
                                            allow_live=not args.llm_replay_only)
                    except ReplayMiss:
                        pass   # replay-only: no live probe needed
                    llm_clients.append(client)
                    print(f"LLM connected: provider={args.llm_provider}  model={model}"
                          + (f"  (attempt {attempt})" if attempt > 1 else ""))
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    if attempt < _CONNECT_ATTEMPTS:
                        time.sleep(_CONNECT_BACKOFF_S * attempt)
            if last_exc is not None:
                # Never a silent drop: recorded and surfaced in the report.
                llm_models_dropped.append({"model": model, "error": str(last_exc)})
                print(f"WARNING: model {model} dropped after {_CONNECT_ATTEMPTS} "
                      f"attempts: {last_exc}", file=sys.stderr)
        if not llm_clients:
            print("ERROR: no LLM model could be connected", file=sys.stderr)
            sys.exit(1)
        if llm_models_dropped:
            print(f"WARNING: {len(llm_models_dropped)} of {len(models)} models were "
                  f"DROPPED — results below do not cover them", file=sys.stderr)
    else:
        print("LLM comparison: disabled (pass --llm-provider to enable)")

    def session_factory():
        return driver.session(database=args.neo4j_db)

    # ---- Query suite ----
    query_suite = QUERY_SUITE
    suite_source = "built-in (7 queries)"
    if args.query_suite:
        loaded = json.loads(Path(args.query_suite).read_text(encoding="utf-8"))
        query_suite = loaded["queries"] if isinstance(loaded, dict) else loaded
        suite_source = args.query_suite
        print(f"Query suite: {len(query_suite)} queries from {suite_source}")

    # ---- Graph snapshot ----
    print("\nCollecting graph snapshot …")
    snap = graph_snapshot_stats(driver, args.neo4j_db)
    print(
        f"  nodes={snap['total_nodes']:,}  rels={snap['total_relationships']:,}  "
        f"persons={snap['Person']:,}  keywords={snap['Keyword']:,}"
    )

    # ---- Graph grounder for the LLM leg ----
    grounder = None
    if llm_clients:
        print("Building graph grounding index …")
        grounder = GraphGrounder(driver, args.neo4j_db)

    # ---- Transport-error re-issue allow-list ----
    reissue_allowed: Set[Tuple[str, str]] = set()
    if args.llm_reissue_from:
        prev = json.loads(Path(args.llm_reissue_from).read_text(encoding="utf-8"))
        for pq in prev.get("query_results", []):
            for pm in (pq.get("llm") or {}).get("models", []) or []:
                if "error" in pm:
                    reissue_allowed.add((pm["model"], pq["id"]))
        print(f"Re-issue allow-list (transport errors in {args.llm_reissue_from}): "
              f"{sorted(reissue_allowed)}")

    # ---- Per-query evaluation ----
    query_results: List[Dict[str, Any]] = []

    for q in query_suite:
        qid      = q["id"]
        template = q["template"]
        topic    = q["topic"]
        unit     = q["unit"]
        question = q["question"]

        print(f"\n{'='*62}")
        print(f"  {qid}  {template}  topic={topic!r}  unit={unit!r}")
        print(f"{'='*62}")

        # ---- RectorKG (API) ----
        print(f"  [RectorKG] calling API …")
        try:
            api_resp, rkg_mean, rkg_std, rkg_times = measure_latency(
                args.api_url, template, question, topic, unit,
                n_warmup=1, n_runs=args.runs,
            )
        except Exception as exc:
            print(f"  ERROR: {exc}")
            query_results.append({"id": qid, "error": str(exc)})
            continue

        rkg_answers  = extract_api_answers(template, api_resp)
        subgraph_nodes = api_resp.get("subgraph", {}).get("node_count", 0)
        subgraph_rels  = api_resp.get("subgraph", {}).get("relationship_count", 0)
        cov = evidence_coverage(template, api_resp)
        print(f"  [RectorKG] answers={len(rkg_answers)}  "
              f"nodes={subgraph_nodes}  rels={subgraph_rels}  "
              f"lat={rkg_mean:.3f}s±{rkg_std:.3f}")

        # ---- Retrieval-only baseline(s) ----
        # Person-valued templates: the baseline returns as many answers as SCOPE
        # so precision is compared at equal depth.  tech_transfer: SCOPE's count
        # is small BECAUSE the temporal constraint filters; the unconstrained
        # baseline is allowed the full answer budget.
        top_k_bl = (_MAX_ANSWERS if template == "tech_transfer"
                    else (len(rkg_answers) or _MAX_ANSWERS))
        baselines: Dict[str, Dict[str, Any]] = {}
        if args.baseline == "legacy":
            print(f"  [Baseline] computing retrieval-only answers …")
            baseline_error_count = 0
            baseline_total_raw   = 0
            baseline_error_label = ""

            try:
                t_bl0 = time.perf_counter()
                with session_factory() as session:
                    if template == "expert_finding":
                        bl_answers, bl_all, bl_pool = baseline_expert_finding(
                            session, os_client, topic, unit, top_k=len(rkg_answers) or _MAX_ANSWERS
                        )
                        baseline_total_raw = bl_pool

                    elif template == "latent_collab":
                        bl_pairs, bl_pids, bl_pool = baseline_latent_collab(
                            session, os_client, topic, unit, top_k=len(rkg_answers) or _MAX_ANSWERS
                        )
                        bl_answers = bl_pairs
                        baseline_total_raw = bl_pool

                        # Count co-author violations across ALL candidate pairs
                        # (not just top-k) — shows how many pairs the baseline cannot
                        # distinguish from latent collaborators without a graph check
                        coauthors = coauthor_pairs_for(session, bl_pids)
                        baseline_error_count = len(coauthors)
                        baseline_error_label = (
                            f"co-author pairs in baseline candidate pool "
                            f"(out of {bl_pool:,} total pairs) that baseline cannot distinguish"
                        )

                    elif template == "tech_transfer":
                        bl_tt, baseline_total_raw, violations_count = baseline_tech_transfer(
                            session, unit, top_k=len(rkg_answers) or _MAX_ANSWERS
                        )
                        bl_answers = bl_tt
                        baseline_error_count = violations_count
                        baseline_error_label = "pub-patent pairs where patent predates publication (invalid)"

                bl_lat = time.perf_counter() - t_bl0

                # Measure baseline latency properly (multiple runs)
                bl_mean, bl_std, bl_times = measure_baseline_latency(
                    session_factory, os_client, template, topic, unit, n_runs=args.runs
                )
            except Exception as exc:
                print(f"  ERROR in baseline: {exc}")
                import traceback; traceback.print_exc()
                bl_answers = []
                bl_mean = bl_std = 0.0
                bl_times = []

            print(f"  [Baseline] answers={len(bl_answers)}  "
                  f"candidate_pool={baseline_total_raw:,}  lat={bl_mean:.3f}s±{bl_std:.3f}")


            baselines["legacy"] = {
                "type": "retrieval_only_opensearch_legacy",
                "description": (
                    "LEGACY: fuzzy multi_match over index _all (title only exists), "
                    "top-75 docs, people ranked by doc count then NAME."),
                "answers": bl_answers, "pool": baseline_total_raw,
                "violations": baseline_error_count,
                "violation_label": baseline_error_label,
                "lat": (bl_mean, bl_std, bl_times), "meta": {},
            }
        else:
            for vname in [v.strip() for v in args.baseline_variants.split(",") if v.strip()]:
                field = bm25.VARIANT_FIELDS[vname]
                print(f"  [Baseline {vname}] BM25 Model-2, N={args.baseline_depth} …")
                try:
                    with session_factory() as session:
                        res = run_bm25_baseline(session, os_client, template, topic, unit,
                                                top_k_bl, field, args.baseline_depth)
                    lat = measure_bm25_latency(session_factory, os_client, template, topic,
                                               unit, top_k_bl, field, args.baseline_depth,
                                               n_warmup=1, n_runs=args.runs)
                except Exception as exc:
                    import traceback; traceback.print_exc()
                    res = {"answers": [], "violations": 0, "violation_label": "",
                           "meta": {"error": str(exc)}}
                    lat = (0.0, 0.0, [])
                meta = res.get("meta", {})
                pool = (meta.get("pair_pool") if template == "latent_collab"
                        else meta.get("pool_pairs") if template == "tech_transfer"
                        else meta.get("candidate_pool", 0))
                baselines[vname] = {
                    "type": f"bm25_model2_{field}",
                    "description": (
                        "Balog et al. (2006) Model 2 over the full-corpus BM25 index "
                        f"scope_bm25_docs, field '{field}', N={args.baseline_depth}, "
                        "a(d,p)=1/|people(d)|, ties by person id. No keyword graph, "
                        "no co-authorship exclusion, no temporal constraint."),
                    "answers": res["answers"], "pool": pool or 0,
                    "violations": res.get("violations", 0),
                    "returned_violations": res.get("returned_violations"),
                    "violation_label": res.get("violation_label", ""),
                    "lat": lat, "meta": meta,
                    "answer_pids": res.get("answer_pids") or res.get("answer_pid_pairs"),
                    "scores": res.get("scores"),
                }
                print(f"  [Baseline {vname}] answers={len(res['answers'])} pool={pool} "
                      f"violations={res.get('violations', 0)} lat={lat[0]:.3f}s±{lat[1]:.3f}")

        primary = next(iter(baselines))
        bl_answers = baselines[primary]["answers"]
        baseline_total_raw = baselines[primary]["pool"]
        baseline_error_count = baselines[primary]["violations"]
        baseline_error_label = baselines[primary]["violation_label"]
        bl_mean, bl_std, bl_times = baselines[primary]["lat"]

        # ---- Overlap ----
        overlap = answer_overlap(rkg_answers, bl_answers)
        print(
            f"  [Overlap]  shared={overlap['shared']}/{overlap['rectorkg_k']}  "
            f"({overlap['overlap_pct']}%)  "
            f"only_RKG={overlap['only_in_rectorkg']}  "
            f"only_baseline={overlap['only_in_baseline']}"
        )
        if baseline_error_count > 0:
            print(f"  [Baseline errors]  {baseline_error_count} {baseline_error_label}")
        else:
            print(f"  [Baseline errors]  0")

        # ---- LLM comparison (optional) ----
        llm_result: Dict[str, Any] = {"enabled": False}
        if llm_clients:
            per_model: List[Dict[str, Any]] = []
            for client in llm_clients:
                try:
                    # Rate limits and provider blips are transient.  Retrying
                    # here keeps a momentary 429 from leaving this model with
                    # no data for this query, which would quietly shrink the
                    # denominator of its aggregate grounding rate.
                    last_exc = None
                    allow_live = (not args.llm_replay_only) or \
                        ((client.model, qid) in reissue_allowed)
                    for attempt in range(1, _QUERY_ATTEMPTS + 1):
                        try:
                            llm_parsed, llm_raw, llm_lat = llm_answers(
                                client, template, question,
                                len(rkg_answers) or _MAX_ANSWERS,
                                variant=args.prompt_variant,
                                allow_live=allow_live,
                            )
                            last_exc = None
                            break
                        except ReplayMiss as exc:
                            last_exc = exc
                            break
                        except Exception as exc:
                            last_exc = exc
                            if attempt < _QUERY_ATTEMPTS:
                                time.sleep(_QUERY_BACKOFF_S * attempt)
                    if last_exc is not None:
                        raise last_exc
                    rclass = classify_llm_response(llm_raw, template)
                    llm_vs_rkg = answer_overlap(rkg_answers, llm_parsed)
                    llm_vs_bl  = answer_overlap(bl_answers,  llm_parsed)
                    grounding  = ground_answers(grounder, template, llm_parsed)
                    hr = grounding["hallucination_rate_pct"]
                    print(
                        f"  [LLM] {client.model:42s} answers={len(llm_parsed):2d}  "
                        f"lat={llm_lat:5.2f}s  overlap_RKG={llm_vs_rkg['overlap_pct']:5.1f}%  "
                        f"ungrounded={grounding['not_in_graph']}/{grounding['entities_named']}"
                        + (f" ({hr}%)" if hr is not None else "")
                    )
                    per_model.append({
                        "provider": client.provider,
                        "model": client.model,
                        "answer_count": len(llm_parsed),
                        "response_class": rclass,
                        "reissued_after_transport_error":
                            (client.model, qid) in reissue_allowed,
                        "overlap_with_baselines": {
                            bn: answer_overlap(bv["answers"], llm_parsed)
                            for bn, bv in baselines.items()},
                        "latency_s": round(llm_lat, 3),
                        "from_cache": client.last_from_cache,
                        "raw_response": llm_raw,
                        "answers_sample": [str(a) for a in llm_parsed[:5]],
                        "answers_full": list(llm_parsed),
                        "overlap_with_rectorkg": llm_vs_rkg,
                        "overlap_with_baseline": llm_vs_bl,
                        "grounding": grounding,
                        "provenance": None,
                        "supporting_paths": None,
                    })
                except Exception as exc:
                    print(f"  [LLM] {client.model}: ERROR: {exc}")
                    per_model.append({"provider": client.provider,
                                      "model": client.model, "error": str(exc),
                                      "response_class": classify_llm_response(
                                          None, template, error=str(exc))})
            llm_result = {
                "enabled": True,
                "models": per_model,
                "note": (
                    "LLM has no access to TU Wien institutional data. Answers are based "
                    "on training-data knowledge only. No provenance, no constraint "
                    "enforcement, no data sovereignty. Latency is a SINGLE unreplicated "
                    "sample (n=1) and is NOT comparable to the n=runs latencies above."
                ),
            }

        # Persist the cache after every query rather than only at the end:
        # a long sweep that is interrupted must not discard the generations it
        # already paid for, and resuming should replay them.
        if llm_clients:
            llm_cache.save()

        query_results.append({
            "id": qid,
            "template": template,
            "topic": topic,
            "unit": unit,
            "question": question,
            "rectorkg": {
                "answer_count": len(rkg_answers),
                "subgraph_nodes": subgraph_nodes,
                "subgraph_rels": subgraph_rels,
                "latency_mean_s": round(rkg_mean, 4),
                "latency_std_s": round(rkg_std, 4),
                "latency_runs_s": [round(t, 4) for t in rkg_times],
                "evidence_coverage": cov,
                "answers_sample": [str(a) for a in rkg_answers[:5]],
                "answers_full": list(rkg_answers),
            },
            "baselines": {
                bn: {
                    "type": bv["type"],
                    "description": bv["description"],
                    "answer_count": len(bv["answers"]),
                    "candidate_pool_size": bv["pool"],
                    "constraint_violations_in_pool": bv["violations"],
                    "constraint_violations_returned": bv.get("returned_violations"),
                    "violation_type": bv["violation_label"] or None,
                    "latency_mean_s": round(bv["lat"][0], 4),
                    "latency_std_s": round(bv["lat"][1], 4),
                    "latency_runs_s": [round(t, 4) for t in bv["lat"][2]],
                    "meta": bv.get("meta", {}),
                    "answer_ids": bv.get("answer_pids"),
                    "scores": bv.get("scores"),
                    "answers_full": list(bv["answers"]),
                    "overlap_with_rectorkg": answer_overlap(rkg_answers, bv["answers"]),
                }
                for bn, bv in baselines.items()
            },
            "baseline_primary": primary,
            "baseline": {
                "type": baselines[primary]["type"],
                "description": baselines[primary]["description"],
                "answer_count": len(bl_answers),
                "candidate_pool_size": baseline_total_raw,
                "latency_mean_s": round(bl_mean, 4),
                "latency_std_s": round(bl_std, 4),
                "latency_runs_s": [round(t, 4) for t in bl_times],
                "answers_sample": [str(a) for a in bl_answers[:5]],
                "answers_full": list(bl_answers),
            },
            "llm": llm_result,
            "comparison": {
                **overlap,
                "baseline_constraint_violations": baseline_error_count,
                "baseline_violation_type": baseline_error_label or None,
            },
        })

    # ---- Summary ----
    print(f"\n{'='*62}")
    print("  SUMMARY")
    print(f"{'='*62}")
    for r in query_results:
        if "error" in r:
            print(f"  {r['id']:3s}  ERROR: {r['error']}")
            continue
        cmp = r["comparison"]
        print(
            f"  {r['id']:3s}  {r['template']:16s}  "
            f"overlap={cmp['shared']}/{r['rectorkg']['answer_count']} ({cmp['overlap_pct']}%)  "
            f"RKG_lat={r['rectorkg']['latency_mean_s']:.3f}s  "
            f"BL_lat={r['baseline']['latency_mean_s']:.3f}s  "
            + (f"violations={cmp['baseline_constraint_violations']}" if cmp['baseline_constraint_violations'] > 0 else "violations=0")
        )

    # ---- Aggregate violation counts ----
    total_violations = sum(
        r["comparison"]["baseline_constraint_violations"]
        for r in query_results if "comparison" in r
    )
    rkg_mean_lat = statistics.mean(
        r["rectorkg"]["latency_mean_s"]
        for r in query_results if "rectorkg" in r
    )
    bl_mean_lat = statistics.mean(
        r["baseline"]["latency_mean_s"]
        for r in query_results if "baseline" in r
    )
    baseline_latency_by_variant = {}
    for r in query_results:
        for bn, bv in (r.get("baselines") or {}).items():
            baseline_latency_by_variant.setdefault(bn, []).append(bv["latency_mean_s"])
    baseline_latency_by_variant = {k: round(statistics.mean(v), 4)
                                   for k, v in baseline_latency_by_variant.items()}
    response_class_counts: Dict[str, Dict[str, int]] = {}
    for r in query_results:
        for m in (r.get("llm", {}) or {}).get("models", []) or []:
            c = (m.get("response_class") or {}).get("class")
            if c:
                d = response_class_counts.setdefault(m["model"], {})
                d[c] = d.get(c, 0) + 1

    # ---- Aggregate LLM grounding per model ----
    llm_grounding_summary: Dict[str, Any] = {}
    for r in query_results:
        for m in (r.get("llm", {}) or {}).get("models", []) or []:
            if "grounding" not in m:
                continue
            acc = llm_grounding_summary.setdefault(m["model"], {
                "entities_named": 0, "not_in_graph": 0,
                "queries": 0, "empty_answers": 0, "tier_counts": {},
            })
            acc["entities_named"] += m["grounding"]["entities_named"]
            acc["not_in_graph"]   += m["grounding"]["not_in_graph"]
            acc["queries"]        += 1
            if m["answer_count"] == 0:
                acc["empty_answers"] += 1
            for tier, cnt in m["grounding"]["tier_counts"].items():
                acc["tier_counts"][tier] = acc["tier_counts"].get(tier, 0) + cnt
    for _model, acc in llm_grounding_summary.items():
        tot = acc["entities_named"]
        acc["hallucination_rate_pct"] = (
            round(acc["not_in_graph"] / tot * 100, 1) if tot else None
        )

    if llm_grounding_summary:
        print("\n  LLM grounding — entities named that are ABSENT from the SCOPE graph:")
        for _model, acc in sorted(llm_grounding_summary.items()):
            hr = acc["hallucination_rate_pct"]
            print(
                f"    {_model:42s} {acc['not_in_graph']:4d}/{acc['entities_named']:<5d}"
                f" = {hr if hr is not None else 'n/a'}%"
                f"   (empty answers: {acc['empty_answers']}/{acc['queries']} queries)"
            )

    print(f"\n  RectorKG mean latency : {rkg_mean_lat:.3f}s")
    print(f"  Baseline mean latency : {bl_mean_lat:.3f}s")
    print(f"  Total baseline constraint violations: {total_violations}")

    # ---- Serialise ----
    def _ser(obj):
        if isinstance(obj, frozenset):
            return sorted(obj)
        if isinstance(obj, set):
            return sorted(str(x) for x in obj)
        return obj

    report = {
        "evaluation_date": time.strftime("%Y-%m-%d"),
        "script": "scripts/evaluate_rectorkg_current.py",
        "evaluation_design": (
            "Comparison of SCOPE (graph-grounded) against retrieval-only baselines. "
            + ("bm25: Balog Model-2 document-centric expert finding over the full-corpus "
               "BM25 index scope_bm25_docs (every person-linked Publication and Project), "
               "variants B-text (title+abstract) and B-text+kw (+ keyword strings); "
               "no co-authorship exclusion for latent_collab and no temporal ordering "
               "constraint for tech_transfer."
               if args.baseline == "bm25" else
               "LEGACY baseline: fuzzy multi_match over index _all (1,988 docs, title "
               "only), people ranked by document count then name.")
        ),
        "prompt_variant": args.prompt_variant,
        "baseline_mode": args.baseline,
        "baseline_depth": args.baseline_depth if args.baseline == "bm25" else 75,
        "baseline_variants": (args.baseline_variants.split(",")
                              if args.baseline == "bm25" else ["legacy"]),
        "llm_replay_only": args.llm_replay_only,
        "llm_reissued_calls": sorted([list(x) for x in reissue_allowed]),
        "latency_protocol": f"1 warm-up + {args.runs} timed runs for SCOPE (HTTP) "
                            "and for every baseline (in-process Neo4j+OpenSearch)",
        "query_suite_source": suite_source,
        "query_count": len(query_suite),
        "api_url": args.api_url,
        "neo4j_uri": args.neo4j_uri,
        "graph_snapshot": snap,
        "summary": {
            "rectorkg_mean_latency_s": round(rkg_mean_lat, 4),
            "baseline_mean_latency_s": round(bl_mean_lat, 4),
            "baseline_mean_latency_by_variant_s": baseline_latency_by_variant,
            "llm_response_classes": response_class_counts,
            "total_baseline_constraint_violations": total_violations,
            "llm_grounding": llm_grounding_summary,
            "llm_models_requested": [c.model for c in llm_clients]
                                    + [d["model"] for d in llm_models_dropped],
            "llm_models_connected": [c.model for c in llm_clients],
            "llm_models_dropped": llm_models_dropped,
        },
        "query_results": query_results,
    }

    if llm_clients:
        llm_cache.save()
        st = llm_cache.stats()
        print(f"\n  LLM cache: {st['entries']} entries  "
              f"({st['hits']} hits, {st['misses']} misses)  -> {args.llm_cache}")

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=_ser)
    print(f"\nReport written to {out}")
    driver.close()


if __name__ == "__main__":
    main()
