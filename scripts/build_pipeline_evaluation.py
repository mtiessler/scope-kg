#!/usr/bin/env python3
import argparse
import csv
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _safe_read_json(path: Path) -> Dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _count_csv(path: Path) -> Tuple[int, int]:
    rows = 0
    cols = 0
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            reader = csv.reader(f)
            first = next(reader, None)
            if first is None:
                return 0, 0
            cols = len(first)
            for _ in reader:
                rows += 1
    except Exception:
        return 0, 0
    return rows, cols


def _find_existing(candidates: List[Path]) -> Optional[Path]:
    for p in candidates:
        if p.exists():
            return p
    return None


def _python_scalar(value):
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return value
    return value


def _ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _detect_raw_layout(raw_root: Path) -> Dict[str, Path]:
    if (raw_root / "projects_patents" / "output").exists():
        return {
            "projects_patents": raw_root / "projects_patents" / "output",
            "repositum": raw_root / "repositum" / "output",
            "org_sch": raw_root / "org_sch" / "combined",
            "org_sch_org": raw_root / "org_sch" / "source_org",
            "org_sch_sch": raw_root / "org_sch" / "source_sch",
        }
    return {
        "projects_patents": raw_root / "projects_patents",
        "repositum": raw_root / "repositum",
        "org_sch": raw_root / "org_sch",
        "org_sch_org": raw_root / "org_sch" / "org",
        "org_sch_sch": raw_root / "org_sch" / "sch",
    }


def _collect_raw_file_counts(raw_root: Path) -> pd.DataFrame:
    layout = _detect_raw_layout(raw_root)
    records: List[Dict] = []
    for domain, domain_path in layout.items():
        if not domain_path.exists():
            continue
        for csv_path in sorted(domain_path.glob("*.csv")):
            rows, cols = _count_csv(csv_path)
            records.append(
                {
                    "stage": "raw",
                    "domain": domain,
                    "file_name": csv_path.name,
                    "rows": rows,
                    "columns": cols,
                    "path": str(csv_path),
                }
            )
    return pd.DataFrame(records)


