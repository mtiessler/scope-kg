#!/usr/bin/env python3
"""
Graph grounding for the external-LLM evaluation leg.
=====================================================

The LLM leg of the evaluation asks a general-purpose model to name TU Wien
researchers, collaboration pairs, and publication/patent pairs.  Overlap with
the other two systems says only that the answer *sets* differ; it does not say
whether the LLM's answers refer to entities that exist at the institution at
all.  This module resolves every LLM-named entity against the Neo4j graph and
reports which tier it matched at.

Resolution is deliberately GENEROUS to the LLM.  A name is only reported as
`not_in_graph` after it fails every tier, including a surname-only match.  The
claim "this entity is absent from the institutional record" must survive a
hostile reading, so near-misses are recorded as weak matches rather than being
counted against the model.

IMPORTANT INTERPRETATION LIMIT: `not_in_graph` means "absent from the SCOPE
graph", NOT "does not exist".  The person may be a real researcher elsewhere,
or the graph may be incomplete.  The claim this supports is about institutional
groundedness and auditability, not about the person's existence in the world.
"""

from __future__ import annotations

import unicodedata
import re
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

# Tier names, ordered from strongest to weakest.
TIER_EXACT        = "exact"
TIER_SURNAME_INIT = "surname_initial"
TIER_SURNAME_ONLY = "surname_only"
TIER_PARTIAL      = "partial_title"
TIER_ABSENT       = "not_in_graph"

# A match at or above this tier counts as "grounded".
_GROUNDED_TIERS = {TIER_EXACT, TIER_SURNAME_INIT, TIER_SURNAME_ONLY, TIER_PARTIAL}

_TITLE_JACCARD_THRESHOLD = 0.6


