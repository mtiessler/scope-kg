from __future__ import annotations

from pathlib import Path

import pandas as pd

from .config import OUT_ROOT_BASE
from .utils import load_csv, log, norm_name, norm_str


def _find_single_csv(dir_path: Path, pattern: str) -> pd.DataFrame:
    files = sorted(dir_path.glob(pattern))
    if not files:
        return pd.DataFrame()
    dfs = [load_csv(p) for p in files]
    if not dfs:
        return pd.DataFrame()
    return pd.concat(dfs, ignore_index=True)

def _canonical_key_from_norm(name_norm: str) -> str:
    if not norm_str(name_norm):
        return ""
    parts = name_norm.split()
    if len(parts) == 2:
        parts = sorted(parts)
        return " ".join(parts)
    return name_norm


def _person_key(first_name: str, last_name: str, full_name: str = "") -> str:
    return _canonical_key_from_norm(norm_name(first_name, last_name, full_name))


def validate_person(out_suffix: str, first_name: str, last_name: str, orcid: str | None = None) -> bool:
    out_root = OUT_ROOT_BASE / f"common_{out_suffix}"
    nodes_dir = out_root / "nodes"
    rels_dir = out_root / "relationships"

    person_df = _find_single_csv(nodes_dir, "*_Person_nodes.csv")
    if person_df.empty:
        log(f"[VALIDATION] Person nodes not found - cannot validate {first_name} {last_name}")
        return False

    def _norm_full_name(r):
        return norm_name(r.get("first_name", ""), r.get("last_name", ""), r.get("name", ""))

    target_key = _person_key(first_name, last_name, "")
    person_df = person_df.copy()
    person_df["__name_norm"] = person_df.apply(_norm_full_name, axis=1)
    person_df["__name_key"] = person_df["__name_norm"].apply(_canonical_key_from_norm)

    matches = person_df[person_df["__name_key"] == target_key]
    if matches.empty:
        log(f"[VALIDATION] {first_name} {last_name} not found in Person nodes")
        return False

    # When an ORCID is provided, disambiguate among same-name persons by filtering to the
    # row whose orcid column (or uid) matches — handles legitimate name ambiguity in the dataset.
    if orcid is not None:
        orcid_norm = orcid.replace("-", "")
        if "orcid" in matches.columns:
            orcid_matches = matches[matches["orcid"].apply(lambda v: norm_str(v).replace("-", "") == orcid_norm)]
        else:
            orcid_matches = matches[matches["id"].apply(lambda v: orcid_norm in norm_str(v))]
        if orcid_matches.empty:
            log(f"[VALIDATION] {first_name} {last_name} with ORCID {orcid} not found in Person nodes")
            return False
        matches = orcid_matches

    unique_ids = sorted({norm_str(x) for x in matches["id"].tolist() if norm_str(x)})
    if len(unique_ids) != 1:
        log(f"[VALIDATION] {first_name} {last_name} duplicated: ids={unique_ids}")
        return False

    person_id = unique_ids[0]
    log(f"[VALIDATION] {first_name} {last_name} id={person_id}")

    def check_relationships(rel_pattern: str, end_node_pattern: str, rel_name: str) -> bool:
        rel_df = _find_single_csv(rels_dir, rel_pattern)
        if rel_df.empty:
            log(f"[VALIDATION] No {rel_name} relationships found - skipping")
            return True

        end_nodes = _find_single_csv(nodes_dir, end_node_pattern)
        end_ids = set(norm_str(x) for x in end_nodes.get("id", []) if norm_str(x))

        rel_df = rel_df.copy()
        rel_df["start_id"] = rel_df["start_id"].apply(norm_str)
        rel_df["end_id"] = rel_df["end_id"].apply(norm_str)

        em_rows = rel_df[rel_df["start_id"] == person_id]
        if em_rows.empty:
            log(f"[VALIDATION] {first_name} {last_name} has no {rel_name} relationships - skipping")
            return True

        missing = em_rows[~em_rows["end_id"].isin(end_ids)]
        if not missing.empty:
            sample = missing["end_id"].head(10).tolist()
            log(f"[VALIDATION] {rel_name} relationships to missing nodes: {sample}")
            return False

        log(f"[VALIDATION] {rel_name} relationships OK: {len(em_rows)}")
        return True

    ok = True
    ok &= check_relationships("*_authored_relationships.csv", "*_Publication_nodes.csv", "AUTHORED")
    ok &= check_relationships("*_invented_relationships.csv", "*_Patent_nodes.csv", "INVENTED")
    ok &= check_relationships("*_participated_in_relationships.csv", "*_Project_nodes.csv", "PARTICIPATED_IN")

    return ok