def _collect_merged_file_counts(merged_root: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    node_rows: List[Dict] = []
    rel_rows: List[Dict] = []
    for csv_path in sorted((merged_root / "nodes").glob("*.csv")):
        rows, cols = _count_csv(csv_path)
        node_rows.append(
            {
                "entity_type": csv_path.name.replace(".csv", ""),
                "rows": rows,
                "columns": cols,
                "path": str(csv_path),
            }
        )
    for csv_path in sorted((merged_root / "relationships").glob("*.csv")):
        rows, cols = _count_csv(csv_path)
        rel_rows.append(
            {
                "relationship_type": csv_path.name.replace(".csv", ""),
                "rows": rows,
                "columns": cols,
                "path": str(csv_path),
            }
        )
    return pd.DataFrame(node_rows), pd.DataFrame(rel_rows)


def _collect_stage_status(
    raw_root: Path,
    merged_root: Path,
    clustering_root: Path,
    run_root: Optional[Path],
) -> pd.DataFrame:
    rows = []

    def add(stage: str, required_path: Path) -> None:
        rows.append(
            {
                "stage": stage,
                "status": "ready" if required_path.exists() else "missing",
                "path": str(required_path),
            }
        )

    add("raw", raw_root)
    add("merging", merged_root)
    add("clustering", clustering_root)
    if run_root is not None:
        add("neo4j", run_root / "04_neo4j")
    return pd.DataFrame(rows)


def _collect_clustering_presence(clustering_root: Path) -> pd.DataFrame:
    expected = {
        "bulk_data": clustering_root / "bulk_data.json",
        "topic_results": clustering_root / "topic_results.csv",
        "topic_summary": clustering_root / "topic_summary_by_title.csv",
        "openalex_classification": clustering_root / "openalex_classification_results.csv",
        "topic_nodes": clustering_root / "nodes" / "032_Topic_nodes.csv",
        "topic_relationships": clustering_root / "relationships" / "123_document_has_topic_relationships.csv",
        "openalex_nodes": clustering_root / "nodes" / "033_OpenAlexCategory_nodes.csv",
        "map_relationships": clustering_root / "relationships" / "127_topic_maps_to_openalex_relationships.csv",
        "reports_metrics": clustering_root / "reports" / "table_metrics.csv",
    }
    records = []
    for artifact, path in expected.items():
        records.append(
            {
                "artifact": artifact,
                "present": bool(path.exists()),
                "path": str(path),
            }
        )
    return pd.DataFrame(records)


def _collect_manual_review_summary(merged_root: Path) -> pd.DataFrame:
    records = []
    review_csv = merged_root / "manual_review" / "person_merge_candidates.csv"
    if review_csv.exists():
        rows, _ = _count_csv(review_csv)
        records.append(
            {
                "name": "person_merge_candidates",
                "rows": rows,
                "path": str(review_csv),
            }
        )
    return pd.DataFrame(records)


def _collect_merge_metrics_tables(merged_root: Path) -> Dict[str, pd.DataFrame]:
    metrics = _safe_read_json(merged_root / "logs" / "funnel_metrics_moderate.json")
    if not metrics:
        # fallback to any funnel metrics in logs
        metric_files = sorted((merged_root / "logs").glob("funnel_metrics_*.json"))
        if metric_files:
            metrics = _safe_read_json(metric_files[0])

    authorship = _safe_read_json(merged_root / "logs" / "authorship_validation_summary.json")
    if not authorship:
        authorship = metrics.get("authorship_validation", {}) if isinstance(metrics, dict) else {}

    core = pd.DataFrame(
        [
            {
                "strategy_name": metrics.get("strategy_name"),
                "strategy_description": metrics.get("strategy_description"),
                "total_time_s": metrics.get("total_time"),
                "person_merge_time_s": metrics.get("person_merge_time"),
                "node_export_time_s": metrics.get("node_export_time"),
                "rel_export_time_s": metrics.get("rel_export_time"),
                "persons_before_merge": metrics.get("persons_before_merge"),
                "persons_after_merge": metrics.get("persons_after_merge"),
                "persons_merged_by_orcid": metrics.get("persons_merged_by_orcid"),
                "persons_merged_by_email": metrics.get("persons_merged_by_email"),
                "persons_merged_by_name": metrics.get("persons_merged_by_name"),
                "persons_lazy_candidates": metrics.get("persons_lazy_candidates"),
                "persons_removed_by_orcid": metrics.get("persons_removed_by_orcid"),
                "persons_removed_by_email": metrics.get("persons_removed_by_email"),
                "persons_removed_by_name": metrics.get("persons_removed_by_name"),
                "persons_removed_postpass": metrics.get("persons_removed_postpass"),
                "persons_removed_phase4_attach": metrics.get("persons_removed_phase4_attach"),
                "persons_removed_overrides": metrics.get("persons_removed_overrides"),
                "persons_removed_other": metrics.get("persons_removed_other"),
                "merge_reduction_rate_pct": metrics.get("merge_reduction_rate"),
                "orcid_coverage": metrics.get("orcid_coverage"),
            }
        ]
    )

    node_counts = metrics.get("node_counts", {}) if isinstance(metrics, dict) else {}
    node_df = pd.DataFrame(
        [{"entity_type": k, "rows": v} for k, v in node_counts.items()]
    ).sort_values("rows", ascending=False) if node_counts else pd.DataFrame(columns=["entity_type", "rows"])

    rel_counts = metrics.get("rel_counts", {}) if isinstance(metrics, dict) else {}
    rel_df = pd.DataFrame(
        [{"relationship_type": k, "rows": v} for k, v in rel_counts.items()]
    ).sort_values("rows", ascending=False) if rel_counts else pd.DataFrame(columns=["relationship_type", "rows"])

    auth_summary_df = pd.DataFrame([authorship]) if authorship else pd.DataFrame()

    issues_by_type = authorship.get("issues_by_type", {}) if isinstance(authorship, dict) else {}
    auth_issues_df = pd.DataFrame(
        [{"issue_type": k, "count": v} for k, v in issues_by_type.items()]
    ).sort_values("count", ascending=False) if issues_by_type else pd.DataFrame(columns=["issue_type", "count"])

    truth_gaps = authorship.get("truth_gaps", {}) if isinstance(authorship, dict) else {}
    truth_gaps_df = pd.DataFrame(
        [{"gap_type": k, "count": v} for k, v in truth_gaps.items()]
    ).sort_values("count", ascending=False) if truth_gaps else pd.DataFrame(columns=["gap_type", "count"])

    org_id_resolution = metrics.get("org_person_id_resolution", {}) if isinstance(metrics, dict) else {}
    org_resolution_df = pd.DataFrame([org_id_resolution]) if org_id_resolution else pd.DataFrame()

    return {
        "merge_core_metrics": core,
        "merge_node_counts": node_df,
        "merge_relationship_counts": rel_df,
        "merge_authorship_validation": auth_summary_df,
        "merge_authorship_issue_types": auth_issues_df,
        "merge_truth_gaps": truth_gaps_df,
        "merge_org_person_id_resolution": org_resolution_df,
    }


def _write_table(df: pd.DataFrame, out_path: Path) -> None:
    if df is None or df.empty:
        out_path.write_text("", encoding="utf-8")
        return
    df.to_csv(out_path, index=False)


def _plot_bar(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    out_path: Path,
    title: str,
    rotate_x: int = 45,
    top_n: Optional[int] = None,
) -> bool:
    try:
        import matplotlib.pyplot as plt
    except Exception:
        return False
    if df is None or df.empty or x_col not in df.columns or y_col not in df.columns:
        return False

    work = df[[x_col, y_col]].copy()
    work[y_col] = pd.to_numeric(work[y_col], errors="coerce").fillna(0)
    if top_n is not None:
        work = work.head(top_n).copy()
    if work.empty:
        return False

    def _fmt(v: float) -> str:
        v = float(v)
        av = abs(v)
        if av >= 1_000_000_000:
            return f"{v / 1_000_000_000:.1f}B"
        if av >= 1_000_000:
            return f"{v / 1_000_000:.1f}M"
        if av >= 1_000:
            return f"{v / 1_000:.1f}K"
        if v.is_integer():
            return f"{int(v):,}"
        return f"{v:.2f}"

    plt.style.use("seaborn-v0_8-whitegrid")
    fig_w = 12
    fig_h = max(5.0, min(11.0, 3.8 + 0.20 * len(work)))
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))

    colors = ["#0B3C5D"] + ["#328CC1"] * max(0, len(work) - 1)
    bars = ax.bar(work[x_col].astype(str), work[y_col], color=colors[: len(work)])

    ax.set_title(title, loc="left", fontweight="bold")
    ax.set_xlabel("")
    ax.set_ylabel("")
    ax.tick_params(axis="x", rotation=rotate_x, labelsize=9)
    for lbl in ax.get_xticklabels():
        lbl.set_ha("right")

    ymax = float(work[y_col].max()) if len(work) else 0.0
    offset = ymax * 0.012 if ymax > 0 else 0.1
    for b, val in zip(bars, work[y_col].tolist()):
        ax.text(
            b.get_x() + b.get_width() / 2,
            b.get_height() + offset,
            _fmt(val),
            ha="center",
            va="bottom",
            fontsize=8,
            color="#1D2731",
        )

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="x", visible=False)
    fig.tight_layout()
    fig.savefig(out_path, dpi=220)
    plt.close(fig)
    return True


