"""
Rule-based reasoning engine for SCOPE institutional queries.

Replaces Vadalog with a pure-Python bottom-up rule evaluator.
"""
from .engine import RuleEngine
from .rules import InstitutionalRules
from .derivation import Fact, DerivationNode, EvaluationResult

__all__ = ["RuleEngine", "InstitutionalRules", "Fact", "DerivationNode", "EvaluationResult"]
