#!/usr/bin/env python3
"""
Relevance adjudication for the Chapter 5 evaluation, using Jev.

WHY THIS EXISTS
---------------
The evaluation compares three kinds of system (graph-grounded, retrieval-only,
external LLM) and finds that they return almost completely disjoint answers.
Disjointness alone is uninterpretable: it says the systems disagree, not which
of them is right.  Converting disagreement into precision needs relevance
labels, and there were none.

Jev (TypeSafe AI) supplies them as typed, calibrated decisions rather than
prose.  Using a *generative* model as judge would be circular — grading
generated answers with a generator, non-deterministically, then parsing prose
back into a number.  A schema-constrained decision model avoids all three
problems and matches the replayable-determinism argument the thesis makes.

HOW A JUDGEMENT IS KEPT HONEST
------------------------------
* The judge is BLIND to which system proposed a person.  It sees only a name
  and that person's publication titles drawn from the graph.
* Evidence is capped and ordered deterministically so two arms proposing the
  same person are judged on identical evidence.
* A person absent from the graph has NO evidence to judge.  That is recorded as
  `unverifiable`, never as a negative — an institution cannot verify such a
  claim either, which is the auditability point rather than a scoring failure.

KNOWN BIAS, STATED PLAINLY
--------------------------
Evidence comes from the same graph SCOPE ranks over, which favours SCOPE.  The
mitigation is that judgement uses raw titles only — never the graph's
ranking, scores, or the keyword normalisation SCOPE applies — so an arm cannot
win merely by having been built on the same store.  The residual advantage
must be disclosed wherever these numbers appear.

EVIDENCE VERSIONS (--evidence v1|v2)
------------------------------------
v1  (reproduces every ``*_20261008`` artefact; cache ``jev_cache.json``)
    At most 25 titles per person, the first 25 in ALPHABETICAL order, from
    ``(:Person)-[:AUTHORED|PARTICIPATED_IN|INVENTED]->(x)`` with ``x.title``.
    Project nodes carry ``title_en`` / ``title_original`` but no ``title``, so
    v1 in fact showed publication and patent titles only, never projects.  In
    the 2026-10-08 runs 563 of 959 (defensive) and 702 of 1,274 (neutral)
    judged person-topic pairs hit the cap: for prolific researchers the judge
    saw an arbitrary alphabetical slice (titles starting with digits, "A..."
    and "B..."), which two examiners flagged as a validity flaw.  The state
    was labelled "Publication titles" although a few were patent titles.

v2  (default since 2026-10-11; artefacts ``*_20261011``; cache
    ``jev_cache_20261011.json``)
    ALL distinct titles of the person's publications, projects
    (``title_en``, else ``title_original``) and patents, grouped and LABELLED
    by type in the state ("Publication titles (n):", "Project titles (n):",
    "Patent titles (n):").  Duplicates are removed per type after case and
    whitespace folding; within a type, titles are listed in case-folded
    alphabetical order (the order carries no relevance signal and, since
    nothing is cut, no longer decides what the judge sees).
    Why "all": Jev's decisions endpoint accepts about 32,000 input tokens
    (measured 2026-10-11 on the most prolific person in the
    graph, 675 titles = 80,254 state characters = 22,069 input tokens:
    accepted; a padded state of 31,939 tokens: accepted; ~33,000 tokens:
    HTTP 400 ``max_tokens_exceeded``).  Every person therefore fits whole.
    Safety net, used only if a person's titles exceed ``MAX_EVIDENCE_CHARS``
    (88,000 characters, ~24k tokens) or the endpoint still reports
    ``max_tokens_exceeded``: a seeded random sample, stratified by type in
    proportion to the type counts (largest remainder, at least one title per
    non-empty type), seeded by ``EVIDENCE_SEED`` and the person's sorted node
    uids.  The sample is a function of the PERSON only -- never of the topic,
    the proposing arm or the verdict -- so it is topic-independent and
    reproducible, and the state then says "showing k of n, random sample".
    Verdicts record ``evidence_version``, ``evidence_total``,
    ``evidence_count`` (shown), ``evidence_by_type`` and ``evidence_sampled``.
    The only wording change in the question is the evidence descriptor:
    "Based only on these publication titles" becomes "Based only on these
    publication, project and patent titles", so the instruction describes
    the state truthfully.  The question itself ("is this researcher an
    expert on <topic>?"), both criteria, the evidence-strength score
    question, the thresholds tau = 0.5 / 0.8 and the strict / lenient
    verification rules are unchanged.  Topic selection
    (filter_topics_jev.py) judges topic terms, not people, and is unaffected.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

from llm_grounding import _tokens, _norm

JEV_ENDPOINT = "https://openrouter.ai/api/alpha/decisions"
JEV_MODEL    = "typesafe/jev-1.13"

_JEV_ATTEMPTS  = 6     # retries before a judgement is surfaced as an error
_JEV_BACKOFF_S = 4.0   # exponential backoff base; 429/529 under load
_JEV_BACKOFF_MAX_S = 60.0

# ---- evidence versions (see module docstring) ----
EVIDENCE_V1 = "v1"
EVIDENCE_V2 = "v2"
EVIDENCE_VERSIONS = (EVIDENCE_V1, EVIDENCE_V2)
DEFAULT_EVIDENCE = EVIDENCE_V2

# v1 evidence cap per person (alphabetical slice).  Kept only to reproduce the
# 2026-10-08 artefacts.
MAX_EVIDENCE_TITLES = 25

# v2: budget for the listed titles (sum of len(title) + 3 per line).  Jev
# accepts ~32k input tokens; observed text runs at ~3.6 chars/token, so 88k
# characters (~24k tokens) leaves room for the header and the questions.
MAX_EVIDENCE_CHARS = 88_000
EVIDENCE_SEED = 20261011
TYPE_ORDER = ("publication", "project", "patent")
TYPE_HEADINGS = {"publication": "Publication titles", "project": "Project titles",
                 "patent": "Patent titles"}

# A person is counted as relevant at or above this probability.  Reported
# alongside a stricter threshold so the headline never rests on one cut-off.
RELEVANCE_THRESHOLD        = 0.5
RELEVANCE_THRESHOLD_STRICT = 0.8


class JevError(RuntimeError):
    pass


class JevInputTooLong(JevError):
    """HTTP 400 max_tokens_exceeded: the state does not fit; never retried as-is."""


class JevClient:
    """Minimal client for the OpenRouter decisions endpoint.

    Deliberately uses urllib rather than the typesafe SDK: the SDK requires
    Python 3.10+ and this project runs on 3.9.
    """

    def __init__(self, api_key: str, cache=None, model: str = JEV_MODEL,
                 request_extra: Optional[Dict[str, Any]] = None) -> None:
        self.api_key = api_key
        # Extra top-level request fields (e.g. OpenRouter provider routing
        # {"provider": {"zdr": true, "data_collection": "deny"}}).  Sent with
        # live requests but NOT part of the cache key, so routing options do
        # not invalidate earlier judgements of the same state and questions.
        self.request_extra = dict(request_extra or {})
        self.cache   = cache
        self.model   = model
        self.calls   = 0
        self.cost    = 0.0
        self.input_tokens = 0
        self.retries = 0
        self.rate_limited = 0

    def decide(self, state: str, questions: Dict[str, Any]) -> Dict[str, Any]:
        payload = {"model": self.model, "state": state, "questions": questions}
        cache_key = json.dumps(payload, sort_keys=True, ensure_ascii=False)

        if self.cache is not None:
            hit = self.cache.get("openrouter-decisions", self.model, cache_key)
            if hit is not None:
                return json.loads(hit[0])

        # Retried: the service returns 429/529 under load, and a dropped
        # judgement would silently shrink a denominator or, worse, silently
        # remove a topic from the query suite.
        body = None
        last = None
        for attempt in range(1, _JEV_ATTEMPTS + 1):
            req = urllib.request.Request(
                JEV_ENDPOINT,
                data=json.dumps({**payload, **self.request_extra}).encode("utf-8"),
                headers={"Authorization": f"Bearer {self.api_key}",
                         "Content-Type": "application/json"},
            )
            wait = min(_JEV_BACKOFF_MAX_S, _JEV_BACKOFF_S * 2 ** (attempt - 1))
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    body = json.loads(resp.read())
                last = None
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read()[:300]
                if exc.code == 400 and b"max_tokens_exceeded" in detail:
                    raise JevInputTooLong(f"400: {detail!r}")
                last = JevError(f"{exc.code}: {detail!r}")
                if 400 <= exc.code < 500 and exc.code not in (408, 409, 425, 429):
                    raise last            # client error: retrying cannot help
                if exc.code == 429:
                    self.rate_limited += 1
                    ra = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        wait = max(wait, min(_JEV_BACKOFF_MAX_S, float(ra)))
                    except (TypeError, ValueError):
                        pass
            except Exception as exc:          # transport-level failures
                last = JevError(str(exc))
            self.retries += 1
            if attempt < _JEV_ATTEMPTS:
                time.sleep(wait)
        if last is not None:
            raise last

        if "answers" not in body:
            raise JevError(f"unexpected response shape: {str(body)[:200]}")

        self.calls += 1
        self.cost  += body.get("usage", {}).get("cost", 0.0)
        self.input_tokens += body.get("usage", {}).get("input_tokens", 0) or 0

        if self.cache is not None:
            self.cache.put("openrouter-decisions", self.model, cache_key,
                           json.dumps(body, ensure_ascii=False), 0.0)
        return body


# ---------------------------------------------------------------------------
# v2 evidence: pure helpers (no I/O, unit-tested)
# ---------------------------------------------------------------------------

Item = Tuple[str, str]   # (type, title), type in TYPE_ORDER


def _fold(title: str) -> str:
    return " ".join(str(title).split()).casefold()


def normalise_items(rows: Sequence[Item]) -> List[Item]:
    """Distinct (type, title) items, deduplicated per type after case and
    whitespace folding, in a fixed order: type (TYPE_ORDER), then folded title.

    Of several spellings of one title the lexicographically smallest is kept,
    so the result does not depend on the order the database returned rows in.
    """
    best: Dict[Tuple[str, str], str] = {}
    for typ, title in rows:
        if typ not in TYPE_HEADINGS or title is None:
            continue
        t = " ".join(str(title).split())
        if not t:
            continue
        k = (typ, _fold(t))
        if k not in best or t < best[k]:
            best[k] = t
    order = {t: i for i, t in enumerate(TYPE_ORDER)}
    return [(typ, best[(typ, f)]) for typ, f in
            sorted(best, key=lambda k: (order[k[0]], k[1], best[k]))]


def evidence_chars(items: Sequence[Item]) -> int:
    """Characters the items occupy in the state ("- " + title + newline)."""
    return sum(len(t) + 3 for _, t in items)


def evidence_seed(uids: Sequence[str]) -> int:
    """Seed for the safety-net sample: the person's node uids and a fixed seed.
    Deliberately NOT a function of the topic, the arm or anything judged."""
    h = hashlib.sha256(("%d|" % EVIDENCE_SEED + "|".join(sorted(map(str, uids))))
                       .encode("utf-8")).hexdigest()
    return int(h[:16], 16)


def _proportional(counts: Dict[str, int], n: int) -> Dict[str, int]:
    """Largest-remainder allocation of n slots over types, >=1 per non-empty type."""
    types = [t for t in TYPE_ORDER if counts.get(t, 0) > 0]
    total = sum(counts[t] for t in types)
    if n >= total:
        return {t: counts[t] for t in types}
    n = max(n, len(types))
    alloc = {t: 1 for t in types}
    rest = n - len(types)
    quotas = {t: rest * (counts[t] - 1) / max(1, total - len(types)) for t in types}
    for t in types:
        alloc[t] += min(counts[t] - 1, int(quotas[t]))
    left = n - sum(alloc.values())
    for t in sorted(types, key=lambda t: (-(quotas[t] - int(quotas[t])), TYPE_ORDER.index(t))):
        if left <= 0:
            break
        if alloc[t] < counts[t]:
            alloc[t] += 1
            left -= 1
    return alloc


def select_evidence(items: Sequence[Item], uids: Sequence[str],
                    budget_chars: int = MAX_EVIDENCE_CHARS
                    ) -> Tuple[List[Item], Dict[str, Any]]:
    """All items if they fit the budget; otherwise a seeded, type-stratified
    random sample that fits.  Returns (shown items in display order, meta)."""
    items = list(items)
    by_type: Dict[str, List[Item]] = {t: [] for t in TYPE_ORDER}
    for it in items:
        by_type[it[0]].append(it)
    totals = {t: len(v) for t, v in by_type.items() if v}
    meta = {"evidence_total": len(items), "evidence_total_by_type": totals,
            "evidence_sampled": False}
    if evidence_chars(items) <= budget_chars:
        meta.update({"evidence_count": len(items), "evidence_by_type": dict(totals)})
        return items, meta
    rng = random.Random(evidence_seed(uids))
    shuffled = {}
    for t in TYPE_ORDER:
        lst = list(by_type[t])
        rng.shuffle(lst)
        shuffled[t] = lst

    def take(n: int) -> List[Item]:
        alloc = _proportional(totals, n)
        chosen = set()
        for t, k in alloc.items():
            chosen.update(shuffled[t][:k])
        return [it for it in items if it in chosen]   # keep display order

    lo, hi = len(totals), len(items)
    while lo < hi:                       # largest n whose sample fits
        mid = (lo + hi + 1) // 2
        if evidence_chars(take(mid)) <= budget_chars:
            lo = mid
        else:
            hi = mid - 1
    shown = take(lo)
    meta.update({"evidence_sampled": True, "evidence_count": len(shown),
                 "evidence_by_type": {t: sum(1 for it in shown if it[0] == t)
                                      for t in totals},
                 "evidence_seed": EVIDENCE_SEED, "evidence_budget_chars": budget_chars})
    return shown, meta


def format_state_v2(name: str, shown: Sequence[Item], meta: Dict[str, Any]) -> str:
    lines = [f"Researcher: {name}"]
    totals = meta.get("evidence_total_by_type", {})
    for t in TYPE_ORDER:
        ts = [title for typ, title in shown if typ == t]
        if not ts:
            continue
        n_all = totals.get(t, len(ts))
        head = (f"{TYPE_HEADINGS[t]} ({len(ts)}):" if len(ts) == n_all else
                f"{TYPE_HEADINGS[t]} (showing {len(ts)} of {n_all}, random sample):")
        lines.append(head)
        lines.extend("- " + x for x in ts)
    return "\n".join(lines)


def build_questions(topic: str, evidence_version: str = DEFAULT_EVIDENCE) -> Dict[str, Any]:
    """The two questions put to Jev.  v1 wording is byte-identical to the
    2026-10-08 runs; v2 differs only in the evidence descriptor."""
    descriptor = ("publication titles" if evidence_version == EVIDENCE_V1
                  else "publication, project and patent titles")
    return {
        "is_expert": {
            "type": "noul",
            "instructions": (
                f"Based only on these {descriptor}, is this researcher an "
                f"expert on {topic}?"
            ),
            "criteria": {
                "true":  f"The titles show direct, substantial work on {topic}",
                "false": f"The titles show no meaningful work on {topic}",
            },
        },
        "evidence_strength": {
            "type": "score",
            "instructions": f"How strong is the evidence of expertise on {topic}?",
            "criteria": ["None", "Weak", "Moderate", "Strong"],
        },
    }


_V1_QUERY = """
    MATCH (p:Person)-[:AUTHORED|PARTICIPATED_IN|INVENTED]->(x)
    WHERE p.uid IN $uids AND x.title IS NOT NULL
    RETURN DISTINCT x.title AS title
    ORDER BY title
    LIMIT $limit
