from __future__ import annotations
import logging
from collections import defaultdict
from typing import Dict, List, Set, Tuple
from .derivation import DerivationNode, Fact

logger = logging.getLogger(__name__)

EXPERT_THRESHOLD = 3


class InstitutionalRules:

    def rule_coauthor(self, facts: Set[Fact]) -> List[Fact]:
        pub_to_authors: Dict[str, List[Fact]] = defaultdict(list)
        for f in facts:
            if f.predicate == "authored":
                pub_to_authors[f.args[1]].append(f)

        derived: List[Fact] = []
        for pub_id, author_facts in pub_to_authors.items():
            for i, f1 in enumerate(author_facts):
                for f2 in author_facts[i + 1:]:
                    p1, p2 = f1.args[0], f2.args[0]
                    if p1 == p2:
                        continue
                    for pair in [(p1, p2), (p2, p1)]:
                        derived.append(Fact(
                            predicate="coauthor", args=pair, is_base=False,
                            derivation=DerivationNode(
                                rule_name="coauthor",
                                rule_text="coauthor(P1,P2) :- authored(P1,Pub), authored(P2,Pub), P1!=P2",
                                supporting_facts=[f1, f2],
                            ),
                        ))
        return derived

    def rule_affiliated_to(self, facts: Set[Fact]) -> List[Fact]:
        function_at: Dict[str, str] = {}
        has_function: Dict[str, List[Fact]] = defaultdict(list)
        part_of: Dict[str, List[Tuple[str, Fact]]] = defaultdict(list)

        for f in facts:
            if f.predicate == "function_at":
                function_at[f.args[0]] = f.args[1]
            elif f.predicate == "has_function":
                has_function[f.args[0]].append(f)
            elif f.predicate == "part_of":
                part_of[f.args[0]].append((f.args[1], f))

        all_affiliated: Dict[Tuple[str, str], Fact] = {}
        for person_id, hf_facts in has_function.items():
            for hf in hf_facts:
                func_id = hf.args[1]
                unit_id = function_at.get(func_id)
                if unit_id is None:
                    continue
                key = (person_id, unit_id)
                if key not in all_affiliated:
                    fa_fact = next(
                        (f for f in facts if f.predicate == "function_at" and f.args[0] == func_id), None
                    )
                    all_affiliated[key] = Fact(
                        predicate="affiliated_to", args=key, is_base=False,
                        derivation=DerivationNode(
                            rule_name="affiliated_to_direct",
                            rule_text="affiliated_to(P,U) :- has_function(P,F), function_at(F,U)",
                            supporting_facts=[hf, fa_fact] if fa_fact else [hf],
                        ),
                    )

        changed = True
        while changed:
            changed = False
            new: Dict[Tuple[str, str], Fact] = {}
            for (person_id, unit_id), aff_fact in list(all_affiliated.items()):
                for ancestor_id, po_fact in part_of.get(unit_id, []):
                    key = (person_id, ancestor_id)
                    if key not in all_affiliated and key not in new:
                        new[key] = Fact(
                            predicate="affiliated_to", args=key, is_base=False,
                            derivation=DerivationNode(
                                rule_name="affiliated_to_transitive",
                                rule_text="affiliated_to(P,A) :- affiliated_to(P,U), part_of(U,A)",
                                supporting_facts=[aff_fact, po_fact],
                            ),
                        )
                        changed = True
            all_affiliated.update(new)

        return list(all_affiliated.values())

    def rule_expert_in(self, facts: Set[Fact]) -> List[Fact]:
        pub_topics: Dict[str, List[Tuple[str, Fact]]] = defaultdict(list)
        for f in facts:
            if f.predicate == "has_topic":
                pub_topics[f.args[0]].append((f.args[1], f))

        person_topic: Dict[Tuple[str, str], List[Tuple[Fact, Fact]]] = defaultdict(list)
        for f in facts:
            if f.predicate == "authored":
                person_id, pub_id = f.args
                for topic_id, ht_fact in pub_topics.get(pub_id, []):
                    person_topic[(person_id, topic_id)].append((f, ht_fact))

        derived: List[Fact] = []
        for (person_id, topic_id), evidence in person_topic.items():
            if len(evidence) >= EXPERT_THRESHOLD:
                derived.append(Fact(
                    predicate="expert_in", args=(person_id, topic_id), is_base=False,
                    derivation=DerivationNode(
                        rule_name="expert_in",
                        rule_text=f"expert_in(P,T) :- authored(P,Pub), has_topic(Pub,T), count>={EXPERT_THRESHOLD}",
                        supporting_facts=[f for pair in evidence for f in pair],
                    ),
                ))
        return derived

    def rule_latent_collab(self, facts: Set[Fact]) -> List[Fact]:
        topic_experts: Dict[str, List[Fact]] = defaultdict(list)
        coauthors: Set[Tuple[str, str]] = set()

        for f in facts:
            if f.predicate == "expert_in":
                topic_experts[f.args[1]].append(f)
            elif f.predicate == "coauthor":
                coauthors.add((f.args[0], f.args[1]))

        derived: List[Fact] = []
        for topic_id, expert_facts in topic_experts.items():
            for i, f1 in enumerate(expert_facts):
                for f2 in expert_facts[i + 1:]:
                    p1, p2 = f1.args[0], f2.args[0]
                    if p1 == p2:
                        continue
                    if (p1, p2) in coauthors or (p2, p1) in coauthors:
                        continue
                    derived.append(Fact(
                        predicate="latent_collab", args=(p1, p2, topic_id), is_base=False,
                        derivation=DerivationNode(
                            rule_name="latent_collab",
                            rule_text="latent_collab(P1,P2,T) :- expert_in(P1,T), expert_in(P2,T), P1!=P2, NOT coauthor(P1,P2)",
                            supporting_facts=[f1, f2],
                        ),
                    ))
        return derived

    def rule_influences(self, facts: Set[Fact]) -> List[Fact]:
        person_pubs: Dict[str, List[Fact]] = defaultdict(list)
        person_patents: Dict[str, List[Fact]] = defaultdict(list)
        pub_topics: Dict[str, Set[str]] = defaultdict(set)
        patent_topics: Dict[str, Set[str]] = defaultdict(set)
        pub_year: Dict[str, int] = {}
        patent_year: Dict[str, int] = {}
        has_topic_facts: Dict[Tuple[str, str], Fact] = {}

        pub_ids: Set[str] = set()
        patent_ids: Set[str] = set()

        for f in facts:
            if f.predicate == "authored":
                person_pubs[f.args[0]].append(f)
                pub_ids.add(f.args[1])
            elif f.predicate == "invented":
                person_patents[f.args[0]].append(f)
                patent_ids.add(f.args[1])
            elif f.predicate == "pub_year":
                try:
                    pub_year[f.args[0]] = int(str(f.args[1]).strip())
                except (TypeError, ValueError):
                    continue
            elif f.predicate == "patent_year":
                try:
                    patent_year[f.args[0]] = int(str(f.args[1]).strip())
                except (TypeError, ValueError):
                    continue
            elif f.predicate == "has_topic":
                has_topic_facts[(f.args[0], f.args[1])] = f

        for (entity_id, topic_id) in has_topic_facts:
            if entity_id in pub_ids:
                pub_topics[entity_id].add(topic_id)
            elif entity_id in patent_ids:
                patent_topics[entity_id].add(topic_id)

        derived: List[Fact] = []
        for person_id, pub_facts in person_pubs.items():
            for pat_fact in person_patents.get(person_id, []):
                patent_id = pat_fact.args[1]
                p_year = patent_year.get(patent_id)
                for pub_fact in pub_facts:
                    pub_id = pub_fact.args[1]
                    b_year = pub_year.get(pub_id)
                    if b_year is None or p_year is None or b_year >= p_year:
                        continue
                    shared = pub_topics[pub_id] & patent_topics[patent_id]
                    for topic_id in sorted(shared):
                        ht_pub = has_topic_facts.get((pub_id, topic_id))
                        ht_pat = has_topic_facts.get((patent_id, topic_id))
                        supporting = [pub_fact, pat_fact]
                        if ht_pub:
                            supporting.append(ht_pub)
                        if ht_pat:
                            supporting.append(ht_pat)
                        derived.append(Fact(
                            predicate="influences", args=(pub_id, patent_id), is_base=False,
                            derivation=DerivationNode(
                                rule_name="influences",
                                rule_text="influences(Pub,Patent) :- authored(P,Pub), invented(P,Patent), has_topic(Pub,T), has_topic(Patent,T), year(Pub)<year(Patent)",
                                supporting_facts=supporting,
                            ),
                        ))
        return derived
