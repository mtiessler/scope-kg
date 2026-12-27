#!/usr/bin/env python3
"""Capture the Chapter 4 frontend screenshots for the latent-collaboration example.

Requires the API on :8000 and the Vite dev server on :3000
(``start_api.sh`` and ``start_frontend.sh``). Uses headless Chromium via
Playwright. Writes PNG files into the given output directory:

  02_frontend_query.png        query form, retrieval panel and ranked answers
  03_frontend_derivation.png   first answer: why, key evidence, then the
                               technical audit trail (rule + base facts) expanded
  04_frontend_paths.png        graph paths of the first answer (negative constraint
                               is shown under “Conditions and caveats” in 03)

Selectors follow the v2 UI (frontend/REDESIGN.md). The viewport is 1440px
wide so the evidence panel sits next to the answer list; captures are
viewport-sized because the query form and evidence panel are sticky.

Usage:
    python scripts/capture_frontend_screenshots.py --out <dir>
"""

from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

TOPIC = "machine learning"
UNIT = "Faculty of Informatics"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--url", default="http://localhost:3000/")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=2)
        page.goto(args.url, wait_until="networkidle")

        # Fill the form the way a user would: question type, topic, unit from the combobox.
        page.get_by_role("radio", name="Latent collaboration").check()
        page.locator("#topic").fill(TOPIC)
        page.get_by_role("combobox").fill(UNIT)
        page.get_by_role("option", name=UNIT).first.click()
        page.get_by_role("button", name="Find Collaborations", exact=True).click()
        page.locator("button[data-row]").first.wait_for(timeout=120_000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(out / "02_frontend_query.png"))

        evidence = page.get_by_role("complementary", name="Evidence for the selected answer")
        evidence.get_by_text("Technical audit trail").click()
        evidence.get_by_text("Technical audit trail").evaluate("e => e.scrollIntoView({block: 'start'})")
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / "03_frontend_derivation.png"))

        evidence.get_by_role("heading", name="Graph paths").first.evaluate("e => e.scrollIntoView({block: 'start'})")
        page.wait_for_timeout(300)
        page.screenshot(path=str(out / "04_frontend_paths.png"))
        browser.close()
    print(f"wrote screenshots to {out}")


if __name__ == "__main__":
    main()
