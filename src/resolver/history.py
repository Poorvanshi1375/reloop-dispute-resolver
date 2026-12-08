"""Rule 6: patterns in history are a reason to look closer, never a reason to skip the evidence.

Pattern flags can lower a refund's confidence or raise an escalation's review priority.
They never change a verdict, so they can never produce a deny.
"""

from collections import Counter

from . import confidence
from .models import DisputeCategory, ReviewPriority, TrackingState, Verdict, VerdictType
from .rules import ADMITS, Case

DEFAULT_PATTERN_MIN = 3


def _known(value: str) -> bool:
    return bool(value) and value != "unknown"


def _unsigned_non_receipt(case: Case) -> bool:
    return case.category == DisputeCategory.NON_RECEIPT and case.state == TrackingState.DELIVERED_UNSIGNED


def pattern_notes(cases: list[Case], pattern_min: int = DEFAULT_PATTERN_MIN) -> dict[str, dict[str, str]]:
    """order_id -> {flag: explanation} for every case that belongs to a pattern."""
    buyer_disputes = Counter(
        (c.order.buyer_handle.lower(), c.category) for c in cases if _known(c.order.buyer_handle)
    )
    seller_errors = Counter(
        c.order.seller_handle.lower() for c in cases if _known(c.order.seller_handle) and c.facts.is_yes(ADMITS)
    )
    carrier_unsigned = Counter(
        c.tracking.carrier.lower() for c in cases if _unsigned_non_receipt(c) and _known(c.tracking.carrier)
    )

    notes: dict[str, dict[str, str]] = {}
    for case in cases:
        found: dict[str, str] = {}
        buyer, seller = case.order.buyer_handle, case.order.seller_handle
        count = buyer_disputes.get((buyer.lower(), case.category), 0) if _known(buyer) else 0
        if count >= pattern_min:
            found["buyer_pattern"] = f"buyer {buyer} has {count} {case.category.value} disputes in this data"
        count = seller_errors.get(seller.lower(), 0) if _known(seller) else 0
        if count >= pattern_min:
            found["seller_pattern"] = f"seller {seller} admitted errors in {count} disputes"
        if _unsigned_non_receipt(case) and _known(case.tracking.carrier):
            count = carrier_unsigned[case.tracking.carrier.lower()]
            if count >= pattern_min:
                found["carrier_pattern"] = (
                    f"{count} non-receipt disputes are unsigned {case.tracking.carrier} drop-offs"
                )
        if found:
            notes[case.order.order_id] = found
    return notes


def apply_history(
    cases: list[Case], verdicts: dict[str, Verdict], pattern_min: int = DEFAULT_PATTERN_MIN
) -> dict[str, Verdict]:
    updated = dict(verdicts)
    for order_id, found in pattern_notes(cases, pattern_min).items():
        verdict = updated.get(order_id)
        if verdict is None:
            continue
        changes = {
            "flags": list(dict.fromkeys([*verdict.flags, *found])),
            "reason": f"{verdict.reason}. Rule 6: {'; '.join(found.values())}; reason to look closer, "
            "not to change the verdict",
        }
        if verdict.verdict == VerdictType.REFUND:
            changes["confidence"] = confidence.lower(verdict.confidence)
        elif verdict.verdict == VerdictType.ESCALATE:
            changes["review_priority"] = ReviewPriority.HIGH
        updated[order_id] = verdict.model_copy(update=changes)
    return updated
