"""
Response list ordering must not depend on set iteration order (PYTHONHASHSEED)
or on the order in which rows arrive. Pure logic, no services needed.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from api.pipeline import (
    QueryPipeline,
    keyword_doc_sort_key,
    retrieval_doc_sort_key,
)

ROOT = Path(__file__).resolve().parent.parent

# Four documents share one title; ids differ. Keyword counts tie as well.
DOC_IDS = ["d9", "d1", "d5", "d3", "d7", "d2", "d8", "d4", "d6"]
DOC_LABELS = {d: ("Same title" if d != "d2" else "Another title") for d in DOC_IDS}
DOC_SOURCES = {d: s for d, s in zip(DOC_IDS, ["zeta", "opensearch", "alpha", "mid", "alpha", "zeta", "mid", "beta", "beta"])}
DOC_KEYWORDS = {d: {"ml", "learning"} for d in DOC_IDS}
SEED_RANK = {d: i for i, d in enumerate(sorted(DOC_IDS))}


def _shuffled_sets(seed: int):
    rng = random.Random(seed)
    ids = DOC_IDS[:]
    rng.shuffle(ids)
    return set(ids)


def test_keyword_doc_sort_key_is_total_on_equal_titles():
    key = keyword_doc_sort_key(DOC_KEYWORDS, DOC_LABELS)
    orders = {tuple(sorted(random.Random(s).sample(DOC_IDS, len(DOC_IDS)), key=key)) for s in range(20)}
    assert len(orders) == 1
    # title first, then id
    assert list(orders)[0][0] == "d2"
    assert list(orders)[0][1:] == tuple(sorted(d for d in DOC_IDS if d != "d2"))


def test_retrieval_doc_sort_key_ties_fall_back_to_id():
    key = retrieval_doc_sort_key({})
    assert sorted(["b", "c", "a"], key=key) == ["a", "b", "c"]
    assert sorted(DOC_IDS, key=retrieval_doc_sort_key(SEED_RANK)) == sorted(DOC_IDS)


def _fact_args(facts):
    return [(f.predicate, f.args, f.source) for f in facts]


def test_keyword_supporting_facts_and_paths_independent_of_set_order():
    outs = []
    for seed in range(10):
        docs = _shuffled_sets(seed)
        facts = QueryPipeline._keyword_supporting_facts(
            "p1", docs, DOC_LABELS, DOC_SOURCES, {"p1": "Person"}, DOC_KEYWORDS
        )
        paths = QueryPipeline._supporting_paths_for_topic_people(
            ["p1"], {"p1": docs}, DOC_LABELS, {"p1": "Person"}, DOC_KEYWORDS
        )
        outs.append((_fact_args(facts), paths))
    assert all(o == outs[0] for o in outs)
    assert len(outs[0][0]) == 5


def test_topic_supporting_facts_and_paths_independent_of_set_order():
    outs = []
    for seed in range(10):
        docs = _shuffled_sets(seed)
        facts = QueryPipeline._topic_supporting_facts(
            "p1", docs, DOC_LABELS, DOC_SOURCES, {"p1": "Person"}, {}
        )
        paths = QueryPipeline._supporting_paths_for_people(
            ["p1"], {"p1": docs}, DOC_LABELS, {"p1": "Person"}, {}
        )
        outs.append((_fact_args(facts), paths))
    assert all(o == outs[0] for o in outs)


def test_provenance_order_is_fixed():
    for seed in range(10):
        docs = _shuffled_sets(seed)
        person_docs = {"p1": docs, "p2": set(reversed(sorted(docs)))}
        entries = QueryPipeline._provenance_entries(DOC_SOURCES, person_docs, ["p1", "p2"])
        assert [e["source"] for e in entries] == ["opensearch", "alpha", "beta", "mid", "zeta"]
        no_default = QueryPipeline._provenance_entries(
            DOC_SOURCES, person_docs, ["p1", "p2"], include_default_opensearch=False
        )
        assert [e["source"] for e in no_default] == ["opensearch", "alpha", "beta", "mid", "zeta"]
    only_neo = QueryPipeline._provenance_entries(
        {"a": "neo4j", "b": "reposiTUM"}, {"p": {"a", "b"}}, ["p"], include_default_opensearch=False
    )
    assert [e["source"] for e in only_neo] == ["neo4j", "reposiTUM"]


def _tt_row(pid, pat, pub, pub_label="Same", patent_label="Patent", pub_year="2010", patent_year="2015"):
    return {
        "pid": pid, "patent_id": pat, "pub_id": pub, "pub_label": pub_label,
        "patent_label": patent_label, "pub_year": pub_year, "patent_year": patent_year,
    }


def test_tech_transfer_selection_independent_of_row_order():
    rows = [
        _tt_row("p1", "pat1", f"pub{i}", pub_label="Same") for i in range(5)
    ] + [
        _tt_row("p2", "pat2", f"pub{i}", pub_label="Same", patent_label="Patent") for i in range(3)
    ] + [_tt_row("p3", "pat3", "pubX", pub_year="2012", patent_year="2018", patent_label="Z")]
    results = set()
    for seed in range(15):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        sel = QueryPipeline._select_tech_transfer_rows(shuffled)
        results.add(json.dumps([(r["pid"], r["patent_id"], r["pub_id"]) for r in sel]))
    assert len(results) == 1


_SUBPROCESS_SNIPPET = r"""
import json, sys
sys.path.insert(0, %(root)r)
from api.pipeline import QueryPipeline, keyword_doc_sort_key
ids = ["d9","d1","d5","d3","d7","d2","d8","d4","d6"]
labels = {d: "Same title" for d in ids}
kws = {d: {"b","a","c","d"} for d in ids}
src = {d: s for d, s in zip(ids, ["zeta","opensearch","alpha","mid","alpha","zeta","mid","beta","beta"])}
docs = set(ids)
facts = QueryPipeline._keyword_supporting_facts("p", docs, labels, src, {"p": "P"}, kws)
paths = QueryPipeline._supporting_paths_for_topic_people(["p"], {"p": docs}, labels, {"p": "P"}, kws)
prov = QueryPipeline._provenance_entries(src, {"p": docs}, ["p"])
print(json.dumps([[f.args for f in facts], paths, prov]))
"""


def test_output_identical_across_pythonhashseed_values():
    outputs = set()
    for seed in ("0", "1", "2", "3", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        proc = subprocess.run(
            [sys.executable, "-c", _SUBPROCESS_SNIPPET % {"root": str(ROOT)}],
            capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120,
        )
        assert proc.returncode == 0, proc.stderr
        outputs.add(proc.stdout.strip().splitlines()[-1])
    assert len(outputs) == 1


_ENGINE_SNIPPET = r"""
import json, random, sys
sys.path.insert(0, %(root)r)
from reasoning.engine import RuleEngine
rels, nodes = [], []
for t in ["k1", "k2"]:
    nodes.append({"id": t, "labels": ["Keyword"], "properties": {}})
