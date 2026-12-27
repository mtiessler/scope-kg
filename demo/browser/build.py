#!/usr/bin/env python3
"""Build the browser demo: the real interface and query code as static files.

    pip install -r requirements-demo.txt && (cd frontend && npm ci)
    python demo/browser/build.py --out docs/demo

The result needs no server-side code. Serve it with any static host, for
example GitHub Pages, or try it with:  python -m http.server -d docs
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "demo")]
PYODIDE = "314.0.8"
RUNTIME = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
NOTE = ('<p id="demo-loading" role="status" style="position:fixed;left:50%;bottom:20px;transform:translateX(-50%);margin:0;padding:12px 18px;border-radius:6px;'
        'background:#0b3f61;color:#fff;font:500 15px/1.4 system-ui,sans-serif;z-index:50;width:max-content;max-width:90vw">Starting the demo in your browser. The first visit loads up to 15 MB.</p>')


def app_zip(merged: Path, target: Path) -> None:
    files = {f"{p}/{f.name}": f for p in ("api", "reasoning") for f in (ROOT / p).glob("*.py") if f.name != "main.py"}
    files |= {f"demo/{n}": ROOT / "demo" / n for n in ("run.py", "memory_graph.py", "generate_university.py")}
    files |= {f"stubs/{f.name}": f for f in (HERE / "stubs").glob("*.py")}
    files["browser_api.py"] = HERE / "browser_api.py"
    files |= {f"data/{d}/{f.name}": f for d in ("nodes", "relationships") for f in (merged / d).glob("*.csv")}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))  # fixed date: the same input gives the same file
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, files[name].read_bytes())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "demo")
    args = ap.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "VITE_INSTITUTION": "Example University"}
    with tempfile.TemporaryDirectory() as tmp:
        import run as demo
        app_zip(demo.build(Path(tmp) / "data"), out / "app.zip")
        subprocess.run(["npx", "vite", "build", "--base", "./", "--outDir", f"{tmp}/site"], cwd=ROOT / "frontend", env=env, check=True)
        shutil.copytree(f"{tmp}/site", out, dirs_exist_ok=True)
        subprocess.run(["npm", "pack", f"pyodide@{PYODIDE}", "--silent"], cwd=tmp, check=True)
        subprocess.run(["tar", "xzf", f"pyodide-{PYODIDE}.tgz"], cwd=tmp, check=True)
        (out / "pyodide").mkdir(exist_ok=True)
        for name in RUNTIME:
            shutil.copy(f"{tmp}/package/{name}", out / "pyodide" / name)
    for name in ("worker.mjs", "client.js"):
        shutil.copy(HERE / name, out / name)
    page = (out / "index.html").read_text(encoding="utf-8")
    page = page.replace("<title>", '<script src="./client.js"></script>\n    <title>', 1).replace("<body>", f"<body>\n    {NOTE}", 1)
    (out / "index.html").write_text(page, encoding="utf-8")
    print("built", out, f"{sum(f.stat().st_size for f in out.rglob('*') if f.is_file()) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
