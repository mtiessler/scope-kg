from __future__ import annotations
import os
from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Neo4j
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "12345678"
    neo4j_database: str = "neo4j"

    # OpenSearch
    opensearch_host: str = "localhost"
    opensearch_port: int = 9200
    opensearch_index: str = "tuwien_index"
    opensearch_vector_field: str = "embedding"
    opensearch_vector_dim: int = 768

    # Embedding model (local, for query encoding)
    embed_model: str = "all-MiniLM-L6-v2"

    # Pipeline
    expert_threshold: int = 3
    subgraph_max_hops: int = 2
    entity_search_top_k: int = 10

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        # .env also carries secrets for tooling around the service (e.g.
        # OPENROUTER_API_KEY used by the evaluation scripts). Unknown keys must
        # be ignored rather than rejected, otherwise adding any unrelated
        # variable to .env prevents the API from starting.
        extra = "ignore"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
