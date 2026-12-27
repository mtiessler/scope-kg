from __future__ import annotations
import logging
from typing import Any, Dict, List, Set

from neo4j import GraphDatabase, Driver

from .config import Settings
from .person_names import person_display_name

logger = logging.getLogger(__name__)

_UNIT_LABELS = [
    "Faculty",
    "Institute",
    "Deanery",
    "Group",
    "ResearchGroup",
    "ResearchUnit",
    "ServiceDepartment",
    "ServiceGroup",
    "ServiceUnit",
    "CentralDivision",
    "Rectorate",
    "SpecialBody",
    "SeniorGovBody",
]

_UNIT_HIERARCHY_REL_TYPES = [
    "RESEARCH",
    "SUPPORT",
    "DEANERY",
    "BRANCH",
    "COMPONENT",
    "SUPPORT_BRANCH",
    "PARENT_OF",
    "BELONGS_TO",
]

# find_people_by_unit also matches an affiliation whose name is contained in a
# unit name ("institute of materials science" in "institute of materials
# science and technology"), because many affiliation strings are truncated.
# Short affiliation names make that reverse direction match almost anything:
# "it", "ur", "tu wien" (2000 people, leaked into 16 "TU Wien ..." units),
# "research group", "research unit", "research center", "materials chemistry".
# All reverse matches of 20+ characters in the graph name a specific unit
# ("faculty of electrical engineering", "molecular diagnostics").
_MIN_REVERSE_AFFILIATION_MATCH_LEN = 20

# Cypher predicate over `aff` (lower-cased, trimmed affiliation name), $names
# (non-empty lower-cased unit names) and $min_reverse_len.
_AFFILIATION_MATCHES_UNIT = """aff <> ''
                  AND any(n IN $names WHERE
                    aff CONTAINS n
                    OR (size(aff) >= $min_reverse_len AND n CONTAINS aff)
                  )"""

# Relationship types we care about for reasoning — limits subgraph size
_RELEVANT_REL_TYPES = {
    "AUTHORED",
    "HAS_TOPIC",
    "HAS_KEYWORD",
    "PUBLICATION_HAS_KEYWORD",
    "PROJECT_HAS_KEYWORD",
    "HAS_FUNCTION",
    "FUNCTION_AT",
    "PART_OF",
    "AFFILIATED_WITH",
    "BELONGS_TO",
    "PARENT_OF",
    "ROLE",
    "RESEARCH",
    "SUPPORT",
    "DEANERY",
    "BRANCH",
    "COMPONENT",
    "SUPPORT_BRANCH",
    "INVENTED",
    "COAUTHOR",
    "PARTICIPATES_IN",
    "PARTICIPATED_IN",
}