def _plot_barh(
    df: pd.DataFrame,
    label_col: str,
    value_col: str,
    out_path: Path,
    title: str,
    top_n: Optional[int] = None,
    with_share: bool = False,
) -> bool:
    try:
        import matplotlib.pyplot as plt
    except Exception:
        return False
    if df is None or df.empty or label_col not in df.columns or value_col not in df.columns:
        return False

    work = df[[label_col, value_col]].copy()
    work[value_col] = pd.to_numeric(work[value_col], errors="coerce").fillna(0)
    work = work.sort_values(value_col, ascending=False)

    total_all = float(work[value_col].sum())
    if top_n is not None and len(work) > top_n:
        top = work.head(top_n).copy()
        other_val = float(work.iloc[top_n:][value_col].sum())
        if other_val > 0:
            top = pd.concat(
                [top, pd.DataFrame([{label_col: "Other", value_col: other_val}])],
                ignore_index=True,
            )
        work = top
    if work.empty:
        return False

    def _fmt(v: float) -> str:
        v = float(v)
        av = abs(v)
        if av >= 1_000_000_000:
            return f"{v / 1_000_000_000:.1f}B"
        if av >= 1_000_000:
            return f"{v / 1_000_000:.1f}M"
        if av >= 1_000:
            return f"{v / 1_000:.1f}K"
        return f"{int(v):,}" if v.is_integer() else f"{v:.2f}"

    plt.style.use("seaborn-v0_8-whitegrid")
    fig_w = 12
    fig_h = max(5.4, min(12.5, 2.6 + 0.40 * len(work)))
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))

    labels = work[label_col].astype(str).tolist()
    vals = work[value_col].tolist()
    colors = ["#0B3C5D"] + ["#328CC1"] * max(0, len(work) - 1)
    bars = ax.barh(labels, vals, color=colors[: len(work)])
    ax.invert_yaxis()

    ax.set_title(title, loc="left", fontweight="bold")
    ax.set_xlabel("")
    ax.set_ylabel("")
    ax.tick_params(axis="y", labelsize=9)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", visible=False)

    xmax = max(vals) if vals else 0.0
    xoff = xmax * 0.01 if xmax > 0 else 0.1
    for bar, val in zip(bars, vals):
        share = (float(val) / total_all * 100.0) if total_all > 0 else 0.0
        label = f"{_fmt(val)} ({share:.1f}%)" if with_share else _fmt(val)
        ax.text(
            bar.get_width() + xoff,
            bar.get_y() + bar.get_height() / 2,
            label,
            va="center",
            ha="left",
            fontsize=8,
            color="#1D2731",
        )

    fig.tight_layout()
    fig.savefig(out_path, dpi=220)
    plt.close(fig)
    return True


