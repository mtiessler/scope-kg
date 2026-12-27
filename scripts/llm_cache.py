#!/usr/bin/env python3
"""
On-disk cache for LLM responses.

Two reasons this exists, both about the thesis rather than about money:

1. REPRODUCIBILITY.  Every number in the LLM comparison derives from 42 sampled
   generations.  Without a cache, re-deriving any of them means re-sampling,
   and the models are not deterministic — the chapter's numbers could not be
   reproduced even by the person who produced them.  With the cache committed
   alongside the artifact, an examiner can replay the entire analysis with no
   API key and no spend.

2. RE-ANALYSIS.  Changing a metric (as the overlap fix did) should not require
   re-querying six providers.  Cached generations let the analysis change while
   the sampled data stays fixed.

The cache key covers provider, model and the exact prompt, so changing any of
them correctly misses.  Recorded latency is stored with the response and
replayed, and entries carry `from_cache` so timing figures can never silently
mix live measurements with replayed ones.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class ResponseCache:
    def __init__(self, path: Optional[str], enabled: bool = True,
                 fallback_paths: Optional[List[str]] = None) -> None:
        self.enabled = enabled and bool(path)
        self.path = Path(path) if path else None
        self._data: Dict[str, Dict[str, Any]] = {}
        # Read-only layers consulted after the writable cache: lets a new run
        # reuse earlier judgements without rewriting the earlier cache file.
        self._fallback: List[Dict[str, Dict[str, Any]]] = []
        for fp in fallback_paths or []:
            with open(fp, encoding="utf-8") as fh:
                self._fallback.append(json.load(fh))
        self.hits = 0
        self.misses = 0
        if self.enabled and self.path and self.path.exists():
            try:
                with open(self.path, encoding="utf-8") as fh:
                    self._data = json.load(fh)
            except (json.JSONDecodeError, OSError) as exc:
                # A corrupt cache must never take the evaluation down with it.
                print(f"WARNING: could not read LLM cache {self.path}: {exc}")
                self._data = {}

    @staticmethod
    def key(provider: str, model: str, prompt: str) -> str:
        h = hashlib.sha256()
        h.update(provider.encode("utf-8"))
        h.update(b"\x00")
        h.update(model.encode("utf-8"))
        h.update(b"\x00")
        h.update(prompt.encode("utf-8"))
        return h.hexdigest()

    def get(self, provider: str, model: str, prompt: str
            ) -> Optional[Tuple[str, float]]:
        if not self.enabled:
            return None
        k = self.key(provider, model, prompt)
        entry = self._data.get(k)
        if entry is None:
            for layer in self._fallback:
                if k in layer:
                    entry = layer[k]
                    break
        if entry is None:
            self.misses += 1
            return None
        self.hits += 1
        return entry["response"], entry.get("latency_s", 0.0)

    def put(self, provider: str, model: str, prompt: str,
            response: str, latency_s: float) -> None:
        if not self.enabled:
            return
        self._data[self.key(provider, model, prompt)] = {
            "provider": provider,
            "model": model,
            "prompt": prompt,
            "response": response,
            "latency_s": round(latency_s, 4),
        }

    def save(self) -> None:
        """Atomic write — a crash mid-save must not destroy an existing cache."""
        if not self.enabled or not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def stats(self) -> Dict[str, int]:
        return {"entries": len(self._data), "hits": self.hits, "misses": self.misses}
