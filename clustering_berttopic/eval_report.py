import argparse
import os
import logging
from pathlib import Path
import pandas as pd

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def _ensure_dir(path):
    Path(path).mkdir(parents=True, exist_ok=True)


def _read_csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _find_file(name, input_dir, repo_root, patterns=None):
    candidates = [
        Path(input_dir) / name,
        Path(repo_root) / name,
        Path(repo_root) / "clustering_berttopic" / name,
    ]
    for p in candidates:
        if p.exists():
            return p
    if patterns:
        search_dirs = [
            Path(input_dir),
            Path(input_dir) / "nodes",
            Path(input_dir) / "relationships",
            Path(repo_root),
            Path(repo_root) / "clustering_berttopic",
        ]
        for d in search_dirs:
            for pat in patterns:
                for p in d.glob(pat):
                    return p
    return None


def _safe_int(s, default=None):
    try:
        return int(float(s))
    except Exception:
        return default


def _plot_or_skip(fig_path, plot_fn):
    try:
        import matplotlib.pyplot as plt
    except Exception:
        logger.warning("matplotlib not installed; skipping plot generation.")
        return False
    plot_fn(plt)
    plt.tight_layout()
    plt.savefig(fig_path, dpi=200)
    plt.close()
    return True


def build_report(input_dir, out_dir, top_n=20):
    repo_root = Path(__file__).resolve().parents[1]
    _ensure_dir(out_dir)

    paths = {
        "topic_results": _find_file("topic_results.csv", input_dir, repo_root),
        "topic_summary": _find_file("topic_summary_by_title.csv", input_dir, repo_root),
        "topic_nodes": _find_file(
            "032_Topic_nodes.csv",
            input_dir,
            repo_root,
            patterns=["*_Topic_nodes.csv"],
        ),
        "openalex_nodes": _find_file(
            "OpenAlexCategory_nodes.csv",
            input_dir,
            repo_root,
            patterns=["*_OpenAlexCategory_nodes.csv"],
        ),
        "openalex_classification": _find_file("openalex_classification_results.csv", input_dir, repo_root),
        "topic_openalex_rel": _find_file(
            "127_topic_maps_to_openalex_relationships.csv",
            input_dir,
            repo_root,
            patterns=["*_topic_maps_to_openalex_relationships.csv"],
        ),
    }

    required = ["topic_results", "topic_summary", "topic_nodes"]
    missing_required = [k for k in required if paths.get(k) is None]
    if missing_required:
        raise FileNotFoundError(f"Missing required files: {', '.join(missing_required)}")

    topic_results = _read_csv(paths["topic_results"])
    topic_summary = _read_csv(paths["topic_summary"])
    topic_nodes = _read_csv(paths["topic_nodes"])
    openalex_nodes = _read_csv(paths["openalex_nodes"]) if paths["openalex_nodes"] else None
    openalex_cls = _read_csv(paths["openalex_classification"]) if paths["openalex_classification"] else None
    topic_map = _read_csv(paths["topic_openalex_rel"]) if paths["topic_openalex_rel"] else None

    # Normalize ids
    for df in [topic_results, topic_summary, topic_nodes]:
        if "topic_id" in df.columns:
            df["topic_id"] = df["topic_id"].apply(lambda x: _safe_int(x, x))
        elif "id" in df.columns:
            df["id"] = df["id"].apply(lambda x: _safe_int(x, x))

    # --- Metrics table ---
    outlier_key = "legacy_topic_id" if "legacy_topic_id" in topic_results.columns else "topic_id"
    total_docs = len(topic_results)
    outlier_docs = len(topic_results[topic_results[outlier_key].astype(str) == "-1"])
    outlier_rate = (outlier_docs / total_docs) if total_docs else 0.0

    num_topics = len(topic_nodes)
    topic_counts = topic_nodes["count"].apply(lambda x: _safe_int(x, 0))
    avg_topic_size = float(topic_counts.mean()) if not topic_counts.empty else 0.0
    median_topic_size = float(topic_counts.median()) if not topic_counts.empty else 0.0

    # Agreement (direct vs mapped)
    agreement = 0.0
    joined = pd.DataFrame()
    openalex_label_map = {}
    if openalex_nodes is not None and "id" in openalex_nodes.columns and "name" in openalex_nodes.columns:
        openalex_label_map = {
            str(k): str(v) for k, v in zip(openalex_nodes["id"], openalex_nodes["name"])
        }
    if openalex_cls is not None and topic_map is not None:
        if "type" in topic_map.columns:
            primary_map = topic_map[
                topic_map["type"].astype(str).str.contains("primary", case=False, na=False)
            ].copy()
        else:
            primary_map = topic_map[topic_map.get("relationship_type", "") == "primary"].copy()

        if primary_map.empty:
            primary_map = topic_map.copy()

        primary_map = primary_map.rename(columns={":START_ID": "topic_id", ":END_ID": "category_id"})

        if "topic_id" not in primary_map.columns:
            primary_map["topic_id"] = primary_map.get("start_id", "")
        if "category_id" not in primary_map.columns:
            primary_map["category_id"] = primary_map.get("end_id", "")

        primary_map["topic_id"] = primary_map["topic_id"].apply(lambda x: _safe_int(x, x))
        topic_to_cat = primary_map.dropna(subset=["topic_id", "category_id"]).set_index("topic_id")["category_id"]

        if "category_id" not in openalex_cls.columns:
            openalex_cls["category_id"] = openalex_cls.get("openalex_category", "")

        cls_cols = ["doc_id", "category_id"]
        if "openalex_category" in openalex_cls.columns:
            cls_cols.append("openalex_category")
        joined = topic_results.merge(openalex_cls[cls_cols], on="doc_id", how="inner")
        joined["mapped_category_id"] = joined["topic_id"].map(topic_to_cat)
        joined = joined.dropna(subset=["mapped_category_id"])
        agreement = (joined["category_id"] == joined["mapped_category_id"]).mean() if not joined.empty else 0.0
    else:
        logger.warning("OpenAlex classification or topic mapping missing; skipping agreement metrics.")

    metrics = pd.DataFrame([{
        "total_docs": total_docs,
        "outlier_docs": outlier_docs,
        "outlier_rate": round(outlier_rate, 4),
        "num_topics": num_topics,
        "avg_topic_size": round(avg_topic_size, 2),
        "median_topic_size": round(median_topic_size, 2),
        "docs_with_direct_category": len(openalex_cls) if openalex_cls is not None else 0,
        "docs_with_mapped_category": len(joined) if not joined.empty else 0,
        "agreement_rate": round(agreement, 4),
    }])
    metrics.to_csv(Path(out_dir) / "table_metrics.csv", index=False)

    # --- Top topics table ---
    top_topics = topic_summary.copy()
    if "count" in top_topics.columns:
        top_topics["count"] = top_topics["count"].apply(lambda x: _safe_int(x, 0))
        top_topics = top_topics.sort_values("count", ascending=False).head(top_n)
    if "titles" in top_topics.columns:
        top_topics["sample_titles"] = top_topics["titles"].apply(
            lambda s: "; ".join(str(s).split("; ")[:3])
        )
    cols = [c for c in ["topic_id", "topic_label", "count", "sample_titles"] if c in top_topics.columns]
    top_topics[cols].to_csv(Path(out_dir) / "table_top_topics.csv", index=False)

    # --- Topic size distribution plot ---
    def plot_topic_sizes(plt):
        data = topic_nodes.copy()
        data["count"] = data["count"].apply(lambda x: _safe_int(x, 0))
        data = data.sort_values("count", ascending=False).head(top_n)
        plt.figure(figsize=(10, 5))
        plt.bar(data["label"], data["count"])
        plt.xticks(rotation=75, ha="right")
        plt.title(f"Top {top_n} Topics by Size")
        plt.ylabel("Documents")
        plt.xlabel("Topic")

    _plot_or_skip(Path(out_dir) / "fig_topic_sizes_top.png", plot_topic_sizes)

    # --- Outlier rate by entity type ---
    def plot_outliers(plt):
        df = topic_results.copy()
        df["is_outlier"] = df[outlier_key].astype(str) == "-1"
        summary = df.groupby("entity_type")["is_outlier"].mean().sort_values(ascending=False)
        plt.figure(figsize=(6, 4))
        plt.bar(summary.index.astype(str), summary.values)
        plt.title("Outlier Rate by Entity Type")
        plt.ylabel("Outlier Rate")
        plt.xlabel("Entity Type")

    _plot_or_skip(Path(out_dir) / "fig_outlier_rate.png", plot_outliers)

    # --- OpenAlex category distribution (top N) ---
    def plot_openalex_dist(plt):
        if openalex_cls is None:
            logger.warning("OpenAlex classification missing; skipping category distribution.")
            return
        if "openalex_category" in openalex_cls.columns:
            counts = openalex_cls["openalex_category"].value_counts().head(top_n)
        else:
            counts = openalex_cls["category_id"].map(lambda x: openalex_label_map.get(str(x), str(x))).value_counts().head(top_n)
        plt.figure(figsize=(10, 5))
        plt.bar(counts.index.astype(str), counts.values)
        plt.xticks(rotation=75, ha="right")
        plt.title(f"Top {top_n} OpenAlex Categories (Direct Classification)")
        plt.ylabel("Documents")
        plt.xlabel("OpenAlex Category")

    _plot_or_skip(Path(out_dir) / "fig_openalex_distribution.png", plot_openalex_dist)

    # --- Agreement heatmap (top N categories) ---
    def plot_agreement_heatmap(plt):
        if joined.empty:
            logger.warning("No joined data for agreement heatmap.")
            return
        top_direct = joined["category_id"].value_counts().head(top_n).index
        filtered = joined[
            joined["category_id"].isin(top_direct) &
            joined["mapped_category_id"].isin(top_direct)
        ]
        if filtered.empty:
            logger.warning("Not enough data for agreement heatmap.")
            return
        def _label(val):
            return openalex_label_map.get(str(val), str(val))
        matrix = pd.crosstab(
            filtered["category_id"].map(_label),
            filtered["mapped_category_id"].map(_label),
        )
        plt.figure(figsize=(8, 7))
        plt.imshow(matrix.values, aspect="auto")
        plt.title("Direct vs Mapped OpenAlex Category (Top Categories)")
        plt.xticks(range(len(matrix.columns)), matrix.columns, rotation=90)
        plt.yticks(range(len(matrix.index)), matrix.index)
        plt.colorbar(label="Documents")

    _plot_or_skip(Path(out_dir) / "fig_agreement_heatmap.png", plot_agreement_heatmap)

    # --- Save confusion matrix table ---
    if not joined.empty:
        matrix = pd.crosstab(joined["category_id"], joined["mapped_category_id"])
        matrix.to_csv(Path(out_dir) / "table_agreement_matrix.csv")

    logger.info(f"Report generated in: {out_dir}")


def main():
    parser = argparse.ArgumentParser(description="Generate evaluation report for clustering_berttopic outputs.")
    parser.add_argument("--input-dir", default="data/clustering_results", help="Directory containing clustering_berttopic outputs")
    parser.add_argument("--out-dir", default="data/clustering_results/reports", help="Output directory for charts/tables")
    parser.add_argument("--top-n", type=int, default=20, help="Top N categories/topics to plot")
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    input_dir = Path(args.input_dir)
    out_dir = Path(args.out_dir)
    if not input_dir.is_absolute():
        input_dir = (repo_root / input_dir).resolve()
    if not out_dir.is_absolute():
        out_dir = (repo_root / out_dir).resolve()
    build_report(str(input_dir), str(out_dir), args.top_n)


if __name__ == "__main__":
    main()
