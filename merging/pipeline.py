import os
import json
import time
import re
import unicodedata
from pathlib import Path
from collections import defaultdict, Counter
from itertools import combinations

import pandas as pd

from .config import (
    INSTITUTION_EMAIL_DOMAIN,
    ROOT_AFFILIATION_ID,
    RAW_ROOT,
    OUT_ROOT_BASE,
    PERSON_MERGE_OVERRIDES,
    PERSON_NO_MERGE_OVERRIDES,
)
from .loaders import load_all_domains
from .metrics import FunnelMetrics
from .structures import IDRegistry, UnionFind
from .utils import (
    HAS_RAPIDFUZZ,
    process,
    fuzz,
    norm_str,
    norm_orcid,
    norm_name,
    name_variants,
    extract_emails,
    block_key,
    similarity,
    stable_uid,
    readable_uid,
    ensure_dir,
    write_csv,
    load_csv,
    log,
    make_unique_columns,
    org_label_from_type,
)


# ==========================================================================
# Person Entity Resolution (Multi-Strategy)
# ==========================================================================

def unify_persons(persons, out_manual_review, strategy, id_registry):
    """Person entity resolution with multiple strategies."""
    log("=" * 80)
    log(f"Person Entity Resolution - {strategy.name} Strategy")
    log(f"Strategy: {strategy.description}")
    log("=" * 80)

    start_time = time.time()
    metrics = FunnelMetrics()
    metrics.strategy_name = strategy.name
    metrics.strategy_description = strategy.description
    removed_by_orcid = 0
    removed_by_email = 0
    removed_by_name = 0
    removed_by_postpass = 0
    removed_by_phase4_attach = 0
    removed_by_overrides = 0

    extra_person_cols = {
        "source_file",
        "enriched",
        "canonical_id",
    }

    base_cols = set()
    for _source, df in persons:
        base_cols.update(df.columns.tolist())
    base_cols.update(["id", "tiss_id", "first_name", "last_name", "name", "orcid", "emails"])
    base_cols.update(extra_person_cols)
    base_cols = sorted(base_cols)

    rows = []
    for source, df in persons:
        d = df.copy()
        d["__source"] = source
        for col in base_cols:
            if col not in d.columns:
                d[col] = ""
        rows.append(d)

    allp = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    if allp.empty:
        return pd.DataFrame(), {}, metrics

    metrics.persons_before_merge = len(allp)
    log(f"Total persons before merge: {metrics.persons_before_merge}")

    # Optional dump of the pre-merge population for external record-linkage
    # experiments. Off unless MERGING_DUMP_PREMERGE names a target path, so
    # normal pipeline runs are unaffected.
    _dump = (os.getenv("MERGING_DUMP_PREMERGE") or "").strip()
    if _dump:
        try:
            Path(_dump).parent.mkdir(parents=True, exist_ok=True)
            allp.to_csv(_dump, index=False)
            log(f"[DEBUG] Pre-merge persons written to {_dump}")
        except Exception as exc:  # never let a debug dump break the pipeline
            log(f"[DEBUG] Pre-merge dump failed: {exc}")

    allp["id_norm"] = allp["id"].apply(norm_str)
    allp["tiss_id_norm"] = allp["tiss_id"].apply(norm_str)
    allp["orcid_norm"] = allp["orcid"].apply(norm_orcid)
    allp["name_norm"] = allp.apply(
        lambda r: norm_name(r.get("first_name", ""), r.get("last_name", ""), r.get("name", "")),
        axis=1,
    )
    def exact_key_from_norm(name_norm):
        if not norm_str(name_norm):
            return ""
        parts = name_norm.split()
        if len(parts) == 2:
            parts = sorted(parts)
            return " ".join(parts)
        return name_norm

    def _id_match(a, b):
        a = norm_str(a)
        b = norm_str(b)
        if not a or not b:
            return False
        if a == b:
            return True
        # Backward-compatible match for regenerated sch person IDs:
        # old style: "12345", new style: "sch_12345".
        if a.startswith("sch_") and a[4:] == b:
            return True
        if b.startswith("sch_") and b[4:] == a:
            return True
        return False

    allp["name_exact_key"] = allp["name_norm"].apply(exact_key_from_norm)
    allp["last_name_norm"] = allp["last_name"].apply(lambda x: norm_name("", x, ""))
    allp.loc[allp["last_name_norm"] == "", "last_name_norm"] = allp["name_norm"].apply(
        lambda x: x.split()[-1] if norm_str(x) else ""
    )
    allp["emails_list"] = allp["emails"].apply(extract_emails)
    allp["emails_norm"] = allp["emails_list"].apply(lambda xs: "; ".join(xs))

    source_id_values = defaultdict(set)
    for s, i in allp[["__source", "id_norm"]].itertuples(index=False, name=None):
        src = norm_str(s)
        if src and norm_str(i):
            source_id_values[src].add(norm_str(i))

    source_key_has_tuw = {}
    for s, i, has_tuw in allp[["__source", "id_norm", "has_tuwien_aff"]].itertuples(index=False, name=None):
        src = norm_str(s)
        sid = norm_str(i)
        if not src or not sid:
            continue
        key = (src, sid)
        is_tuw = norm_str(has_tuw).lower() == "true"
        source_key_has_tuw[key] = source_key_has_tuw.get(key, False) or is_tuw

    with_orcid = allp[allp["orcid_norm"] != ""].copy()
    without_orcid = allp[allp["orcid_norm"] == ""].copy()

    log(f"Persons with ORCID: {len(with_orcid)}")
    log(f"Persons without ORCID: {len(without_orcid)}")

    uid_map = {}
    merged_rows = []

    MULTI_JOIN_COLS = {
        "emails",
        "phone_numbers",
        "addresses",
        "websites",
        "file",
        "source_file",
        "affiliation_ids",
    }
    NUMERIC_MAX_COLS = {"h_index"}
    BOOL_OR_COLS = {"has_tuwien_aff", "to_revise"}

    def split_multi_value(raw):
        s = norm_str(raw)
        if not s:
            return []
        parts = [p.strip() for p in s.split(";")]
        return [p for p in parts if p]

    def merge_base_fields(records):
        merged = {}
        for col in base_cols:
            if col == "emails":
                emails = set()
                for r in records:
                    for e in (r.get("emails_list") or []):
                        if e:
                            emails.add(norm_str(e).lower())
                    raw = r.get("emails", "")
                    for e in extract_emails(raw):
                        if e:
                            emails.add(norm_str(e).lower())
                merged[col] = "; ".join(sorted(emails))
                continue

            if col in MULTI_JOIN_COLS:
                vals = set()
                for r in records:
                    v = r.get(col, "")
                    if isinstance(v, (list, tuple, set)):
                        for item in v:
                            s = norm_str(item)
                            if s:
                                vals.add(s)
                        continue
                    for item in split_multi_value(v):
                        vals.add(item)
                merged[col] = "; ".join(sorted(vals))
                continue

            if col in NUMERIC_MAX_COLS:
                nums = []
                raw_vals = []
                for r in records:
                    v = r.get(col, "")
                    s = norm_str(v)
                    if not s:
                        continue
                    raw_vals.append(s)
                    try:
                        nums.append(float(s))
                    except Exception:
                        pass
                if nums:
                    maxv = max(nums)
                    merged[col] = str(int(maxv)) if maxv.is_integer() else str(maxv)
                else:
                    merged[col] = raw_vals[0] if raw_vals else ""
                continue

            if col in BOOL_OR_COLS:
                bool_vals = []
                for r in records:
                    s = norm_str(r.get(col, "")).lower()
                    if s in {"true", "false"}:
                        bool_vals.append(s == "true")
                if bool_vals:
                    merged[col] = "True" if any(bool_vals) else "False"
                else:
                    merged[col] = ""
                continue

            for r in records:
                v = r.get(col, "")
                if norm_str(v):
                    merged[col] = v
                    break
            else:
                merged[col] = ""

        if not norm_str(merged.get("name", "")):
            merged["name"] = (norm_str(merged.get("first_name", "")) + " " + norm_str(merged.get("last_name", ""))).strip()

        return merged

    def _norm_aff_set(val):
        s = norm_str(val)
        if not s:
            return set()
        return {p.strip() for p in s.split(";") if p.strip()}

    def _aff_overlap(a, b):
        sa = _norm_aff_set(a)
        sb = _norm_aff_set(b)
        if not sa or not sb:
            return True
        return len(sa & sb) > 0

    def _aff_overlap_strict(a, b):
        sa = _norm_aff_set(a)
        sb = _norm_aff_set(b)
        if not sa or not sb:
            return False
        return len(sa & sb) > 0

    def _tuwien_overlap(a, b, ta, tb):
        sa = _norm_aff_set(a)
        sb = _norm_aff_set(b)
        ha = norm_str(ta).lower() == "true"
        hb = norm_str(tb).lower() == "true"
        # Merge if both are in TU Wien (or descendant), regardless of exact org_sch affiliation ids.
        if ha and hb:
            return True
        # Otherwise require explicit overlap.
        return len(sa & sb) > 0

    def _emails_set(row):
        out = set()
        for e in (row.get("emails_list") or []):
            e = norm_str(e).lower()
            if e:
                out.add(e)
        for e in extract_emails(row.get("emails", "")):
            e = norm_str(e).lower()
            if e:
                out.add(e)
        return out

    def _org_sch_tiss_ids(row):
        out = set()
        src = norm_str(row.get("__source", row.get("source", "")))
        if src == "org_sch":
            tid = norm_str(row.get("tiss_id_norm", row.get("tiss_id", "")))
            if tid:
                out.add(tid)
        raw_source_ids = row.get("source_ids", "")
        if raw_source_ids:
            try:
                parsed = json.loads(raw_source_ids)
            except Exception:
                parsed = []
            if isinstance(parsed, list):
                for entry in parsed:
                    if norm_str(entry.get("source", "")) != "org_sch":
                        continue
                    tid = norm_str(entry.get("tiss_id", ""))
                    if tid:
                        out.add(tid)
        return out

    def _has_conflicting_org_sch_tiss(a, b):
        ta = _org_sch_tiss_ids(a)
        tb = _org_sch_tiss_ids(b)
        if not ta or not tb:
            return False
        if ta & tb:
            return False
        # Keep exact-name merge only when there is direct email evidence.
        return len(_emails_set(a) & _emails_set(b)) == 0

    org_sch_name_affs = defaultdict(set)
    org_sch_name_tiss = defaultdict(set)
    if "affiliation_ids" in allp.columns:
        org_rows = allp[allp["__source"].apply(lambda x: norm_str(x) == "org_sch")]
        if not org_rows.empty:
            for name_key, aff_ids in org_rows[["name_exact_key", "affiliation_ids"]].itertuples(index=False, name=None):
                key = norm_str(name_key)
                if not key:
                    continue
                for aid in _norm_aff_set(aff_ids):
                    org_sch_name_affs[key].add(aid)
            for name_key, tiss_id in org_rows[["name_exact_key", "tiss_id_norm"]].itertuples(index=False, name=None):
                key = norm_str(name_key)
                tid = norm_str(tiss_id)
                if key and tid:
                    org_sch_name_tiss[key].add(tid)
    org_sch_ambiguous_names = {k for k, v in org_sch_name_affs.items() if len(v) > 1}
    org_sch_ambiguous_tiss_names = {k for k, v in org_sch_name_tiss.items() if len(v) > 1}

    def add_uid_keys_for_row(src, id_norm, tiss_id_norm, uid):
        src = norm_str(src)
        if src and id_norm:
            uid_map[(src, id_norm)] = uid
        if src and tiss_id_norm:
            if tiss_id_norm not in source_id_values.get(src, set()):
                uid_map[(src, tiss_id_norm)] = uid

    def build_source_ids_from_grp(grp):
        out = []
        for s, i, t in grp[["__source", "id_norm", "tiss_id_norm"]].itertuples(index=False, name=None):
            out.append({"source": norm_str(s), "id": norm_str(i), "tiss_id": norm_str(t)})
        return out

    def build_source_ids_from_records(recs):
        out = []
        for p in recs:
            out.append({
                "source": norm_str(p.get("__source", "")),
                "id": norm_str(p.get("id_norm", p.get("id", ""))),
                "tiss_id": norm_str(p.get("tiss_id_norm", p.get("tiss_id", ""))),
            })
        return out

    def _source_key(src, sid):
        src_n = norm_str(src)
        sid_n = norm_str(sid)
        if not src_n or not sid_n:
            return None
        return (src_n, sid_n)

    def _source_keys_from_row(row):
        keys = set()
        raw_source_ids = row.get("source_ids", "")
        if raw_source_ids:
            try:
                entries = json.loads(raw_source_ids)
            except Exception:
                entries = []
            if isinstance(entries, list):
                for entry in entries:
                    key = _source_key(entry.get("source", ""), entry.get("id", ""))
                    if key is not None:
                        keys.add(key)
        if keys:
            return keys
        key = _source_key(row.get("__source", row.get("source", "")), row.get("id_norm", row.get("id", "")))
        if key is not None:
            keys.add(key)
        return keys

    def _row_all_tuw(row):
        keys = _source_keys_from_row(row)
        if not keys:
            return norm_str(row.get("has_tuwien_aff", "")).lower() == "true"
        vals = [source_key_has_tuw.get(k, norm_str(row.get("has_tuwien_aff", "")).lower() == "true") for k in keys]
        return all(vals)

    def _raw_row_matches_selector(row, selector):
        if not isinstance(selector, dict):
            return False
        if selector.get("orcid"):
            target = norm_orcid(selector["orcid"])
            return target and norm_orcid(row.get("orcid_norm", row.get("orcid", ""))) == target
        if selector.get("email"):
            target = norm_str(selector["email"]).lower()
            return target in _emails_set(row) if target else False
        if selector.get("tiss_id"):
            return norm_str(row.get("tiss_id_norm", row.get("tiss_id", ""))) == norm_str(selector["tiss_id"])
        if selector.get("source") and selector.get("id"):
            src = norm_str(selector["source"])
            sid = norm_str(selector["id"])
            return norm_str(row.get("__source", row.get("source", ""))) == src and _id_match(
                row.get("id_norm", row.get("id", "")),
                sid,
            )
        return False

    def _load_person_no_merge_overrides():
        path = PERSON_NO_MERGE_OVERRIDES
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            log(f"  WARNING: failed to load no-merge overrides from {path}: {exc}")
            return []
        if isinstance(data, dict):
            return data.get("person_no_merge_overrides", [])
        if isinstance(data, list):
            return data
        return []

    blocked_no_merge_pairs = set()
    blocked_no_merge_keys = set()
    no_merge_overrides = _load_person_no_merge_overrides()
    if no_merge_overrides:
        all_rows_records = allp.to_dict(orient="records")
        for rule in no_merge_overrides:
            selectors = rule.get("selectors", []) if isinstance(rule, dict) else []
            reason = rule.get("reason", "") if isinstance(rule, dict) else ""
            matched_keys = set()
            for selector in selectors:
                for row in all_rows_records:
                    if _raw_row_matches_selector(row, selector):
                        key = _source_key(
                            row.get("__source", row.get("source", "")),
                            row.get("id_norm", row.get("id", "")),
                        )
                        if key is not None:
                            matched_keys.add(key)
            if len(matched_keys) < 2:
                log(f"  No-merge override '{reason or 'unnamed'}' matched {len(matched_keys)} row(s); skipping")
                continue
            blocked_no_merge_keys.update(matched_keys)
            for a, b in combinations(sorted(matched_keys), 2):
                blocked_no_merge_pairs.add(frozenset((a, b)))
            log(f"  No-merge override '{reason or 'unnamed'}' matched {len(matched_keys)} row(s)")

    # PHASE 1: ORCID-BASED MERGING
    if strategy.use_orcid:
        log("Phase 1: ORCID-based merging...")
        orcid_groups = 0

        for orcid_val, grp in with_orcid.groupby("orcid_norm", dropna=False):
            uid = readable_uid("person_orcid", "orcid", orcid_val)
            sources = sorted([norm_str(x) for x in grp["__source"].unique().tolist()])
            source_ids = build_source_ids_from_grp(grp)
            emails = sorted({e for sub in grp["emails_list"].tolist() for e in (sub or []) if e})
            group_records = grp.to_dict(orient="records")
            merged_fields = merge_base_fields(group_records)

            merged_row = {
                "uid": uid,
                "sources": "; ".join(sources),
                "source_ids": json.dumps(source_ids, ensure_ascii=False),
                "merge_method": "ORCID",
            }
            merged_row.update(merged_fields)
            merged_row["orcid"] = orcid_val
            if emails:
                merged_row["emails"] = "; ".join(emails)
            merged_rows.append(merged_row)
            orcid_groups += 1

            for s, i, t in grp[["__source", "id_norm", "tiss_id_norm"]].itertuples(index=False, name=None):
                add_uid_keys_for_row(s, norm_str(i), norm_str(t), uid)

        metrics.persons_merged_by_orcid = orcid_groups
        removed_by_orcid = max(0, len(with_orcid) - orcid_groups)
        log(f"ORCID merging: {len(with_orcid)} persons -> {orcid_groups} unified entities")

    # PHASE 2: EMAIL-BASED MERGING
    remaining_without_orcid = without_orcid.copy()
    email_merged_count = 0

    if strategy.use_email:
        log("Phase 2: Email-based merging...")

        wo_all = remaining_without_orcid.copy()
        wo_all_list = wo_all.to_dict(orient="records")
        n_all = len(wo_all_list)

        if n_all == 0:
            log("  No non-ORCID persons found.")
        else:
            uf = UnionFind(n_all)

            email_to_idxs = defaultdict(list)
            for idx, r in enumerate(wo_all_list):
                for e in (r.get("emails_list") or []):
                    email_to_idxs[e].append(idx)

            def last_name_key(r):
                ln = norm_str(r.get("last_name_norm", ""))
                if ln:
                    base_ln = ln
                else:
                    name_n = norm_str(r.get("name_norm", ""))
                    base_ln = name_n.split()[-1] if name_n else ""
                if not base_ln:
                    return ""
                fn = norm_str(r.get("first_name", "")).lower()
                if not fn:
                    name_n = norm_str(r.get("name_norm", "")).lower()
                    fn = name_n.split()[0] if name_n else ""
                initial = fn[:1] if fn else ""
                return f"{base_ln}|{initial}" if initial else base_ln

            require_same_last = getattr(strategy, "email_require_same_last_name", True)

            for e, idxs in email_to_idxs.items():
                if len(idxs) <= 1:
                    continue
                if require_same_last:
                    last_names = {last_name_key(wo_all_list[i]) for i in idxs if last_name_key(wo_all_list[i])}
                    if len(last_names) != 1:
                        continue
                base = idxs[0]
                for j in idxs[1:]:
                    uf.union(base, j)

            email_groups = uf.get_groups()
            merged_indices = set()

            for group in email_groups:
                group_persons = [wo_all_list[i] for i in group]
                merged_indices.update(group)

                all_sources = sorted({norm_str(p["__source"]) for p in group_persons})
                all_ids = [norm_str(p.get("id_norm", p.get("id", ""))) for p in group_persons]
                group_emails = sorted({e for p in group_persons for e in (p.get("emails_list") or []) if e})

                uid = stable_uid("person_email", *group_emails, *all_sources, *all_ids)
                source_ids = build_source_ids_from_records(group_persons)
                merged_fields = merge_base_fields(group_persons)
                merged_row = {
                    "uid": uid,
                    "sources": "; ".join(all_sources),
                    "source_ids": json.dumps(source_ids, ensure_ascii=False),
                    "merge_method": "EMAIL",
                }
                merged_row.update(merged_fields)
                merged_row["emails"] = "; ".join(group_emails)
                merged_rows.append(merged_row)
                email_merged_count += 1
                removed_by_email += max(0, len(group_persons) - 1)

                for p in group_persons:
                    s = norm_str(p.get("__source", ""))
                    sid = norm_str(p.get("id_norm", p.get("id", "")))
                    tid = norm_str(p.get("tiss_id_norm", p.get("tiss_id", "")))
                    add_uid_keys_for_row(s, sid, tid, uid)

            if merged_indices:
                merged_id_pairs = {
                    (norm_str(wo_all_list[i]["__source"]), norm_str(wo_all_list[i].get("id_norm", wo_all_list[i].get("id", ""))))
                    for i in merged_indices
                }
                remaining_without_orcid = remaining_without_orcid[
                    ~remaining_without_orcid.apply(
                        lambda r: (norm_str(r["__source"]), norm_str(r.get("id_norm", r.get("id", "")))) in merged_id_pairs,
                        axis=1,
                    )
                ]

        metrics.persons_merged_by_email = email_merged_count
        if email_merged_count > 0:
            log(f"Email merging: produced {email_merged_count} merged groups")

    # PHASE 3: NAME-BASED MERGING
    name_merged_count = 0
    within_source_exact_count = 0
    within_source_fuzzy_count = 0
    cross_source_count = 0
    blocked_non_tuw_exact_groups = 0
    blocked_non_tuw_exact_rows = 0
    blocked_org_sch_tiss_name_links = 0
    blocked_ambiguous_org_sch_exact_groups = 0
    blocked_tuw_cross_source_exact_groups = 0
    blocked_tuw_cross_source_exact_name_keys = set()
    blocked_no_merge_override_links = 0
    blocked_non_tuw_name_links = 0

    if strategy.use_name_matching or strategy.allow_within_source_exact_name or strategy.allow_within_source_fuzzy_name:
        log("Phase 3: Name-based merging...")
        if not HAS_RAPIDFUZZ and (strategy.use_name_matching or strategy.allow_within_source_fuzzy_name):
            log("  WARNING: rapidfuzz not installed - using slow difflib fallback")

        wo = remaining_without_orcid.copy()
        wo["name_norm"] = wo.apply(
            lambda r: norm_name(r.get("first_name", ""), r.get("last_name", ""), r.get("name", "")),
            axis=1,
        )
        wo["name_exact_key"] = wo["name_norm"].apply(exact_key_from_norm)
        wo = wo[wo["name_norm"] != ""]
        wo_list = wo.to_dict(orient="records")
        n = len(wo_list)

        merged_indices = set()
        name_groups = []

        if n == 0:
            log("  No persons to match by name")
        else:
            log(f"  Processing {n} persons...")

            uf = UnionFind(n)
            component_org_tiss = {idx: _org_sch_tiss_ids(wo_list[idx]) for idx in range(n)}
            component_emails = {idx: _emails_set(wo_list[idx]) for idx in range(n)}
            component_source_keys = {}
            component_all_tuw = {}
            for idx in range(n):
                key = _source_key(wo_list[idx].get("__source", ""), wo_list[idx].get("id_norm", wo_list[idx].get("id", "")))
                component_source_keys[idx] = {key} if key else set()
                component_all_tuw[idx] = _row_all_tuw(wo_list[idx])

            def _union_name_match(i, j):
                nonlocal blocked_org_sch_tiss_name_links, blocked_no_merge_override_links, blocked_non_tuw_name_links
                ri = uf.find(i)
                rj = uf.find(j)
                if ri == rj:
                    return False
                if not (component_all_tuw.get(ri, False) and component_all_tuw.get(rj, False)):
                    blocked_non_tuw_name_links += 1
                    return False
                keys_i = component_source_keys.get(ri, set())
                keys_j = component_source_keys.get(rj, set())
                if blocked_no_merge_pairs and keys_i and keys_j:
                    blocked = False
                    for ka in keys_i:
                        for kb in keys_j:
                            if frozenset((ka, kb)) in blocked_no_merge_pairs:
                                blocked = True
                                break
                        if blocked:
                            break
                    if blocked:
                        blocked_no_merge_override_links += 1
                        return False
                t_i = component_org_tiss.get(ri, set())
                t_j = component_org_tiss.get(rj, set())
                e_i = component_emails.get(ri, set())
                e_j = component_emails.get(rj, set())
                if t_i and t_j and len(t_i | t_j) > 1 and not (e_i & e_j):
                    blocked_org_sch_tiss_name_links += 1
                    return False
                uf.union(ri, rj)
                new_root = uf.find(ri)
                merged_tiss = set(t_i) | set(t_j)
                merged_emails = set(e_i) | set(e_j)
                merged_keys = set(keys_i) | set(keys_j)
                merged_all_tuw = component_all_tuw.get(ri, False) and component_all_tuw.get(rj, False)
                component_org_tiss[new_root] = merged_tiss
                component_emails[new_root] = merged_emails
                component_source_keys[new_root] = merged_keys
                component_all_tuw[new_root] = merged_all_tuw
                if ri != new_root:
                    component_org_tiss.pop(ri, None)
                    component_emails.pop(ri, None)
                    component_source_keys.pop(ri, None)
                    component_all_tuw.pop(ri, None)
                if rj != new_root:
                    component_org_tiss.pop(rj, None)
                    component_emails.pop(rj, None)
                    component_source_keys.pop(rj, None)
                    component_all_tuw.pop(rj, None)
                return True

            by_source = defaultdict(list)
            for idx, r in enumerate(wo_list):
                by_source[norm_str(r["__source"])].append(idx)

            if strategy.allow_within_source_exact_name:
                log("  Within-source exact-name matching...")
                for src, src_idxs in by_source.items():
                    if len(src_idxs) < 2:
                        continue
                    by_exact_name = defaultdict(list)
                    for idx in src_idxs:
                        name_n = norm_str(wo_list[idx].get("name_exact_key", ""))
                        if name_n:
                            by_exact_name[name_n].append(idx)

                    for name_n, name_idxs in by_exact_name.items():
                        restrict_org_sch_to_tiss_groups = False
                        org_tiss_ids = set()
                        has_tuwien_group = False
                        for idx in name_idxs:
                            org_tiss_ids.update(_org_sch_tiss_ids(wo_list[idx]))
                            if norm_str(wo_list[idx].get("has_tuwien_aff", "")).lower() == "true":
                                has_tuwien_group = True

                        if src == "org_sch" and (len(org_tiss_ids) > 1 or name_n in org_sch_ambiguous_tiss_names):
                            blocked_ambiguous_org_sch_exact_groups += 1
                            restrict_org_sch_to_tiss_groups = True
                        if restrict_org_sch_to_tiss_groups:
                            by_tiss = defaultdict(list)
                            for idx in name_idxs:
                                tid = norm_str(wo_list[idx].get("tiss_id_norm", wo_list[idx].get("tiss_id", "")))
                                if tid:
                                    by_tiss[tid].append(idx)
                            for tid_idxs in by_tiss.values():
                                if len(tid_idxs) < 2:
                                    continue
                                base = tid_idxs[0]
                                for j in tid_idxs[1:]:
                                    if _union_name_match(base, j):
                                        within_source_exact_count += 1
                            continue
                        if len(name_idxs) > 1:
                            base = name_idxs[0]
                            for j in name_idxs[1:]:
                                if _union_name_match(base, j):
                                    within_source_exact_count += 1

                log(f"    Within-source exact matches: {within_source_exact_count}")

            if strategy.allow_within_source_fuzzy_name and not getattr(strategy, "name_exact_only", False):
                log(f"  Within-source fuzzy matching (threshold >= {strategy.within_source_fuzzy_threshold})...")
                FUZZY_THRESH = strategy.within_source_fuzzy_threshold

                for src, src_idxs in by_source.items():
                    if len(src_idxs) < 2:
                        continue

                    src_blocks = defaultdict(list)
                    for idx in src_idxs:
                        bk = block_key(wo_list[idx]["name_norm"])
                        if bk:
                            src_blocks[bk].append(idx)

                    for bk, block_idxs in src_blocks.items():
                        if len(block_idxs) < 2:
                            continue

                        if HAS_RAPIDFUZZ:
                            for i_pos, idx_i in enumerate(block_idxs):
                                query = wo_list[idx_i]["name_norm"]
                                for j_pos in range(i_pos + 1, len(block_idxs)):
                                    idx_j = block_idxs[j_pos]
                                    sim = fuzz.WRatio(query, wo_list[idx_j]["name_norm"]) / 100.0
                                    if sim >= FUZZY_THRESH:
                                        if _union_name_match(idx_i, idx_j):
                                            within_source_fuzzy_count += 1
                        else:
                            for i_pos, idx_i in enumerate(block_idxs):
                                for j_pos in range(i_pos + 1, len(block_idxs)):
                                    idx_j = block_idxs[j_pos]
                                    sim = similarity(wo_list[idx_i]["name_norm"], wo_list[idx_j]["name_norm"])
                                    if sim >= FUZZY_THRESH:
                                        if _union_name_match(idx_i, idx_j):
                                            within_source_fuzzy_count += 1

                log(f"    Within-source fuzzy matches: {within_source_fuzzy_count}")

            if strategy.use_name_matching and getattr(strategy, "name_exact_only", False):
                log("  Cross-source exact-name matching...")
                by_exact_name = defaultdict(list)
                for idx, r in enumerate(wo_list):
                    name_n = norm_str(r.get("name_exact_key", ""))
                    if name_n:
                        by_exact_name[name_n].append(idx)

                for name_n, idxs in by_exact_name.items():
                    if len(idxs) < 2:
                        continue
                    source_counts = defaultdict(int)
                    has_tuwien_group = False
                    for i in idxs:
                        src_i = norm_str(wo_list[i]["__source"])
                        source_counts[src_i] += 1
                        if norm_str(wo_list[i].get("has_tuwien_aff", "")).lower() == "true":
                            has_tuwien_group = True

                    if has_tuwien_group and any(c != 1 for c in source_counts.values()):
                        blocked_tuw_cross_source_exact_groups += 1
                        blocked_tuw_cross_source_exact_name_keys.add(name_n)
                        continue
                    org_tiss_ids = set()
                    for i in idxs:
                        org_tiss_ids.update(_org_sch_tiss_ids(wo_list[i]))
                    if len(org_tiss_ids) > 1 or name_n in org_sch_ambiguous_tiss_names:
                        blocked_ambiguous_org_sch_exact_groups += 1
                        continue
                    sources = {norm_str(wo_list[i]["__source"]) for i in idxs}
                    if len(sources) < 2:
                        continue
                    base = idxs[0]
                    for j in idxs[1:]:
                        if norm_str(wo_list[base]["__source"]) == norm_str(wo_list[j]["__source"]):
                            continue
                        if _union_name_match(base, j):
                            cross_source_count += 1

                log(f"    Cross-source exact matches: {cross_source_count}")

            elif strategy.use_name_matching and strategy.name_threshold > 0:
                log(f"  Cross-source name matching (threshold >= {strategy.name_threshold})...")

                blocks = defaultdict(list)
                for idx, r in enumerate(wo_list):
                    bk = block_key(r["name_norm"])
                    if bk:
                        blocks[bk].append(idx)

                THRESH = strategy.name_threshold
                TOPK = 10

                for bk, idxs in blocks.items():
                    if len(idxs) < 2:
                        continue

                    block_by_source = defaultdict(list)
                    for i in idxs:
                        block_by_source[norm_str(wo_list[i]["__source"])].append(i)

                    sources = list(block_by_source.keys())
                    if len(sources) < 2:
                        continue

                    for src_a in sources:
                        a_idxs = block_by_source[src_a]
                        other_idxs = [i for s in sources if s != src_a for i in block_by_source[s]]
                        if not other_idxs:
                            continue

                        if HAS_RAPIDFUZZ:
                            other_names = [wo_list[i]["name_norm"] for i in other_idxs]
                            for i in a_idxs:
                                query = wo_list[i]["name_norm"]
                                results = process.extract(query, other_names, scorer=fuzz.WRatio, limit=TOPK)
                                for _, score, pos in results:
                                    sim = score / 100.0
                                    if sim >= THRESH:
                                        j = other_idxs[pos]
                                        if _union_name_match(i, j):
                                            cross_source_count += 1
                        else:
                            for i in a_idxs:
                                a_name = wo_list[i]["name_norm"]
                                for j in other_idxs:
                                    sim = similarity(a_name, wo_list[j]["name_norm"])
                                    if sim >= THRESH:
                                        if _union_name_match(i, j):
                                            cross_source_count += 1

                log(f"    Cross-source matches: {cross_source_count}")

            name_groups = uf.get_groups()
            merged_indices = set()

        for group_indices in name_groups:
            group_persons = [wo_list[i] for i in group_indices]

            all_sources = sorted({norm_str(p["__source"]) for p in group_persons})
            all_ids = [norm_str(p.get("id_norm", p.get("id", ""))) for p in group_persons]
            uid = stable_uid("person_name", *all_sources, *all_ids)

            source_ids = build_source_ids_from_records(group_persons)

            if len(all_sources) > 1:
                merge_method = f"CROSS_SOURCE_NAME_{strategy.name_threshold}"
            elif strategy.allow_within_source_fuzzy_name:
                merge_method = f"WITHIN_SOURCE_FUZZY_{strategy.within_source_fuzzy_threshold}"
            else:
                merge_method = "WITHIN_SOURCE_EXACT_NAME"

            has_tuwien_aff = any(
                norm_str(p.get("has_tuwien_aff", "")).lower() == "true"
                for p in group_persons
            )

            if merge_method == "WITHIN_SOURCE_EXACT_NAME" and not has_tuwien_aff:
                blocked_non_tuw_exact_groups += 1
                blocked_non_tuw_exact_rows += len(group_persons)
                merged_indices.update(group_indices)

                for pos, p in enumerate(group_persons):
                    src = norm_str(p.get("__source", ""))
                    sid = norm_str(p.get("id_norm", p.get("id", "")))
                    tid = norm_str(p.get("tiss_id_norm", p.get("tiss_id", "")))
                    name_n = norm_name(p.get("first_name", ""), p.get("last_name", ""), p.get("name", ""))
                    uid_single = stable_uid(
                        "person_single",
                        "blocked_non_tuw_exact",
                        src,
                        sid,
                        tid,
                        name_n,
                        pos,
                    )
                    source_ids_single = build_source_ids_from_records([p])
                    merged_fields_single = merge_base_fields([p])
                    merged_row_single = {
                        "uid": uid_single,
                        "sources": "; ".join(sorted({src} if src else set())),
                        "source_ids": json.dumps(source_ids_single, ensure_ascii=False),
                        "merge_method": "UNMERGED_NON_TUW_EXACT_NAME",
                        "to_revise": "True",
                    }
                    merged_row_single.update(merged_fields_single)
                    merged_row_single["to_revise"] = "True"
                    merged_rows.append(merged_row_single)
                    add_uid_keys_for_row(src, sid, tid, uid_single)
                continue

            merged_fields = merge_base_fields(group_persons)
            merged_row = {
                "uid": uid,
                "sources": "; ".join(all_sources),
                "source_ids": json.dumps(source_ids, ensure_ascii=False),
                "merge_method": merge_method,
            }
            merged_row.update(merged_fields)
            name_keys_group = {norm_str(p.get("name_exact_key", "")) for p in group_persons if norm_str(p.get("name_exact_key", ""))}
            if has_tuwien_aff and any(k in blocked_tuw_cross_source_exact_name_keys for k in name_keys_group):
                merged_row["to_revise"] = "True"
            merged_rows.append(merged_row)
            merged_indices.update(group_indices)

            name_merged_count += 1
            removed_by_name += max(0, len(group_persons) - 1)
            for p in group_persons:
                s = norm_str(p.get("__source", ""))
                sid = norm_str(p.get("id_norm", p.get("id", "")))
                tid = norm_str(p.get("tiss_id_norm", p.get("tiss_id", "")))
                add_uid_keys_for_row(s, sid, tid, uid)

        if merged_indices:
            merged_id_pairs = {
                (norm_str(wo_list[i]["__source"]), norm_str(wo_list[i].get("id_norm", wo_list[i].get("id", ""))))
                for i in merged_indices
            }
            remaining_without_orcid = remaining_without_orcid[
                ~remaining_without_orcid.apply(
                    lambda r: (norm_str(r["__source"]), norm_str(r.get("id_norm", r.get("id", "")))) in merged_id_pairs,
                    axis=1,
                )
            ]

        metrics.persons_merged_by_name = name_merged_count
        if name_merged_count > 0:
            log(f"  Name-based merging: produced {name_merged_count} merged groups")
        if blocked_non_tuw_exact_groups > 0:
            log(
                f"  Blocked non-TU exact-name merges: {blocked_non_tuw_exact_groups} groups "
                f"({blocked_non_tuw_exact_rows} persons) -> marked to_revise"
            )
        if blocked_org_sch_tiss_name_links > 0:
            log(
                f"  Blocked exact-name links across distinct org_sch tiss_id values: "
                f"{blocked_org_sch_tiss_name_links}"
            )
        if blocked_ambiguous_org_sch_exact_groups > 0:
            log(
                f"  Blocked ambiguous org_sch exact-name groups (multiple tiss_id candidates): "
                f"{blocked_ambiguous_org_sch_exact_groups}"
            )
        if blocked_tuw_cross_source_exact_groups > 0:
            log(
                f"  Blocked TU exact-name cross-source merges due to multi-profile source ambiguity: "
                f"{blocked_tuw_cross_source_exact_groups}"
            )
        if blocked_non_tuw_name_links > 0:
            log(f"  Blocked name links where any side is non-TU: {blocked_non_tuw_name_links}")
        if blocked_no_merge_override_links > 0:
            log(f"  Blocked name links via no-merge overrides: {blocked_no_merge_override_links}")

    def _source_keys_from_merged_row(row):
        return _source_keys_from_row(row)

    def _rows_hit_no_merge_pair(base_row, add_row):
        if not blocked_no_merge_pairs:
            return False
        a_keys = _source_keys_from_merged_row(base_row)
        b_keys = _source_keys_from_merged_row(add_row)
        if not a_keys or not b_keys:
            return False
        for a in a_keys:
            for b in b_keys:
                if frozenset((a, b)) in blocked_no_merge_pairs:
                    return True
        return False

    post_thresh = getattr(strategy, "post_orcid_name_threshold", None)
    if post_thresh is not None and post_thresh > 0:
        log(f"Post-pass: merging name groups into ORCID groups (threshold >= {post_thresh})...")

        def _load_source_ids(row):
            try:
                raw = json.loads(row.get("source_ids", "[]"))
                return raw if isinstance(raw, list) else []
            except Exception:
                return []

        def _merge_rows(base_row, add_row):
            base_ids = _load_source_ids(base_row)
            add_ids = _load_source_ids(add_row)
            merged_ids = base_ids[:]
            for entry in add_ids:
                if entry not in merged_ids:
                    merged_ids.append(entry)
            base_row["source_ids"] = json.dumps(merged_ids, ensure_ascii=False)

            sources = set([s for s in base_row.get("sources", "").split("; ") if s])
            sources.update([s for s in add_row.get("sources", "").split("; ") if s])
            base_row["sources"] = "; ".join(sorted(sources))

            combined = merge_base_fields([base_row, add_row])
            for col in base_cols:
                base_row[col] = combined.get(col, "")

        orcid_entries = []
        orcid_block_idx = defaultdict(list)

        for idx, row in enumerate(merged_rows):
            if row.get("merge_method") != "ORCID":
                continue
            name_n = norm_name(row.get("first_name", ""), row.get("last_name", ""), row.get("name", ""))
            if not name_n:
                continue
            entry_idx = len(orcid_entries)
            orcid_entries.append((idx, name_n))
            for variant in name_variants(name_n) or [name_n]:
                bk = block_key(variant)
                if bk:
                    orcid_block_idx[bk].append(entry_idx)

        postpass_row_idxs = [
            i for i, r in enumerate(merged_rows)
            if norm_str(r.get("merge_method", "")).startswith("WITHIN_SOURCE")
            or norm_str(r.get("merge_method", "")).startswith("CROSS_SOURCE_NAME")
            or norm_str(r.get("merge_method", "")) == "EMAIL"
        ]

        merged_into_orcid = 0
        drop_idxs = set()

        for idx in postpass_row_idxs:
            if idx in drop_idxs:
                continue
            row = merged_rows[idx]
            if not _row_all_tuw(row):
                continue
            name_n = norm_name(row.get("first_name", ""), row.get("last_name", ""), row.get("name", ""))
            if not name_n:
                continue
            last_name = norm_name("", row.get("last_name", ""), "") or (name_n.split()[-1] if name_n else "")
            row_exact = exact_key_from_norm(name_n)
            if (
                row_exact in blocked_tuw_cross_source_exact_name_keys
                and norm_str(row.get("has_tuwien_aff", "")).lower() == "true"
            ):
                continue

            candidates = set()
            for variant in name_variants(name_n) or [name_n]:
                bk = block_key(variant)
                for entry_idx in orcid_block_idx.get(bk, []):
                    candidates.add(entry_idx)

            if not candidates:
                continue

            best_entry = None
            best_sim = 0.0
            for entry_idx in candidates:
                orcid_idx, orcid_name = orcid_entries[entry_idx]
                if not _row_all_tuw(merged_rows[orcid_idx]):
                    continue
                orcid_exact = exact_key_from_norm(orcid_name)
                if row_exact and orcid_exact and row_exact == orcid_exact:
                    sim = 1.0
                else:
                    sim = similarity(name_n, orcid_name)
                orcid_last = orcid_name.split()[-1] if orcid_name else ""
                if last_name and orcid_last and last_name != orcid_last:
                    continue
                if sim > best_sim:
                    best_sim = sim
                    best_entry = orcid_idx

            if best_entry is None or best_sim < post_thresh:
                continue

            base_row = merged_rows[best_entry]
            if not _row_all_tuw(base_row):
                continue

            if norm_str(row.get("merge_method", "")) == "EMAIL":
                ok = _tuwien_overlap(
                    base_row.get("affiliation_ids", ""), row.get("affiliation_ids", ""),
                    base_row.get("has_tuwien_aff", ""), row.get("has_tuwien_aff", "")
                )
                if not ok:
                    continue
            if _has_conflicting_org_sch_tiss(base_row, row):
                continue
            if _rows_hit_no_merge_pair(base_row, row):
                continue

            _merge_rows(base_row, row)

            for entry in _load_source_ids(row):
                src = norm_str(entry.get("source", ""))
                sid = norm_str(entry.get("id", ""))
                tid = norm_str(entry.get("tiss_id", ""))
                add_uid_keys_for_row(src, sid, tid, base_row.get("uid", ""))

            drop_idxs.add(idx)
            merged_into_orcid += 1
            removed_by_postpass += 1

        if drop_idxs:
            merged_rows = [r for i, r in enumerate(merged_rows) if i not in drop_idxs]
            log(f"  Post-pass merged {merged_into_orcid} name groups into ORCID groups")
        else:
            log("  Post-pass merged 0 name groups into ORCID groups")

    # PHASE 4: REMAINING PERSONS
    log(f"Phase 4: Attaching {len(remaining_without_orcid)} remaining persons to existing entities when possible...")
    merged_name_norms = []
    merged_block_idx = defaultdict(list)
    merged_exact_idx = defaultdict(list)

    for idx, row in enumerate(merged_rows):
        name_n = norm_name(row.get("first_name", ""), row.get("last_name", ""), row.get("name", ""))
        merged_name_norms.append(name_n)
        exact_key = exact_key_from_norm(name_n)
        if exact_key:
            merged_exact_idx[exact_key].append(idx)
        for variant in name_variants(name_n):
            bk = block_key(variant)
            if bk:
                merged_block_idx[bk].append(idx)

    def merge_person_row(base_row, source, sid, tid, r):
        if not (_row_all_tuw(base_row) and _row_all_tuw(r)):
            return False
        if _has_conflicting_org_sch_tiss(base_row, r):
            return False
        incoming_key = _source_key(source, sid)
        if blocked_no_merge_pairs and incoming_key is not None:
            for base_key in _source_keys_from_merged_row(base_row):
                if frozenset((incoming_key, base_key)) in blocked_no_merge_pairs:
                    return False
        try:
            base_sids = json.loads(base_row.get("source_ids", "[]"))
        except Exception:
            base_sids = []
        entry = {"source": source, "id": sid, "tiss_id": tid}
        if entry not in base_sids:
            base_sids.append(entry)
        base_row["source_ids"] = json.dumps(base_sids, ensure_ascii=False)

        sources = set([s for s in base_row.get("sources", "").split("; ") if s])
        sources.add(source)
        base_row["sources"] = "; ".join(sorted(sources))
        combined = merge_base_fields([base_row, r])
        for col in base_cols:
            base_row[col] = combined.get(col, "")
        return True

    lazy_candidates = []
    unmerged_rows = []

    for _, r in remaining_without_orcid.iterrows():
        src = norm_str(r.get("__source", ""))
        sid = norm_str(r.get("id_norm", r.get("id", "")))
        tid = norm_str(r.get("tiss_id_norm", r.get("tiss_id", "")))
        name_n = norm_name(r.get("first_name", ""), r.get("last_name", ""), r.get("name", ""))
        if not name_n:
            unmerged_rows.append((r, src, sid, tid, name_n))
            continue

        name_exact = exact_key_from_norm(name_n)
        is_ambiguous_org_name = (src == "org_sch" and name_exact in org_sch_ambiguous_names)
        blocked_tuw_exact_name = (
            name_exact in blocked_tuw_cross_source_exact_name_keys
            and norm_str(r.get("has_tuwien_aff", "")).lower() == "true"
        )
        if blocked_tuw_exact_name:
            lazy_candidates.append({
                "source": src,
                "id": sid,
                "tiss_id": tid,
                "name": name_n,
                "best_similarity": 0.0,
                "best_match_uid": "",
                "best_match_name": "",
                "best_match_sources": "",
                "best_match_orcid": "",
            })
            unmerged_rows.append((r, src, sid, tid, name_n))
            continue
        if getattr(strategy, "name_exact_only", False) and name_exact:
            exact_candidates = merged_exact_idx.get(name_exact, [])
            if len(exact_candidates) == 1:
                base_row = merged_rows[exact_candidates[0]]
                if is_ambiguous_org_name:
                    ok = _tuwien_overlap(
                        base_row.get("affiliation_ids", ""), r.get("affiliation_ids", ""),
                        base_row.get("has_tuwien_aff", ""), r.get("has_tuwien_aff", "")
                    )
                else:
                    ok = _aff_overlap(base_row.get("affiliation_ids", ""), r.get("affiliation_ids", ""))
                if ok:
                    if merge_person_row(base_row, src, sid, tid, r):
                        add_uid_keys_for_row(src, sid, tid, base_row["uid"])
                        removed_by_phase4_attach += 1
                        continue

        candidates = []
        for variant in name_variants(name_n):
            bk = block_key(variant)
            for idx in merged_block_idx.get(bk, []):
                candidates.append(idx)

        best_idx = None
        best_sim = 0.0
        for idx in candidates:
            sim = similarity(name_n, merged_name_norms[idx])
            if sim > best_sim:
                best_sim = sim
                best_idx = idx

        if best_idx is not None and best_sim >= strategy.manual_review_threshold:
            base_row = merged_rows[best_idx]
            if is_ambiguous_org_name:
                ok = _tuwien_overlap(
                    base_row.get("affiliation_ids", ""), r.get("affiliation_ids", ""),
                    base_row.get("has_tuwien_aff", ""), r.get("has_tuwien_aff", "")
                )
            else:
                ok = _aff_overlap(base_row.get("affiliation_ids", ""), r.get("affiliation_ids", ""))
            if ok:
                if merge_person_row(base_row, src, sid, tid, r):
                    add_uid_keys_for_row(src, sid, tid, base_row["uid"])
                    removed_by_phase4_attach += 1
                    continue


        best_row = merged_rows[best_idx] if best_idx is not None else {}
        lazy_candidates.append({
            "source": src,
            "id": sid,
            "tiss_id": tid,
            "name": name_n,
            "best_similarity": best_sim,
            "best_match_uid": best_row.get("uid", ""),
            "best_match_name": best_row.get("name", ""),
            "best_match_sources": best_row.get("sources", ""),
            "best_match_orcid": best_row.get("orcid", ""),
        })
        unmerged_rows.append((r, src, sid, tid, name_n))

    if lazy_candidates:
        min_sim = getattr(strategy, "manual_review_min_similarity", 0.70)
        filtered = [
            r for r in lazy_candidates
            if float(r.get("best_similarity", 0.0) or 0.0) >= min_sim
        ]
        if filtered:
            ensure_dir(out_manual_review.parent)
            pd.DataFrame(filtered).to_csv(out_manual_review, index=False)
            metrics.persons_lazy_candidates = len(filtered)
            log(f"  Manual review candidates written: {out_manual_review} (min_similarity={min_sim})")
        else:
            metrics.persons_lazy_candidates = 0
            log(f"  Manual review candidates skipped: none >= {min_sim}")

    for idx, (r, src, sid, tid, name_n) in enumerate(unmerged_rows):
        uid = stable_uid("person_single", src, sid, tid, name_n, idx)
        source_ids = build_source_ids_from_records([r])
        merged_fields = merge_base_fields([r])
        name_exact = exact_key_from_norm(name_n)
        blocked_tuw_exact_name = (
            name_exact in blocked_tuw_cross_source_exact_name_keys
            and norm_str(r.get("has_tuwien_aff", "")).lower() == "true"
        )
        blocked_no_merge_override = _source_key(src, sid) in blocked_no_merge_keys
        if blocked_tuw_exact_name:
            merge_method = "UNMERGED_AMBIGUOUS_TUW_CROSS_SOURCE_EXACT_NAME"
        elif blocked_no_merge_override:
            merge_method = "UNMERGED_NO_MERGE_OVERRIDE"
        else:
            merge_method = "UNMERGED"
        merged_row = {
            "uid": uid,
            "sources": "; ".join(sorted({src} if src else set())),
            "source_ids": json.dumps(source_ids, ensure_ascii=False),
            "merge_method": merge_method,
        }
        merged_row.update(merged_fields)
        if blocked_tuw_exact_name or blocked_no_merge_override:
            merged_row["to_revise"] = "True"
        merged_rows.append(merged_row)
        add_uid_keys_for_row(src, sid, tid, uid)

    # Apply explicit merge overrides (safety: only when explicitly configured)
    def _load_source_ids_for_override(row):
        try:
            raw = json.loads(row.get("source_ids", "[]"))
            return raw if isinstance(raw, list) else []
        except Exception:
            return []

    def _merge_rows_for_override(base_row, add_row, reason):
        base_ids = _load_source_ids_for_override(base_row)
        add_ids = _load_source_ids_for_override(add_row)
        merged_ids = base_ids[:]
        for entry in add_ids:
            if entry not in merged_ids:
                merged_ids.append(entry)
        base_row["source_ids"] = json.dumps(merged_ids, ensure_ascii=False)

        sources = set([s for s in base_row.get("sources", "").split("; ") if s])
        sources.update([s for s in add_row.get("sources", "").split("; ") if s])
        base_row["sources"] = "; ".join(sorted(sources))

        combined = merge_base_fields([base_row, add_row])
        for col in base_cols:
            base_row[col] = combined.get(col, "")

        base_row["merge_method"] = f"OVERRIDE:{reason}" if reason else "OVERRIDE"

    def _row_matches_selector(row, selector):
        if not isinstance(selector, dict):
            return False
        if selector.get("uid"):
            return norm_str(row.get("uid", "")) == norm_str(selector["uid"])
        if selector.get("orcid"):
            return norm_orcid(row.get("orcid", "")) == norm_orcid(selector["orcid"])
        if selector.get("email"):
            target = norm_str(selector["email"]).lower()
            emails = {e.lower() for e in extract_emails(row.get("emails", ""))}
            return target in emails if target else False
        if selector.get("tiss_id"):
            return norm_str(row.get("tiss_id", "")) == norm_str(selector["tiss_id"])
        if selector.get("source") and selector.get("id"):
            try:
                raw = json.loads(row.get("source_ids", "[]"))
                if not isinstance(raw, list):
                    raw = []
            except Exception:
                raw = []
            src = norm_str(selector.get("source", ""))
            sid = norm_str(selector.get("id", ""))

            def _id_match(a, b):
                a = norm_str(a)
                b = norm_str(b)
                if not a or not b:
                    return False
                if a == b:
                    return True
                # old style: "12345", new style: "sch_12345".
                if a.startswith("sch_") and a[4:] == b:
                    return True
                if b.startswith("sch_") and b[4:] == a:
                    return True
                return False

            for entry in raw:
                if norm_str(entry.get("source", "")) == src and _id_match(entry.get("id", ""), sid):
                    return True
        return False

    def _load_person_merge_overrides():
        path = PERSON_MERGE_OVERRIDES
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            log(f"  WARNING: failed to load overrides from {path}: {exc}")
            return []
        if isinstance(data, dict):
            return data.get("person_merge_overrides", [])
        if isinstance(data, list):
            return data
        return []

    overrides = _load_person_merge_overrides()
    if overrides:
        log("Applying person merge overrides...")
        drop_idxs = set()
        for override in overrides:
            selectors = override.get("selectors", []) if isinstance(override, dict) else []
            reason = override.get("reason", "") if isinstance(override, dict) else ""
            matched_idxs = set()
            for selector in selectors:
                for idx, row in enumerate(merged_rows):
                    if _row_matches_selector(row, selector):
                        matched_idxs.add(idx)
            if len(matched_idxs) < 2:
                log(f"  Override '{reason or 'unnamed'}' matched {len(matched_idxs)} row(s); skipping")
                continue
            base_idx = sorted(matched_idxs)[0]
            base_row = merged_rows[base_idx]
            for idx in sorted(matched_idxs)[1:]:
                if idx in drop_idxs:
                    continue
                add_row = merged_rows[idx]
                _merge_rows_for_override(base_row, add_row, reason)
                for entry in _load_source_ids_for_override(add_row):
                    src = norm_str(entry.get("source", ""))
                    sid = norm_str(entry.get("id", ""))
                    tid = norm_str(entry.get("tiss_id", ""))
                    add_uid_keys_for_row(src, sid, tid, base_row.get("uid", ""))
                drop_idxs.add(idx)
                removed_by_overrides += 1
            log(f"  Override '{reason or 'unnamed'}' merged {len(matched_idxs)} row(s)")

        if drop_idxs:
            merged_rows = [r for i, r in enumerate(merged_rows) if i not in drop_idxs]

    def _row_has_source(row, source_name):
        source_n = norm_str(source_name)
        if not source_n:
            return False

        sources_field = norm_str(row.get("sources", ""))
        if sources_field:
            row_sources = {norm_str(s) for s in sources_field.split("; ") if norm_str(s)}
            if source_n in row_sources:
                return True

        for entry in _load_source_ids_for_override(row):
            if norm_str(entry.get("source", "")) == source_n:
                return True
        return False

    def _row_tuw_signal(row):
        return norm_str(row.get("has_tuwien_aff", "")).lower() == "true"


    prof_drop_idxs = set()
    prof_auto_merged = 0
    rows_by_exact_name = defaultdict(list)

    for idx, row in enumerate(merged_rows):
        name_n = norm_name(row.get("first_name", ""), row.get("last_name", ""), row.get("name", ""))
        name_exact = exact_key_from_norm(name_n)
        if name_exact:
            rows_by_exact_name[name_exact].append(idx)

    for _name_exact, idxs in rows_by_exact_name.items():
        prof_idxs = [i for i in idxs if _row_has_source(merged_rows[i], "professorships")]
        if not prof_idxs:
            continue

        for prof_idx in prof_idxs:
            if prof_idx in prof_drop_idxs:
                continue
            prof_row = merged_rows[prof_idx]
            if not _row_tuw_signal(prof_row):
                continue

            candidates = []
            for cand_idx in idxs:
                if cand_idx == prof_idx or cand_idx in prof_drop_idxs:
                    continue
                cand_row = merged_rows[cand_idx]
                if _row_has_source(cand_row, "professorships"):
                    continue
                if not _row_tuw_signal(cand_row):
                    continue
                if _has_conflicting_org_sch_tiss(cand_row, prof_row):
                    continue
                if _rows_hit_no_merge_pair(cand_row, prof_row):
                    continue
                candidates.append(cand_idx)

            # Only auto-merge when the non-professorship target is unique.
            if len(candidates) != 1:
                continue

            base_idx = candidates[0]
            base_row = merged_rows[base_idx]
            _merge_rows_for_override(base_row, prof_row, "AUTO_PROFESSORSHIP_EXACT_NAME")

            for entry in _load_source_ids_for_override(prof_row):
                src = norm_str(entry.get("source", ""))
                sid = norm_str(entry.get("id", ""))
                tid = norm_str(entry.get("tiss_id", ""))
                add_uid_keys_for_row(src, sid, tid, base_row.get("uid", ""))

            prof_drop_idxs.add(prof_idx)
            prof_auto_merged += 1
            removed_by_overrides += 1

    if prof_drop_idxs:
        merged_rows = [r for i, r in enumerate(merged_rows) if i not in prof_drop_idxs]
        log(f"  Auto-merged professorship exact-name rows: {prof_auto_merged}")

    unified = pd.DataFrame(merged_rows)
    unified["id"] = unified["uid"].apply(lambda uid: id_registry.get_or_create_id("Person", uid))

    metrics.persons_after_merge = len(unified)
    metrics.person_merge_time = time.time() - start_time

    total_removed = max(0, metrics.persons_before_merge - metrics.persons_after_merge)
    tracked_removed = (
        removed_by_orcid
        + removed_by_email
        + removed_by_name
        + removed_by_postpass
        + removed_by_phase4_attach
        + removed_by_overrides
    )
    removed_other = max(0, total_removed - tracked_removed)
    metrics.persons_removed_by_orcid = removed_by_orcid
    metrics.persons_removed_by_email = removed_by_email
    metrics.persons_removed_by_name = removed_by_name
    metrics.persons_removed_postpass = removed_by_postpass
    metrics.persons_removed_phase4_attach = removed_by_phase4_attach
    metrics.persons_removed_overrides = removed_by_overrides
    metrics.persons_removed_other = removed_other

    if metrics.persons_before_merge > 0:
        metrics.merge_reduction_rate = (
            (metrics.persons_before_merge - metrics.persons_after_merge) / metrics.persons_before_merge * 100.0
        )
        metrics.orcid_coverage = metrics.persons_merged_by_orcid / max(1, metrics.persons_after_merge)

    log(f"Person entity resolution done in {metrics.person_merge_time:.2f}s")

    int_id_map = {}
    for row in unified.itertuples(index=False):
        uid = getattr(row, "uid")
        int_id = getattr(row, "id")
        for key, val in uid_map.items():
            if val == uid:
                int_id_map[key] = int_id

    return unified, int_id_map, metrics