for i in range(12):
    pub = f"pub{i}"
    nodes.append({"id": pub, "labels": ["Publication"], "properties": {"year": 2000 + i}})
    rels.append({"type": "HAS_KEYWORD", "start_id": pub, "end_id": "k1" if i %% 2 else "k2"})
    for a in range(5):
        pid = f"person{(i * 3 + a) %% 9}"
        rels.append({"type": "AUTHORED", "start_id": pid, "end_id": pub, "properties": {"source": f"src{a %% 3}"}})
random.Random(int(sys.argv[1])).shuffle(rels)
res = RuleEngine(expert_threshold=1).evaluate({"nodes": nodes, "relationships": rels}, "latent_collab", {}, None, None)
print(json.dumps([[repr(a) for a in res.answers], [repr(f) for f in res.all_derived],
                  res.explanation["provenance"], [str(p) for p in res.supporting_paths]]))
"""


def test_reasoning_engine_order_independent_of_hashseed_and_input_order():
    outputs = set()
    for seed, shuffle in (("0", "1"), ("1", "2"), ("2", "3"), ("777", "4")):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        proc = subprocess.run(
            [sys.executable, "-c", _ENGINE_SNIPPET % {"root": str(ROOT)}, shuffle],
            capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120,
        )
        assert proc.returncode == 0, proc.stderr
        outputs.add(proc.stdout.strip().splitlines()[-1])
    assert len(outputs) == 1
