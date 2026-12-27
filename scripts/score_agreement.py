#!/usr/bin/env python3
"""
Score human-vs-adjudicator agreement on the blind sample.

Reports raw agreement and Cohen's kappa. Kappa is the figure to cite: raw
agreement is inflated whenever one class dominates, which it does here because
most sampled researchers are genuinely relevant or genuinely not.

Disagreements are listed individually, by confidence band, so that a systematic
failure is visible rather than averaged away.
"""

from __future__ import annotations

import argparse, csv, json
from pathlib import Path


def kappa(a, b):
    n = len(a)
    if n == 0:
        return None
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pa1, pb1 = sum(a) / n, sum(b) / n
    pe = pa1 * pb1 + (1 - pa1) * (1 - pb1)
    return None if pe == 1 else (po - pe) / (1 - pe)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labelled", required=True)
    ap.add_argument("--key", required=True)
    args = ap.parse_args(argv)

    key = {i["item_id"]: i for i in json.loads(Path(args.key).read_text())["items"]}
    human, model, rows = [], [], []
    with open(args.labelled, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            v = (r.get("your_verdict") or "").strip()
            if v not in ("0", "1"):
                continue
            k = key[int(r["item_id"])]
            human.append(int(v)); model.append(k["model_verdict"]); rows.append((r, k, int(v)))

    if not rows:
        print("No labelled rows found. Fill the 'your_verdict' column with 0 or 1.")
        return 1

    n = len(rows)
    agree = sum(1 for h, m in zip(human, model) if h == m)
    kp = kappa(human, model)
    print("labelled items   : %d" % n)
    print("raw agreement    : %d/%d = %.3f" % (agree, n, agree / n))
    print("Cohen's kappa    : %s" % ("%.3f" % kp if kp is not None else "undefined"))

    from collections import defaultdict
    byband = defaultdict(lambda: [0, 0])
    for r, k, h in rows:
        byband[k["band"]][1] += 1
        if h == k["model_verdict"]:
            byband[k["band"]][0] += 1
    print("\nagreement by model-confidence band:")
    for b in ("high", "middle", "low"):
        if byband[b][1]:
            a, t = byband[b]
            print("  %-7s %2d/%-2d = %.2f" % (b, a, t, a / t))

    dis = [(r, k, h) for r, k, h in rows if h != k["model_verdict"]]
    if dis:
        print("\ndisagreements (%d):" % len(dis))
        for r, k, h in dis:
            print("  [%s] %-28s topic=%-26s model=%d (p=%.2f) human=%d"
                  % (k["band"], k["researcher"][:28], k["topic"][:26],
                     k["model_verdict"], k["model_noul"], h))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
