from __future__ import annotations

import argparse
import os
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT = Path(os.getenv("MERGING_RAW_ROOT") or REPO_ROOT / "data" / "raw") / "org_sch"
if not ROOT.exists():
    legacy_root = REPO_ROOT / "merging" / "data" / "raw" / "org_sch"
    if legacy_root.exists():
        ROOT = legacy_root
ORG = ROOT / "org"
SCH = ROOT / "sch"

ORG_NODE_BY_TYPE = {
    "centraldivision": "000_centraldivision_nodes.csv",
    "deanery": "001_deanery_nodes.csv",
    "faculty": "002_faculty_nodes.csv",
    "group": "003_group_nodes.csv",
    "institute": "004_institute_nodes.csv",
    "otherinstitution": "005_otherinstitution_nodes.csv",
    "rectorate": "006_rectorate_nodes.csv",
    "researchgroup": "007_researchgroup_nodes.csv",
    "researchunit": "008_researchunit_nodes.csv",
    "seniorgovbody": "009_seniorgovbody_nodes.csv",
    "servicedepartment": "010_servicedepartment_nodes.csv",
    "servicegroup": "011_servicegroup_nodes.csv",
    "serviceunit": "012_serviceunit_nodes.csv",
    "specialbody": "013_specialbody_nodes.csv",
}

REL_OUT_BY_TYPE = {
    "BRANCH": "101_branch_relationships.csv",
    "COMPONENT": "102_component_relationships.csv",
    "DEANERY": "103_deanery_relationships.csv",
    "RESEARCH": "104_research_relationships.csv",
    "SUPPORT": "105_support_relationships.csv",
    "SUPPORT_BRANCH": "106_support_branch_relationships.csv",
}


def _norm(v: object) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    if s.lower() in {"nan", "none"}:
        return ""
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _read(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False).fillna("")


def _write(df: pd.DataFrame, path: Path) -> None:
    df.to_csv(path, index=False)


def _norm_org_type(v: object) -> str:
    return _norm(v).lower().replace(" ", "").replace("_", "")


