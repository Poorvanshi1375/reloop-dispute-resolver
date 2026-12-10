"""Combine the two readers: a verified "yes" from either counts.

Where the offline reader found a fact, its quote is used, so offline-proven behaviour never changes.
Where only the LLM found it, the LLM's quote is used, after checking it against the policy's own
definitions. The rules then decide how far to trust a verdict that rests on LLM-only facts.
"""

import logging
from dataclasses import dataclass, field

from .extract_heuristic import definition_conflict, extract_facts
from .extract_llm import LLMError, LLMExtractor
from .models import FACT_FIELDS, Fact, Facts, FactValue, Message, Order

log = logging.getLogger(__name__)

COMBINED = "llm+heuristic"


@dataclass(frozen=True)
class Extraction:
    facts: Facts
    disagreements: frozenset[str] = frozenset()  # every fact where only one reader said yes
    llm_only: frozenset[str] = frozenset()  # facts only the LLM found; the rules treat these with care
    flags: tuple[str, ...] = ()


def vet(llm: Facts) -> tuple[Facts, list[str]]:
    """Drop LLM "yes" answers that contradict the policy's definitions. Returns the vetted facts and what was dropped."""
    rejected = []
    updates = {}
    for name in FACT_FIELDS:
        fact = getattr(llm, name)
        if fact.value == FactValue.YES and definition_conflict(name, fact.quote or ""):
            rejected.append(name)
            updates[name] = Fact(value=FactValue.UNKNOWN, source=fact.source)
    return llm.model_copy(update=updates), rejected


def merge(llm: Facts, heuristic: Facts) -> Extraction:
    merged: dict[str, Fact] = {}
    disagreements, llm_only = [], []
    for name in FACT_FIELDS:
        from_llm, from_heuristic = getattr(llm, name), getattr(heuristic, name)
        llm_yes, heuristic_yes = from_llm.value == FactValue.YES, from_heuristic.value == FactValue.YES
        if llm_yes != heuristic_yes:
            disagreements.append(name)
        if heuristic_yes:
            merged[name] = from_heuristic
        elif llm_yes:
            merged[name] = from_llm
            llm_only.append(name)
        elif FactValue.NO in (from_llm.value, from_heuristic.value):
            merged[name] = from_heuristic if from_heuristic.value == FactValue.NO else from_llm
        else:
            merged[name] = from_heuristic
    facts = Facts(order_id=llm.order_id, extractor=COMBINED, dispute_category=llm.dispute_category, **merged)
    return Extraction(facts, frozenset(disagreements), frozenset(llm_only))


def heuristic_only(order: Order, messages: list[Message]) -> Extraction:
    return Extraction(extract_facts(order, messages))


@dataclass
class CrossCheckedExtractor:
    """Runs the LLM and the heuristic on each case; falls back to the heuristic alone if the LLM fails."""

    llm: LLMExtractor
    disabled_reason: str = ""
    errors: list[str] = field(default_factory=list)

    def __call__(self, order: Order, messages: list[Message]) -> Extraction:
        heuristic = extract_facts(order, messages)
        if self.disabled_reason:
            return Extraction(heuristic, flags=("llm_error",))
        try:
            result = self.llm.extract(order, messages)
        except LLMError as exc:
            message = f"{order.order_id}: LLM extraction failed, heuristic used alone ({exc})"
            log.warning(message)
            self.errors.append(message)
            if exc.fatal:
                self.disabled_reason = str(exc)
            return Extraction(heuristic, flags=("llm_error",))

        vetted, rejected = vet(result.facts)
        combined = merge(vetted, heuristic)
        flags = []
        if result.unverified:
            flags.append("llm_quote_unverified")
        if rejected:
            flags.append("llm_answer_rejected")
        return Extraction(combined.facts, combined.disagreements, combined.llm_only, tuple(flags))