"""

_V2_QUERY = """
    MATCH (p:Person)-[:AUTHORED|PARTICIPATED_IN|INVENTED]->(x)
    WHERE p.uid IN $uids
    WITH x, CASE WHEN x:Publication THEN 'publication'
                 WHEN x:Project THEN 'project'
                 WHEN x:Patent THEN 'patent' ELSE NULL END AS typ,
         coalesce(x.title, x.title_en, x.title_original) AS title
    WHERE typ IS NOT NULL AND title IS NOT NULL
    RETURN DISTINCT typ, title
"""


class EvidenceProvider:
    """Looks up a person's evidence titles by canonical name or node uids.

    ``evidence`` selects the evidence version (module docstring): ``v1``
    returns a list of title strings (alphabetical, capped at 25), ``v2`` a list
    of ``(type, title)`` items covering everything the person has.
    """

    def __init__(self, driver, database: str = "neo4j",
                 evidence: str = DEFAULT_EVIDENCE) -> None:
        if evidence not in EVIDENCE_VERSIONS:
            raise ValueError(f"unknown evidence version {evidence!r}")
        self.evidence = evidence
        self._by_tokens: Dict[Any, List[str]] = {}
        with driver.session(database=database) as session:
            rows = session.run(
                """
                MATCH (p:Person)
                RETURN p.uid AS uid,
                       coalesce(p.name, trim(coalesce(p.first_name,'') + ' ' +
                                coalesce(p.last_name,''))) AS full_name
                """
            )
            for r in rows:
                toks = _tokens(r["full_name"])
                if toks:
                    self._by_tokens.setdefault(toks, []).append(r["uid"])
        self._driver   = driver
        self._database = database
        self._cache: Dict[Any, List[Any]] = {}

    def uids_for(self, name: str) -> List[str]:
        return list(self._by_tokens.get(_tokens(name), []))

    def items_for_uids(self, uids: Sequence[str]) -> List[Any]:
        key = ("uids",) + tuple(sorted(map(str, uids)))
        if key in self._cache:
            return self._cache[key]
        for attempt in range(4):        # a dropped bolt connection is transient
            try:
                with self._driver.session(database=self._database) as session:
                    if self.evidence == EVIDENCE_V1:
                        rows = session.run(_V1_QUERY, uids=list(uids),
                                           limit=MAX_EVIDENCE_TITLES)
                        out: List[Any] = [r["title"] for r in rows]
                    else:
                        rows = session.run(_V2_QUERY, uids=list(uids))
                        out = normalise_items([(r["typ"], r["title"]) for r in rows])
                break
            except Exception as exc:   # neo4j ServiceUnavailable / SessionExpired
                if attempt == 3 or exc.__class__.__module__.split(".")[0] != "neo4j":
                    raise
                time.sleep(2 * (attempt + 1))
        self._cache[key] = out
        return out

    def titles_for(self, name: str) -> List[Any]:
        """Evidence for every person matching this name exactly (token set).

        v1: alphabetical, capped -- the 2026-10-08 behaviour.  v2: all items.
        """
        toks = _tokens(name)
        if not toks:
            return []
        uids = self._by_tokens.get(toks, [])
        if not uids:
            return []
        return self.items_for_uids(uids)

    def is_in_graph(self, name: str) -> bool:
        return bool(self._by_tokens.get(_tokens(name)))


# ---------------------------------------------------------------------------
# Lenient (tiered) verification
# ---------------------------------------------------------------------------
#
# The strict rule above verifies a name only on an EXACT token-set match.
# SCOPE's names are read out of the graph, so they always pass; an LLM that
# writes the same person differently ("M. Orduvan", "Orduvan, Malena", a
# missing middle name) does not, and its answer is reported as unverifiable.
# Groundedness, by contrast, accepts surname+initial and surname-only matches.
# Verification therefore used a stricter rule than grounding, and the
# difference fell entirely on the LLM arms.
#
# PersonResolver applies the grounding tiers to verification:
#   * an identity is the class of Person nodes sharing one full-name token set
#     (exactly the unit the strict rule already merges);
#   * tiers are tried in order exact -> surname+initial -> surname-only;
#   * at the first tier that matches anything, a name matching exactly ONE
#     identity is VERIFIED as that identity; a name matching SEVERAL is
#     AMBIGUOUS and is not judged.  Picking the best-scoring candidate would
#     let the judge's verdict choose the identity, favouring the arm judged.
#   * no match at any tier is ABSENT.
#
# The judge is shown the identity's canonical graph name, never the spelling a
# system used, so all name variants that resolve to the same identity produce
# the same Jev payload and therefore share one cached verdict.  The payload
# cache key itself is unchanged, so existing cache entries stay valid.

VERIFIED = "verified"
AMBIGUOUS = "ambiguous"
ABSENT = "absent"
TIER_EXACT = "exact"
TIER_SURNAME_INIT = "surname_initial"
TIER_SURNAME_ONLY = "surname_only"


def identity_key(tokens) -> str:
    return " ".join(sorted(tokens))


class PersonResolver:
    """Tiered name -> identity resolution over the Person nodes of the graph."""

    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        """``rows``: dicts with uid, full_name, first_name, last_name."""
        self.uids: Dict[str, List[str]] = {}
        names: Dict[str, Dict[str, int]] = {}
        self._surname_init: Dict[Tuple[str, str], set] = {}
        self._surname: Dict[str, set] = {}
        for r in rows:
            toks = _tokens(r.get("full_name") or "")
            if not toks:
                continue
            key = identity_key(toks)
            self.uids.setdefault(key, []).append(str(r["uid"]))
            nm = str(r.get("full_name")).strip()
            names.setdefault(key, {})
            names[key][nm] = names[key].get(nm, 0) + 1
            last_n = _norm(r.get("last_name") or "")
            first_n = _norm(r.get("first_name") or "")
            if last_n:
                self._surname.setdefault(last_n, set()).add(key)
                if first_n:
                    self._surname_init.setdefault((last_n, first_n[0]), set()).add(key)
        # canonical display name: most frequent spelling, ties alphabetical
        self.canonical: Dict[str, str] = {
            k: sorted(v.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            for k, v in names.items()
        }
        for k in self.uids:
            self.uids[k].sort()

    @classmethod
    def from_driver(cls, driver, database: str = "neo4j") -> "PersonResolver":
        with driver.session(database=database) as session:
            rows = [r.data() for r in session.run(
                """
                MATCH (p:Person)
                RETURN p.uid AS uid,
                       coalesce(p.name, trim(coalesce(p.first_name,'') + ' ' +
                                coalesce(p.last_name,''))) AS full_name,
                       p.first_name AS first_name, p.last_name AS last_name
                """)]
        return cls(rows)

    def resolve(self, name: str, allow_surname_only: bool = True) -> Dict[str, Any]:
        toks = _tokens(name)
        if not toks:
            return {"name": name, "status": ABSENT, "tier": None, "candidates": 0}
        key = identity_key(toks)
        if key in self.uids:
            return self._hit(name, TIER_EXACT, {key})
        found: set = set()
        for surname in toks:
            for other in toks:
                if other != surname:
                    found |= self._surname_init.get((surname, other[0]), set())
        if found:
            return self._hit(name, TIER_SURNAME_INIT, found)
        if allow_surname_only:
            for surname in toks:
                found |= self._surname.get(surname, set())
            if found:
                return self._hit(name, TIER_SURNAME_ONLY, found)
        return {"name": name, "status": ABSENT, "tier": None, "candidates": 0}

    def _hit(self, name: str, tier: str, keys: set) -> Dict[str, Any]:
        if len(keys) == 1:
            k = next(iter(keys))
            return {"name": name, "status": VERIFIED, "tier": tier, "candidates": 1,
                    "identity": k, "canonical_name": self.canonical[k],
                    "uids": self.uids[k]}
        return {"name": name, "status": AMBIGUOUS, "tier": tier,
                "candidates": len(keys)}


def titles_for_uids(evidence: "EvidenceProvider", uids: List[str]) -> List[Any]:
    """Same evidence query as EvidenceProvider.titles_for, keyed on uids."""
    return evidence.items_for_uids(uids)


def judge_resolved(client: "JevClient", evidence: "EvidenceProvider",
                   resolution: Dict[str, Any], topic: str) -> Dict[str, Any]:
    """Judge a name under the lenient rule.  Only VERIFIED names are judged."""
    base = {"name": resolution["name"], "topic": topic,
            "resolution": resolution["status"], "tier": resolution.get("tier"),
            "identity": resolution.get("identity")}
    if resolution["status"] != VERIFIED:
        return {**base, "verifiable": False, "noul": None}
    titles = titles_for_uids(evidence, resolution["uids"])
    if not titles:
        return {**base, "resolution": "no_evidence", "verifiable": False, "noul": None}
    v = _judge_titles(client, resolution["canonical_name"], titles, topic,
                      evidence.evidence, resolution["uids"])
    return {**base, **v, "judged_as": resolution["canonical_name"]}


def _judge_titles(client: "JevClient", name: str, titles: List[Any],
                  topic: str, evidence_version: str = EVIDENCE_V1,
                  uids: Sequence[str] = ()) -> Dict[str, Any]:
    questions = build_questions(topic, evidence_version)
    meta: Dict[str, Any] = {}
    if evidence_version == EVIDENCE_V1:
        state = "Researcher: {}\nPublication titles:\n{}".format(
            name, "\n".join("- " + t for t in titles))
        body = client.decide(state, questions)
        count = len(titles)
    else:
        budget = MAX_EVIDENCE_CHARS
        for _ in range(8):
            shown, meta = select_evidence(titles, uids, budget)
            state = format_state_v2(name, shown, meta)
            try:
                body = client.decide(state, questions)
                break
            except JevInputTooLong:
                # deterministic shrink from what was actually sent; topic-free
                budget = int(min(budget, evidence_chars(shown)) * 0.8)
        else:
            raise JevInputTooLong(f"evidence for {name!r} does not fit after shrinking")
        count = meta["evidence_count"]
    ans = body["answers"]
    noul = ans["is_expert"]["noul"]
    out = {
        "verifiable": True,
        "in_graph": True,
        "evidence_count": count,
        "noul": noul,
        "score": ans["evidence_strength"]["score"],
        "confidence": ans["evidence_strength"].get("confidence"),
        "relevant": noul >= RELEVANCE_THRESHOLD,
        "relevant_strict": noul >= RELEVANCE_THRESHOLD_STRICT,
    }
    if evidence_version != EVIDENCE_V1:
        out.update({"evidence_version": evidence_version,
                    "evidence_total": meta["evidence_total"],
                    "evidence_by_type": meta["evidence_by_type"],
                    "evidence_sampled": meta["evidence_sampled"]})
    return out


def judge_expertise(
    client: JevClient, evidence: EvidenceProvider, name: str, topic: str
) -> Dict[str, Any]:
    """Judge whether one person is an expert on one topic (strict rule).

    Returns a verdict dict.  `verifiable` is False when the graph holds no
    evidence for this person; callers MUST exclude those from precision rather
    than scoring them as wrong.
    """
    titles = evidence.titles_for(name)
    if not titles:
        return {
            "name": name, "topic": topic,
            "verifiable": False,
            "reason": "no publications in graph for this name",
            "in_graph": evidence.is_in_graph(name),
            "noul": None, "score": None, "confidence": None,
        }
    v = _judge_titles(client, name, titles, topic, evidence.evidence,
                      evidence.uids_for(name))
    return {"name": name, "topic": topic, **v}


def precision_at_k(verdicts: List[Dict[str, Any]], strict: bool = False) -> Dict[str, Any]:
    """Precision over the VERIFIABLE subset, with the unverifiable count kept.

    Unverifiable answers are excluded from the denominator rather than counted
    as wrong, and reported separately: an answer nobody can check is a distinct
    failure from an answer that is checkably wrong, and collapsing the two would
    flatter systems that return nothing and punish those that return much.
    """
    key = "relevant_strict" if strict else "relevant"
    verifiable = [v for v in verdicts if v["verifiable"]]
    hits = sum(1 for v in verifiable if v.get(key))
    return {
        "k": len(verdicts),
        "verifiable": len(verifiable),
        "unverifiable": len(verdicts) - len(verifiable),
        "relevant": hits,
        "precision": round(hits / len(verifiable), 3) if verifiable else None,
        "threshold": RELEVANCE_THRESHOLD_STRICT if strict else RELEVANCE_THRESHOLD,
    }