def _backup_existing(target_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = target_root / f"_backup_{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for p in sorted(target_root.glob("*.csv")):
        shutil.copy2(p, backup_dir / p.name)
    return backup_dir


def rebuild_org_sch(target_root: Path, dry_run: bool = False) -> dict:
    if not ORG.exists() or not SCH.exists():
        raise FileNotFoundError(f"Expected both source dirs: {ORG} and {SCH}")

    if not dry_run:
        backup_dir = _backup_existing(target_root)
    else:
        backup_dir = None

    # --- ORG organization nodes -> typed node files (000..013) ---
    org_nodes = _read(ORG / "Organization_nodes.csv")
    org_nodes["id"] = org_nodes["id"].map(_norm)
    org_nodes["type_norm"] = org_nodes["type"].map(_norm_org_type)

    for tnorm, out_name in ORG_NODE_BY_TYPE.items():
        part = org_nodes[org_nodes["type_norm"] == tnorm].copy()
        part = part.drop(columns=["type_norm"], errors="ignore")
        # Keep same schema as historical files
        cols = ["id", "id_number", "name", "phone_numbers", "websites", "emails", "address", "type"]
        for c in cols:
            if c not in part.columns:
                part[c] = ""
        part = part[cols]
        if not dry_run:
            _write(part, target_root / out_name)

    # --- Publications: keep PubID Scopus as ID (do NOT collapse to DOI) ---
    org_pubs = _read(ORG / "Publication_nodes.csv")
    for c in ["id", "doi", "year", "title", "person"]:
        if c not in org_pubs.columns:
            org_pubs[c] = ""
    org_pubs["id"] = org_pubs["id"].map(_norm)
    org_pubs["doi"] = org_pubs["doi"].map(_norm)
    org_pubs = org_pubs[["id", "doi", "year", "title", "person"]]
    org_pubs = org_pubs[org_pubs["id"] != ""].drop_duplicates(subset=["id"], keep="first")
    if not dry_run:
        _write(org_pubs, target_root / "014_publication_nodes.csv")

    # --- Persons: combine org + sch, namespace sch ids to avoid collisions ---
    org_persons = _read(ORG / "Person_nodes.csv")
    sch_persons = _read(SCH / "Person_nodes.csv")

    org_persons["id"] = org_persons["id"].map(_norm)
    sch_persons["id"] = sch_persons["id"].map(lambda x: f"sch_{_norm(x)}" if _norm(x) else "")

    person_cols = sorted(set(org_persons.columns).union(set(sch_persons.columns)).union({"to_revise"}))
    for c in person_cols:
        if c not in org_persons.columns:
            org_persons[c] = ""
        if c not in sch_persons.columns:
            sch_persons[c] = ""
    if "to_revise" in org_persons.columns:
        org_persons["to_revise"] = org_persons["to_revise"].map(_norm).replace("", "False")
    if "to_revise" in sch_persons.columns:
        sch_persons["to_revise"] = sch_persons["to_revise"].map(_norm).replace("", "False")

    persons = pd.concat([org_persons[person_cols], sch_persons[person_cols]], ignore_index=True)
    persons = persons[persons["id"].map(_norm) != ""]
    if not dry_run:
        _write(persons, target_root / "015_person_nodes.csv")

    # --- Sch nodes ---
    sch_aff = _read(SCH / "Affiliation_nodes.csv").rename(columns={"id:ID": "id"})
    if "id" not in sch_aff.columns:
        sch_aff["id"] = ""
    sch_aff["id"] = sch_aff["id"].map(_norm)
    if not dry_run:
        _write(sch_aff[["id", "name", "aliases"]], target_root / "016_affiliation_nodes.csv")

    sch_country = _read(SCH / "Country_nodes.csv").rename(columns={"code:ID": "id"})
    if "id" not in sch_country.columns:
        sch_country["id"] = ""
    sch_country["id"] = sch_country["id"].map(_norm)
    if not dry_run:
        _write(sch_country[["id", "name"]], target_root / "017_country_nodes.csv")

    # --- Function nodes ---
    fn = _read(ORG / "Function_nodes.csv")
    if not dry_run:
        _write(fn, target_root / "018_function_nodes.csv")

    # --- Organization relationships (100 + split 101..106) ---
    org_rels = _read(ORG / "Organization_relationships.csv")
    org_rels = org_rels.rename(columns={"source_id": "start_id", "target_id": "end_id", "relationship_type": "type"})
    org_rels["start_id"] = org_rels["start_id"].map(_norm)
    org_rels["end_id"] = org_rels["end_id"].map(_norm)
    org_rels["type"] = org_rels["type"].map(lambda x: _norm(x).upper())

    type_map = dict(zip(org_nodes["id"].map(_norm), org_nodes["type_norm"]))
    org_rels["source_type"] = org_rels["start_id"].map(lambda x: type_map.get(x, ""))
    org_rels["target_type"] = org_rels["end_id"].map(lambda x: type_map.get(x, ""))
    org_rels = org_rels[["start_id", "end_id", "type", "source_type", "target_type"]]
    org_rels = org_rels[(org_rels["start_id"] != "") & (org_rels["end_id"] != "")]
    if not dry_run:
        _write(org_rels, target_root / "100_organization_relationships.csv")

    for rtype, out_name in REL_OUT_BY_TYPE.items():
        part = org_rels[org_rels["type"] == rtype].copy()
        part["__rtype__"] = rtype
        if not dry_run:
            _write(part, target_root / out_name)

    # --- Person-publication (sch): namespace person ids, keep pubid_scopus end_id ---
    sch_pp = _read(SCH / "Person_Publication_relationships.csv")
    sch_pp["start_id"] = sch_pp["start_id"].map(lambda x: f"sch_{_norm(x)}" if _norm(x) else "")
    sch_pp["end_id"] = sch_pp["end_id"].map(_norm)
    if "type" not in sch_pp.columns:
        sch_pp["type"] = "AUTHORED"
    sch_pp["type"] = sch_pp["type"].map(lambda x: _norm(x) or "AUTHORED")
    sch_pp = sch_pp[(sch_pp["start_id"] != "") & (sch_pp["end_id"] != "")]
    sch_pp = sch_pp.drop_duplicates(subset=["start_id", "end_id", "type"], keep="first")
    if not dry_run:
        _write(sch_pp[["start_id", "end_id", "type"]], target_root / "107_person_publication_relationships.csv")

    # --- Person-affiliation (sch): namespace person ids ---
    sch_pa = _read(SCH / "Person_Affiliation_relationships.csv")
    sch_pa["start_id"] = sch_pa["start_id"].map(lambda x: f"sch_{_norm(x)}" if _norm(x) else "")
    sch_pa["end_id"] = sch_pa["end_id"].map(_norm)
    sch_pa = sch_pa[(sch_pa["start_id"] != "") & (sch_pa["end_id"] != "")]
    sch_pa = sch_pa.drop_duplicates(subset=["start_id", "end_id"], keep="first")
    if not dry_run:
        _write(sch_pa[["start_id", "end_id", "type"]], target_root / "108_person_affiliation_relationships.csv")

    # --- Affiliation relationships (sch) ---
    sch_aa = _read(SCH / "Affiliation_Affiliation_relationships.csv")
    sch_aa["start_id"] = sch_aa["start_id"].map(_norm)
    sch_aa["end_id"] = sch_aa["end_id"].map(_norm)
    sch_aa = sch_aa[(sch_aa["start_id"] != "") & (sch_aa["end_id"] != "")]
    sch_aa = sch_aa.drop_duplicates(subset=["start_id", "end_id"], keep="first")
    if not dry_run:
        _write(sch_aa[["start_id", "end_id", "type"]], target_root / "109_affiliation_parent_relationships.csv")

    sch_ac = _read(SCH / "Affiliation_Country_relationships.csv")
    sch_ac["start_id"] = sch_ac["start_id"].map(_norm)
    sch_ac["end_id"] = sch_ac["end_id"].map(_norm)
    sch_ac = sch_ac[(sch_ac["start_id"] != "") & (sch_ac["end_id"] != "")]
    sch_ac = sch_ac.drop_duplicates(subset=["start_id", "end_id"], keep="first")
    if not dry_run:
        _write(sch_ac[["start_id", "end_id", "type"]], target_root / "110_affiliation_located_relationships.csv")

    # --- Person-function (org) ---
    pf = _read(ORG / "Person_Function_relationships.csv")
    pf = pf.rename(columns={"person_id": "start_id", "function_id": "end_id"})
    pf["start_id"] = pf["start_id"].map(_norm)
    pf["end_id"] = pf["end_id"].map(_norm)
    pf["type"] = "PERSON_FUNCTION"
    pf = pf[(pf["start_id"] != "") & (pf["end_id"] != "")]
    if not dry_run:
        _write(pf[["start_id", "end_id", "type", "id", "name", "function_tiss_id"]], target_root / "111_person_function_relationships.csv")

    summary = {
        "backup_dir": str(backup_dir) if backup_dir else "",
        "dry_run": dry_run,
        "org_nodes_total": int(len(org_nodes)),
        "org_rels_total": int(len(org_rels)),
        "org_publications_total": int(len(org_pubs)),
        "persons_total": int(len(persons)),
        "sch_pp_total": int(len(sch_pp)),
    }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild org_sch numbered CSVs from org/ + sch/")
    parser.add_argument("--dry-run", action="store_true", help="Do not write output files")
    args = parser.parse_args()

    summary = rebuild_org_sch(ROOT, dry_run=args.dry_run)
    print("[REBUILD] Completed")
    for k, v in summary.items():
        print(f"[REBUILD] {k}: {v}")


if __name__ == "__main__":
    main()
