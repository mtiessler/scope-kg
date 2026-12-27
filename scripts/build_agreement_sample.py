#!/usr/bin/env python3
"""
Build a blind sample for human validation of the relevance adjudicator.

WHY
---
Every precision figure in Chapter 5 rests on one adjudicator's verdicts. The
chapter states this as a limitation, but a stated limitation that is never
measured is weaker than one that is. Hand-labelling a sample and reporting
agreement converts "a model judged this" into "a model judged this, and it
agreed with the author on N of 50 cases".

DESIGN
------
The sample is BLIND: the emitted CSV carries the researcher, the topic and the
publication titles the adjudicator saw, and nothing else. The model's verdict
is withheld, kept in a separate answer key. A rater who can see the verdict is
not an independent rater.

The sample is STRATIFIED over the adjudicator's confidence, deliberately
oversampling the middle. Agreement measured only on cases the model was certain
about would be flattering and uninformative; the band between 0.3 and 0.7 is
where a disagreement would actually change a precision figure.

USAGE
-----
    python scripts/build_agreement_sample.py --adjudication <file> --out-dir <dir>
    # label the 'your_verdict' column with 1 (expert) or 0 (not expert)
    python scripts/score_agreement.py --labelled <csv> --key <key.json>

RE-JUDGING AN EXISTING SAMPLE (2026-10-11, v2 evidence)
-------------------------------------------------------
    python scripts/build_agreement_sample.py --rejudge-key <old key.json> \
        --evidence v2 --cache <jev_cache_20261011.json> --out-dir <dir>
keeps the SAME 50 items (ids, order, researcher, topic), re-judges each with
the selected judge evidence, and writes a new CSV whose evidence column shows
exactly the typed titles the judge saw, plus a key carrying the new verdict
(``model_noul``/``model_verdict``/``band``) next to the old one
(``model_noul_v1``/``model_verdict_v1``/``band_v1``).  The items were drawn by
the v1 confidence bands, so the strata are those of v1.
"""

from __future__ import annotations

import argparse, csv, json, random, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jev_judge import (DEFAULT_EVIDENCE, EVIDENCE_V1, EVIDENCE_VERSIONS,  # noqa: E402
                       TYPE_HEADINGS, TYPE_ORDER, EvidenceProvider, JevClient,
                       judge_expertise, select_evidence)

SEED = 7


def band(noul):
    if noul is None: return "n/a"
    if noul >= 0.7:  return "high"
    if noul >= 0.3:  return "middle"
    return "low"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adjudication")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--rejudge-key", default=None,
                    help="re-judge the items of an existing key instead of sampling")
    ap.add_argument("--evidence", choices=EVIDENCE_VERSIONS, default=DEFAULT_EVIDENCE)
    ap.add_argument("--cache", default=None, help="Jev cache (needed with --rejudge-key)")
    ap.add_argument("--n-high", type=int, default=15)
    ap.add_argument("--n-middle", type=int, default=20)
    ap.add_argument("--n-low", type=int, default=15)
    args = ap.parse_args(argv)
    if args.rejudge_key:
        return rejudge(args)
    if not args.adjudication:
        ap.error("--adjudication is required unless --rejudge-key is given")

    adj = json.loads(Path(args.adjudication).read_text(encoding="utf-8"))

    seen, pool = set(), []
    for q in adj["query_results"]:
        for arm, data in q["arms"].items():
            for v in data["verdicts"]:
                if not v.get("verifiable"):
                    continue
                key = (v["name"].strip().lower(), q["topic"])
                if key in seen:
                    continue
                seen.add(key)
                pool.append({"name": v["name"], "topic": q["topic"],
                             "noul": v["noul"], "band": band(v["noul"])})

    rng = random.Random(SEED)
    want = {"high": args.n_high, "middle": args.n_middle, "low": args.n_low}
    picked = []
    for b, n in want.items():
        cand = sorted([p for p in pool if p["band"] == b], key=lambda d: (d["topic"], d["name"]))
        picked.extend(cand if len(cand) <= n else rng.sample(cand, n))
    rng.shuffle(picked)   # order must not leak the band

    from api.config import Settings
    from neo4j import GraphDatabase
    st = Settings()
    driver = GraphDatabase.driver(st.neo4j_uri, auth=(st.neo4j_user, st.neo4j_password))
    print("Building evidence index ...")
    ev = EvidenceProvider(driver, st.neo4j_database, evidence=EVIDENCE_V1)

    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "agreement_sample.csv"
    key_path = out / "agreement_key.json"

    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["item_id", "topic", "researcher", "publication_titles", "your_verdict"])
        for i, p in enumerate(picked, start=1):
            titles = ev.titles_for(p["name"])[:12]
            w.writerow([i, p["topic"], p["name"], " | ".join(titles), ""])

    key_path.write_text(json.dumps(
        {"seed": SEED,
         "note": "Model verdicts withheld from the CSV so the rater is independent.",
         "items": [{"item_id": i, "topic": p["topic"], "researcher": p["name"],
                    "model_noul": p["noul"], "model_verdict": 1 if p["noul"] >= 0.5 else 0,
                    "band": p["band"]}
                   for i, p in enumerate(picked, start=1)]},
        indent=2), encoding="utf-8")

    from collections import Counter
    print("sample: %d items  %s" % (len(picked), dict(Counter(p["band"] for p in picked))))
    print("label  :", csv_path)
    print("key    :", key_path, "(do not open before labelling)")
    driver.close()
    return 0