def _norm(text: str) -> str:
    """Accent-fold, lowercase, strip punctuation, collapse whitespace."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = stripped.lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _tokens(text: str) -> FrozenSet[str]:
    n = _norm(text)
    return frozenset(n.split()) if n else frozenset()


def canonical_answer(value: Any) -> Any:
    """
    Canonical, order-insensitive form of a single answer for set comparison.

    Person names are stored in BOTH orders in the graph ("Sundqvist Elias"
    appears alongside "Luca Benvenuti" in one result set), so comparing raw
    strings silently misses genuine agreements.  Reducing each name to its
    accent-folded token set makes "Sundqvist Elias" and "Elias Sundqvist"
    compare equal, as they must.

    Pair answers (latent_collab, tech_transfer) are canonicalised element-wise
    and held in a frozenset, so pair order does not matter either.
    """
    if isinstance(value, (frozenset, set, list, tuple)):
        return frozenset(_tokens(str(v)) for v in value)
    return _tokens(str(value))


class GraphGrounder:
    """In-memory resolver for Person / Publication / Patent names and titles."""

    def __init__(self, driver, database: str = "neo4j") -> None:
        self._person_exact: Dict[FrozenSet[str], int] = {}
        self._person_surname_init: Dict[Tuple[str, str], int] = {}
        self._person_surname: Dict[str, int] = {}
        self._titles: Dict[str, Dict[str, Any]] = {}

        with driver.session(database=database) as session:
            self._load_persons(session)
            self._load_titles(session, "Publication")
            self._load_titles(session, "Patent")

    # -- loading ---------------------------------------------------------

    def _load_persons(self, session) -> None:
        rows = session.run(
            """
            MATCH (p:Person)
            RETURN coalesce(p.name,
                     trim(coalesce(p.first_name,'') + ' ' + coalesce(p.last_name,''))
                   ) AS full_name,
                   p.first_name AS first_name,
                   p.last_name  AS last_name
            """
        )
        for r in rows:
            full = r["full_name"]
            first = r["first_name"]
            last = r["last_name"]

            toks = _tokens(full)
            if toks:
                self._person_exact[toks] = self._person_exact.get(toks, 0) + 1

            last_n = _norm(last) if last else ""
            first_n = _norm(first) if first else ""
            if last_n:
                self._person_surname[last_n] = self._person_surname.get(last_n, 0) + 1
                if first_n:
                    key = (last_n, first_n[0])
                    self._person_surname_init[key] = self._person_surname_init.get(key, 0) + 1

    def _load_titles(self, session, label: str) -> None:
        rows = session.run(
            f"MATCH (n:{label}) WHERE n.title IS NOT NULL RETURN n.title AS title"
        )
        bucket = self._titles.setdefault(label, {"exact": {}, "token_list": []})
        for r in rows:
            title = r["title"]
            norm = _norm(title)
            if not norm:
                continue
            bucket["exact"][norm] = bucket["exact"].get(norm, 0) + 1
            bucket["token_list"].append(_tokens(title))

    # -- resolution ------------------------------------------------------

    def resolve_person(self, name: str) -> Dict[str, Any]:
        """Resolve one person name to its strongest matching tier."""
        toks = _tokens(name)
        if not toks:
            return {"name": name, "tier": TIER_ABSENT, "candidates": 0}

        if toks in self._person_exact:
            return {"name": name, "tier": TIER_EXACT,
                    "candidates": self._person_exact[toks]}

        # Try every token as a potential surname, paired with every other
        # token's initial.  Handles "Halvorsen Greta" and "Greta Halvorsen" alike.
        for surname in toks:
            for other in toks:
                if other == surname:
                    continue
                key = (surname, other[0])
                if key in self._person_surname_init:
                    return {"name": name, "tier": TIER_SURNAME_INIT,
                            "candidates": self._person_surname_init[key]}

        for surname in toks:
            if surname in self._person_surname:
                return {"name": name, "tier": TIER_SURNAME_ONLY,
                        "candidates": self._person_surname[surname]}

        return {"name": name, "tier": TIER_ABSENT, "candidates": 0}

    def resolve_title(self, title: str, label: str) -> Dict[str, Any]:
        """Resolve one Publication/Patent title to its strongest matching tier."""
        bucket = self._titles.get(label)
        if bucket is None:
            return {"title": title, "tier": TIER_ABSENT, "candidates": 0}

        norm = _norm(title)
        if not norm:
            return {"title": title, "tier": TIER_ABSENT, "candidates": 0}

        if norm in bucket["exact"]:
            return {"title": title, "tier": TIER_EXACT,
                    "candidates": bucket["exact"][norm]}

        toks = frozenset(norm.split())
        if toks:
            best = 0.0
            for cand in bucket["token_list"]:
                if not cand:
                    continue
                inter = len(toks & cand)
                if not inter:
                    continue
                jac = inter / len(toks | cand)
                if jac > best:
                    best = jac
                    if best >= 0.99:
                        break
            if best >= _TITLE_JACCARD_THRESHOLD:
                return {"title": title, "tier": TIER_PARTIAL,
                        "candidates": 1, "jaccard": round(best, 3)}

        return {"title": title, "tier": TIER_ABSENT, "candidates": 0,
                "best_jaccard": round(best, 3) if toks else 0.0}


def ground_answers(
    grounder: GraphGrounder, template: str, parsed: List[Any]
) -> Dict[str, Any]:
    """
    Resolve a parsed LLM answer list against the graph.

    Returns per-tier counts plus a hallucination rate, where the rate is the
    fraction of named entities that matched NO tier at all.
    """
    items: List[Dict[str, Any]] = []

    if template == "expert_finding":
        for name in parsed:
            items.append(grounder.resolve_person(str(name)))
    elif template == "latent_collab":
        for pair in parsed:
            for name in sorted(pair) if isinstance(pair, (frozenset, set)) else list(pair):
                items.append(grounder.resolve_person(str(name)))
    else:  # tech_transfer -> (publication_title, patent_title)
        for pair in parsed:
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            items.append(grounder.resolve_title(str(pair[0]), "Publication"))
            items.append(grounder.resolve_title(str(pair[1]), "Patent"))

    tier_counts: Dict[str, int] = {}
    for it in items:
        tier_counts[it["tier"]] = tier_counts.get(it["tier"], 0) + 1

    total = len(items)
    absent = tier_counts.get(TIER_ABSENT, 0)
    grounded = total - absent

    return {
        "entities_named": total,
        "grounded": grounded,
        "not_in_graph": absent,
        "hallucination_rate_pct": round(absent / total * 100, 1) if total else None,
        "tier_counts": tier_counts,
        "entity_type": "person" if template != "tech_transfer" else "publication+patent",
        "resolutions": items,
        "note": (
            "not_in_graph means absent from the SCOPE graph, NOT non-existent. "
            "Resolution is generous: surname-only matches count as grounded."
        ),
    }