class Neo4jClient:
    """Extracts 2-hop subgraphs from Neo4j for reasoning."""

    def __init__(self, settings: Settings) -> None:
        self._driver: Driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password),
        )
        self._database = settings.neo4j_database

    def is_connected(self) -> bool:
        try:
            self._driver.verify_connectivity()
            return True
        except Exception:
            return False

    def close(self) -> None:
        self._driver.close()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def extract_subgraph(self, seed_ids: List[str]) -> Dict[str, Any]:
        """
        Return a subgraph dict for the reasoning engine:
        {
            "nodes": [{"id": ..., "labels": [...], "properties": {...}}],
            "relationships": [{"type": ..., "start_id": ..., "end_id": ..., "properties": {...}}]
        }

        Strategy: 2-hop BFS restricted to _RELEVANT_REL_TYPES.
        """
        with self._driver.session(database=self._database) as session:
            node_map: Dict[str, Dict[str, Any]] = {}
            rel_set: List[Dict[str, Any]] = []
            seen_rels: Set[str] = set()

            # Step 1 — collect seeds
            seeds = session.run(
                "MATCH (n) WHERE n.id IN $ids RETURN n",
                ids=seed_ids,
            )
            for record in seeds:
                n = record["n"]
                self._add_node(node_map, n)

            if not node_map:
                logger.warning("No seed nodes found for ids: %s", seed_ids)
                return {"nodes": [], "relationships": []}

            # Step 2 — 1-hop
            hop1_ids = list(node_map.keys())
            hop1_records = session.run(
                """
                MATCH (a)-[r]-(b)
                WHERE a.id IN $ids
                  AND type(r) IN $rel_types
                RETURN a, r, b
                """,
                ids=hop1_ids,
                rel_types=list(_RELEVANT_REL_TYPES),
            )
            hop1_node_ids: Set[str] = set()
            for record in hop1_records:
                self._add_node(node_map, record["a"])
                self._add_node(node_map, record["b"])
                self._add_rel(rel_set, seen_rels, record["r"])
                b_id = self._node_id(record["b"])
                if b_id:
                    hop1_node_ids.add(b_id)

            # Step 3 — 2-hop (from hop1 nodes not already in seeds)
            new_ids = sorted(nid for nid in hop1_node_ids if nid not in seed_ids)
            if new_ids:
                hop2_records = session.run(
                    """
                    MATCH (a)-[r]-(b)
                    WHERE a.id IN $ids
                      AND type(r) IN $rel_types
                    RETURN a, r, b
                    """,
                    ids=new_ids,
                    rel_types=list(_RELEVANT_REL_TYPES),
                )
                for record in hop2_records:
                    self._add_node(node_map, record["a"])
                    self._add_node(node_map, record["b"])
                    self._add_rel(rel_set, seen_rels, record["r"])

        return {
            "nodes": list(node_map.values()),
            "relationships": rel_set,
        }

    def find_nodes_by_name(self, name: str, label: str | None = None) -> List[str]:
        """Return node IDs matching a name (fuzzy via CONTAINS, case-insensitive)."""
        cypher = (
            """
            MATCH (n)
            WHERE toLower(
                coalesce(
                    n.name,
                    n.label,
                    n.keyword,
                    n.source_id,
                    n.title,
                    trim(coalesce(n.first_name, '') + ' ' + coalesce(n.last_name, '')),
                    ''
                )
            ) CONTAINS toLower($name)
            """
            + (f" AND $label IN labels(n)" if label else "")
            + " RETURN n.id AS id LIMIT 20"
        )
        with self._driver.session(database=self._database) as session:
            result = session.run(cypher, name=name, label=label or "")
            return [r["id"] for r in result if r["id"] is not None]

    def find_people_by_unit(self, unit_name: str) -> Set[str]:
        """
        Resolve people by organisational unit using affiliation text and
        names of matching org nodes plus their immediate descendants.

        The result is complete (no row cap) and deterministic. Empty or
        whitespace-only unit and affiliation names never match. An affiliation
        name contained in a unit name counts only when it has at least
        _MIN_REVERSE_AFFILIATION_MATCH_LEN characters.
        """
        unit_key = (unit_name or "").strip().lower()
        if not unit_key:
            return set()
        with self._driver.session(database=self._database) as session:
            names: Set[str] = {unit_key}

            org_name_rows = session.run(
                """
                MATCH (u)
                WHERE toLower(coalesce(u.name, u.label, '')) CONTAINS toLower($unit_name)
                  AND any(lbl IN labels(u) WHERE lbl IN $unit_labels)
                OPTIONAL MATCH (u)-[r]->(d)
                WHERE type(r) IN $hierarchy_rel_types
                RETURN DISTINCT
                    coalesce(u.name, u.label, '') AS unit_label,
                    collect(DISTINCT coalesce(d.name, d.label, '')) AS descendant_labels
                """,
                unit_name=unit_key,
                unit_labels=_UNIT_LABELS,
                hierarchy_rel_types=_UNIT_HIERARCHY_REL_TYPES,
            )
            for row in org_name_rows:
                names.add(str(row["unit_label"] or "").strip().lower())
                for label_name in row["descendant_labels"] or []:
                    names.add(str(label_name or "").strip().lower())
            names.discard("")

            # No LIMIT: the largest unit (TU Wien) resolves to ~2.5k people
            # in 0.1-0.3 s, and a cap without ORDER BY made the membership
            # of broad units depend on the query plan.
            result = session.run(
                """
                MATCH (p:Person)-[:AFFILIATED_WITH]->(a:Affiliation)
                WITH p, toLower(trim(coalesce(a.name, a.label, ''))) AS aff
                WHERE """
                + _AFFILIATION_MATCHES_UNIT
                + """
                RETURN DISTINCT p.id AS id
                ORDER BY id
                """,
                names=sorted(names),
                min_reverse_len=_MIN_REVERSE_AFFILIATION_MATCH_LEN,
            )
            return {str(r["id"]) for r in result if r["id"] is not None}

    def list_units(self, limit: int = 1000) -> List[Dict[str, str | None]]:
        with self._driver.session(database=self._database) as session:
            result = session.run(
                """
                MATCH (n)
                WHERE any(lbl IN labels(n) WHERE lbl IN $unit_labels)
                WITH n, labels(n)[0] AS kind, coalesce(n.name, n.label, '') AS label
                WHERE trim(label) <> ''
                ORDER BY label
                LIMIT $limit
                OPTIONAL MATCH (p)-[r]->(n)
                WHERE any(lbl IN labels(p) WHERE lbl IN $unit_labels)
                  AND type(r) IN $hierarchy_rel_types
                WITH
                    n,
                    kind,
                    label,
                    head(collect(DISTINCT {
                        id: p.id,
                        label: coalesce(p.name, p.label, ''),
                        kind: labels(p)[0]
                    })) AS parent
                RETURN DISTINCT
                    n.id AS id,
                    label AS label,
                    kind AS kind,
                    CASE
                        WHEN parent.kind = 'Group' THEN null
                        ELSE parent.id
                    END AS parent_id
                ORDER BY label
                """,
                limit=limit,
                unit_labels=_UNIT_LABELS,
                hierarchy_rel_types=_UNIT_HIERARCHY_REL_TYPES,
            )
            return [
                {
                    "id": str(row["id"]),
                    "label": str(row["label"]),
                    "kind": str(row["kind"]),
                    "parent_id": str(row["parent_id"]) if row["parent_id"] is not None else None,
                }
                for row in result
                if row["id"] is not None and row["label"]
            ]

    def find_collaborators_by_topic_and_unit(
        self,
        topic_tokens: List[str],
        unit_names: Set[str] | None = None,
        expert_threshold: int = 2,
        limit: int = 30,
    ) -> List[Dict[str, Any]]:
        """
        Find collaborators of topic experts in an optional organizational unit.
        Returns list of collaboration records:
        {
            "expert_id": str,
            "expert_name": str,
            "collab_id": str,
            "collab_name": str,
            "expert_display_name": str,
            "collab_display_name": str,
            "shared_pub_count": int,
            "sample_titles": List[str],
        }
        """
        with self._driver.session(database=self._database) as session:
            # Step 1: Match keywords for the topic (case-insensitive partial match on any token)
            cypher_keywords = """
            MATCH (k:Keyword)
            WHERE any(tok IN $topic_tokens WHERE toLower(k.keyword) CONTAINS toLower(tok))
            RETURN collect(DISTINCT k.id) AS kw_ids
            """
            kw_result = session.run(cypher_keywords, topic_tokens=topic_tokens)
            kw_ids = kw_result.single()["kw_ids"] or []
            if not kw_ids:
                logger.warning("No keywords found for topic tokens: %s", topic_tokens)
                return []

            # Step 2: Find experts in the topic (and optionally in unit scope)
            # Build the unit filter if provided
            unit_filter = ""
            if unit_names and unit_names:
                unit_filter = f"""
                MATCH (p)-[:HAS_FUNCTION]->(f:Function)-[:FUNCTION_AT]->(u)
                WHERE any(n IN $unit_names WHERE toLower(coalesce(u.name, u.label, '')) CONTAINS toLower(n))
                """

            cypher_experts = f"""
            MATCH (k:Keyword)
            WHERE k.id IN $kw_ids
            WITH collect(DISTINCT k) AS keywords

            MATCH (p:Person)-[:AUTHORED|:PARTICIPATED_IN]->(d)
            WHERE (d:Publication OR d:Project)
              AND any(k IN keywords WHERE (d)-[:PUBLICATION_HAS_KEYWORD|:PROJECT_HAS_KEYWORD]->(k))
            {unit_filter}
            WITH DISTINCT p, count(DISTINCT d) AS evidence_count
            WHERE evidence_count >= $expert_threshold
            RETURN collect(DISTINCT p.id) AS expert_ids
            """

            expert_result = session.run(
                cypher_experts,
                kw_ids=kw_ids,
                unit_names=list(unit_names or []),
                expert_threshold=expert_threshold,
            )
            expert_ids = expert_result.single()["expert_ids"] or []
            if not expert_ids:
                logger.warning("No experts found for keywords and unit filter")
                return []

            # Step 3: Find collaborators of each expert
            cypher_collabs = """
            MATCH (p:Person)
            WHERE p.id IN $expert_ids
            MATCH (p)-[:AUTHORED]->(pub:Publication)<-[:AUTHORED]-(coauth:Person)
            WHERE coauth.id <> p.id
            WITH p.id AS expert_id,
                 p.name AS expert_name,
                 coauth.id AS collab_id,
                 coauth.name AS collab_name,
                 count(DISTINCT pub) AS shared_pub_count,
                 collect(DISTINCT pub.title)[..3] AS sample_titles
            ORDER BY expert_id, shared_pub_count DESC, collab_id
            RETURN expert_id, expert_name, collab_id, collab_name, shared_pub_count, sample_titles
            LIMIT $limit
            """

            result = session.run(
                cypher_collabs,
                expert_ids=expert_ids,
                limit=limit,
            )
            records = [
                {
                    "expert_id": str(row["expert_id"]),
                    "expert_name": str(row["expert_name"]),
                    "collab_id": str(row["collab_id"]),
                    "collab_name": str(row["collab_name"]),
                    "shared_pub_count": int(row["shared_pub_count"]),
                    "sample_titles": list(row["sample_titles"]) if row["sample_titles"] else [],
                }
                for row in result
            ]

        # Display names come from a separate lookup so the query above, and
        # therefore the selection and order of collaborators, stay unchanged.
        display = self.person_display_names(
            [r["expert_id"] for r in records] + [r["collab_id"] for r in records]
        )
        for r in records:
            r["expert_display_name"] = display.get(r["expert_id"], r["expert_name"])
            r["collab_display_name"] = display.get(r["collab_id"], r["collab_name"])
        return records

    def person_display_names(self, person_ids: List[str]) -> Dict[str, str]:
        """Display name per Person id (see api/person_names.py); unknown ids are omitted."""
        ids = sorted(set(person_ids))
        if not ids:
            return {}
        with self._driver.session(database=self._database) as session:
            rows = session.run(
                """
                MATCH (p:Person)
                WHERE p.id IN $ids
                RETURN p.id AS id, p.name AS name, p.first_name AS first_name, p.last_name AS last_name
                """,
                ids=ids,
            )
            return {
                str(row["id"]): person_display_name(
                    row["name"], row["first_name"], row["last_name"], row["id"]
                )
                for row in rows
                if row["id"] is not None
            }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _node_id(node: Any) -> str | None:
        nid = node.get("id")
        if nid is not None:
            return str(nid)
        return node.element_id  # fallback

    @staticmethod
    def _add_node(node_map: Dict[str, Dict[str, Any]], node: Any) -> None:
        nid = node.get("id")
        if nid is None:
            nid = node.element_id
        nid = str(nid)
        if nid not in node_map:
            props = dict(node)
            node_map[nid] = {
                "id": nid,
                "labels": list(node.labels),
                "properties": props,
            }

    @staticmethod
    def _add_rel(
        rel_list: List[Dict[str, Any]],
        seen: Set[str],
        rel: Any,
    ) -> None:
        start_id = rel.start_node.get("id") or rel.start_node.element_id
        end_id = rel.end_node.get("id") or rel.end_node.element_id
        key = f"{rel.type}|{start_id}|{end_id}"
        if key not in seen:
            seen.add(key)
            rel_list.append(
                {
                    "type": rel.type,
                    "start_id": str(start_id),
                    "end_id": str(end_id),
                    "properties": dict(rel),
                }
            )
