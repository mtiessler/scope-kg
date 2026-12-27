from __future__ import annotations
import logging
from typing import Any, Callable, Dict, List, Optional, Set
from .derivation import EvaluationResult, Fact, SupportingPath
from .rules import InstitutionalRules
import reasoning.rules as _rules_mod

logger = logging.getLogger(__name__)

_REL_TO_PREDICATE: Dict[str, str] = {
    "AUTHORED":        "authored",
    "HAS_TOPIC":       "has_topic",
    "HAS_KEYWORD":     "has_topic",
    "HAS_FUNCTION":    "has_function",
    "FUNCTION_AT":     "function_at",
    "PART_OF":         "part_of",
    "INVENTED":        "invented",
    "COAUTHOR":        "coauthor",
    "PARTICIPATES_IN": "participates_in",
}

_YEAR_PROPS: Dict[str, str] = {
    "Publication": "year",
    "Patent":      "filing_year",
}

_YEAR_PREDICATE: Dict[str, str] = {
    "Publication": "pub_year",
    "Patent":      "patent_year",
}


class RuleEngine:
    _RULE_ORDER = [
        "rule_coauthor",
        "rule_affiliated_to",
        "rule_expert_in",
        "rule_latent_collab",
        "rule_influences",
    ]

    def __init__(self, expert_threshold: int = 3) -> None:
        self._rules_obj = InstitutionalRules()
        _rules_mod.EXPERT_THRESHOLD = expert_threshold

    def evaluate(
        self,
        subgraph: Dict[str, Any],
        query_template: str,
        parameters: Dict[str, Any],
        unit_filter: Optional[str] = None,
        topic_filter: Optional[str] = None,
    ) -> EvaluationResult:
        base_facts = self._load_base_facts(subgraph)
        all_facts = self._fixpoint(base_facts)
        derived_facts = [f for f in all_facts if not f.is_base]
        answers = self._select_answers(derived_facts, query_template, unit_filter, topic_filter)
        paths = self._extract_supporting_paths(answers)
        explanation = self._build_explanation(query_template, parameters, answers, derived_facts, paths)
        return EvaluationResult(
            query_template=query_template,
            parameters=parameters,
            answers=answers,
            all_derived=derived_facts,
            supporting_paths=paths,
            explanation=explanation,
        )

    def _load_base_facts(self, subgraph: Dict[str, Any]) -> Set[Fact]:
        facts: Set[Fact] = set()

        for rel in subgraph.get("relationships", []):
            rel_type = rel.get("type", "").upper()
            predicate = _REL_TO_PREDICATE.get(rel_type)
            if predicate is None:
                continue
            start = rel.get("start_id") or rel.get("startId")
            end = rel.get("end_id") or rel.get("endId")
            if start is None or end is None:
                continue
            props = rel.get("properties", {})
            facts.add(Fact(predicate=predicate, args=(start, end), is_base=True,
                           source=props.get("source"), source_date=props.get("source_date")))

        for node in subgraph.get("nodes", []):
            labels = node.get("labels", [])
            props = node.get("properties", {})
            node_id = node.get("id") or props.get("id")
            if node_id is None:
                continue
            for label in labels:
                year_prop = _YEAR_PROPS.get(label)
                year_pred = _YEAR_PREDICATE.get(label)
                if year_prop and year_pred and year_prop in props:
                    facts.add(Fact(predicate=year_pred, args=(node_id, props[year_prop]),
                                   is_base=True, source=props.get("source")))

        return facts

    @staticmethod
    def _fact_sort_key(fact: Fact) -> Any:
        return (fact.predicate, tuple(str(a) for a in fact.args))

    def _fixpoint(self, base_facts: Set[Fact]) -> List[Fact]:
        """Apply the rules in order. Facts are kept in a fixed order (predicate,
        then arguments) and handed to each rule as a sorted list, so derived
        facts, answers and paths never depend on set iteration order, i.e. on
        PYTHONHASHSEED. Equal facts keep their first occurrence, as with a set."""
        all_facts: Dict[Fact, None] = {f: None for f in sorted(base_facts, key=self._fact_sort_key)}
        for rule_name in self._RULE_ORDER:
            rule_fn: Callable = getattr(self._rules_obj, rule_name)
            ordered = sorted(all_facts, key=self._fact_sort_key)
            for f in rule_fn(ordered):
                all_facts.setdefault(f, None)
        return sorted(all_facts, key=self._fact_sort_key)

    def _select_answers(self, derived: List[Fact], template: str,
                        unit_filter: Optional[str], topic_filter: Optional[str]) -> List[Fact]:
        if template == "latent_collab":
            answers = [f for f in derived if f.predicate == "latent_collab"]
            if topic_filter:
                answers = [f for f in answers if f.args[2] == topic_filter]
            if unit_filter:
                affiliated = {f.args[0] for f in derived
                              if f.predicate == "affiliated_to" and f.args[1] == unit_filter}
                answers = [f for f in answers
                           if f.args[0] in affiliated and f.args[1] in affiliated]
        elif template == "expert_finding":
            answers = [f for f in derived if f.predicate == "expert_in"]
            if topic_filter:
                answers = [f for f in answers if f.args[1] == topic_filter]
            if unit_filter:
                affiliated = {f.args[0] for f in derived
                              if f.predicate == "affiliated_to" and f.args[1] == unit_filter}
                answers = [f for f in answers if f.args[0] in affiliated]
        elif template == "tech_transfer":
            answers = [f for f in derived if f.predicate == "influences"]
        else:
            answers = derived
        return answers

    def _extract_supporting_paths(self, answers: List[Fact]) -> List[SupportingPath]:
        paths: List[SupportingPath] = []
        for answer in answers:
            paths.extend(self._paths_for_fact(answer))
        return paths

    def _paths_for_fact(self, fact: Fact) -> List[SupportingPath]:
        if fact.derivation is None:
            return []
        result: List[SupportingPath] = []
        for supporting in fact.derivation.supporting_facts:
            if supporting.is_base and len(supporting.args) == 2:
                result.append(SupportingPath(
                    nodes=[str(supporting.args[0]), str(supporting.args[1])],
                    edge_types=[supporting.predicate],
                ))
            else:
                result.extend(self._paths_for_fact(supporting))
        return result

    def _build_explanation(self, template: str, parameters: Dict[str, Any],
                           answers: List[Fact], all_derived: List[Fact],
                           paths: List[SupportingPath]) -> Dict[str, Any]:
        intermediate = [f for f in all_derived
                        if f not in answers and f.predicate in ("expert_in", "affiliated_to", "coauthor")]
        provenance: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        for answer in answers:
            for base_fact in self._collect_base_facts(answer):
                if base_fact.source and base_fact.source not in seen:
                    seen.add(base_fact.source)
                    provenance.append({"source": base_fact.source, "date": base_fact.source_date})
        return {
            "query": template,
            "parameters": parameters,
            "answer_count": len(answers),
            "answers": [repr(a) for a in answers],
            "intermediate_facts": [
                {"fact": repr(f), "rule": f.derivation.rule_name if f.derivation else None,
                 "evidence_count": len(f.derivation.supporting_facts) // 2 if f.derivation else 0}
                for f in intermediate
            ],
            "supporting_paths": [str(p) for p in paths],
            "provenance": provenance,
            "negative_constraints_checked": [
                f"NOT coauthor({a.args[0]}, {a.args[1]})"
                for a in answers if a.predicate == "latent_collab"
            ],
        }

    def _collect_base_facts(self, fact: Fact) -> List[Fact]:
        if fact.is_base:
            return [fact]
        if fact.derivation is None:
            return []
        result: List[Fact] = []
        for supporting in fact.derivation.supporting_facts:
            result.extend(self._collect_base_facts(supporting))
        return result
