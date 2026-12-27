#!/usr/bin/env python3
"""Export / import OpenSearch indices as portable files (stdlib only).

Used by export_data.sh and restore_data.sh. A snapshot repository would need
`path.repo` configured at node start-up, which the running development node
does not have; a logical export works against any node without a restart.

Per index <name> the export writes:
    <name>.index.json   settings (portable subset) + mappings
    <name>.ndjson.gz    one {"_id": ..., "_source": {...}} object per line
    <name>.count        number of exported documents

Usage:
    os_index_io.py export --url http://localhost:9200 --out DIR INDEX [INDEX...]
    os_index_io.py import --url http://opensearch:9200 --in DIR [--overwrite] INDEX [INDEX...]
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

# Index settings that are node/cluster specific and must not be re-applied.
_DROP_INDEX_SETTINGS = {
    "uuid", "version", "creation_date", "provided_name", "routing",
    "resize", "verified_before_close", "history", "blocks",
}


def _request(url: str, method: str = "GET", body: Optional[Any] = None,
             ndjson: bool = False, timeout: int = 120) -> Any:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        if ndjson:
            data = body.encode("utf-8")
            headers["Content-Type"] = "application/x-ndjson"
        else:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"{method} {url} -> HTTP {exc.code}: {detail}") from None
    return json.loads(raw) if raw else None


def _wait(url: str, attempts: int = 60) -> None:
    for _ in range(attempts):
        try:
            _request(f"{url}/_cluster/health?wait_for_status=yellow&timeout=5s", timeout=10)
            return
        except Exception:
            time.sleep(2)
    raise RuntimeError(f"OpenSearch at {url} did not become ready")


def _portable_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    index = dict(settings.get("index", {}))
    for key in _DROP_INDEX_SETTINGS:
        index.pop(key, None)
    # Single-node target: replicas would leave the index yellow forever.
    index["number_of_replicas"] = "0"
    return {"index": index}


def _scroll(url: str, index: str, batch: int) -> Iterator[Dict[str, Any]]:
    page = _request(f"{url}/{index}/_search?scroll=5m",
                    "POST", {"size": batch, "sort": ["_doc"], "query": {"match_all": {}}})
    scroll_id = page.get("_scroll_id")
    try:
        while page["hits"]["hits"]:
            for hit in page["hits"]["hits"]:
                yield {"_id": hit["_id"], "_source": hit.get("_source", {})}
            page = _request(f"{url}/_search/scroll", "POST",
                            {"scroll": "5m", "scroll_id": scroll_id})
            scroll_id = page.get("_scroll_id", scroll_id)
    finally:
        if scroll_id:
            try:
                _request(f"{url}/_search/scroll", "DELETE", {"scroll_id": [scroll_id]})
            except Exception:
                pass


def export_indices(url: str, out_dir: str, indices: List[str], batch: int) -> None:
    _wait(url)
    os.makedirs(out_dir, exist_ok=True)
    for index in indices:
        meta = _request(f"{url}/{index}")
        body = next(iter(meta.values()))
        definition = {
            "settings": _portable_settings(body.get("settings", {})),
            "mappings": body.get("mappings", {}),
        }
        with open(os.path.join(out_dir, f"{index}.index.json"), "w", encoding="utf-8") as fh:
            json.dump(definition, fh, indent=2, sort_keys=True)

        count = 0
        with gzip.open(os.path.join(out_dir, f"{index}.ndjson.gz"), "wt", encoding="utf-8") as fh:
            for doc in _scroll(url, index, batch):
                fh.write(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
                fh.write("\n")
                count += 1

        expected = _request(f"{url}/{index}/_count")["count"]
        if count != expected:
            raise RuntimeError(f"{index}: exported {count} docs but index reports {expected}")
        with open(os.path.join(out_dir, f"{index}.count"), "w", encoding="utf-8") as fh:
            fh.write(f"{count}\n")
        print(f"[os-export] {index}: {count} documents")


def _bulk(url: str, index: str, docs: List[Dict[str, Any]]) -> None:
    lines = []
    for doc in docs:
        lines.append(json.dumps({"index": {"_index": index, "_id": doc["_id"]}}))
        lines.append(json.dumps(doc["_source"], ensure_ascii=False, separators=(",", ":")))
    resp = _request(f"{url}/_bulk", "POST", "\n".join(lines) + "\n", ndjson=True, timeout=300)
    if resp.get("errors"):
        first = next(i for i in resp["items"] if "error" in next(iter(i.values())))
        raise RuntimeError(f"bulk import into {index} failed, first error: {json.dumps(first)[:500]}")


def import_indices(url: str, in_dir: str, indices: List[str], batch: int, overwrite: bool) -> None:
    _wait(url)
    for index in indices:
        with open(os.path.join(in_dir, f"{index}.index.json"), encoding="utf-8") as fh:
            definition = json.load(fh)
        with open(os.path.join(in_dir, f"{index}.count"), encoding="utf-8") as fh:
            expected = int(fh.read().strip())

        exists = True
        try:
            _request(f"{url}/{index}", "HEAD")
        except RuntimeError:
            exists = False
        if exists:
            if not overwrite:
                raise RuntimeError(f"index {index} already exists (use --overwrite)")
            _request(f"{url}/{index}", "DELETE")

        _request(f"{url}/{index}", "PUT", definition)
        buf: List[Dict[str, Any]] = []
        total = 0
        with gzip.open(os.path.join(in_dir, f"{index}.ndjson.gz"), "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                buf.append(json.loads(line))
                if len(buf) >= batch:
                    _bulk(url, index, buf)
                    total += len(buf)
                    buf = []
        if buf:
            _bulk(url, index, buf)
            total += len(buf)

        _request(f"{url}/{index}/_refresh", "POST")
        actual = _request(f"{url}/{index}/_count")["count"]
        if actual != expected:
            raise RuntimeError(f"{index}: expected {expected} docs after import, found {actual}")
        print(f"[os-import] {index}: {actual} documents")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("export", "import"):
        p = sub.add_parser(name)
        p.add_argument("--url", required=True)
        p.add_argument("--batch", type=int, default=500)
        p.add_argument("indices", nargs="+")
        if name == "export":
            p.add_argument("--out", required=True)
        else:
            p.add_argument("--in", dest="in_dir", required=True)
            p.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    url = args.url.rstrip("/")
    try:
        if args.cmd == "export":
            export_indices(url, args.out, args.indices, args.batch)
        else:
            import_indices(url, args.in_dir, args.indices, args.batch, args.overwrite)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
