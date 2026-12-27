import logging
import pandas as pd
from typing import Iterable
from neo4j_driver.service import Neo4jDatabase

logger = logging.getLogger("topic_engine")

class TopicEngine:
    def __init__(self, db: Neo4jDatabase):
        self.db = db
        self.topic_label = "Topic"
        self.publication_label = "Publication"
        self.rel_type = "BELONGS_TO_TOPIC"

    def ensure_constraints(self, pub_key: str = "doi"):
        queries = [
            f"CREATE CONSTRAINT topic_name_unique IF NOT EXISTS "
            f"FOR (t:{self.topic_label}) REQUIRE t.cluster_name IS UNIQUE",
            f"CREATE CONSTRAINT pub_doi_unique IF NOT EXISTS "
            f"FOR (p:{self.publication_label}) REQUIRE p.{pub_key} IS UNIQUE"
        ]
        for q in queries:
            try:
                self.db.run(q)
                logger.info(f"Constraint ensured: {q}")
            except Exception as e:
                logger.warning(f"Constraint skipped: {e}")

    @staticmethod
    def _load_csv(path: str) -> pd.DataFrame:
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        for col in ["layer", "cluster_id", "cluster_size"]:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        return df

    @staticmethod
    def _to_batches(df: pd.DataFrame, batch_size: int) -> Iterable[pd.DataFrame]:
        for i in range(0, len(df), batch_size):
            yield df.iloc[i:i + batch_size]

    def link_topic_hierarchy(self, topics_csv: str, batch_size: int = 2000):
        df = self._load_csv(topics_csv)
        df = df.dropna(subset=["layer", "parent_layer"])
        df = df[df["parent_layer"].astype(str).str.len() > 0]
        logger.info(f"Linking topic hierarchy for {len(df)} topics...")

        cypher = (
            "UNWIND $rows AS row "
            "MATCH (child:Topic {layer: toInteger(row.layer), cluster_id: toInteger(row.cluster_id)}) "
            "MATCH (parent:Topic {layer: toInteger(row.parent_layer), cluster_id: toInteger(row.parent_cluster_id)}) "
            "MERGE (child)-[:SUBTOPIC_OF]->(parent)"
        )

        total = 0
        for batch in self._to_batches(df, batch_size):
            rows = []
            for r in batch.to_dict(orient="records"):
                parent_layer = str(r.get("parent_layer", "")).strip()
                if parent_layer == "" or parent_layer.lower() == "none":
                    continue
                try:
                    rows.append({
                        "layer": int(float(r["layer"])),
                        "cluster_id": int(float(r["cluster_id"])),
                        "parent_layer": int(float(parent_layer)),
                        "parent_cluster_id": int(float(r["cluster_id"]))  # same cluster_id at higher layer
                    })
                except (ValueError, TypeError):
                    continue

            if rows:
                self.db.run(cypher, {"rows": rows})
                total += len(rows)

        logger.info(f"Linked {total} topic hierarchy relationships.")

    def upsert_topics(self, topics_csv: str, batch_size: int = 2000):
        df = self._load_csv(topics_csv)
        df = df.dropna(subset=["cluster_name"])
        df = df[df["cluster_name"].astype(str).str.strip() != ""]
        df = df.drop_duplicates(subset=["cluster_name"])
        logger.info(f"Inserting {len(df)} unique topics into Neo4j (using MERGE on cluster_name)...")

        cypher = (
            "UNWIND $rows AS row "
            "MERGE (t:Topic {cluster_name: row.cluster_name}) "
            "SET t.layer = toInteger(row.layer), "
            "    t.cluster_id = toInteger(row.cluster_id), "
            "    t.cluster_file = COALESCE(row.cluster_file, t.cluster_file), "
            "    t.cluster_path = COALESCE(row.cluster_path, t.cluster_path), "
            "    t.cluster_size = CASE WHEN row.cluster_size IS NULL THEN t.cluster_size ELSE toInteger(row.cluster_size) END"
        )

        total = 0
        for batch in self._to_batches(df, batch_size):
            self.db.run(cypher, {"rows": batch.to_dict(orient="records")})
            total += len(batch)
        logger.info(f"Inserted {total} unique topics successfully (MERGE on cluster_name).")

    def link_publications(
            self,
            assignments_csv: str,
            pub_key: str = "doi",
            batch_size: int = 2000,
            limit: int = 0 # 0 is no limit :P
    ):
        df = self._load_csv(assignments_csv)
        df = df[df[pub_key].astype(str).str.len() > 0]
        df = df.drop_duplicates(subset=[pub_key, "layer", "cluster_id"])

        if limit > 0:
            df = df.head(limit)
            logger.info(f"⚙Limiting to first {limit} publications for testing...")

        logger.info(f"Linking {len(df)} publications to topics...")

        cypher = (
            f"UNWIND $rows AS row "
            f"MERGE (p:{self.publication_label} {{{pub_key}: row.pub_key}}) "
            f"SET p.title = COALESCE(row.title, p.title), "
            f"    p.authors = COALESCE(row.authors, p.authors) "
            f"WITH p, row "
            f"MERGE (t:{self.topic_label} {{layer: toInteger(row.layer), cluster_id: toInteger(row.cluster_id)}}) "
            f"MERGE (p)-[:{self.rel_type}]->(t)"
        )

        total = 0
        for batch in self._to_batches(df, batch_size):
            rows = [
                {
                    "pub_key": str(r[pub_key]),
                    "title": str(r.get("title", "")),
                    "authors": str(r.get("authors", "")),
                    "layer": int(float(r["layer"])),
                    "cluster_id": int(float(r["cluster_id"]))
                }
                for r in batch.to_dict(orient="records")
            ]
            self.db.run(cypher, {"rows": rows})
            total += len(batch)

        logger.info(f"Linked {total} publications to topics.")