# ==========================================================================
# Node & Relationship Export
# ==========================================================================

def add_uid_and_int_id_to_nodes(df, label, source, id_registry, source_id_col="id"):
    """Add UID, integer id, and provenance to node DataFrame."""
    d = df.copy()
    if source_id_col not in d.columns:
        raise KeyError(f"Expected column '{source_id_col}' in {label} nodes from {source}")

    d["source"] = source
    d["source_id"] = d[source_id_col].apply(norm_str)
    d["uid"] = d.apply(lambda r: readable_uid(label.lower(), source, r["source_id"]), axis=1)

    d["id"] = d["uid"].apply(lambda uid: id_registry.get_or_create_id(label, uid))

    int_id_map = {}
    for _, row in d.iterrows():
        if pd.isna(row["id"]):
            continue
        int_id_map[(source, norm_str(row["source_id"]))] = int(row["id"])

    return d, int_id_map


def map_relationship_endpoints_int(
    rel,
    start_source,
    end_source,
    start_map,
    end_map,
    start_id_col="start_id",
    end_id_col="end_id",
    allow_any_source=True,
):
    """Map relationship endpoints to runtime integer IDs."""
    d = rel.copy()

    def looks_int_series(s):
        if s is None or s.empty:
            return False
        sample = s.dropna().astype(str).head(200)
        if sample.empty:
            return False

        def is_int_like(x):
            x = x.strip()
            if not x:
                return False
            if x.isdigit():
                return True
            if x.endswith(".0") and x[:-2].isdigit():
                return True
            return False

        return sample.map(is_int_like).mean() > 0.95

    def safe_int(x):
        s = norm_str(x)
        if not s:
            return None
        if s.isdigit():
            return int(s)
        if s.endswith(".0") and s[:-2].isdigit():
            return int(s[:-2])
        return None

    start_any = {norm_str(raw_id): int_id for (_src, raw_id), int_id in start_map.items()} if allow_any_source else {}
    end_any = {norm_str(raw_id): int_id for (_src, raw_id), int_id in end_map.items()} if allow_any_source else {}

    start_looks_int = looks_int_series(d[start_id_col])
    end_looks_int = looks_int_series(d[end_id_col])

    use_passthrough = (
        start_looks_int and end_looks_int and
        len(start_map) == 0 and len(end_map) == 0
    )

    if use_passthrough:
        d["start_id"] = d[start_id_col].apply(safe_int)
        d["end_id"] = d[end_id_col].apply(safe_int)

        bad = d[d["start_id"].isna() | d["end_id"].isna()]
        if not bad.empty:
            log(f"    Warning: Dropped {len(bad)} relationships with non-numeric endpoints (pass-through mode)")

        d = d.dropna(subset=["start_id", "end_id"])
        if d.empty:
            return d

        d["start_id"] = d["start_id"].astype(int)
        d["end_id"] = d["end_id"].astype(int)
        return d

    def map_start(x):
        k = norm_str(x)
        if not k:
            return None
        v = start_map.get((start_source, k))
        if v is not None:
            return v
        return start_any.get(k) if allow_any_source else None

    def map_end(x):
        k = norm_str(x)
        if not k:
            return None
        v = end_map.get((end_source, k))
        if v is not None:
            return v
        return end_any.get(k) if allow_any_source else None

    d["start_id"] = d[start_id_col].apply(map_start)
    d["end_id"] = d[end_id_col].apply(map_end)

    missing = d[d["start_id"].isna() | d["end_id"].isna()]
    if not missing.empty:
        log(f"    Warning: Dropped {len(missing)} relationships with unmapped endpoints")

    d = d.dropna(subset=["start_id", "end_id"])
    if not d.empty:
        d["start_id"] = d["start_id"].astype(int)
        d["end_id"] = d["end_id"].astype(int)
    return d


