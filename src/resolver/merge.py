"""Combine extractors: LLM primary, heuristic cross-check. Disagreements are recorded, never silently resolved."""

import logging
from dataclasses import dataclass, field
from typing import Optional

from .extract_heuristic import extract_facts
from .extract_llm import LLMError, LLMExtractor
from .models import FACT_FIELDS, Facts, FactValue, Message, Order

log = logging.getLogger(__name__)

COMBINED = "llm+heuristic"


@dataclass(frozen=True)
class Extraction:
    facts: Facts
    disagreements: frozenset[str] = frozenset()
    flags: tuple[str, ...] = ()
    cross_check: Optional[Facts] = None


def merge(llm: Facts, heuristic: Facts) -> Extraction:
    """Take the LLM's answer unless it is unknown; record every fact where only one extractor says yes.

    The rules escalate only when a recorded disagreement is on a fact the deciding step used.
    """
    merged = {}
    disagreements = []
    for name in FACT_FIELDS:
        primary, check = getattr(llm, name), getattr(heuristic, name)
        if (primary.value == FactValue.YES) != (check.value == FactValue.YES):
            disagreements.append(name)
        merged[name] = primary if primary.value != FactValue.UNKNOWN else check
    facts = Facts(order_id=llm.order_id, extractor=COMBINED, dispute_category=llm.dispute_category, **merged)
    return Extraction(facts, frozenset(disagreements), cross_check=heuristic)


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

        combined = merge(result.facts, heuristic)
        flags = ("llm_quote_unverified",) if result.unverified else ()
        return Extraction(combined.facts, combined.disagreements, flags, cross_check=heuristic)
