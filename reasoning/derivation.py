from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class DerivationNode:
    rule_name: str
    rule_text: str
    supporting_facts: List["Fact"] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_name": self.rule_name,
            "rule_text": self.rule_text,
            "supporting_facts": [f.to_dict() for f in self.supporting_facts],
        }


@dataclass
class Fact:
    predicate: str
    args: Tuple[Any, ...]
    is_base: bool = True
    derivation: Optional[DerivationNode] = None
    source: Optional[str] = None
    source_date: Optional[str] = None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Fact):
            return False
        return self.predicate == other.predicate and self.args == other.args

    def __hash__(self) -> int:
        return hash((self.predicate, self.args))

    def __repr__(self) -> str:
        return f"{self.predicate}({', '.join(str(a) for a in self.args)})"

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "fact": repr(self),
            "predicate": self.predicate,
            "args": list(self.args),
            "is_base": self.is_base,
        }
        if self.source:
            d["source"] = self.source
        if self.source_date:
            d["source_date"] = self.source_date
        if self.derivation:
            d["derivation"] = self.derivation.to_dict()
        return d


@dataclass
class SupportingPath:
    nodes: List[str]
    edge_types: List[str]
    is_negative: bool = False

    def __str__(self) -> str:
        parts: List[str] = []
        for i, node in enumerate(self.nodes):
            parts.append(node)
            if i < len(self.edge_types):
                parts.append(f"-[{self.edge_types[i]}]->")
        return " ".join(parts)


@dataclass
class EvaluationResult:
    query_template: str
    parameters: Dict[str, Any]
    answers: List[Fact]
    all_derived: List[Fact]
    supporting_paths: List[SupportingPath]
    explanation: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query_template": self.query_template,
            "parameters": self.parameters,
            "answers": [f.to_dict() for f in self.answers],
            "intermediate_facts": [
                f.to_dict() for f in self.all_derived if f not in self.answers
            ],
            "supporting_paths": [str(p) for p in self.supporting_paths],
            "explanation": self.explanation,
        }