def validate_relationship_integrity(out_suffix: str) -> bool:
    out_root = OUT_ROOT_BASE / f"common_{out_suffix}"
    nodes_dir = out_root / "nodes"
    rels_dir = out_root / "relationships"

    node_files = sorted(nodes_dir.glob("*_nodes.csv"))
    if not node_files:
        log("[VALIDATION] No node files found - cannot validate relationships")
        return False

    # Build label -> set(id)
    node_ids_by_label = {}
    for p in node_files:
        name = p.name
        if "_nodes.csv" not in name:
            continue
        label = name.split("_", 1)[1].replace("_nodes.csv", "")
        df = load_csv(p)
        if df.empty or "id" not in df.columns:
            node_ids_by_label[label] = set()
            continue
        node_ids_by_label[label] = set(norm_str(x) for x in df["id"].tolist() if norm_str(x))

    rel_files = sorted(rels_dir.glob("*_relationships.csv"))
    if not rel_files:
        log("[VALIDATION] No relationship files found - cannot validate relationships")
        return False

    ok = True
    for p in rel_files:
        df = load_csv(p)
        if df.empty or "start_id" not in df.columns or "end_id" not in df.columns:
            continue

        has_kinds = "start_kind" in df.columns and "end_kind" in df.columns
        if not has_kinds:
            log(f"[VALIDATION] Missing start_kind/end_kind in {p.name} - skipping")
            continue

        df = df.copy()
        df["start_id"] = df["start_id"].apply(norm_str)
        df["end_id"] = df["end_id"].apply(norm_str)
        df["start_kind"] = df["start_kind"].apply(norm_str)
        df["end_kind"] = df["end_kind"].apply(norm_str)

        missing_total = 0
        for (sk, ek), grp in df.groupby(["start_kind", "end_kind"], dropna=False):
            if not sk or not ek:
                continue
            start_ids = node_ids_by_label.get(sk, set())
            end_ids = node_ids_by_label.get(ek, set())
            missing_start = grp[~grp["start_id"].isin(start_ids)]
            missing_end = grp[~grp["end_id"].isin(end_ids)]
            missing_total += len(missing_start) + len(missing_end)

        if missing_total > 0:
            log(f"[VALIDATION] {p.name}: {missing_total} endpoints missing from expected node labels")
            ok = False
        else:
            log(f"[VALIDATION] {p.name}: endpoints OK")

    return ok