def _plot_runtime_breakdown(merge_core: pd.DataFrame, out_path: Path) -> bool:
    try:
        import matplotlib.pyplot as plt
    except Exception:
        return False
    if merge_core is None or merge_core.empty:
        return False

    row = merge_core.iloc[0]
    total = float(row.get("total_time_s", 0) or 0)
    person = float(row.get("person_merge_time_s", 0) or 0)
    node = float(row.get("node_export_time_s", 0) or 0)
    rel = float(row.get("rel_export_time_s", 0) or 0)
    other = max(0.0, total - (person + node + rel))

    items = pd.DataFrame(
        [
            {"metric": "Person Merge", "seconds": person},
            {"metric": "Node Export", "seconds": node},
            {"metric": "Relationship Export", "seconds": rel},
            {"metric": "Other", "seconds": other},
        ]
    )
    items = items[items["seconds"] > 0]
    if items.empty:
        return False

    plt.style.use("seaborn-v0_8-whitegrid")
    fig, ax = plt.subplots(figsize=(10, 5))
    colors = ["#0B3C5D", "#328CC1", "#7DAA92", "#D9B310"]
    bars = ax.bar(items["metric"], items["seconds"], color=colors[: len(items)])
    ax.set_title("Merge Runtime Breakdown", loc="left", fontweight="bold")
    ax.set_xlabel("")
    ax.set_ylabel("seconds")
    ax.tick_params(axis="x", rotation=15)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    ymax = float(items["seconds"].max())
    off = ymax * 0.02 if ymax > 0 else 0.1
    for b, sec in zip(bars, items["seconds"].tolist()):
        pct = (sec / total * 100.0) if total > 0 else 0.0
        ax.text(
            b.get_x() + b.get_width() / 2,
            b.get_height() + off,
            f"{sec:.1f}s ({pct:.1f}%)",
            ha="center",
            va="bottom",
            fontsize=8,
        )

    fig.tight_layout()
    fig.savefig(out_path, dpi=220)
    plt.close(fig)
    return True