def validate_publication_authorship(publication_nodes, person_nodes, authored_rels, out_issues_csv, out_summary_json=None):
    """Validate whether AUTHORED relationship counts align with publication author metadata."""
    if publication_nodes is None or publication_nodes.empty:
        summary = {
            "status": "skipped",
            "reason": "no_publication_nodes",
            "publications_checked": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Authorship validation skipped: no Publication nodes available")
        return summary

    if authored_rels is None or authored_rels.empty:
        summary = {
            "status": "skipped",
            "reason": "no_authored_relationships",
            "publications_checked": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Authorship validation skipped: no AUTHORED relationships available")
        return summary

    if "id" not in publication_nodes.columns:
        summary = {
            "status": "skipped",
            "reason": "publication_nodes_missing_id",
            "publications_checked": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Authorship validation skipped: Publication nodes missing id column")
        return summary

    if "start_id" not in authored_rels.columns or "end_id" not in authored_rels.columns:
        summary = {
            "status": "skipped",
            "reason": "authored_missing_endpoint_columns",
            "publications_checked": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Authorship validation skipped: AUTHORED relationships missing start_id/end_id")
        return summary

    def _ascii_fold(raw):
        s = norm_str(raw)
        if not s:
            return ""
        return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))

    def _surname_key(raw):
        s = norm_str(_ascii_fold(raw)).lower().replace("ẞ", "ss").replace("ß", "ss")
        for ch in ".,;:":
            s = s.replace(ch, "")
        s = " ".join(s.split())
        return s

    def _surname_match(a, b):
        if not a or not b:
            return False
        if a == b:
            return True
        if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
            return True
        return False

    def _shared_surname_count(attr_surnames, rel_surnames):
        used_rel = set()
        shared = 0
        for a in sorted(attr_surnames, key=len, reverse=True):
            for r in sorted(rel_surnames, key=len, reverse=True):
                if r in used_rel:
                    continue
                if _surname_match(a, r):
                    used_rel.add(r)
                    shared += 1
                    break
        return shared

    def _count_tolerance(expected_max):
        # Large collaboration papers often differ by a few names between metadata fields.
        n = int(expected_max or 0)
        if n >= 1000:
            return 3
        if n >= 500:
            return 2
        if n >= 100:
            return 1
        return 0

    def _authors_from_person_field(raw):
        s = norm_str(raw)
        if not s:
            return 0, set()
        out = set()
        count = 0
        for token in [p.strip() for p in s.split(";") if p.strip()]:
            cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", token).strip()
            if not cleaned:
                continue
            count += 1
            if "," in cleaned:
                surname = cleaned.split(",", 1)[0]
            else:
                parts = cleaned.split()
                surname = parts[-1] if parts else cleaned
            key = _surname_key(surname)
            if key:
                out.add(key)
        return count, out

    def _person_surname_variants(row):
        last_name = norm_str(row.get("last_name", ""))
        if last_name:
            key = _surname_key(last_name)
            if key:
                return {key}

        full_name = norm_str(row.get("name", ""))
        if full_name:
            if "," in full_name:
                surname = full_name.split(",", 1)[0]
            else:
                parts = full_name.split()
                surname = parts[-1] if parts else full_name
            key = _surname_key(surname)
            if key:
                return {key}

        fallback_last = norm_str(row.get("last_name_norm", ""))
        if fallback_last:
            key = _surname_key(fallback_last)
            if key:
                return {key}
        return set()

    pub_df = publication_nodes.copy()
    pub_df["id"] = pub_df["id"].apply(norm_str)
    pub_df = pub_df[pub_df["id"] != ""]

    auth_df = authored_rels[["start_id", "end_id"]].copy()
    auth_df["start_id"] = auth_df["start_id"].apply(norm_str)
    auth_df["end_id"] = auth_df["end_id"].apply(norm_str)
    auth_df = auth_df[(auth_df["start_id"] != "") & (auth_df["end_id"] != "")]
    auth_df = auth_df.drop_duplicates(subset=["start_id", "end_id"])

    authored_by_pub = (
        auth_df.groupby("end_id")["start_id"]
        .apply(lambda xs: set(xs.tolist()))
        .to_dict()
    )

    person_surnames_by_id = {}
    if person_nodes is not None and not person_nodes.empty and "id" in person_nodes.columns:
        p = person_nodes.copy()
        p["id"] = p["id"].apply(norm_str)
        p = p[p["id"] != ""]
        for row in p.to_dict(orient="records"):
            pid = norm_str(row.get("id", ""))
            if not pid:
                continue
            person_surnames_by_id[pid] = _person_surname_variants(row)

    issues = []
    issue_counter = Counter()
    pubs_checked = 0
    pubs_with_person_field = 0

    for pub_id, group in pub_df.groupby("id", sort=False):
        pubs_checked += 1
        rel_person_ids = authored_by_pub.get(pub_id, set())
        rel_count = len(rel_person_ids)

        attr_surname_sets = []
        attr_counts = []
        titles = []
        dois = []
        years = []
        sources = []
        source_ids = []
        for row in group.to_dict(orient="records"):
            parsed_count, parsed_surnames = _authors_from_person_field(row.get("person", ""))
            attr_counts.append(parsed_count)
            attr_surname_sets.append(parsed_surnames)
            titles.append(norm_str(row.get("title", "")))
            dois.append(norm_str(row.get("doi", "")))
            years.append(norm_str(row.get("year", "")))
            sources.append(norm_str(row.get("source", "")))
            source_ids.append(norm_str(row.get("source_id", "")))

        non_empty_attr_counts = [c for c in attr_counts if c > 0]
        attr_union = set().union(*attr_surname_sets) if attr_surname_sets else set()
        attr_min = min(non_empty_attr_counts, default=0)
        attr_max = max(non_empty_attr_counts, default=0)
        attr_union_count = len(attr_union)
        pub_rows = len(group)
        if attr_max > 0:
            pubs_with_person_field += 1

        rel_last_names = set()
        for pid in rel_person_ids:
            rel_last_names.update(person_surnames_by_id.get(pid, set()))
        attr_last_names = set(attr_union)
        shared_last_names_count = _shared_surname_count(attr_last_names, rel_last_names)

        issue_types = []
        title_set = {t for t in titles if t}
        attr_signature_set = {tuple(sorted(s)) for s in attr_surname_sets if s}
        count_tolerance = _count_tolerance(attr_max)
        if pub_rows > 1 and (len(title_set) > 1 or len(attr_signature_set) > 1):
            issue_types.append("duplicate_publication_rows_conflict")
        # Count and surname checks are only meaningful when publication has populated `person` metadata.
        if attr_max > 0:
            if rel_count == 0:
                issue_types.append("missing_authored_relationships")
            if rel_count > (attr_max + count_tolerance):
                issue_types.append("authored_count_exceeds_person_field_max")
            if attr_min > 0 and rel_count < max(0, attr_min - count_tolerance):
                issue_types.append("authored_count_below_person_field_min")
            # Apply surname-overlap checks only for non-trivial author lists.
            if attr_max >= 2 and rel_count >= 2 and attr_last_names and rel_last_names:
                overlap_min_ratio = shared_last_names_count / max(1, min(len(attr_last_names), len(rel_last_names)))
                if overlap_min_ratio < 0.35:
                    issue_types.append("low_surname_overlap")

        if issue_types:
            for it in issue_types:
                issue_counter[it] += 1
            issues.append({
                "publication_id": pub_id,
                "doi": next((d for d in dois if d), ""),
                "year": next((y for y in years if y), ""),
                "source": "; ".join(sorted({s for s in sources if s})),
                "source_ids": "; ".join(sorted({s for s in source_ids if s})),
                "publication_rows": pub_rows,
                "authored_count": rel_count,
                "person_field_min_count": attr_min,
                "person_field_max_count": attr_max,
                "person_field_union_count": attr_union_count,
                "count_tolerance": count_tolerance,
                "attr_last_names_count": len(attr_last_names),
                "rel_last_names_count": len(rel_last_names),
                "shared_last_names_count": shared_last_names_count,
                "issues": "|".join(issue_types),
                "title_sample": next((t for t in titles if t), ""),
            })

    issues_df = pd.DataFrame(issues)
    ensure_dir(out_issues_csv.parent)
    issues_df.to_csv(out_issues_csv, index=False)

    summary = {
        "status": "ok",
        "publications_checked": pubs_checked,
        "publications_with_person_field": pubs_with_person_field,
        "publications_without_person_field": max(0, pubs_checked - pubs_with_person_field),
        "publications_with_issues": len(issues),
        "issue_rate_pct": round((len(issues) / max(1, pubs_checked)) * 100.0, 4),
        "issues_by_type": dict(issue_counter),
        "issues_csv": str(out_issues_csv),
    }
    if out_summary_json is not None:
        ensure_dir(out_summary_json.parent)
        with open(out_summary_json, "w") as f:
            json.dump(summary, f, indent=2)

    log(
        "Authorship validation: "
        f"{summary['publications_with_issues']}/{summary['publications_checked']} publications flagged"
    )
    return summary


def validate_authorship_against_golden_truth(
    publication_nodes,
    authored_rels,
    repositum_authored_rels,
    org_sch_pub_truth_counts,
    org_sch_pub_conflict_keys,
    scopus_truth_counts,
    scopus_conflict_keys,
    out_issues_csv,
    out_summary_json=None,
):
    """Validate authored counts against source-of-truth authored data."""
    if publication_nodes is None or publication_nodes.empty:
        summary = {
            "status": "skipped",
            "reason": "no_publication_nodes",
            "publications_total": 0,
            "publications_checked_against_truth": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Golden authorship validation skipped: no Publication nodes available")
        return summary

    if authored_rels is None or authored_rels.empty:
        summary = {
            "status": "skipped",
            "reason": "no_authored_relationships",
            "publications_total": 0,
            "publications_checked_against_truth": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Golden authorship validation skipped: no AUTHORED relationships available")
        return summary

    if "id" not in publication_nodes.columns:
        summary = {
            "status": "skipped",
            "reason": "publication_nodes_missing_id",
            "publications_total": 0,
            "publications_checked_against_truth": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Golden authorship validation skipped: Publication nodes missing id column")
        return summary

    if "start_id" not in authored_rels.columns or "end_id" not in authored_rels.columns:
        summary = {
            "status": "skipped",
            "reason": "authored_missing_endpoint_columns",
            "publications_total": 0,
            "publications_checked_against_truth": 0,
            "publications_with_issues": 0,
            "issues_by_type": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        log("Golden authorship validation skipped: AUTHORED relationships missing start_id/end_id")
        return summary

    pub_df = publication_nodes.copy()
    pub_df["id"] = pub_df["id"].apply(norm_str)
    pub_df = pub_df[pub_df["id"] != ""]

    auth_df = authored_rels[["start_id", "end_id"]].copy()
    auth_df["start_id"] = auth_df["start_id"].apply(norm_str)
    auth_df["end_id"] = auth_df["end_id"].apply(norm_str)
    auth_df = auth_df[(auth_df["start_id"] != "") & (auth_df["end_id"] != "")]
    auth_df = auth_df.drop_duplicates(subset=["start_id", "end_id"])
    actual_counts = auth_df.groupby("end_id")["start_id"].nunique().to_dict()

    repositum_truth_counts = {}
    if repositum_authored_rels is not None and not repositum_authored_rels.empty:
        if "start_id" in repositum_authored_rels.columns and "end_id" in repositum_authored_rels.columns:
            rt = repositum_authored_rels[["start_id", "end_id"]].copy()
            rt["start_id"] = rt["start_id"].apply(norm_str)
            rt["end_id"] = rt["end_id"].apply(norm_str)
            rt = rt[(rt["start_id"] != "") & (rt["end_id"] != "")]
            rt = rt.drop_duplicates(subset=["start_id", "end_id"])
            repositum_truth_counts = rt.groupby("end_id")["start_id"].nunique().to_dict()

    org_sch_pub_truth_counts = org_sch_pub_truth_counts or {}
    org_sch_pub_conflict_keys = org_sch_pub_conflict_keys or set()
    scopus_truth_counts = scopus_truth_counts or {}
    scopus_conflict_keys = scopus_conflict_keys or set()

    issues = []
    issue_counter = Counter()
    truth_gap_counter = Counter()
    checked_total = 0
    checked_sch_pub = 0
    checked_scopus = 0
    checked_repositum = 0

    for pub_id, group in pub_df.groupby("id", sort=False):
        rows = group.to_dict(orient="records")
        sources = {norm_str(r.get("source", "")) for r in rows if norm_str(r.get("source", ""))}
        actual = int(actual_counts.get(pub_id, 0))

        title_sample = next((norm_str(r.get("title", "")) for r in rows if norm_str(r.get("title", ""))), "")
        doi = next((norm_str(r.get("doi", "")) for r in rows if norm_str(r.get("doi", ""))), "")
        year = next((norm_str(r.get("year", "")) for r in rows if norm_str(r.get("year", ""))), "")

        expected = None
        issue_label = ""
        truth_source = ""
        truth_key = ""

        if "org_sch" in sources:
            source_keys = sorted({norm_str(r.get("source_id", "")) for r in rows if norm_str(r.get("source_id", ""))})
            if source_keys and len(source_keys) == 1:
                key = source_keys[0]
                if key in org_sch_pub_conflict_keys:
                    truth_gap_counter["sch_publication_truth_conflicting_counts"] += 1
                    continue
                if key in org_sch_pub_truth_counts:
                    expected = int(org_sch_pub_truth_counts[key])
                    truth_source = "sch_publication"
                    truth_key = key
                    checked_total += 1
                    checked_sch_pub += 1
                    if actual != expected:
                        issue_label = "mismatch_sch_publication"
                else:
                    truth_gap_counter["missing_sch_publication_truth_for_source_id"] += 1
                    continue
            else:
                if not source_keys:
                    truth_gap_counter["missing_sch_source_id_on_publication"] += 1
                else:
                    truth_gap_counter["ambiguous_sch_source_id_on_publication"] += 1
                continue

        elif "repositum" in sources:
            rep_keys = sorted({norm_str(r.get("source_id", "")) for r in rows if norm_str(r.get("source_id", ""))})
            if not rep_keys:
                truth_gap_counter["missing_repositum_source_id_on_publication"] += 1
                continue
            if len(rep_keys) > 1:
                truth_gap_counter["ambiguous_repositum_source_id_on_publication"] += 1
                continue
            key = rep_keys[0]
            if key not in repositum_truth_counts:
                truth_gap_counter["missing_repositum_truth_for_source_id"] += 1
                continue
            expected = int(repositum_truth_counts[key])
            truth_source = "repositum"
            truth_key = key
            checked_total += 1
            checked_repositum += 1
            if actual != expected:
                issue_label = "mismatch_repositum"

        else:
            truth_gap_counter["unsupported_publication_source"] += 1
            continue

        if issue_label:
            issue_counter[issue_label] += 1
            issues.append({
                "publication_id": pub_id,
                "source": truth_source,
                "truth_key": truth_key,
                "doi": doi,
                "year": year,
                "publication_rows": len(rows),
                "actual_authored_count": actual,
                "expected_authored_count": expected,
                "delta": actual - expected,
                "issue": issue_label,
                "title_sample": title_sample,
            })

    issues_df = pd.DataFrame(issues)
    ensure_dir(out_issues_csv.parent)
    issues_df.to_csv(out_issues_csv, index=False)

    summary = {
        "status": "ok",
        "publications_total": int(pub_df["id"].nunique()),
        "publications_checked_against_truth": checked_total,
        "truth_sch_publications_checked": checked_sch_pub,
        "truth_scopus_publications_checked": checked_scopus,
        "truth_repositum_publications_checked": checked_repositum,
        "publications_with_issues": len(issues),
        "issue_rate_pct": round((len(issues) / max(1, checked_total)) * 100.0, 4),
        "issues_by_type": dict(issue_counter),
        "truth_gaps": dict(truth_gap_counter),
        "sch_publication_truth_entries": len(org_sch_pub_truth_counts),
        "sch_publication_truth_conflict_keys": len(org_sch_pub_conflict_keys),
        "scopus_truth_entries": len(scopus_truth_counts),
        "scopus_truth_conflict_keys": len(scopus_conflict_keys),
        "repositum_truth_entries": len(repositum_truth_counts),
        "issues_csv": str(out_issues_csv),
    }
    if out_summary_json is not None:
        ensure_dir(out_summary_json.parent)
        with open(out_summary_json, "w") as f:
            json.dump(summary, f, indent=2)

    log(
        "Golden authorship validation: "
        f"{summary['publications_with_issues']}/{summary['publications_checked_against_truth']} publications flagged"
    )
    return summary


def resolve_conflicting_org_person_ids(osch, out_summary_json=None):
    """Split conflicting duplicate org_sch person IDs and remap person-based relationships."""
    people_key = "015_person_nodes.csv"
    if people_key not in osch or osch[people_key].empty:
        summary = {
            "status": "skipped",
            "reason": "missing_or_empty_person_nodes",
            "conflicting_ids": 0,
            "remapped_rows": {},
            "authored_resolution_methods": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        return summary

    people_df = osch[people_key].copy()
    if "id" not in people_df.columns:
        summary = {
            "status": "skipped",
            "reason": "person_nodes_missing_id",
            "conflicting_ids": 0,
            "remapped_rows": {},
            "authored_resolution_methods": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        return summary

    def _ascii_fold(raw):
        s = norm_str(raw)
        if not s:
            return ""
        return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))

    def _surname_key(raw):
        s = norm_str(_ascii_fold(raw)).lower().replace("ẞ", "ss").replace("ß", "ss")
        for ch in ".,;:":
            s = s.replace(ch, "")
        return " ".join(s.split())

    def _surname_match(a, b):
        if not a or not b:
            return False
        if a == b:
            return True
        if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
            return True
        return False

    def _has_tuwien_hint(row):
        if norm_str(row.get("tiss_id", "")):
            return True
        emails = extract_emails(row.get("emails", ""))
        return any(e.endswith(INSTITUTION_EMAIL_DOMAIN) for e in emails)

    people_df["__id_raw"] = people_df["id"].apply(norm_str)
    non_empty_people = people_df[people_df["__id_raw"] != ""].copy()

    conflict_ids = []
    row_new_id = {}
    candidates_by_old = {}
    preferred_new_by_old = {}

    for old_id, grp in non_empty_people.groupby("__id_raw", sort=False):
        if len(grp) < 2:
            continue

        signatures = set()
        for row in grp.to_dict(orient="records"):
            name_sig = norm_name(row.get("first_name", ""), row.get("last_name", ""), row.get("name", ""))
            signatures.add((
                name_sig,
                norm_orcid(row.get("orcid", "")),
                norm_str(row.get("scopus_id", "")),
                norm_str(row.get("tiss_id", "")),
                tuple(extract_emails(row.get("emails", ""))),
            ))
        if len(signatures) < 2:
            continue

        conflict_ids.append(old_id)
        used_new_ids = set()
        candidates = []

        for pos, (idx, row) in enumerate(grp.iterrows(), start=1):
            tiss_id = norm_str(row.get("tiss_id", ""))
            scopus_id = norm_str(row.get("scopus_id", ""))
            orcid = norm_orcid(row.get("orcid", ""))
            surname = _surname_key(row.get("last_name", ""))
            if not surname:
                full = norm_str(row.get("name", ""))
                surname = _surname_key(full.split(",")[0] if "," in full else (full.split()[-1] if full else ""))

            if tiss_id:
                suffix = f"tiss_{tiss_id}"
            elif scopus_id:
                suffix = f"scopus_{scopus_id}"
            elif orcid:
                suffix = f"orcid_{orcid}"
            elif surname:
                suffix = f"name_{surname.replace(' ', '_')}"
            else:
                suffix = f"dup_{pos}"

            new_id = f"{old_id}__{suffix}"
            dedupe_seq = 2
            while new_id in used_new_ids:
                new_id = f"{old_id}__{suffix}_{dedupe_seq}"
                dedupe_seq += 1
            used_new_ids.add(new_id)
            row_new_id[idx] = new_id

            candidate = {
                "new_id": new_id,
                "tiss_id": tiss_id,
                "scopus_id": scopus_id,
                "orcid_norm": orcid,
                "surname_key": surname,
                "has_tuwien_hint": _has_tuwien_hint(row),
            }
            candidates.append(candidate)

        candidates = sorted(
            candidates,
            key=lambda c: (
                0 if c["has_tuwien_hint"] else 1,
                0 if c["tiss_id"] else 1,
                0 if c["orcid_norm"] else 1,
                c["new_id"],
            ),
        )
        candidates_by_old[old_id] = candidates
        preferred_new_by_old[old_id] = candidates[0]["new_id"]

    if not conflict_ids:
        summary = {
            "status": "ok",
            "conflicting_ids": 0,
            "remapped_rows": {},
            "authored_resolution_methods": {},
        }
        if out_summary_json is not None:
            ensure_dir(out_summary_json.parent)
            with open(out_summary_json, "w") as f:
                json.dump(summary, f, indent=2)
        return summary

    conflict_set = set(conflict_ids)
    conflict_mask = people_df["__id_raw"].isin(conflict_set)
    people_df.loc[conflict_mask, "id"] = people_df.loc[conflict_mask].index.map(row_new_id.get)
    people_df = people_df.drop(columns=["__id_raw"])
    osch[people_key] = people_df

    pub_hints = defaultdict(lambda: {"scopus_ids": set(), "surnames": set()})
    pub_key = "014_publication_nodes.csv"
    if pub_key in osch and not osch[pub_key].empty and "id" in osch[pub_key].columns:
        for row in osch[pub_key].to_dict(orient="records"):
            pub_id = norm_str(row.get("id", ""))
            if not pub_id:
                continue
            person_field = norm_str(row.get("person", ""))
            if not person_field:
                continue
            for token in [p.strip() for p in person_field.split(";") if p.strip()]:
                cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", token).strip()
                if cleaned:
                    if "," in cleaned:
                        surname = cleaned.split(",", 1)[0]
                    else:
                        parts = cleaned.split()
                        surname = parts[-1] if parts else cleaned
                    key = _surname_key(surname)
                    if key:
                        pub_hints[pub_id]["surnames"].add(key)
                m = re.search(r"\((\d{6,})\)\s*$", token)
                if m:
                    pub_hints[pub_id]["scopus_ids"].add(norm_str(m.group(1)))

    remapped_counts = {}
    authored_method_counts = Counter()
    simple_old_to_new = {k: preferred_new_by_old[k] for k in conflict_ids}

    def _remap_simple_person_id(raw_id):
        sid = norm_str(raw_id)
        return simple_old_to_new.get(sid, sid)

    # Person -> Publication (AUTHORED)
    authored_key = "107_person_publication_relationships.csv"
    if authored_key in osch and not osch[authored_key].empty and "start_id" in osch[authored_key].columns:
        df = osch[authored_key].copy()
        df["start_id"] = df["start_id"].apply(norm_str)
        if "end_id" in df.columns:
            df["end_id"] = df["end_id"].apply(norm_str)
        mask = df["start_id"].isin(conflict_set)

        def _pick_candidate(old_id, pub_id):
            candidates = candidates_by_old.get(old_id, [])
            if not candidates:
                authored_method_counts["missing_candidate"] += 1
                return old_id
            hint = pub_hints.get(norm_str(pub_id), {"scopus_ids": set(), "surnames": set()})

            scopus_hits = [
                c for c in candidates
                if c.get("scopus_id") and c["scopus_id"] in hint["scopus_ids"]
            ]
            if len(scopus_hits) == 1:
                authored_method_counts["scopus_exact"] += 1
                return scopus_hits[0]["new_id"]

            surname_hits = [
                c for c in candidates
                if c.get("surname_key") and any(
                    _surname_match(c["surname_key"], s) for s in hint["surnames"]
                )
            ]
            if len(surname_hits) == 1:
                authored_method_counts["surname_match"] += 1
                return surname_hits[0]["new_id"]

            if len(scopus_hits) > 1:
                authored_method_counts["ambiguous_scopus_hits"] += 1
            elif len(surname_hits) > 1:
                authored_method_counts["ambiguous_surname_hits"] += 1

            fallback = preferred_new_by_old.get(old_id, candidates[0]["new_id"])
            authored_method_counts["fallback_preferred"] += 1
            return fallback

        if mask.any():
            df.loc[mask, "start_id"] = df.loc[mask, ["start_id", "end_id"]].apply(
                lambda r: _pick_candidate(r["start_id"], r["end_id"]),
                axis=1,
            )
            remapped_counts[authored_key] = int(mask.sum())
        osch[authored_key] = df

    # Person -> Affiliation
    aff_key = "108_person_affiliation_relationships.csv"
    if aff_key in osch and not osch[aff_key].empty and "start_id" in osch[aff_key].columns:
        df = osch[aff_key].copy()
        df["start_id"] = df["start_id"].apply(norm_str)
        mask = df["start_id"].isin(conflict_set)
        if mask.any():
            df.loc[mask, "start_id"] = df.loc[mask, "start_id"].apply(_remap_simple_person_id)
            remapped_counts[aff_key] = int(mask.sum())
        osch[aff_key] = df

    # Person -> Keyword
    rp_key = "120_research_profile_relationships.csv"
    if rp_key in osch and not osch[rp_key].empty and "start_id" in osch[rp_key].columns:
        df = osch[rp_key].copy()
        df["start_id"] = df["start_id"].apply(norm_str)
        mask = df["start_id"].isin(conflict_set)
        if mask.any():
            df.loc[mask, "start_id"] = df.loc[mask, "start_id"].apply(_remap_simple_person_id)
            remapped_counts[rp_key] = int(mask.sum())
        osch[rp_key] = df

    # Person -> Function (start_id points to person raw id)
    pf_key = "111_person_function_relationships.csv"
    if pf_key in osch and not osch[pf_key].empty and "start_id" in osch[pf_key].columns:
        df = osch[pf_key].copy()
        df["start_id"] = df["start_id"].apply(norm_str)
        mask = df["start_id"].isin(conflict_set)
        if mask.any():
            df.loc[mask, "start_id"] = df.loc[mask, "start_id"].apply(_remap_simple_person_id)
            remapped_counts[pf_key] = int(mask.sum())
        osch[pf_key] = df

    summary = {
        "status": "ok",
        "conflicting_ids": len(conflict_ids),
        "conflict_ids": sorted(conflict_ids),
        "remapped_rows": remapped_counts,
        "authored_resolution_methods": dict(authored_method_counts),
    }
    if out_summary_json is not None:
        ensure_dir(out_summary_json.parent)
        with open(out_summary_json, "w") as f:
            json.dump(summary, f, indent=2)

    log(
        "Resolved conflicting org_sch person IDs: "
        f"{summary['conflicting_ids']} IDs, remapped rows={sum(remapped_counts.values())}"
    )
    return summary


# ==========================================================================
# Main Funneling Logic
# ==========================================================================

def funnel(strategy, out_suffix):
    overall_start = time.time()
    out_root = OUT_ROOT_BASE / f"common_{out_suffix}"

    if not RAW_ROOT.exists():
        raise FileNotFoundError(f"RAW_ROOT not found: {RAW_ROOT}")

    nodes_dir = out_root / "nodes"
    rels_dir = out_root / "relationships"
    manual_dir = out_root / "manual_review"
    logs_dir = out_root / "logs"

    ensure_dir(nodes_dir)
    ensure_dir(rels_dir)
    ensure_dir(manual_dir)
    ensure_dir(logs_dir)

    # Remove stale exports from previous runs so rel/node inventories stay consistent.
    for stale in nodes_dir.glob("*_nodes.csv"):
        stale.unlink()
    for stale in rels_dir.glob("*_relationships.csv"):
        stale.unlink()

    id_registry = IDRegistry()

    node_file_idx = {}
    rel_file_idx = {}

    def node_path(label):
        if label not in node_file_idx:
            node_file_idx[label] = len(node_file_idx)
        return nodes_dir / f"{node_file_idx[label]:03d}_{label}_nodes.csv"

    def rel_path(rel_label):
        if rel_label not in rel_file_idx:
            rel_file_idx[rel_label] = 100 + len(rel_file_idx)
        return rels_dir / f"{rel_file_idx[rel_label]:03d}_{rel_label.lower()}_relationships.csv"

    log("=" * 80)
    log(f"SCOPE Knowledge Graph Funneling - {strategy.name} Strategy")
    log("=" * 80)
    log(f"Strategy: {strategy.description}")
    log(f"Input:  {RAW_ROOT}")
    log(f"Output: {out_root}")
    log("")

    pp, rt, osch, prof = load_all_domains()

    org_person_resolution = resolve_conflicting_org_person_ids(
        osch,
        out_summary_json=logs_dir / "org_person_id_conflict_resolution.json",
    )

    repo_root = Path(__file__).resolve().parents[1]

    def _load_scopus_keywords_and_pubids():
        scopus_paths = [
            repo_root / "data" / "papers" / "scopus" / "Publ_2018-2025_scopus.csv",
            repo_root / "data" / "csv_data" / "Publ_2018-2025_scopus.csv",
        ]
        path = next((p for p in scopus_paths if p.exists()), None)
        if path is None:
            return {}, pd.DataFrame(), "", {}, set()

        try:
            df = pd.read_csv(path, dtype=str, keep_default_na=False)
        except Exception as exc:
            log(f"  Warning: failed to load scopus file {path}: {exc}")
            return {}, pd.DataFrame(), "", {}, set()

        col_map = {
            "doi": "DOI",
            "pubid": "PubID Scopus",
            "kw_author": "Keyword Original (Author keywords from the website)",
            "kw_index": "Keyword indexed (Indexed keywords from the website)",
        }
        missing_cols = [v for v in col_map.values() if v not in df.columns]
        if missing_cols:
            log(f"  Warning: scopus file missing columns: {missing_cols}")

        pubid_map = {}
        if col_map["doi"] in df.columns and col_map["pubid"] in df.columns:
            for doi, pid in df[[col_map["doi"], col_map["pubid"]]].itertuples(index=False, name=None):
                d = norm_str(doi)
                p = norm_str(pid)
                if d and p and d not in pubid_map:
                    pubid_map[d] = p

        def _split_keywords(raw):
            s = norm_str(raw)
            if not s:
                return []
            if ";" in s:
                parts = re.split(r";\s*", s)
            else:
                parts = re.split(r",\s*", s)
            return [p.strip() for p in parts if p.strip()]

        kw_rows = []
        authored_count_sets = defaultdict(set)
        if col_map["doi"] in df.columns:
            for _, row in df.iterrows():
                doi = norm_str(row.get(col_map["doi"], ""))
                if not doi:
                    continue

                pubid = norm_str(row.get(col_map["pubid"], "")) if col_map["pubid"] in df.columns else ""
                if pubid:
                    author_count = 0
                    if "PersID Scopus" in df.columns:
                        ids = [norm_str(x) for x in re.split(r";\s*", norm_str(row.get("PersID Scopus", ""))) if norm_str(x)]
                        if ids:
                            author_count = len(set(ids))
                    if author_count == 0 and "Person" in df.columns:
                        names = [x.strip() for x in norm_str(row.get("Person", "")).split(";") if x.strip()]
                        if names:
                            author_count = len(names)
                    if author_count > 0:
                        authored_count_sets[pubid].add(int(author_count))

                kws = []
                if col_map["kw_author"] in df.columns:
                    kws.extend(_split_keywords(row.get(col_map["kw_author"], "")))
                if col_map["kw_index"] in df.columns:
                    kws.extend(_split_keywords(row.get(col_map["kw_index"], "")))
                for kw in kws:
                    kid = " ".join(norm_str(kw).split()).lower()
                    if kid:
                        kw_rows.append({"start_id": doi, "end_id": kid, "type": "HAS_KEYWORD"})

        kw_df = pd.DataFrame(kw_rows).drop_duplicates() if kw_rows else pd.DataFrame()
        scopus_conflicts = {k for k, vals in authored_count_sets.items() if len(vals) > 1}
        scopus_authored_truth = {
            k: next(iter(vals))
            for k, vals in authored_count_sets.items()
            if len(vals) == 1
        }

        authored_truth_candidates = [
            repo_root / "data" / "papers" / "scopus" / "out" / "121_authored_relationships.csv",
            repo_root / "data" / "papers" / "scopus" / "121_authored_relationships.csv",
            repo_root / "data" / "csv_data" / "121_authored_relationships_scopus.csv",
            repo_root / "merging" / "data" / "raw" / "scopus" / "121_authored_relationships.csv",
        ]
        authored_truth_path = next((p for p in authored_truth_candidates if p.exists()), None)
        if authored_truth_path is not None:
            try:
                rel_df = pd.read_csv(authored_truth_path, dtype=str, keep_default_na=False)
                if "start_id" in rel_df.columns and "end_id" in rel_df.columns:
                    rel_df["start_id"] = rel_df["start_id"].apply(norm_str)
                    rel_df["end_id"] = rel_df["end_id"].apply(norm_str)
                    rel_df = rel_df[(rel_df["start_id"] != "") & (rel_df["end_id"] != "")]
                    rel_df = rel_df.drop_duplicates(subset=["start_id", "end_id"])
                    authored_counts = rel_df.groupby("end_id")["start_id"].nunique().to_dict()
                    if authored_counts:
                        scopus_authored_truth = {k: int(v) for k, v in authored_counts.items()}
                        scopus_conflicts = set()
                        log(f"  Using Scopus authored truth from relationships file: {authored_truth_path}")
            except Exception as exc:
                log(f"  Warning: failed to load Scopus authored relationships truth file {authored_truth_path}: {exc}")

        return pubid_map, kw_df, str(path), scopus_authored_truth, scopus_conflicts

    (
        scopus_pubid_map,
        scopus_kw_rels,
        scopus_kw_source_file,
        scopus_authored_truth,
        scopus_authored_conflicts,
    ) = _load_scopus_keywords_and_pubids()

    def _load_org_sch_publication_truth_counts():
        rel_df = osch.get("107_person_publication_relationships.csv", pd.DataFrame())
        if (
            rel_df is not None
            and not rel_df.empty
            and "start_id" in rel_df.columns
            and "end_id" in rel_df.columns
        ):
            tmp = rel_df[["start_id", "end_id"]].copy()
            tmp["start_id"] = tmp["start_id"].apply(norm_str)
            tmp["end_id"] = tmp["end_id"].apply(norm_str)
            tmp = tmp[(tmp["start_id"] != "") & (tmp["end_id"] != "")]
            tmp = tmp.drop_duplicates(subset=["start_id", "end_id"])
            counts = tmp.groupby("end_id")["start_id"].nunique().to_dict()
            return {k: int(v) for k, v in counts.items()}, set()

        # Fallback only: publication.person string token counts.
        df = osch.get("014_publication_nodes.csv", pd.DataFrame())
        if df is None or df.empty or "id" not in df.columns:
            return {}, set()

        counts_by_id = defaultdict(set)
        tmp = df.copy()
        tmp["id"] = tmp["id"].apply(norm_str)
        if "person" not in tmp.columns:
            return {}, set()

        for pub_id, person_raw in tmp[["id", "person"]].itertuples(index=False, name=None):
            pid = norm_str(pub_id)
            if not pid:
                continue
            person_s = norm_str(person_raw)
            if not person_s:
                continue
            author_tokens = [x.strip() for x in person_s.split(";") if x.strip()]
            if author_tokens:
                counts_by_id[pid].add(len(author_tokens))

        conflict_keys = {k for k, vals in counts_by_id.items() if len(vals) > 1}
        truth_counts = {k: int(next(iter(vals))) for k, vals in counts_by_id.items() if len(vals) == 1}
        return truth_counts, conflict_keys

    org_sch_pub_truth_counts, org_sch_pub_truth_conflicts = _load_org_sch_publication_truth_counts()

    def _has_tuwien_email(raw):
        return any(e.endswith(INSTITUTION_EMAIL_DOMAIN) for e in extract_emails(raw))

    def _prof_person_source_id_from_name(raw_name):
        name = " ".join(norm_str(raw_name).split())
        name_key = norm_name("", "", name)
        if not name_key:
            return ""
        return stable_uid("prof_person", name_key)

    def _build_professorship_persons(prof_inputs):
        if not prof_inputs:
            return pd.DataFrame()

        name_candidates = ["name", "person", "full_name", "full name", "professor", "candidate"]
        first_candidates = ["first_name", "firstname", "first name", "vorname"]
        last_candidates = ["last_name", "lastname", "last name", "nachname", "surname", "family_name"]

        def _pick_column(df, candidates):
            lower_map = {norm_str(c).lower(): c for c in df.columns}
            for cand in candidates:
                if cand in lower_map:
                    return lower_map[cand]
            return None

        rows = []
        seen_names = set()

        for source_file, raw_df in prof_inputs.items():
            if raw_df is None or raw_df.empty:
                continue
            df = make_unique_columns(raw_df.copy())
            name_col = _pick_column(df, name_candidates)
            first_col = _pick_column(df, first_candidates)
            last_col = _pick_column(df, last_candidates)
            if name_col is None and first_col is None and last_col is None:
                log(
                    f"  Warning: skipping professorship input '{source_file}' "
                    f"(missing one of: name/person/full_name or first_name+last_name columns)"
                )
                continue

            for _, row in df.iterrows():
                if name_col is not None:
                    raw_name = norm_str(row.get(name_col, ""))
                else:
                    first_name = norm_str(row.get(first_col, "")) if first_col is not None else ""
                    last_name = norm_str(row.get(last_col, "")) if last_col is not None else ""
                    raw_name = f"{first_name} {last_name}".strip()

                name = " ".join(raw_name.split())
                name_key = norm_name("", "", name)
                if not name_key:
                    continue
                if name_key in seen_names:
                    continue
                seen_names.add(name_key)

                rows.append(
                    {
                        "id": _prof_person_source_id_from_name(name),
                        "name": name,
                        "tiss_id": "",
                        "orcid": "",
                        "emails": "",
                        "has_tuwien_aff": "True",
                        "source_file": source_file,
                    }
                )

        if not rows:
            log("  Warning: professorship inputs found, but no valid person names were extracted")
            return pd.DataFrame()
        out = pd.DataFrame(rows)
        log(f"Loaded professorship persons: {len(out)} unique names")
        return out

    person_dfs = []
    if "002_Person_nodes.csv" in pp:
        pp_persons = pp["002_Person_nodes.csv"].copy()
        if "emails" in pp_persons.columns:
            pp_persons["has_tuwien_aff"] = pp_persons["emails"].map(_has_tuwien_email).astype(str)
        else:
            pp_persons["has_tuwien_aff"] = "False"
        person_dfs.append(("projects_patents", pp_persons))
    if "029_Person_nodes.csv" in rt:
        rt_persons = rt["029_Person_nodes.csv"].copy()
        if "emails" in rt_persons.columns:
            rt_persons["has_tuwien_aff"] = rt_persons["emails"].map(_has_tuwien_email).astype(str)
        else:
            rt_persons["has_tuwien_aff"] = "False"
        person_dfs.append(("repositum", rt_persons))
    if "015_person_nodes.csv" in osch:
        org_persons = osch["015_person_nodes.csv"].copy()
        if "108_person_affiliation_relationships.csv" in osch:
            aff_rels = osch["108_person_affiliation_relationships.csv"]
            if not aff_rels.empty and "start_id" in aff_rels.columns and "end_id" in aff_rels.columns:
                aff_map = (
                    aff_rels[["start_id", "end_id"]]
                    .dropna()
                    .astype(str)
                    .groupby("start_id")["end_id"]
                    .apply(lambda xs: ";".join(sorted(set(x for x in xs if str(x).strip() != ""))))
                    .to_dict()
                )
                org_persons["affiliation_ids"] = org_persons["id"].astype(str).map(lambda x: aff_map.get(x, ""))
            else:
                org_persons["affiliation_ids"] = ""
        else:
            org_persons["affiliation_ids"] = ""
        # Precompute TU Wien + descendants for safer merges
        tuwien_root = ROOT_AFFILIATION_ID
        tuwien_aff_ids = {tuwien_root}
        if "109_affiliation_parent_relationships.csv" in osch:
            parent_rels = osch["109_affiliation_parent_relationships.csv"]
            if not parent_rels.empty and "start_id" in parent_rels.columns and "end_id" in parent_rels.columns:
                graph = {}
                for s, e in parent_rels[["start_id", "end_id"]].dropna().astype(str).itertuples(index=False, name=None):
                    graph.setdefault(s, set()).add(e)
                stack = [tuwien_root]
                seen = set(tuwien_aff_ids)
                while stack:
                    cur = stack.pop()
                    for child in graph.get(cur, set()):
                        if child not in seen:
                            seen.add(child)
                            tuwien_aff_ids.add(child)
                            stack.append(child)
        def _has_tuwien_aff_ids(val):
            s = norm_str(val)
            if not s:
                return False
            for part in s.split(";"):
                if part.strip() in tuwien_aff_ids:
                    return True
            return False
        has_tuwien_aff = org_persons["affiliation_ids"].map(_has_tuwien_aff_ids)
        if "emails" in org_persons.columns:
            has_tuwien_email = org_persons["emails"].map(_has_tuwien_email)
        else:
            has_tuwien_email = False
        org_persons["has_tuwien_aff"] = (has_tuwien_aff | has_tuwien_email).astype(str)
        person_dfs.append(("org_sch", org_persons))
    prof_persons = _build_professorship_persons(prof)
    if not prof_persons.empty:
        person_dfs.append(("professorships", prof_persons))

    unified_persons, person_int_id_map, person_metrics = unify_persons(
        person_dfs,
        out_manual_review=manual_dir / "person_merge_candidates.csv",
        strategy=strategy,
        id_registry=id_registry,
    )

    cols = unified_persons.columns.tolist()
    if "id" in cols:
        cols.remove("id")
        cols = ["id"] + cols
    unified_persons = unified_persons[cols]

    write_csv(unified_persons, node_path("Person"))
    log("")

    metrics = person_metrics
    metrics.org_person_id_resolution = org_person_resolution
    metrics.node_counts["Person"] = len(unified_persons)
    metrics.sources_processed = len(pp) + len(rt) + len(osch) + len(prof)

    log("=" * 80)
    log("Exporting other node types...")
    log("=" * 80)

    node_start = time.time()
    node_int_maps = {"Person": person_int_id_map}
    collected_nodes = defaultdict(list)
    publication_doi_to_int_id = {}
    aqp_nodes = pd.DataFrame()
    aqp_fak_by_id = {}
    faculty_idnum_int_map = {}

    def _norm_doi(value):
        return norm_str(value).lower()

    def collect_node(label, source, df, id_col="id"):
        d, int_map = add_uid_and_int_id_to_nodes(df, label, source, id_registry, source_id_col=id_col)
        if label == "Publication" and "doi" in d.columns:
            # Keep only DOI-backed publications.
            d["doi"] = d["doi"].apply(_norm_doi)
            before = len(d)
            d = d[d["doi"] != ""].copy()
            dropped = before - len(d)
            if dropped > 0:
                log(f"  Filtered Publication ({source}): dropped {dropped} rows without DOI")

            # Rebuild source-id map after filtering.
            int_map = {}
            for _, row in d.iterrows():
                int_map[(source, norm_str(row.get("source_id", "")))] = int(row["id"])

            # Merge publications globally by DOI when DOI is present.
            remap_int_ids = {}
            for _, row in d.iterrows():
                int_id = int(row["id"])
                doi_key = _norm_doi(row.get("doi", ""))
                if not doi_key:
                    continue
                existing_id = publication_doi_to_int_id.get(doi_key)
                if existing_id is None:
                    publication_doi_to_int_id[doi_key] = int_id
                    continue
                if existing_id != int_id:
                    remap_int_ids[int_id] = existing_id

            if remap_int_ids:
                d["id"] = d["id"].apply(lambda x: remap_int_ids.get(int(x), int(x)))
                int_map = {k: remap_int_ids.get(v, v) for k, v in int_map.items()}

        node_int_maps.setdefault(label, {}).update(int_map)
        if label == "Keyword":
            d = d.drop(columns=["source", "source_id"], errors="ignore")
        collected_nodes[label].append(d)
        log(f"  Collected {label} ({source}): {len(d)} nodes")
        return d, int_map

    def export_collected_nodes():
        for label, dfs in collected_nodes.items():
            if not dfs:
                continue
            combined = pd.concat(dfs, ignore_index=True)
            if label == "Publication":
                combined["id"] = combined["id"].apply(lambda x: int(norm_str(x)) if norm_str(x) else x)

                meta = {}
                for pub_id, grp in combined.groupby("id", sort=False):
                    source_pubids_by_source = defaultdict(set)
                    source_pubids_all = set()
                    sources = set()
                    dois = set()
                    titles = set()
                    years = set()

                    for row in grp.to_dict(orient="records"):
                        src = norm_str(row.get("source", ""))
                        sid = norm_str(row.get("source_id", ""))
                        doi = _norm_doi(row.get("doi", ""))
                        title = norm_str(row.get("title", ""))
                        year = norm_str(row.get("year", ""))

                        if src:
                            sources.add(src)
                        if sid:
                            source_pubids_all.add(sid)
                            if src:
                                source_pubids_by_source[src].add(sid)
                        if doi:
                            dois.add(doi)
                        if title:
                            titles.add(title)
                        if year:
                            years.add(year)

                    revise = any(len(ids) > 1 for ids in source_pubids_by_source.values()) and bool(dois)
                    merged_by_doi = bool(dois) and len(source_pubids_all) > 1
                    source_pubids_by_source_s = {
                        src: sorted(ids) for src, ids in sorted(source_pubids_by_source.items())
                    }
                    meta[pub_id] = {
                        "to_revise": "True" if revise else "False",
                        "merged_by_doi": "True" if merged_by_doi else "False",
                        "sources_merged": ";".join(sorted(sources)),
                        "source_pubids": json.dumps(sorted(source_pubids_all), ensure_ascii=False),
                        "source_pubids_by_source": json.dumps(source_pubids_by_source_s, ensure_ascii=False),
                        "doi_values": json.dumps(sorted(dois), ensure_ascii=False),
                        "title_values": json.dumps(sorted(titles), ensure_ascii=False),
                        "year_values": json.dumps(sorted(years), ensure_ascii=False),
                    }

                combined["to_revise"] = combined["id"].map(lambda x: meta.get(x, {}).get("to_revise", "False"))
                combined["merged_by_doi"] = combined["id"].map(lambda x: meta.get(x, {}).get("merged_by_doi", "False"))
                combined["sources_merged"] = combined["id"].map(lambda x: meta.get(x, {}).get("sources_merged", ""))
                combined["source_pubids"] = combined["id"].map(lambda x: meta.get(x, {}).get("source_pubids", "[]"))
                combined["source_pubids_by_source"] = combined["id"].map(
                    lambda x: meta.get(x, {}).get("source_pubids_by_source", "{}")
                )
                combined["doi_values"] = combined["id"].map(lambda x: meta.get(x, {}).get("doi_values", "[]"))
                combined["title_values"] = combined["id"].map(lambda x: meta.get(x, {}).get("title_values", "[]"))
                combined["year_values"] = combined["id"].map(lambda x: meta.get(x, {}).get("year_values", "[]"))

            cols = combined.columns.tolist()
            if "id" in cols:
                cols.remove("id")
                cols = ["id"] + cols
            combined = combined[cols]
            write_csv(combined, node_path(label))
            if label == "Publication":
                unique_nodes = int(combined["id"].nunique())
                metrics.node_counts[label] = unique_nodes
                log(
                    f"  Exported {label}: {len(combined)} rows, {unique_nodes} unique nodes "
                    f"(from {len(dfs)} source(s))"
                )
            else:
                metrics.node_counts[label] = len(combined)
                log(f"  Exported {label}: {len(combined)} nodes (from {len(dfs)} source(s))")

    if "003_Project_nodes.csv" in pp:
        prj = pp["003_Project_nodes.csv"].copy()
        if prj.empty:
            log("  Skipping Project nodes (projects_patents): empty input file")
        else:
            if "uuid" not in prj.columns and "id" in prj.columns:
                prj["uuid"] = prj["id"].astype(str)

            if "project_id" in prj.columns:
                project_id_col = "project_id"
            elif "tiss_id" in prj.columns:
                project_id_col = "tiss_id"
            elif "id" in prj.columns:
                project_id_col = "id"
            elif "uuid" in prj.columns:
                project_id_col = "uuid"
            else:
                raise KeyError(f"Project nodes missing id columns; columns={list(prj.columns)}")

            collect_node("Project", "projects_patents", prj, id_col=project_id_col)

    if "001_Patent_nodes.csv" in pp:
        collect_node("Patent", "projects_patents", pp["001_Patent_nodes.csv"])

    all_keywords = []
    keyword_files = defaultdict(set)

    def _add_keyword_file(kw_id, file_val):
        kid = norm_str(kw_id)
        if not kid:
            return
        fval = norm_str(file_val)
        if fval:
            keyword_files[kid].add(fval)

    if "000_Keyword_nodes.csv" in pp:
        kw = pp["000_Keyword_nodes.csv"].copy()
        kw["id"] = kw["id"].apply(lambda x: " ".join(norm_str(x).split()).lower())
        if "file" in kw.columns:
            for kid, fval in kw[["id", "file"]].itertuples(index=False, name=None):
                _add_keyword_file(kid, fval)

        if "102_project_has_keyword_relationships.csv" in pp:
            rel_kw = pp["102_project_has_keyword_relationships.csv"].copy()
            if "end_id" in rel_kw.columns:
                extra = (
                    rel_kw["end_id"]
                    .apply(lambda x: " ".join(norm_str(x).split()).lower())
                    .dropna()
                )
                extra = extra[extra != ""].drop_duplicates()
                extra_kw_df = pd.DataFrame({"id": extra})
                kw = pd.concat([kw, extra_kw_df], ignore_index=True).drop_duplicates(subset=["id"])
                if "file" in rel_kw.columns:
                    for kid, fval in rel_kw[["end_id", "file"]].itertuples(index=False, name=None):
                        _add_keyword_file(" ".join(norm_str(kid).split()).lower(), fval)

        all_keywords.append(kw[["id"]].copy())

    if "030_Keyword_nodes.csv" in rt:
        kw = rt["030_Keyword_nodes.csv"].copy()
        kw["id"] = kw["id"].apply(lambda x: " ".join(norm_str(x).split()).lower())

        if "122_publication_has_keyword_relationships.csv" in rt:
            rel_kw = rt["122_publication_has_keyword_relationships.csv"].copy()
            if "end_id" in rel_kw.columns:
                extra = (
                    rel_kw["end_id"]
                    .apply(lambda x: " ".join(norm_str(x).split()).lower())
                    .dropna()
                )
                extra = extra[extra != ""].drop_duplicates()
                extra_kw_df = pd.DataFrame({"id": extra})
                kw = pd.concat([kw, extra_kw_df], ignore_index=True).drop_duplicates(subset=["id"])
                if "file" in rel_kw.columns:
                    for kid, fval in rel_kw[["end_id", "file"]].itertuples(index=False, name=None):
                        _add_keyword_file(" ".join(norm_str(kid).split()).lower(), fval)

        all_keywords.append(kw[["id"]].copy())

    if "120_research_profile_relationships.csv" in osch:
        rel_kw = osch["120_research_profile_relationships.csv"].copy()
        if "end_id" in rel_kw.columns:
            extra = (
                rel_kw["end_id"]
                .apply(lambda x: " ".join(norm_str(x).split()).lower())
                .dropna()
            )
            extra = extra[extra != ""].drop_duplicates()
            extra_kw_df = pd.DataFrame({"id": extra})
            all_keywords.append(extra_kw_df)

    if not scopus_kw_rels.empty:
        extra = scopus_kw_rels["end_id"].dropna()
        extra = extra[extra != ""].drop_duplicates()
        extra_kw_df = pd.DataFrame({"id": extra})
        all_keywords.append(extra_kw_df)
        if scopus_kw_source_file:
            for kid in extra.tolist():
                _add_keyword_file(kid, scopus_kw_source_file)

    if all_keywords:
        unified_kw = pd.concat(all_keywords, ignore_index=True).drop_duplicates(subset=["id"])
        unified_kw = unified_kw[unified_kw["id"] != ""]
        unified_kw["keyword"] = unified_kw["id"]
        if keyword_files:
            unified_kw["file"] = unified_kw["id"].map(
                lambda k: "; ".join(sorted(keyword_files.get(k, set())))
            )
        collect_node("Keyword", "unified", unified_kw)

    if "031_Publication_nodes.csv" in rt:
        pub = rt["031_Publication_nodes.csv"].copy()
        if pub.empty or "id" not in pub.columns:
            log("  Skipping Publication nodes (repositum): empty input file or missing 'id' column")
        else:
            pub["id"] = pub["id"].apply(norm_str)
            if "doi" not in pub.columns:
                pub["doi"] = pub["id"]
            else:
                pub["doi"] = pub["doi"].apply(norm_str)
                missing_doi = pub["doi"] == ""
                pub.loc[missing_doi, "doi"] = pub.loc[missing_doi, "id"]
            collect_node("Publication", "repositum", pub, id_col="id")

    org_node_files = {
        "000_centraldivision_nodes.csv": "CentralDivision",
        "001_deanery_nodes.csv": "Deanery",
        "002_faculty_nodes.csv": "Faculty",
        "003_group_nodes.csv": "Group",
        "004_institute_nodes.csv": "Institute",
        "005_otherinstitution_nodes.csv": "OtherInstitution",
        "006_rectorate_nodes.csv": "Rectorate",
        "007_researchgroup_nodes.csv": "ResearchGroup",
        "008_researchunit_nodes.csv": "ResearchUnit",
        "009_seniorgovbody_nodes.csv": "SeniorGovBody",
        "010_servicedepartment_nodes.csv": "ServiceDepartment",
        "011_servicegroup_nodes.csv": "ServiceGroup",
        "012_serviceunit_nodes.csv": "ServiceUnit",
        "013_specialbody_nodes.csv": "SpecialBody",
    }

    for fname, label in org_node_files.items():
        if fname in osch and not osch[fname].empty and "id" in osch[fname].columns:
            collect_node(label, "org_sch", osch[fname])

    if "014_publication_nodes.csv" in osch and not osch["014_publication_nodes.csv"].empty:
        pub = osch["014_publication_nodes.csv"].copy()
        if scopus_pubid_map:
            if "doi" in pub.columns:
                pub["pubid_scopus"] = pub["doi"].apply(lambda x: scopus_pubid_map.get(norm_str(x), ""))
            elif "id" in pub.columns:
                pub["pubid_scopus"] = pub["id"].apply(lambda x: scopus_pubid_map.get(norm_str(x), ""))
        pub_nodes, _ = collect_node("Publication", "org_sch", pub, id_col="id")
        if "doi" in pub_nodes.columns:
            for _, row in pub_nodes.iterrows():
                doi = norm_str(row.get("doi", ""))
                if doi:
                    node_int_maps.setdefault("Publication", {})[("org_sch", doi)] = int(row["id"])

    if "016_affiliation_nodes.csv" in osch and not osch["016_affiliation_nodes.csv"].empty:
        collect_node("Affiliation", "org_sch", osch["016_affiliation_nodes.csv"])

    if "017_country_nodes.csv" in osch and not osch["017_country_nodes.csv"].empty:
        collect_node("Country", "org_sch", osch["017_country_nodes.csv"])

    if "018_function_nodes.csv" in osch and not osch["018_function_nodes.csv"].empty:
        collect_node("Function", "org_sch", osch["018_function_nodes.csv"])

    if "002_faculty_nodes.csv" in osch and not osch["002_faculty_nodes.csv"].empty:
        fac = osch["002_faculty_nodes.csv"]
        if "id" in fac.columns and "id_number" in fac.columns:
            fac_id_map = node_int_maps.get("Faculty", {})
            for sid, id_number in fac[["id", "id_number"]].dropna().itertuples(index=False, name=None):
                sid_s = norm_str(sid)
                idnum_s = norm_str(id_number).upper()
                if not sid_s or not idnum_s:
                    continue
                int_id = fac_id_map.get(("org_sch", sid_s))
                if int_id is not None:
                    faculty_idnum_int_map[("org_sch", idnum_s)] = int_id

    if "AcademicQualificationProfile_nodes.csv" in prof:
        aqp = prof["AcademicQualificationProfile_nodes.csv"].copy()
        if not aqp.empty and "id" in aqp.columns:
            aqp["id"] = aqp["id"].apply(norm_str)
            aqp = aqp[aqp["id"] != ""].copy()
            if "FAK_code" not in aqp.columns:
                aqp["FAK_code"] = ""
            aqp["FAK_code"] = aqp["FAK_code"].apply(lambda x: norm_str(x).upper())
            aqp_nodes, _ = collect_node("AcademicQualificationProfile", "professorships", aqp, id_col="id")
            if not aqp_nodes.empty and "source_id" in aqp_nodes.columns and "FAK_code" in aqp_nodes.columns:
                for aqp_id, fak_code in aqp_nodes[["source_id", "FAK_code"]].itertuples(index=False, name=None):
                    sid = norm_str(aqp_id)
                    code = norm_str(fak_code).upper()
                    if sid and code:
                        aqp_fak_by_id[sid] = code
        else:
            log("  Warning: AcademicQualificationProfile_nodes.csv is empty or missing 'id' column")

    log("\nWriting collected nodes to files...")
    export_collected_nodes()

    metrics.node_export_time = time.time() - node_start
    log(f"\nNode export completed in {metrics.node_export_time:.2f}s")
    log("")

    log("=" * 80)
    log("Exporting relationships...")
    log("=" * 80)

    rel_start = time.time()

    def load_node_if_exists(label):
        p = node_path(label)
        return load_csv(p) if p.exists() else pd.DataFrame()

    project_nodes = load_node_if_exists("Project")
    patent_nodes = load_node_if_exists("Patent")
    publication_nodes = load_node_if_exists("Publication")

    collected_rels = defaultdict(list)
    org_unit_labels = list(org_node_files.values())
    org_unit_map = {}
    for label in org_unit_labels:
        org_unit_map.update(node_int_maps.get(label, {}))

    def collect_rel(
        rel_label,
        source,
        df,
        start_kind,
        end_kind,
        start_source,
        end_source,
        start_map,
        end_map,
        add_time_from=None,
        allow_any_source=True,
    ):
        mapped = map_relationship_endpoints_int(
            df,
            start_source,
            end_source,
            start_map,
            end_map,
            allow_any_source=allow_any_source,
        )

        if mapped.empty:
            log(f"  {rel_label} ({source}): 0 relationships (all endpoints unmapped)")
            return

        mapped = make_unique_columns(mapped)

        mapped["rel_type"] = rel_label
        mapped["source"] = source

        mapped["uid"] = mapped.apply(
            lambda r: stable_uid("rel", rel_label, str(r["start_id"]), str(r["end_id"]), source),
            axis=1
        )

        if add_time_from is not None:
            node_df, sy, ey = add_time_from
            if node_df is not None and not node_df.empty and "id" in node_df.columns:
                cols = ["id"]
                if sy in node_df.columns:
                    cols.append(sy)
                if ey in node_df.columns:
                    cols.append(ey)

                node_years = node_df[cols].copy().rename(columns={"id": "end_id"})

                node_years["end_id"] = pd.to_numeric(node_years["end_id"], errors="coerce")
                node_years = node_years.dropna(subset=["end_id"])
                node_years["end_id"] = node_years["end_id"].astype(int)

                mapped = mapped.merge(node_years, on="end_id", how="left")

                if sy in mapped.columns:
                    mapped = mapped.rename(columns={sy: "rel_start_year"})
                else:
                    mapped["rel_start_year"] = ""

                if ey in mapped.columns:
                    mapped = mapped.rename(columns={ey: "rel_end_year"})
                else:
                    mapped["rel_end_year"] = ""
            else:
                mapped["rel_start_year"] = ""
                mapped["rel_end_year"] = ""
        else:
            mapped["rel_start_year"] = ""
            mapped["rel_end_year"] = ""

        mapped = make_unique_columns(mapped)

        mapped["start_source"] = start_source
        mapped["end_source"] = end_source
        mapped["start_kind"] = start_kind
        mapped["end_kind"] = end_kind

        collected_rels[rel_label].append(mapped)
        log(f"  Collected {rel_label} ({source}): {len(mapped)} relationships")

    def export_collected_rels():
        for rel_label, dfs in collected_rels.items():
            if not dfs:
                continue
            combined = pd.concat(dfs, ignore_index=True)
            if rel_label == "ROLE" and "function_tiss_id" in combined.columns:
                combined["__has_function_tiss_id"] = combined["function_tiss_id"].apply(
                    lambda v: 1 if norm_str(v) else 0
                )
                combined = combined.sort_values("__has_function_tiss_id", ascending=False, kind="stable")
            dedupe_cols = [
                c for c in ["start_id", "end_id", "rel_type", "start_kind", "end_kind"]
                if c in combined.columns
            ]
            if dedupe_cols:
                before = len(combined)
                combined = combined.drop_duplicates(subset=dedupe_cols, keep="first")
                removed = before - len(combined)
                if removed:
                    log(f"  Deduplicated {removed} rows for {rel_label}")
            if "__has_function_tiss_id" in combined.columns:
                combined = combined.drop(columns=["__has_function_tiss_id"])
            cols = combined.columns.tolist()
            priority_cols = ["start_id", "end_id"]
            for c in priority_cols:
                if c in cols:
                    cols.remove(c)
            cols = priority_cols + cols
            combined = combined[cols]
            write_csv(combined, rel_path(rel_label))
            metrics.rel_counts[rel_label] = len(combined)
            log(f"  Exported {rel_label}: {len(combined)} relationships (from {len(dfs)} source(s))")

    if "100_invented_relationships.csv" in pp:
        collect_rel(
            "INVENTED", "projects_patents", pp["100_invented_relationships.csv"],
            "Person", "Patent", "projects_patents", "projects_patents",
            node_int_maps.get("Person", {}), node_int_maps.get("Patent", {}),
            (patent_nodes, "year_application", "year_patented") if not patent_nodes.empty else None
        )

    if "101_participated_in_relationships.csv" in pp:
        collect_rel(
            "PARTICIPATED_IN", "projects_patents", pp["101_participated_in_relationships.csv"],
            "Person", "Project", "projects_patents", "projects_patents",
            node_int_maps.get("Person", {}), node_int_maps.get("Project", {}),
            (project_nodes, "start_year", "end_year") if not project_nodes.empty else None
        )

    if "102_project_has_keyword_relationships.csv" in pp:
        df = pp["102_project_has_keyword_relationships.csv"].copy()
        df["end_id"] = df["end_id"].apply(lambda x: " ".join(norm_str(x).split()).lower())
        collect_rel(
            "PROJECT_HAS_KEYWORD", "projects_patents", df,
            "Project", "Keyword", "projects_patents", "unified",
            node_int_maps.get("Project", {}), node_int_maps.get("Keyword", {}),
            None
        )

    if "121_authored_relationships.csv" in rt:
        time_tuple = None
        if not publication_nodes.empty and "year" in publication_nodes.columns:
            time_tuple = (publication_nodes, "year", "year")

        collect_rel(
            "AUTHORED", "repositum", rt["121_authored_relationships.csv"],
            "Person", "Publication", "repositum", "repositum",
            node_int_maps.get("Person", {}), node_int_maps.get("Publication", {}),
            time_tuple,
            allow_any_source=False
        )

    if "122_publication_has_keyword_relationships.csv" in rt:
        df = rt["122_publication_has_keyword_relationships.csv"].copy()
        df["start_id"] = df["start_id"].apply(norm_str)
        df["end_id"] = df["end_id"].apply(lambda x: " ".join(norm_str(x).split()).lower())

        collect_rel(
            "PUBLICATION_HAS_KEYWORD", "repositum", df,
            "Publication", "Keyword", "repositum", "unified",
            node_int_maps.get("Publication", {}), node_int_maps.get("Keyword", {}),
            None,
            allow_any_source=False
        )

    if not scopus_kw_rels.empty:
        df = scopus_kw_rels.copy()
        if scopus_kw_source_file:
            df["file"] = scopus_kw_source_file
        collect_rel(
            "PUBLICATION_HAS_KEYWORD", "org_sch", df,
            "Publication", "Keyword", "org_sch", "unified",
            node_int_maps.get("Publication", {}), node_int_maps.get("Keyword", {}),
            None
        )

    if "107_person_publication_relationships.csv" in osch:
        df = osch["107_person_publication_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            collect_rel(
                "AUTHORED", "org_sch", df,
                "Person", "Publication", "org_sch", "org_sch",
                node_int_maps.get("Person", {}), node_int_maps.get("Publication", {}),
                None,
                allow_any_source=False
            )

    if "108_person_affiliation_relationships.csv" in osch:
        df = osch["108_person_affiliation_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            collect_rel(
                "AFFILIATED_WITH", "org_sch", df,
                "Person", "Affiliation", "org_sch", "org_sch",
                node_int_maps.get("Person", {}), node_int_maps.get("Affiliation", {}),
                None
            )

    if "109_affiliation_parent_relationships.csv" in osch:
        df = osch["109_affiliation_parent_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            collect_rel(
                "PARENT_OF", "org_sch", df,
                "Affiliation", "Affiliation", "org_sch", "org_sch",
                node_int_maps.get("Affiliation", {}), node_int_maps.get("Affiliation", {}),
                None
            )

    if "110_affiliation_located_relationships.csv" in osch:
        df = osch["110_affiliation_located_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            collect_rel(
                "LOCATED_IN", "org_sch", df,
                "Affiliation", "Country", "org_sch", "org_sch",
                node_int_maps.get("Affiliation", {}), node_int_maps.get("Country", {}),
                None
            )

    if "111_person_function_relationships.csv" in osch:
        df = osch["111_person_function_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            df_role = df.copy()
            df_role["start_id"], df_role["end_id"] = df_role["end_id"], df_role["start_id"]
            if "type" in df_role.columns:
                df_role["type"] = "ROLE"
            if "function_tiss_id" not in df_role.columns:
                # Keep the function-level identifier as relationship metadata when available.
                df_role["function_tiss_id"] = df_role["id"].apply(norm_str) if "id" in df_role.columns else ""
            else:
                df_role["function_tiss_id"] = df_role["function_tiss_id"].apply(norm_str)
                if "id" in df_role.columns:
                    missing_ftid = df_role["function_tiss_id"] == ""
                    if missing_ftid.any():
                        df_role.loc[missing_ftid, "function_tiss_id"] = df_role.loc[missing_ftid, "id"].apply(norm_str)
            collect_rel(
                "ROLE", "org_sch", df_role,
                "Function", "Person", "org_sch", "org_sch",
                node_int_maps.get("Function", {}), node_int_maps.get("Person", {}),
                None
            )

    if "112_delegation_relationships.csv" in osch:
        df = osch["112_delegation_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            if "type" in df.columns:
                df = df.copy()
                df["type"] = "DELEGATION"
            collect_rel(
                "DELEGATION", "org_sch", df,
                "TUWienOrgUnit", "Function", "org_sch", "org_sch",
                org_unit_map, node_int_maps.get("Function", {}),
                None
            )
    elif "018_function_nodes.csv" in osch:
        log("  112_delegation_relationships.csv missing - deriving DELEGATION from function org_code mapping")
        func = osch["018_function_nodes.csv"].copy()
        if "id" in func.columns and "org_code" in func.columns:
            func = func[["id", "org_code"]].dropna()
            for fname, label in org_node_files.items():
                if fname not in osch:
                    continue
                units = osch[fname]
                if units.empty or "id" not in units.columns or "id_number" not in units.columns:
                    continue
                merged = (
                    units[["id", "id_number"]]
                    .dropna()
                    .astype(str)
                    .merge(func.astype(str), left_on="id_number", right_on="org_code", how="inner")
                )
                if merged.empty:
                    continue
                df = merged.rename(columns={"id_x": "start_id", "id_y": "end_id"})[["start_id", "end_id"]]
                df["type"] = "DELEGATION"
                collect_rel(
                    "DELEGATION", "org_sch", df,
                    label, "Function", "org_sch", "org_sch",
                    node_int_maps.get(label, {}), node_int_maps.get("Function", {}),
                    None
                )

    if "120_research_profile_relationships.csv" in osch:
        df = osch["120_research_profile_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            df = df.copy()
            df["end_id"] = df["end_id"].apply(lambda x: " ".join(norm_str(x).split()).lower())
            if "type" in df.columns:
                df["type"] = "RESEARCH_PROFILE"
            collect_rel(
                "RESEARCH_PROFILE", "org_sch", df,
                "Person", "Keyword", "org_sch", "unified",
                node_int_maps.get("Person", {}), node_int_maps.get("Keyword", {}),
                None
            )
    else:
        log("  Warning: 120_research_profile_relationships.csv missing - RESEARCH_PROFILE relationships not exported")

    if "Person_AcademicQualificationProfile_relationships.csv" in prof:
        df = prof["Person_AcademicQualificationProfile_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            df = df.copy()
            df["person_name_raw"] = df["start_id"].apply(norm_str)
            df["start_id"] = df["start_id"].apply(_prof_person_source_id_from_name)
            df["end_id"] = df["end_id"].apply(norm_str)
            collect_rel(
                "HAS_ACADEMIC_PROFILE", "professorships", df,
                "Person", "AcademicQualificationProfile", "professorships", "professorships",
                node_int_maps.get("Person", {}), node_int_maps.get("AcademicQualificationProfile", {}),
                None,
                allow_any_source=False
            )
        else:
            log("  Warning: Person_AcademicQualificationProfile_relationships.csv missing start_id/end_id columns")

    if "AcademicQualificationProfile_TuWienOrgUnit_relationships.csv" in prof:
        df = prof["AcademicQualificationProfile_TuWienOrgUnit_relationships.csv"]
        if not df.empty and "start_id" in df.columns and "end_id" in df.columns:
            df = df.copy()
            df["start_id"] = df["start_id"].apply(norm_str)
            df["orgunit_raw_id"] = df["end_id"].apply(norm_str)
            if aqp_fak_by_id:
                df["end_id"] = df["start_id"].map(lambda sid: norm_str(aqp_fak_by_id.get(norm_str(sid), "")).upper())
            else:
                df["end_id"] = ""
            missing_fak = df["end_id"] == ""
            if missing_fak.any():
                df.loc[missing_fak, "end_id"] = df.loc[missing_fak, "orgunit_raw_id"]
            df["end_id"] = df["end_id"].apply(
                lambda x: norm_str(x).upper() if norm_str(x).upper().startswith("E") else norm_str(x)
            )
            collect_rel(
                "BELONGS_TO", "professorships", df,
                "AcademicQualificationProfile", "Faculty", "professorships", "org_sch",
                node_int_maps.get("AcademicQualificationProfile", {}), faculty_idnum_int_map,
                None,
                allow_any_source=False
            )
        else:
            log("  Warning: AcademicQualificationProfile_TuWienOrgUnit_relationships.csv missing start_id/end_id columns")

    org_structure_rels = [
        ("100_organization_relationships.csv", "ORGANIZATION"),
        ("101_branch_relationships.csv", "BRANCH"),
        ("102_component_relationships.csv", "COMPONENT"),
        ("103_deanery_relationships.csv", "DEANERY"),
        ("104_research_relationships.csv", "RESEARCH"),
        ("105_support_relationships.csv", "SUPPORT"),
        ("106_support_branch_relationships.csv", "SUPPORT_BRANCH"),
    ]

    for fname, default_rel_label in org_structure_rels:
        if fname not in osch:
            continue
        df = osch[fname]
        if df.empty or "start_id" not in df.columns or "end_id" not in df.columns:
            continue
        if "source_type" not in df.columns or "target_type" not in df.columns:
            log(f"  Warning: {fname} missing source_type/target_type columns, skipping")
            continue

        grouped = df.groupby(["source_type", "target_type"], dropna=False)

        for (src_type, tgt_type), group_df in grouped:
            src_type_str = norm_str(src_type)
            tgt_type_str = norm_str(tgt_type)

            if not src_type_str or not tgt_type_str:
                log(f"  Warning: Skipping group with empty source_type or target_type in {fname}")
                continue

            start_label = org_label_from_type(src_type_str)
            end_label = org_label_from_type(tgt_type_str)

            if "type" in group_df.columns and not group_df["type"].isna().iloc[0]:
                rel_label = norm_str(group_df["type"].iloc[0]).upper()
            else:
                rel_label = default_rel_label

            start_map = node_int_maps.get(start_label, {})
            end_map = node_int_maps.get(end_label, {})

            if not start_map:
                log(f"  Warning: No node map found for start label '{start_label}' in {fname}")
            if not end_map:
                log(f"  Warning: No node map found for end label '{end_label}' in {fname}")

            collect_rel(
                rel_label, "org_sch", group_df.copy(),
                start_label, end_label, "org_sch", "org_sch",
                start_map, end_map,
                None
            )

    if "105_support_relationships.csv" in osch:
        df = osch["105_support_relationships.csv"]
        if not df.empty and "source_type" in df.columns and "target_type" in df.columns:
            extra = df[
                (df["source_type"] == "servicedepartment") &
                (df["target_type"] == "serviceunit")
            ].copy()
            if not extra.empty:
                if "type" in extra.columns:
                    extra["type"] = "BRANCH"
                collect_rel(
                    "BRANCH", "org_sch", extra,
                    "ServiceDepartment", "ServiceUnit", "org_sch", "org_sch",
                    node_int_maps.get("ServiceDepartment", {}), node_int_maps.get("ServiceUnit", {}),
                    None
                )

    log("\nWriting collected relationships to files...")
    export_collected_rels()

    authored_rel_df = pd.DataFrame()
    if "AUTHORED" in rel_file_idx:
        authored_path = rel_path("AUTHORED")
        if authored_path.exists():
            authored_rel_df = load_csv(authored_path)

    authorship_summary = validate_authorship_against_golden_truth(
        publication_nodes,
        authored_rel_df,
        rt.get("121_authored_relationships.csv", pd.DataFrame()),
        org_sch_pub_truth_counts,
        org_sch_pub_truth_conflicts,
        scopus_authored_truth,
        scopus_authored_conflicts,
        logs_dir / "authorship_validation_issues.csv",
        logs_dir / "authorship_validation_summary.json",
    )
    metrics.authorship_validation = authorship_summary

    metrics.rel_export_time = time.time() - rel_start
    log(f"\nRelationship export completed in {metrics.rel_export_time:.2f}s")
    log("")

    metrics.total_time = time.time() - overall_start
    metrics.nodes_with_provenance = sum(metrics.node_counts.values())
    metrics.rels_with_provenance = sum(metrics.rel_counts.values())

    log("=" * 80)
    log(f"FUNNELING COMPLETE - {strategy.name} Strategy")
    log("=" * 80)
    log(f"Total time: {metrics.total_time:.2f}s")
    log(f"Nodes exported: {metrics.nodes_with_provenance} across {len(metrics.node_counts)} types")
    log(f"Relationships exported: {metrics.rels_with_provenance} across {len(metrics.rel_counts)} types")
    log("=" * 80)

    metrics_file = logs_dir / f"funnel_metrics_{out_suffix}.json"
    with open(metrics_file, "w") as f:
        json.dump(metrics.to_dict(), f, indent=2)
    log(f"Metrics saved: {metrics_file}")

    return metrics
