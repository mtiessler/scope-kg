#!/usr/bin/env python3
"""Take the numbered screenshots of the user guide from the running demo.

    python demo/run.py --serve
    cd frontend && VITE_INSTITUTION="Example University" npm run dev
    python docs/capture_guide.py            # needs: pip install playwright

The numbers come from guide_content.py. A missing element stops the script, so
a change in the interface cannot leave a wrong legend behind.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from guide_content import SCREENS  # noqa: E402

LABEL = {"expert_finding": ("Expert finding", "Find experts"), "latent_collab": ("Latent collaboration", "Find collaborations"),
         "tech_transfer": ("Technology transfer", "Find patent links")}
WIDTH = 1300  # the evidence panel sits beside the list from 1280px

DRAW = """(marks) => {
  for (const {n, x, y, w, h} of marks) {
    const box = document.createElement('div');
    box.style.cssText = `position:absolute;left:${x-5}px;top:${y-5}px;width:${w+10}px;height:${h+10}px;border:2.5px solid #c2410c;border-radius:8px;z-index:9998;pointer-events:none;box-sizing:border-box`;
    const dot = document.createElement('div');
    dot.textContent = n;
    dot.style.cssText = `position:absolute;left:${Math.max(1, x-31)}px;top:${y + Math.min(6, (h-31)/2)}px;width:31px;height:31px;border-radius:50%;background:#c2410c;color:#fff;font:700 18px/31px 'IBM Plex Sans',sans-serif;text-align:center;z-index:9999;box-shadow:0 0 0 2.5px #fff;pointer-events:none`;
    document.body.append(box, dot);
  }
}"""


def run(url: str, out: Path, chrome: str | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"] if chrome else [])
        for s in SCREENS:
            page = browser.new_page(viewport={"width": WIDTH, "height": 3400 if s.get("expand") else s["height"]}, device_scale_factor=2, color_scheme="light", reduced_motion="reduce")
            page.goto(url, wait_until="networkidle")
            if s["setup"]:
                template, topic, unit = s["setup"]
                label, action = LABEL[template]
                page.get_by_role("radio", name=label).check()
                if topic:
                    page.locator("#topic").fill(topic)
                if unit:
                    page.get_by_role("combobox").fill(unit)
                    page.get_by_role("option", name=unit).first.click()
                page.get_by_role("button", name=action, exact=True).click()
                page.locator("button[data-row], #no-match-heading").first.wait_for()
            if s.get("expand"):
                page.get_by_text("How this was derived").click()
            page.wait_for_timeout(500)
            page.evaluate("() => { document.activeElement?.blur(); window.scrollTo(0, 0); }")
            page.mouse.move(0, 0)
            boxes = []
            for n, (locate, title, _) in enumerate(s["marks"], 1):
                target = locate(page).first
                box = target.bounding_box()
                if not box:
                    raise SystemExit(f"{s['id']}: element {n} ({title}) not found")
                boxes.append({"n": n, "x": box["x"], "y": box["y"], "w": box["width"], "h": box["height"]})
            if s.get("split"):  # a long panel becomes two images, cut at the given text
                b = page.get_by_role("complementary", name="Evidence for the selected answer").bounding_box()
                cut = page.get_by_text(s["split"]).bounding_box()["y"] - 14
                boxes[-1]["h"] = 330
                end = boxes[-1]["y"] + 340
                page.evaluate(DRAW, boxes)
                side = {"x": b["x"] - 36, "width": b["width"] + 48}
                page.screenshot(path=str(out / f"{s['id']}-1.png"), clip={**side, "y": b["y"] - 12, "height": cut - b["y"] + 12})
                page.screenshot(path=str(out / f"{s['id']}-2.png"), clip={**side, "y": cut, "height": end - cut})
            else:
                page.evaluate(DRAW, boxes)
                page.screenshot(path=str(out / f"{s['id']}.png"), clip={"x": 0, "y": 0, "width": WIDTH, "height": s.get("crop", s["height"])})
            page.close()
            print(f"{s['id']}: {len(boxes)} marks")
        browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:3000/")
    ap.add_argument("--out", type=Path, default=Path(__file__).parent / "img")
    ap.add_argument("--chrome", help="path of a Chrome binary (default: Playwright's Chromium)")
    args = ap.parse_args()
    run(args.url, args.out, args.chrome)