def rejudge(args) -> int:
    import os
    from llm_cache import ResponseCache
    from api.config import Settings
    from neo4j import GraphDatabase
    old = json.loads(Path(args.rejudge_key).read_text(encoding="utf-8"))
    st = Settings()
    driver = GraphDatabase.driver(st.neo4j_uri, auth=(st.neo4j_user, st.neo4j_password))
    ev = EvidenceProvider(driver, st.neo4j_database, evidence=args.evidence)
    cache = ResponseCache(args.cache)
    client = JevClient(os.getenv("OPENROUTER_API_KEY") or "", cache=cache)
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)
    items = []
    with open(out / "agreement_sample.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["item_id", "topic", "researcher", "evidence_titles", "your_verdict"])
        for it in old["items"]:
            v = judge_expertise(client, ev, it["researcher"], it["topic"])
            raw = ev.titles_for(it["researcher"])
            if args.evidence == EVIDENCE_V1:
                shown_txt = " | ".join(raw)
            else:
                shown, _ = select_evidence(raw, ev.uids_for(it["researcher"]))
                shown_txt = " || ".join(
                    "%s: %s" % (TYPE_HEADINGS[t], " | ".join(x for k, x in shown if k == t))
                    for t in TYPE_ORDER if any(k == t for k, _ in shown))
            w.writerow([it["item_id"], it["topic"], it["researcher"], shown_txt, ""])
            noul = v.get("noul")
            items.append({"item_id": it["item_id"], "topic": it["topic"],
                          "researcher": it["researcher"], "model_noul": noul,
                          "model_verdict": (1 if noul is not None and noul >= 0.5 else 0),
                          "band": band(noul),
                          "evidence_count": v.get("evidence_count"),
                          "evidence_total": v.get("evidence_total"),
                          "model_noul_v1": it.get("model_noul"),
                          "model_verdict_v1": it.get("model_verdict"),
                          "band_v1": it.get("band")})
    cache.save()
    (out / "agreement_key.json").write_text(json.dumps(
        {"seed": old.get("seed"), "evidence_version": args.evidence,
         "rejudged_from": str(args.rejudge_key),
         "note": "Same items as the v1 key, re-judged with the selected evidence. "
                 "Model verdicts withheld from the CSV so the rater is independent.",
         "items": items}, indent=2), encoding="utf-8")
    flips = sum(1 for i in items if i["model_verdict"] != i["model_verdict_v1"])
    print("re-judged %d items, verdict flips vs v1: %d, jev calls %d, cost $%.6f"
          % (len(items), flips, client.calls, client.cost))
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