def _plot_authorship_coverage(auth: pd.DataFrame, out_path: Path) -> bool:
    try:
        import matplotlib.pyplot as plt
    except Exception:
        return False
    if auth is None or auth.empty:
        return False

    row = auth.iloc[0]
    total = int(row.get("publications_total", 0) or 0)
    checked = int(row.get("publications_checked_against_truth", 0) or 0)
    issues = int(row.get("publications_with_issues", 0) or 0)
    ok_checked = max(0, checked - issues)
    unchecked = max(0, total - checked)

    vals = [ok_checked, issues, unchecked]
    if sum(vals) <= 0:
        return False

    labels = ["Checked (match)", "Checked (issue)", "Not checked"]
    colors = ["#7DAA92", "#C44D58", "#9AA0A6"]

    plt.style.use("seaborn-v0_8-whitegrid")
    fig, ax = plt.subplots(figsize=(9, 4.6))
    left = 0
    for label, val, color in zip(labels, vals, colors):
        ax.barh(["Publications"], [val], left=left, color=color, label=label)
        left += val

    ax.set_title("Authorship Truth-Set Coverage", loc="left", fontweight="bold")
    ax.set_xlabel("publication count")
    ax.set_ylabel("")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", visible=False)
    ax.legend(loc="lower right", frameon=False, fontsize=8)

    if total > 0:
        ax.text(
            total * 0.01,
            0,
            f"Checked: {checked:,}/{total:,} ({checked/total*100:.1f}%) | Issue rate on checked: {(issues/max(1, checked))*100:.2f}%",
            va="center",
            ha="left",
            fontsize=8,
            color="#1D2731",
        )

    fig.tight_layout()
    fig.savefig(out_path, dpi=220)
    plt.close(fig)
    return True


