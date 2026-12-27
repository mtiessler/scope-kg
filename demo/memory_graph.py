"""In-memory stand-ins for Neo4j and OpenSearch, for the demo and the tests.

The query pipeline (api/pipeline.py) runs unchanged on top of these classes.
MemoryGraph loads the node and relationship CSV files that the merging step
writes for the Neo4j importer, and answers the fixed set of Cypher queries that
the pipeline issues with equivalent Python code. It is not a Cypher engine: an
unknown query raises NotImplementedError. MemorySearch is a small BM25 search
over titles and abstracts. It replaces the hybrid OpenSearch fallback, so
fallback rankings differ from a full deployment.
"""
from __future__ import annotations

import csv
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from api.models import EntityHit
from api.neo4j_client import (
    _MIN_REVERSE_AFFILIATION_MATCH_LEN,
    _UNIT_HIERARCHY_REL_TYPES,
    _UNIT_LABELS,
    Neo4jClient,
)
from api.person_names import person_display_name


def _text(value: Any) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text or None


def _int(value: Any) -> Optional[int]:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


class Row(dict):
    def data(self) -> Dict[str, Any]:
        return dict(self)


class MemoryGraph(Neo4jClient):
    """Same public methods as Neo4jClient, backed by dictionaries."""

    def __init__(self, merged_root: Path) -> None:  # noqa: super().__init__ would open a connection
        self._database = "memory"
        self._driver = self  # `with driver.session(...) as s: s.run(...)` ends up in run()
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.labels: Dict[str, str] = {}
        self.out: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))
        self.into: Dict[str, Dict[str, List[str]]] = defaultdict(lambda: defaultdict(list))
        root = Path(merged_root)
        for path in sorted((root / "nodes").glob("*_nodes.csv")):
            label = re.sub(r"^\d+_", "", path.name.removesuffix("_nodes.csv"))
            for row in self._read(path):
                # MERGE on id, then SET n += row, as the Neo4j importer does
                self.nodes.setdefault(row["id"], {}).update(row)
                self.labels[row["id"]] = label
        for path in sorted((root / "relationships").glob("*_relationships.csv")):
            rel = re.sub(r"^\d+_", "", path.name.removesuffix("_relationships.csv")).upper()
            for row in self._read(path):
                a, b = row["start_id"], row["end_id"]
                if a in self.nodes and b in self.nodes and b not in self.out[rel][a]:
                    self.out[rel][a].append(b)
                    self.into[rel][b].append(a)

    @staticmethod
    def _read(path: Path) -> List[Dict[str, str]]:
        with path.open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    # driver / session protocol -------------------------------------------
    def session(self, **_: Any) -> "MemoryGraph":
        return self

    def __enter__(self) -> "MemoryGraph":
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def close(self) -> None:
        return None

    def is_connected(self) -> bool:
        return True

    # helpers -------------------------------------------------------------
    def ids(self, label: str) -> List[str]:
        return [i for i, l in self.labels.items() if l == label]

    def _doc_fields(self, doc: str) -> Dict[str, Any]:
        n = self.nodes[doc]
        return {
            "doc_id": doc,
            "doc_label": _text(n.get("title")) or _text(n.get("title_en")) or doc,
            "source": _text(n.get("source")) or "neo4j",
            "doc_year": n.get("year") or n.get("start_year"),
            "doc_doi": n.get("doi") if self.labels[doc] == "Publication" else None,
        }

    def _person_fields(self, pid: str) -> Dict[str, Any]:
        n = self.nodes[pid]
        return {
            "pid": pid,
            "person_label": n.get("name") or f"{n.get('first_name', '')} {n.get('last_name', '')}".strip() or pid,
            "person_name": n.get("name"),
            "person_first_name": n.get("first_name"),
            "person_last_name": n.get("last_name"),
        }

    def _people_of(self, doc: str) -> List[str]:
        return self.into["AUTHORED"][doc] + self.into["PARTICIPATED_IN"][doc]

    # the Cypher queries of api/pipeline.py -------------------------------
    def run(self, cypher: str, **p: Any) -> List[Row]:
        if "toLower($topic)" in cypher:
            return self._topic_rows(p["topic"])
        if "d.id IN $doc_ids" in cypher:
            return [Row(**self._person_fields(pid), **self._doc_fields(d)) for d in p["doc_ids"] if d in self.nodes for pid in self._people_of(d)]
        if "$candidate_ids" in cypher:
            return self._coauthor_rows(set(p["candidate_ids"]))
        if "docs >= $min_docs" in cypher:
            counts = {k: len(self._keyword_docs(k)) for k in self.ids("Keyword")}
            return [Row(kw=self.nodes[k]["keyword"], docs=c) for k, c in counts.items() if c >= p["min_docs"]]
        if "[:INVENTED]->(pat:Patent)" in cypher:
            return self._patent_chain_rows()
        raise NotImplementedError("Query not supported by the in-memory graph:\n" + cypher)

    def _keyword_docs(self, keyword_id: str) -> List[str]:
        return self.into["PUBLICATION_HAS_KEYWORD"][keyword_id] + self.into["PROJECT_HAS_KEYWORD"][keyword_id]

    def _topic_rows(self, topic: str) -> List[Row]:
        rows, needle = [], topic.lower()
        for k in self.ids("Keyword"):
            term = self.nodes[k]["keyword"]
            if not term.strip() or not (needle in term.lower() or term.lower() in needle):
                continue
            for doc in self._keyword_docs(k):
                base = {**self._doc_fields(doc), "doc_type": self.labels[doc], "keyword_label": term}
                people = self._people_of(doc)
                rows += [Row(**base, **self._person_fields(pid)) for pid in people] or [Row(**base, pid=None)]
        return rows

    def _coauthor_rows(self, candidates: Set[str]) -> List[Row]:
        pairs = set()
        for authors in self.into["AUTHORED"].values():
            here = sorted(candidates.intersection(authors))
            pairs.update((a, b) for i, a in enumerate(here) for b in here[i + 1:])
        return [Row(p1=a, p2=b) for a, b in sorted(pairs)]

    def _patent_chain_rows(self) -> List[Row]:
        rows = []
        for pid, patents in self.out["INVENTED"].items():
            who = self._person_fields(pid)
            for pat in patents:
                t = self.nodes[pat]
                pat_year = _int(t.get("year_application")) or _int(t.get("year_patented"))
                for pub in self.out["AUTHORED"][pid]:
                    d = self.nodes[pub]
                    year = _int(d.get("year"))
                    if year is None or pat_year is None or year >= pat_year:
                        continue
                    rows.append(Row(
                        who, pub_id=pub, pub_label=d.get("title") or pub, pub_year=str(year), pub_source=d.get("source") or "neo4j",
                        patent_id=pat, patent_label=t.get("title") or pat, patent_year=str(pat_year), patent_source=t.get("source") or "neo4j",
                        pub_doi=d.get("doi"), patent_number=t.get("source_id")))
        return sorted(rows, key=lambda r: (-int(r["patent_year"]), -int(r["pub_year"]), r["pub_label"]))

    # the remaining Neo4jClient methods -----------------------------------
    def find_people_by_unit(self, unit_name: str) -> Set[str]:
        key = (unit_name or "").strip().lower()
        if not key:
            return set()
        names = {key}
        for uid, label in self.labels.items():
            if label in _UNIT_LABELS and key in self.nodes[uid].get("name", "").lower():
                names.add(self.nodes[uid]["name"].strip().lower())
                for rel in _UNIT_HIERARCHY_REL_TYPES:
                    names.update(self.nodes[c].get("name", "").strip().lower() for c in self.out[rel][uid])
        names.discard("")
        people: Set[str] = set()
        for aid in self.ids("Affiliation"):
            aff = self.nodes[aid].get("name", "").strip().lower()
            if aff and any(n in aff or (len(aff) >= _MIN_REVERSE_AFFILIATION_MATCH_LEN and aff in n) for n in names):
                people.update(self.into["AFFILIATED_WITH"][aid])
        return people

    def list_units(self, limit: int = 1000) -> List[Dict[str, Optional[str]]]:
        parent = {c: u for rel in _UNIT_HIERARCHY_REL_TYPES for u, cs in self.out[rel].items() if self.labels[u] in _UNIT_LABELS for c in cs}
        units = [
            {"id": uid, "label": self.nodes[uid]["name"], "kind": label, "parent_id": parent.get(uid)}
            for uid, label in self.labels.items() if label in _UNIT_LABELS and self.nodes[uid].get("name")
        ]
        return sorted(units, key=lambda u: u["label"])[:limit]

    def find_nodes_by_name(self, name: str, label: str | None = None) -> List[str]:
        hits = [i for i, n in self.nodes.items() if (label is None or self.labels[i] == label)
                and name.lower() in (n.get("name") or n.get("keyword") or n.get("title") or "").lower()]
        return hits[:20]

    def person_display_names(self, person_ids: List[str]) -> Dict[str, str]:
        return {i: person_display_name(self.nodes[i].get("name"), self.nodes[i].get("first_name"), self.nodes[i].get("last_name"), i)
                for i in set(person_ids) if i in self.nodes}

    def extract_subgraph(self, seed_ids: List[str]) -> Dict[str, Any]:
        """Empty on purpose: the reference engine yields no answers on the live schema either."""
        return {"nodes": [], "relationships": []}


