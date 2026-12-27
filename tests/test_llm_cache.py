"""
Tests for the LLM response cache.

The cache underwrites the reproducibility claim: an examiner should be able to
replay the whole LLM comparison with no API key.  A cache that silently misses
would quietly re-spend and re-sample; one that silently over-hits would serve a
stale answer for a changed prompt.  Both are pinned here.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from llm_cache import ResponseCache  # noqa: E402


@pytest.fixture
def cache_path(tmp_path):
    return str(tmp_path / "cache.json")


def test_miss_then_hit(cache_path):
    c = ResponseCache(cache_path)
    assert c.get("openrouter", "m", "prompt") is None
    c.put("openrouter", "m", "prompt", "answer", 1.23)
    assert c.get("openrouter", "m", "prompt") == ("answer", 1.23)


def test_different_prompt_misses(cache_path):
    c = ResponseCache(cache_path)
    c.put("openrouter", "m", "prompt A", "answer", 1.0)
    assert c.get("openrouter", "m", "prompt B") is None


def test_different_model_misses(cache_path):
    """A cached answer from one model must never be served for another."""
    c = ResponseCache(cache_path)
    c.put("openrouter", "model-1", "p", "answer", 1.0)
    assert c.get("openrouter", "model-2", "p") is None


def test_different_provider_misses(cache_path):
    c = ResponseCache(cache_path)
    c.put("openrouter", "m", "p", "answer", 1.0)
    assert c.get("anthropic", "m", "p") is None


def test_survives_a_save_and_reload(cache_path):
    c = ResponseCache(cache_path)
    c.put("openrouter", "m", "p", "answer", 2.5)
    c.save()
    reloaded = ResponseCache(cache_path)
    assert reloaded.get("openrouter", "m", "p") == ("answer", 2.5)


def test_disabled_cache_never_hits(cache_path):
    c = ResponseCache(cache_path, enabled=False)
    c.put("openrouter", "m", "p", "answer", 1.0)
    assert c.get("openrouter", "m", "p") is None


def test_disabled_cache_writes_no_file(cache_path):
    c = ResponseCache(cache_path, enabled=False)
    c.put("openrouter", "m", "p", "answer", 1.0)
    c.save()
    assert not Path(cache_path).exists()


def test_corrupt_cache_does_not_raise(cache_path):
    Path(cache_path).write_text("{ this is not json", encoding="utf-8")
    c = ResponseCache(cache_path)          # must not raise
    assert c.get("openrouter", "m", "p") is None


def test_corrupt_cache_can_still_be_rewritten(cache_path):
    Path(cache_path).write_text("{ broken", encoding="utf-8")
    c = ResponseCache(cache_path)
    c.put("openrouter", "m", "p", "answer", 1.0)
    c.save()
    assert ResponseCache(cache_path).get("openrouter", "m", "p") == ("answer", 1.0)


def test_stats_track_hits_and_misses(cache_path):
    c = ResponseCache(cache_path)
    c.get("openrouter", "m", "p")           # miss
    c.put("openrouter", "m", "p", "a", 1.0)
    c.get("openrouter", "m", "p")           # hit
    s = c.stats()
    assert s["hits"] == 1 and s["misses"] == 1 and s["entries"] == 1


def test_unicode_prompts_and_responses_round_trip(cache_path):
    c = ResponseCache(cache_path)
    c.put("openrouter", "m", "Grötzner?", "Grötzner ✓", 1.0)
    c.save()
    assert ResponseCache(cache_path).get("openrouter", "m", "Grötzner?")[0] == "Grötzner ✓"


def test_saved_file_is_valid_json(cache_path):
    c = ResponseCache(cache_path)
    c.put("openrouter", "m", "p", "a", 1.0)
    c.save()
    with open(cache_path, encoding="utf-8") as fh:
        json.load(fh)   # must not raise