def _build_charts(
    tables: Dict[str, pd.DataFrame],
    charts_dir: Path,
    top_n: int,
) -> List[str]:
    created: List[str] = []

    raw_domain = tables["raw_file_rows"].groupby("domain", as_index=False)["rows"].sum() if not tables["raw_file_rows"].empty else pd.DataFrame()
    if _plot_bar(raw_domain, "domain", "rows", charts_dir / "01_raw_rows_by_domain.png", "Raw Rows by Domain", rotate_x=20):
        created.append("01_raw_rows_by_domain.png")

    raw_top = tables["raw_file_rows"].sort_values("rows", ascending=False) if not tables["raw_file_rows"].empty else pd.DataFrame()
    if _plot_barh(raw_top, "file_name", "rows", charts_dir / "02_raw_top_files_by_rows.png", "Top Raw Files by Rows", top_n=top_n, with_share=True):
        created.append("02_raw_top_files_by_rows.png")

    if _plot_barh(
        tables["merge_node_counts"],
        "entity_type",
        "rows",
        charts_dir / "03_merged_nodes_by_type.png",
        "Merged Node Distribution",
        top_n=top_n,
        with_share=True,
    ):
        created.append("03_merged_nodes_by_type.png")

    if _plot_barh(
        tables["merge_relationship_counts"],
        "relationship_type",
        "rows",
        charts_dir / "04_merged_relationships_by_type.png",
        "Merged Relationship Distribution",
        top_n=top_n,
        with_share=True,
    ):
        created.append("04_merged_relationships_by_type.png")

    merge_core = tables["merge_core_metrics"]
    if not merge_core.empty:
        before = int(merge_core.iloc[0].get("persons_before_merge", 0) or 0)
        after = int(merge_core.iloc[0].get("persons_after_merge", 0) or 0)
        removed = max(0, before - after)
        lazy = int(merge_core.iloc[0].get("persons_lazy_candidates", 0) or 0)
        rem_orcid = int(merge_core.iloc[0].get("persons_removed_by_orcid", 0) or 0)
        rem_email = int(merge_core.iloc[0].get("persons_removed_by_email", 0) or 0)
        rem_name = int(merge_core.iloc[0].get("persons_removed_by_name", 0) or 0)
        rem_post = int(merge_core.iloc[0].get("persons_removed_postpass", 0) or 0)
        rem_attach = int(merge_core.iloc[0].get("persons_removed_phase4_attach", 0) or 0)
        rem_ovr = int(merge_core.iloc[0].get("persons_removed_overrides", 0) or 0)
        rem_other = int(merge_core.iloc[0].get("persons_removed_other", 0) or 0)

        person_metrics = pd.DataFrame(
            [
                {"metric": "Total removed", "value": removed},
                {"metric": "Removed via ORCID", "value": rem_orcid},
                {"metric": "Removed via Email", "value": rem_email},
                {"metric": "Removed via Name", "value": rem_name},
                {"metric": "Removed via Post-pass", "value": rem_post},
                {"metric": "Removed via Attach", "value": rem_attach},
                {"metric": "Removed via Overrides", "value": rem_ovr},
                {"metric": "Removed via Other", "value": rem_other},
                {"metric": "Manual review queue", "value": lazy},
            ]
        )
        if _plot_bar(
            person_metrics,
            "metric",
            "value",
            charts_dir / "05_person_merge_overview.png",
            "Where Removed Duplicates Come From (Person Merge)",
            rotate_x=20,
        ):
            created.append("05_person_merge_overview.png")

        merge_signal_metrics = pd.DataFrame(
            [
                {"metric": "ORCID unified groups", "value": merge_core.iloc[0].get("persons_merged_by_orcid", 0)},
                {"metric": "Email merged groups", "value": merge_core.iloc[0].get("persons_merged_by_email", 0)},
                {"metric": "Name merged groups", "value": merge_core.iloc[0].get("persons_merged_by_name", 0)},
            ]
        )
        if _plot_bar(
            merge_signal_metrics,
            "metric",
            "value",
            charts_dir / "10_person_merge_signals_groups.png",
            "Person Merge Signals (Group Counts, Not Net Reduction)",
            rotate_x=15,
        ):
            created.append("10_person_merge_signals_groups.png")

        if _plot_runtime_breakdown(merge_core, charts_dir / "08_merge_runtime_breakdown.png"):
            created.append("08_merge_runtime_breakdown.png")

    auth = tables["merge_authorship_validation"]
    if not auth.empty:
        auth_metrics = pd.DataFrame(
            [
                {"metric": "pubs_checked", "value": auth.iloc[0].get("publications_checked_against_truth", 0)},
                {"metric": "pubs_with_issues", "value": auth.iloc[0].get("publications_with_issues", 0)},
                {"metric": "truth_sch_checked", "value": auth.iloc[0].get("truth_sch_publications_checked", 0)},
                {"metric": "truth_repositum_checked", "value": auth.iloc[0].get("truth_repositum_publications_checked", 0)},
                {"metric": "truth_scopus_checked", "value": auth.iloc[0].get("truth_scopus_publications_checked", 0)},
            ]
        )
        if _plot_bar(auth_metrics, "metric", "value", charts_dir / "06_authorship_validation_overview.png", "Authorship Validation Overview", rotate_x=20):
            created.append("06_authorship_validation_overview.png")
        if _plot_authorship_coverage(auth, charts_dir / "09_authorship_truth_coverage.png"):
            created.append("09_authorship_truth_coverage.png")

    stage_status = tables["stage_status"].copy()
    if not stage_status.empty:
        stage_status["ready_flag"] = stage_status["status"].map(lambda x: 1 if x == "ready" else 0)
        if _plot_bar(stage_status, "stage", "ready_flag", charts_dir / "07_stage_readiness.png", "Pipeline Stage Readiness", rotate_x=20):
            created.append("07_stage_readiness.png")

    return created


