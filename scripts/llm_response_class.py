#!/usr/bin/env python3
"""
Four-way classification of external-LLM responses.

The original parser returned [] for ANY output it could not parse, so a
truncated, degenerate generation ("Hannes P. H. H. H. ...") and a provider
HTTP 429 were both counted as "zero answers", and zero answers were then read
as abstention.  Those are three different events:

    answered         a valid JSON array with at least one usable item
    explicit_empty   a valid, empty JSON array: the model abstained
    malformed        no valid JSON array could be recovered (truncated at the
                     token limit, degenerate repetition, prose, broken JSON),
                     or an array with no usable items
    transport_error  no response at all (HTTP error, rate limit, timeout)

Only ``explicit_empty`` is a refusal.  ``malformed`` is a generation failure
and ``transport_error`` is an infrastructure failure; neither says anything
about what the model knows.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

ANSWERED = "answered"
EXPLICIT_EMPTY = "explicit_empty"
MALFORMED = "malformed"
TRANSPORT_ERROR = "transport_error"
CLASSES = (ANSWERED, EXPLICIT_EMPTY, MALFORMED, TRANSPORT_ERROR)

_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
# Six or more repetitions of the same 1-4 character token separated by
# spaces/periods: "H. H. H. H. H. H." -- the degenerate loop observed when a
# model runs into max_tokens.
_DEGENERATE = re.compile(r"(\b\w{1,4}\.?\s+)\1{5,}")


def _usable_items(data: List[Any], template: str) -> int:
    if template == "expert_finding":
        return sum(1 for x in data if isinstance(x, str) and x.strip())
    if template == "latent_collab":
        n = 0
        for item in data:
            if isinstance(item, list) and len(item) >= 2:
                n += 1
            elif isinstance(item, str) and "," in item:
                n += 1
        return n
    return sum(1 for x in data if isinstance(x, list) and len(x) >= 2)


def _try_array(text: str) -> Optional[List[Any]]:
    """Return a parsed JSON array if one can be recovered, else None.

    Tries the whole (fence-stripped) text first, then the span from the LAST
    '[' that yields a valid array closing at the final ']' (so "prose ... []"
    is recognised), then the outermost first-'['..last-']' span.
    """
    s = _FENCE.sub("", text.strip()).strip()
    try:
        data = json.loads(s)
        return data if isinstance(data, list) else None
    except (json.JSONDecodeError, ValueError):
        pass
    end = s.rfind("]")
    if end == -1:
        return None
    start = s.find("[")
    if start == -1 or start > end:
        return None
    try:
        data = json.loads(s[start:end + 1])
        if isinstance(data, list):
            return data
    except (json.JSONDecodeError, ValueError):
        pass
    # trailing "[]" after prose
    tail = s[: end + 1]
    j = tail.rfind("[")
    if j != -1:
        try:
            data = json.loads(tail[j:])
            if isinstance(data, list):
                return data
        except (json.JSONDecodeError, ValueError):
            pass
    return None


def classify_llm_response(raw: Optional[str], template: str,
                          error: Optional[str] = None) -> Dict[str, Any]:
    """Classify one response.  ``error`` is set when no response was received."""
    if error is not None:
        return {"class": TRANSPORT_ERROR, "subtype": _error_subtype(error), "items": 0}
    text = raw or ""
    data = _try_array(text)
    if data is None:
        if not text.strip():
            sub = "empty_text"
        elif _DEGENERATE.search(text):
            sub = "degenerate_repetition"
        elif "[" in text and "]" not in text[text.find("["):]:
            sub = "truncated"
        elif "[" not in text:
            sub = "prose_no_array"
        else:
            sub = "invalid_json"
        return {"class": MALFORMED, "subtype": sub, "items": 0}
    if len(data) == 0:
        return {"class": EXPLICIT_EMPTY, "subtype": None, "items": 0}
    n = _usable_items(data, template)
    if n == 0:
        return {"class": MALFORMED, "subtype": "no_usable_items", "items": 0}
    return {"class": ANSWERED, "subtype": None, "items": n}


def _error_subtype(error: str) -> str:
    e = str(error)
    if "429" in e:
        return "http_429"
    m = re.search(r"Error code: (\d{3})", e)
    if m:
        return f"http_{m.group(1)}"
    if "timed out" in e.lower() or "timeout" in e.lower():
        return "timeout"
    return "other"