def write_person_summary(out_suffix: str, first_name: str, last_name: str, orcid: str | None = None) -> bool:
    out_root = OUT_ROOT_BASE / f"common_{out_suffix}"
    nodes_dir = out_root / "nodes"
    rels_dir = out_root / "relationships"
    logs_dir = out_root / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    person_df = _find_single_csv(nodes_dir, "*_Person_nodes.csv")
    if person_df.empty:
        log(f"[VALIDATION] Person nodes not found - cannot write {first_name} {last_name} summary")
        return False

    person_df = person_df.copy()
    person_df["__name_norm"] = person_df.apply(
        lambda r: norm_name(r.get("first_name", ""), r.get("last_name", ""), r.get("name", "")),
        axis=1,
    )
    person_df["__name_key"] = person_df["__name_norm"].apply(_canonical_key_from_norm)
    target_key = _person_key(first_name, last_name, "")

    matches = person_df[person_df["__name_key"] == target_key]
    if matches.empty:
        log(f"[VALIDATION] {first_name} {last_name} not found - cannot write summary")
        return False

    if orcid is not None:
        orcid_norm = orcid.replace("-", "")
        if "orcid" in matches.columns:
            orcid_matches = matches[matches["orcid"].apply(lambda v: norm_str(v).replace("-", "") == orcid_norm)]
        else:
            orcid_matches = matches[matches["id"].apply(lambda v: orcid_norm in norm_str(v))]
        if not orcid_matches.empty:
            matches = orcid_matches

    person_ids = sorted({norm_str(x) for x in matches["id"].tolist() if norm_str(x)})
    if len(person_ids) != 1:
        log(f"[VALIDATION] {first_name} {last_name} duplicated: ids={person_ids}")
        return False

    person_id = person_ids[0]
    person_name_map = {}
    for _, r in person_df.iterrows():
        pid = norm_str(r.get("id", ""))
        if not pid:
            continue
        name = norm_str(r.get("name", ""))
        if not name:
            name = (norm_str(r.get("first_name", "")) + " " + norm_str(r.get("last_name", ""))).strip()
        person_name_map[pid] = name

    def load_nodes(label: str) -> pd.DataFrame:
        return _find_single_csv(nodes_dir, f"*_{label}_nodes.csv")

    pubs_df = load_nodes("Publication")
    patents_df = load_nodes("Patent")
    projects_df = load_nodes("Project")

    authored_rels = _find_single_csv(rels_dir, "*_authored_relationships.csv")
    invented_rels = _find_single_csv(rels_dir, "*_invented_relationships.csv")
    participated_rels = _find_single_csv(rels_dir, "*_participated_in_relationships.csv")

    def norm_ids(df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        df = df.copy()
        if "start_id" in df.columns:
            df["start_id"] = df["start_id"].apply(norm_str)
        if "end_id" in df.columns:
            df["end_id"] = df["end_id"].apply(norm_str)
        return df

    authored_rels = norm_ids(authored_rels)
    invented_rels = norm_ids(invented_rels)
    participated_rels = norm_ids(participated_rels)

    em_authored = authored_rels[authored_rels.get("start_id") == person_id] if not authored_rels.empty else pd.DataFrame()
    em_invented = invented_rels[invented_rels.get("start_id") == person_id] if not invented_rels.empty else pd.DataFrame()
    em_participated = participated_rels[participated_rels.get("start_id") == person_id] if not participated_rels.empty else pd.DataFrame()

    summary_lines = []
    summary_lines.append(f"Validation summary for strategy: {out_suffix}")
    summary_lines.append(f"{first_name} {last_name} id: {person_id}")
    summary_lines.append("")

    slug = f"{first_name}_{last_name}".lower().replace(" ", "_")
    person_dir = logs_dir / "people" / slug
    person_dir.mkdir(parents=True, exist_ok=True)

    def write_publications():
        if pubs_df.empty or em_authored.empty:
            summary_lines.append("Publications: 0")
            return
        pubs = pubs_df.copy()
        pubs["id"] = pubs["id"].apply(norm_str)
        pubs = pubs[pubs["id"] != ""].drop_duplicates(subset=["id"], keep="first")
        pub_map = pubs.set_index("id").to_dict(orient="index")

        all_auth = authored_rels
        all_auth = all_auth[all_auth["end_id"].isin(pub_map.keys())] if not all_auth.empty else pd.DataFrame()

        rows = []
        for pub_id in em_authored["end_id"].tolist():
            meta = pub_map.get(pub_id, {})
            title = norm_str(meta.get("title", meta.get("title_en", meta.get("title_original", ""))))
            doi = norm_str(meta.get("doi", ""))
            year = norm_str(meta.get("year", ""))
            coauthor_ids = []
            if not all_auth.empty:
                coauthor_ids = all_auth[all_auth["end_id"] == pub_id]["start_id"].dropna().unique().tolist()
            coauthor_names = [person_name_map.get(pid, pid) for pid in coauthor_ids]
            rows.append({
                "publication_id": pub_id,
                "title": title,
                "year": year,
                "doi": doi,
                "coauthor_count": len(coauthor_names),
                "coauthors": "; ".join(sorted(set(coauthor_names))),
            })

        pub_out = person_dir / "publications.csv"
        pd.DataFrame(rows).to_csv(pub_out, index=False)
        summary_lines.append(f"Publications: {len(rows)} (details: {pub_out})")

    def write_patents():
        if patents_df.empty or em_invented.empty:
            summary_lines.append("Patents: 0")
            return
        pats = patents_df.copy()
        pats["id"] = pats["id"].apply(norm_str)
        pats = pats[pats["id"] != ""].drop_duplicates(subset=["id"], keep="first")
        pat_map = pats.set_index("id").to_dict(orient="index")
        rows = []
        for pat_id in em_invented["end_id"].tolist():
            meta = pat_map.get(pat_id, {})
            rows.append({
                "patent_id": pat_id,
                "title": norm_str(meta.get("title", "")),
                "year_patented": norm_str(meta.get("year_patented", "")),
                "year_application": norm_str(meta.get("year_application", "")),
            })
        pat_out = person_dir / "patents.csv"
        pd.DataFrame(rows).to_csv(pat_out, index=False)
        summary_lines.append(f"Patents: {len(rows)} (details: {pat_out})")

    def write_projects():
        if projects_df.empty or em_participated.empty:
            summary_lines.append("Projects: 0")
            return
        prj = projects_df.copy()
        prj["id"] = prj["id"].apply(norm_str)
        prj = prj[prj["id"] != ""].drop_duplicates(subset=["id"], keep="first")
        prj_map = prj.set_index("id").to_dict(orient="index")
        all_part = participated_rels
        if not all_part.empty:
            all_part = all_part.copy()
            all_part["end_id"] = all_part["end_id"].apply(norm_str)
            all_part["start_id"] = all_part["start_id"].apply(norm_str)
        rows = []
        for prj_id in em_participated["end_id"].tolist():
            meta = prj_map.get(prj_id, {})
            title_en = norm_str(meta.get("title_en", ""))
            title_orig = norm_str(meta.get("title_original", ""))
            title = title_en or title_orig
            participants = []
            if not all_part.empty:
                participants = (
                    all_part[all_part["end_id"] == prj_id]["start_id"]
                    .dropna()
                    .unique()
                    .tolist()
                )
            participant_names = [person_name_map.get(pid, pid) for pid in participants]
            co_participant_names = [n for n in participant_names if n and n != person_name_map.get(person_id, "")]
            rows.append({
                "project_id": prj_id,
                "title": title,
                "title_en": title_en,
                "title_original": title_orig,
                "start_year": norm_str(meta.get("start_year", "")),
                "end_year": norm_str(meta.get("end_year", "")),
                "participant_count": len(participant_names),
                "participants": "; ".join(sorted(set(participant_names))),
                "co_participants": "; ".join(sorted(set(co_participant_names))),
            })
        prj_out = person_dir / "projects.csv"
        pd.DataFrame(rows).to_csv(prj_out, index=False)
        summary_lines.append(f"Projects: {len(rows)} (details: {prj_out})")

    write_publications()
    write_patents()
    write_projects()

    summary_path = person_dir / "summary.txt"
    summary_path.write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    log(f"[VALIDATION] Summary written: {summary_path}")
    return True