def _default_paths(mode: str, run_root: Optional[Path]) -> Tuple[Path, Path, Path]:
    root = _repo_root()
    if run_root is not None:
        raw_root = run_root / "01_raw_pipelines"
        merged_root = run_root / "02_merging" / f"common_{mode}"
        clustering_root = run_root / "03_clustering" / mode
        return raw_root, merged_root, clustering_root

    raw_root = _find_existing(
        [
            root / "data" / "raw",
            root / "merging" / "data" / "raw",
        ]
    ) or (root / "data" / "raw")

    merged_root = _find_existing(
        [
            root / "data" / "merging_results" / f"common_{mode}",
            root / "data" / "latest" / "merged",
        ]
    ) or (root / "data" / "merging_results" / f"common_{mode}")

    clustering_root = _find_existing(
        [
            root / "data" / "clustering_results",
            root / "data" / "latest" / "clustering",
        ]
    ) or (root / "data" / "clustering_results")
    return raw_root, merged_root, clustering_root


def _write_summary(
    out_dir: Path,
    tables: Dict[str, pd.DataFrame],
    chart_files: List[str],
    mode: str,
    raw_root: Path,
    merged_root: Path,
    clustering_root: Path,
) -> None:
    stage_status = tables["stage_status"]
    auth = tables["merge_authorship_validation"]
    merge = tables["merge_core_metrics"]
    clustering_presence = tables["clustering_presence"]

    summary = {
        "status": "ok",
        "mode": mode,
        "paths": {
            "raw_root": str(raw_root),
            "merged_root": str(merged_root),
            "clustering_root": str(clustering_root),
        },
        "stages_ready": _python_scalar(
            int((stage_status["status"] == "ready").sum()) if not stage_status.empty else 0
        ),
        "stages_total": int(len(stage_status)),
        "raw_files_counted": int(len(tables["raw_file_rows"])),
        "merged_node_files_counted": int(len(tables["merged_nodes_files"])),
        "merged_relationship_files_counted": int(len(tables["merged_relationships_files"])),
        "charts_generated": chart_files,
        "tables_generated": sorted([f.name for f in (out_dir / "tables").glob("*.csv")]),
    }
    if not merge.empty:
        summary["merge"] = {
            "persons_before_merge": _python_scalar(merge.iloc[0].get("persons_before_merge")),
            "persons_after_merge": _python_scalar(merge.iloc[0].get("persons_after_merge")),
            "merge_reduction_rate_pct": _python_scalar(merge.iloc[0].get("merge_reduction_rate_pct")),
        }
    if not auth.empty:
        summary["authorship_validation"] = {
            "publications_checked_against_truth": _python_scalar(auth.iloc[0].get("publications_checked_against_truth")),
            "publications_with_issues": _python_scalar(auth.iloc[0].get("publications_with_issues")),
            "issue_rate_pct": _python_scalar(auth.iloc[0].get("issue_rate_pct")),
        }
    if not clustering_presence.empty:
        summary["clustering_artifacts_present"] = _python_scalar(int(clustering_presence["present"].sum()))
        summary["clustering_artifacts_expected"] = int(len(clustering_presence))

    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    lines = [
        "# Pipeline Evaluation Summary",
        "",
        f"- Mode: `{mode}`",
        f"- Raw root: `{raw_root}`",
        f"- Merged root: `{merged_root}`",
        f"- Clustering root: `{clustering_root}`",
        f"- Stages ready: {summary['stages_ready']}/{summary['stages_total']}",
        f"- Raw files counted: {summary['raw_files_counted']}",
        f"- Merged node files counted: {summary['merged_node_files_counted']}",
        f"- Merged relationship files counted: {summary['merged_relationship_files_counted']}",
        f"- Charts generated: {len(chart_files)}",
        "",
        "## Outputs",
        "",
        f"- Tables: `{out_dir / 'tables'}`",
        f"- Charts: `{out_dir / 'charts'}`",
        f"- Summary JSON: `{out_dir / 'summary.json'}`",
    ]
    (out_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build thesis-ready evaluation bundle for raw -> merge -> clustering pipeline."
    )
    parser.add_argument("--mode", default="moderate", choices=["conservative", "moderate", "aggressive"])
    parser.add_argument("--run-root", help="Optional run root under data/pipeline_runs/<run_id>.")
    parser.add_argument("--raw-root", help="Optional override for raw root.")
    parser.add_argument("--merged-root", help="Optional override for merged output root.")
    parser.add_argument("--clustering-root", help="Optional override for clustering output root.")
    parser.add_argument("--out-dir", help="Optional output directory for evaluation bundle.")
    parser.add_argument("--top-n", type=int, default=20, help="Top N bars for high-cardinality charts.")
    args = parser.parse_args()

    run_root = Path(args.run_root).resolve() if args.run_root else None

    default_raw, default_merged, default_clustering = _default_paths(args.mode, run_root)
    raw_root = Path(args.raw_root).resolve() if args.raw_root else default_raw
    merged_root = Path(args.merged_root).resolve() if args.merged_root else default_merged
    clustering_root = Path(args.clustering_root).resolve() if args.clustering_root else default_clustering

    if args.out_dir:
        out_dir = Path(args.out_dir).resolve()
    elif run_root is not None:
        out_dir = (run_root / "06_evaluation").resolve()
    else:
        out_dir = (_repo_root() / "data" / "evaluation" / f"common_{args.mode}").resolve()

    tables_dir = out_dir / "tables"
    charts_dir = out_dir / "charts"
    _ensure_dir(tables_dir)
    _ensure_dir(charts_dir)

    raw_df = _collect_raw_file_counts(raw_root)
    merged_nodes_df, merged_rels_df = _collect_merged_file_counts(merged_root)
    stage_status_df = _collect_stage_status(raw_root, merged_root, clustering_root, run_root)
    clustering_presence_df = _collect_clustering_presence(clustering_root)
    manual_review_df = _collect_manual_review_summary(merged_root)
    merge_tables = _collect_merge_metrics_tables(merged_root)

    raw_by_domain_df = (
        raw_df.groupby("domain", as_index=False)["rows"].sum().sort_values("rows", ascending=False)
        if not raw_df.empty
        else pd.DataFrame(columns=["domain", "rows"])
    )

    tables: Dict[str, pd.DataFrame] = {
        "stage_status": stage_status_df,
        "raw_file_rows": raw_df.sort_values("rows", ascending=False) if not raw_df.empty else raw_df,
        "raw_domain_rows": raw_by_domain_df,
        "merged_nodes_files": merged_nodes_df,
        "merged_relationships_files": merged_rels_df,
        "clustering_presence": clustering_presence_df,
        "manual_review_summary": manual_review_df,
    }
    tables.update(merge_tables)

    ordered_output = [
        ("00_stage_status.csv", tables["stage_status"]),
        ("01_raw_file_rows.csv", tables["raw_file_rows"]),
        ("02_raw_domain_rows.csv", tables["raw_domain_rows"]),
        ("03_merge_core_metrics.csv", tables["merge_core_metrics"]),
        ("04_merge_node_counts_from_metrics.csv", tables["merge_node_counts"]),
        ("05_merge_relationship_counts_from_metrics.csv", tables["merge_relationship_counts"]),
        ("06_merge_node_file_rows.csv", tables["merged_nodes_files"]),
        ("07_merge_relationship_file_rows.csv", tables["merged_relationships_files"]),
        ("08_merge_authorship_validation.csv", tables["merge_authorship_validation"]),
        ("09_merge_authorship_issue_types.csv", tables["merge_authorship_issue_types"]),
        ("10_merge_truth_gaps.csv", tables["merge_truth_gaps"]),
        ("11_merge_org_person_id_resolution.csv", tables["merge_org_person_id_resolution"]),
        ("12_manual_review_summary.csv", tables["manual_review_summary"]),
        ("13_clustering_artifact_presence.csv", tables["clustering_presence"]),
    ]
    for name, df in ordered_output:
        _write_table(df, tables_dir / name)

    chart_files = _build_charts(tables, charts_dir, top_n=args.top_n)
    _write_summary(
        out_dir=out_dir,
        tables=tables,
        chart_files=chart_files,
        mode=args.mode,
        raw_root=raw_root,
        merged_root=merged_root,
        clustering_root=clustering_root,
    )

    print(f"[EVAL] Output: {out_dir}")
    print(f"[EVAL] Tables: {tables_dir}")
    print(f"[EVAL] Charts: {charts_dir}")
    print(f"[EVAL] Charts generated: {len(chart_files)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