class MemorySearch:
    """BM25 (k1=1.2, b=0.75) over the titles and abstracts of publications and projects."""

    STOP = set("a an and at by find for from in of on or the to with experts expert latent collaboration opportunities".split())

    def __init__(self, graph: MemoryGraph) -> None:
        self.docs: Dict[str, Counter] = {}
        self.graph = graph
        for doc in graph.ids("Publication") + graph.ids("Project"):
            n = graph.nodes[doc]
            self.docs[doc] = Counter(self._tokens(f"{n.get('title') or n.get('title_en') or ''} {n.get('abstract') or ''}"))
        self.mean_len = sum(sum(c.values()) for c in self.docs.values()) / max(1, len(self.docs))
        self.df = Counter(t for c in self.docs.values() for t in c)

    @classmethod
    def _tokens(cls, text: str) -> List[str]:
        return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in cls.STOP]

    def is_connected(self) -> bool:
        return True

    def search_entities(self, query_text: str, top_k: int = 10, entity_types: Optional[List[str]] = None,
                        query_vector: Optional[List[float]] = None) -> List[EntityHit]:
        terms = set(self._tokens(query_text))
        scored = []
        for doc, tf in self.docs.items():
            kind = self.graph.labels[doc].lower()
            if entity_types and kind not in entity_types:
                continue
            length = sum(tf.values())
            score = sum(
                math.log(1 + (len(self.docs) - self.df[t] + 0.5) / (self.df[t] + 0.5)) * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * length / self.mean_len))
                for t in terms if tf[t])
            if score > 0:
                scored.append((score, doc, kind))
        scored.sort(key=lambda s: (-s[0], s[1]))
        return [EntityHit(id=d, label=self.graph._doc_fields(d)["doc_label"], entity_type=k, score=s) for s, d, k in scored[:top_k]]
