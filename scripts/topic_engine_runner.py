import os
import logging
from neo4j_driver.service import Neo4jDatabase
from services.topic_engine import TopicEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

def find_latest_csvs():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    root_dir = os.path.abspath(os.path.join(script_dir, ".."))
    base_dir = os.path.join(root_dir, "data", "topics", "tree-networkx-clusters-annotations")

    topics_csv = os.path.join(base_dir, "topics_summary.csv")
    assignments_csv = os.path.join(base_dir, "complete_papers_analysis.csv")

    if not os.path.exists(topics_csv):
        raise FileNotFoundError(f"topics_summary.csv not found at {topics_csv}")
    if not os.path.exists(assignments_csv):
        raise FileNotFoundError(f"complete_papers_analysis.csv not found at {assignments_csv}")

    return topics_csv, assignments_csv


def main():
    print("\nStarting Topic Engine enrichment...")

    topics_csv, assignments_csv = find_latest_csvs()
    print(f"  Topics file:      {topics_csv}")
    print(f"  Assignments file: {assignments_csv}")

    db = Neo4jDatabase()
    if not db.is_running():
        logging.error("Neo4j not reachable. Check credentials or service status.")
        return

    engine = TopicEngine(db)

    print("\nEnsuring constraints...")
    engine.ensure_constraints(pub_key="doi")

    print("inserting topics into Neo4j...")
    engine.upsert_topics(topics_csv)

    print("Linking publications to topics...")
    engine.link_publications(assignments_csv, pub_key="doi", limit=10000)

    print("Linking topic hierarchy...")
    engine.link_topic_hierarchy(topics_csv)

    db.close()
    print("\nTopic enrichment completed successfully.")


if __name__ == "__main__":
    main()
