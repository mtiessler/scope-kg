from __future__ import annotations
import logging
from typing import Any, Dict, List, Optional

from opensearchpy import OpenSearch, NotFoundError

from .config import Settings
from .models import EntityHit

logger = logging.getLogger(__name__)


class OpenSearchClient:
    """Entity retrieval from the OpenSearch tuwien_index."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = OpenSearch(
            hosts=[{"host": settings.opensearch_host, "port": settings.opensearch_port}],
            http_compress=True,
            use_ssl=False,
            verify_certs=False,
        )
        self._index = settings.opensearch_index
        self._vector_field = settings.opensearch_vector_field

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def is_connected(self) -> bool:
        try:
            return self._client.ping()
        except Exception:
            return False

    def search_entities(
        self,
        query_text: str,
        top_k: int = 10,
        entity_types: Optional[List[str]] = None,
        query_vector: Optional[List[float]] = None,
    ) -> List[EntityHit]:
        """
        Retrieve relevant entities from OpenSearch.

        Strategy:
        1. If query_vector is provided → hybrid: knn + BM25 with reciprocal rank fusion
        2. Fallback → BM25 keyword search across name, title, label, abstract, keywords
        """
        if query_vector is not None:
            hits = self._hybrid_search(query_text, query_vector, top_k, entity_types)
        else:
            hits = self._keyword_search(query_text, top_k, entity_types)
        return hits

    # ------------------------------------------------------------------
    # Search strategies
    # ------------------------------------------------------------------

    def _keyword_search(
        self, text: str, top_k: int, entity_types: Optional[List[str]]
    ) -> List[EntityHit]:
        must_clauses: List[Dict[str, Any]] = [
            {
                "multi_match": {
                    "query": text,
                    "fields": ["name^3", "label^3", "title^2", "abstract", "keywords"],
                    "type": "best_fields",
                    "fuzziness": "AUTO",
                }
            }
        ]
        if entity_types:
            must_clauses.append({"terms": {"entity_type": entity_types}})

        body = {
            "query": {"bool": {"must": must_clauses}},
            "size": top_k,
            "_source": ["doc_id", "id", "name", "label", "title", "entity_type"],
        }
        try:
            response = self._client.search(index=self._index, body=body)
            return self._parse_hits(response["hits"]["hits"])
        except NotFoundError:
            logger.warning("OpenSearch index '%s' not found", self._index)
            return []
        except Exception as exc:
            logger.error("OpenSearch keyword search failed: %s", exc)
            return []

    def _hybrid_search(
        self,
        text: str,
        vector: List[float],
        top_k: int,
        entity_types: Optional[List[str]],
    ) -> List[EntityHit]:
        """knn + keyword with score combination."""
        filter_clause: List[Dict[str, Any]] = []
        if entity_types:
            filter_clause.append({"terms": {"entity_type": entity_types}})

        body: Dict[str, Any] = {
            "size": top_k,
            "_source": ["doc_id", "id", "name", "label", "title", "entity_type"],
            "query": {
                "bool": {
                    "should": [
                        {
                            "multi_match": {
                                "query": text,
                                "fields": ["name^3", "label^3", "title^2", "abstract", "keywords"],
                                "boost": 0.4,
                            }
                        },
                        {
                            "knn": {
                                self._vector_field: {
                                    "vector": vector,
                                    "k": top_k,
                                }
                            }
                        },
                    ],
                    "filter": filter_clause,
                }
            },
        }
        try:
            response = self._client.search(index=self._index, body=body)
            return self._parse_hits(response["hits"]["hits"])
        except Exception as exc:
            logger.warning("Hybrid search failed (%s), falling back to keyword", exc)
            return self._keyword_search(text, top_k, entity_types)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _parse_hits(self, raw_hits: List[Dict[str, Any]]) -> List[EntityHit]:
        results: List[EntityHit] = []
        for hit in raw_hits:
            src = hit.get("_source", {})
            # Prefer the graph-aligned document id written during indexing.
            entity_id = src.get("doc_id") or src.get("id") or hit.get("_id", "")
            label = src.get("name") or src.get("label") or src.get("title") or entity_id
            results.append(
                EntityHit(
                    id=entity_id,
                    label=label,
                    entity_type=src.get("entity_type", "unknown"),
                    score=hit.get("_score", 0.0),
                )
            )
        return results
