import argparse
import importlib.util
import os
import sys
import logging
from pathlib import Path
from config_loader import apply_clustering_config


REPO_ROOT = Path(__file__).resolve().parents[1]
CLUSTERING_DIR = REPO_ROOT / "clustering_berttopic"
if str(CLUSTERING_DIR) not in sys.path:
    sys.path.insert(0, str(CLUSTERING_DIR))

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def _load_module(module_name, file_path):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {file_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(
        description="Run the full clustering_berttopic pipeline (export -> OpenSearch -> classify -> map -> eval report)."
    )
    parser.add_argument("--skip-export", action="store_true", help="Skip 01_export_for_opensearch")
    parser.add_argument("--skip-opensearch", action="store_true", help="Skip 02_opensearch_workflow")
    parser.add_argument("--skip-classify", action="store_true", help="Skip 03_taxonomy_classifier")
    parser.add_argument("--skip-map", action="store_true", help="Skip 04_topic_mapper")
    parser.add_argument(
        "--merged-root",
        help="Path to merged output root (contains nodes/ and relationships/). Sets CLUSTERING_MERGED_ROOT."
    )
    parser.add_argument(
        "--output-root",
        help="Path for clustering_berttopic outputs (nodes/relationships prefixes). Sets CLUSTERING_OUTPUT_ROOT."
    )
    parser.add_argument(
        "--results-dir",
        help="Path for clustering_berttopic results (csvs, model, bulk data). Sets CLUSTERING_RESULTS_DIR."
    )
    parser.add_argument(
        "--config",
        help="Path to YAML config (default: clustering_berttopic/config.yaml)."
    )

    args = parser.parse_args()

    clustering_cfg = apply_clustering_config(
        config_path=args.config if args.config else None,
        override=True,
        log=True
    )
    pipeline_cfg = clustering_cfg.get("pipeline") or {}

    if args.merged_root:
        os.environ["CLUSTERING_MERGED_ROOT"] = args.merged_root
    if args.output_root:
        os.environ["CLUSTERING_OUTPUT_ROOT"] = args.output_root
    if args.results_dir:
        os.environ["CLUSTERING_RESULTS_DIR"] = args.results_dir
        if "CLUSTERING_OUTPUT_ROOT" not in os.environ:
            os.environ["CLUSTERING_OUTPUT_ROOT"] = args.results_dir

    skip_export = bool(pipeline_cfg.get("skip_export", False) or args.skip_export)
    skip_opensearch = bool(pipeline_cfg.get("skip_opensearch", False) or args.skip_opensearch)
    skip_classify = bool(pipeline_cfg.get("skip_classify", False) or args.skip_classify)
    skip_map = bool(pipeline_cfg.get("skip_map", False) or args.skip_map)

    if not skip_export:
        export_mod = _load_module(
            "clustering_export",
            REPO_ROOT / "clustering_berttopic" / "01_export_for_opensearch.py"
        )
        export_mod.build_bulk_from_merged()

    if not skip_opensearch:
        embed_source = os.getenv("CLUSTERING_EMBED_SOURCE", "opensearch").strip().lower()
        if embed_source == "local":
            logger.info("CLUSTERING_EMBED_SOURCE=local; skipping OpenSearch workflow.")
            train_mod = _load_module(
                "clustering_train",
                REPO_ROOT / "clustering_berttopic" / "train_export.py"
            )
            train_mod.run_training_workflow()
        else:
            opensearch_mod = _load_module(
                "clustering_opensearch",
                REPO_ROOT / "clustering_berttopic" / "02_opensearch_workflow.py"
            )
            ok = opensearch_mod.run_opensearch_workflow()
            if ok is False:
                logger.warning("OpenSearch workflow failed; falling back to local embeddings.")
                os.environ["CLUSTERING_EMBED_SOURCE"] = "local"
                train_mod = _load_module(
                    "clustering_train",
                    REPO_ROOT / "clustering_berttopic" / "train_export.py"
                )
                train_mod.run_training_workflow()

    if not skip_classify:
        classifier_mod = _load_module(
            "clustering_classifier",
            REPO_ROOT / "clustering_berttopic" / "03_taxonomy_classifier.py"
        )
        classifier_mod.main()

    if not skip_map:
        mapper_mod = _load_module(
            "clustering_mapper",
            REPO_ROOT / "clustering_berttopic" / "04_topic_mapper.py"
        )
        mapper_mod.main()

    eval_mod = _load_module(
        "clustering_eval_report",
        REPO_ROOT / "clustering_berttopic" / "eval_report.py"
    )
    results_dir = Path(os.getenv("CLUSTERING_RESULTS_DIR", REPO_ROOT / "data" / "clustering_results"))
    if not results_dir.is_absolute():
        results_dir = (REPO_ROOT / results_dir).resolve()
    reports_dir = results_dir / "reports"
    eval_mod.build_report(str(results_dir), str(reports_dir), top_n=20)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
