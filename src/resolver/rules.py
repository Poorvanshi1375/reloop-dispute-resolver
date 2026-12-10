"""Ordered policy steps: data gate, R5 settlement gate, R1, R2, R3, R4. The first step to decide wins.

Rule 6 (history) runs afterwards in history.py and can never turn a verdict into deny.
"""

from dataclasses import dataclass, field, replace
from typing import Callable, Optional

from . import confidence
from .models import (
    ConfidenceLevel,
    Fact,
    FactValue,
    DisputeCategory,
    FACT_SPEAKER,
    Facts,
    Order,
    ReviewPriority,
    Tracking,
    TrackingState,
    Verdict,
    VerdictType,
)
from .normalize import (
    SIGNATURE_MATCH,
    SIGNATURE_MISMATCH,
    categorize_dispute,
    delivered_to_label_address,
    real_signer,
    signature_match,
    stall_age_days,
    tracking_state,
)

REFUND, DENY, ESCALATE = VerdictType.REFUND, VerdictType.DENY, VerdictType.ESCALATE
HIGH, MEDIUM, LOW = ConfidenceLevel.HIGH, ConfidenceLevel.MEDIUM, ConfidenceLevel.LOW
C, S = DisputeCategory, TrackingState

NOT_DELIVERED = {S.NEVER_SHIPPED, S.LOST, S.STALLED, S.MISDELIVERED}
DELIVERED = {S.DELIVERED_SIGNED, S.DELIVERED_UNSIGNED}

RECEIPT = "buyer_confirmed_receipt"
NAMES_ITEM = "receipt_names_item"
RETRACTED = "buyer_retracted_receipt"
CLAIM = "buyer_claims_non_receipt"
ADMITS = "seller_admits_error"
GRANT = "seller_granted_full_refund"
OFFER = "remedy_offered"
ACCEPTED = "buyer_accepted_remedy"
REOPENED = "buyer_reopened_after_remedy"
DISPUTES = "seller_disputes_claim"
ADDR_REQUEST = "address_change_requested"
ADDR_CONFIRMED = "address_change_confirmed"
OTHER_SIGNER = "buyer_alleges_other_signer"

_NOT_DELIVERED_REASON = {
    S.NEVER_SHIPPED: "Tracking shows the carrier never picked the package up",
    S.LOST: "Tracking shows the package was lost or returned to sender",
    S.STALLED: "Tracking has not moved for {age} days before the dispute (threshold {days}); treated as lost in transit",
    S.MISDELIVERED: "Carrier notes say it was delivered to a different address or person",
}


@dataclass
class Case:
    order: Order
    tracking: Optional[Tracking]
    facts: Facts
    category: DisputeCategory
    state: TrackingState
    stall_age: Optional[int]
    label_address_delivery: bool
    stall_days: int = 7
    unsigned_confirms: bool = False  # policy switch UNSIGNED_DELIVERY_CONFIRMS
    flags: list[str] = field(default_factory=list)
    disagreements: frozenset[str] = frozenset()  # facts where the two readers differ (shown by explain)
    llm_only: frozenset[str] = frozenset()  # facts only the LLM reader found


def build_case(
    order: Order,
    tracking: Optional[Tracking],
    facts: Facts,
    config: dict,
    flags: tuple[str, ...] | list[str] = (),
    disagreements: frozenset[str] = frozenset(),
    llm_only: frozenset[str] = frozenset(),
) -> Case:
    stall_days = int(config.get("STALL_DAYS", 7))
    flags = list(flags)
    category = categorize_dispute(order.dispute_reason)
    if category == C.OTHER and facts.dispute_category not in (None, C.OTHER):
        category = facts.dispute_category
        flags.append("category_from_llm")
    return Case(
        order=order,
        tracking=tracking,
        facts=facts,
        category=category,
        state=tracking_state(tracking, order.dispute_filed_date, stall_days),
        stall_age=stall_age_days(tracking, order.dispute_filed_date),
        label_address_delivery=delivered_to_label_address(tracking),
        stall_days=stall_days,
        unsigned_confirms=bool(config.get("UNSIGNED_DELIVERY_CONFIRMS", False)),
        flags=flags,
        disagreements=frozenset(disagreements),
        llm_only=frozenset(llm_only),
    )


@dataclass
class Outcome:
    verdict: VerdictType
    confidence: ConfidenceLevel
    rule_id: str
    reason: str
    evidence: list[str]
    flags: list[str] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)


@dataclass
class Trace:
    """What the engine looked at: steps passed, facts consulted, and side notes (flags) on the way."""

    steps: list[str] = field(default_factory=list)
    consulted: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def consult(self, *names: str) -> None:
        self.consulted.extend(n for n in names if n not in self.consulted)


def quote(case: Case, name: str) -> str:
    fact = getattr(case.facts, name)
    when = fact.message_date.isoformat() if fact.message_date else "undated"
    return f'[{when}] {FACT_SPEAKER[name].value.capitalize()}: "{fact.quote}"'


def tracking_evidence(case: Case) -> str:
    t = case.tracking
    if t is None:
        return "tracking: no record"
    parts = [f"{t.delivery_status}"]
    if t.delivered_date:
        parts.append(f"delivered {t.delivered_date.isoformat()}")
    elif t.last_scan_date:
        parts.append(f"last scan {t.last_scan_date.isoformat()}")
    signer = real_signer(t)
    if signer:
        parts.append(f"signed by {signer}")
    elif t.signed_by:
        parts.append(f"no signature (signature field reads '{t.signed_by}')")
    else:
        parts.append("no signature")
    if t.delivery_notes:
        parts.append(f"notes '{t.delivery_notes}'")
    return f"tracking ({t.carrier}): " + ", ".join(parts)


def _quotes(case: Case, *names: str) -> list[str]:
    return [quote(case, n) for n in names if case.facts.is_yes(n)]


def data_gate(case: Case, trace: Trace) -> Optional[Outcome]:
    if case.tracking is None and case.category in (C.NON_RECEIPT, C.NOT_SHIPPED):
        return Outcome(
            ESCALATE, MEDIUM, "R0-data",
            "No carrier tracking record for a claim that the item never arrived; delivery cannot be checked",
            ["tracking: no record", *_quotes(case, CLAIM)],
            missing_info=["tracking"],
        )
    return None


def settlement_gate(case: Case, trace: Trace) -> Optional[Outcome]:
    f = case.facts
    trace.consult(GRANT, OFFER, ACCEPTED, REOPENED)
    if f.is_yes(REOPENED):
        trace.notes.append("settlement_reopened")
        return None
    if f.is_yes(GRANT):
        return Outcome(
            REFUND, HIGH, "R5",
            "Seller already agreed to a full refund in chat; the parties settled this themselves",
            _quotes(case, GRANT),
        )
    if f.is_yes(OFFER) and f.is_yes(ACCEPTED):
        conflicts = [
            f"rule_conflict:{rule}_vs_R5"
            for rule, fits in (("R1", case.state in NOT_DELIVERED), ("R2", f.is_yes(ADMITS)))
            if fits
        ]
        return Outcome(
            DENY, MEDIUM, "R5",
            "Buyer accepted the remedy the seller offered in chat (quoted below); "
            "no refund beyond what was already agreed",
            _quotes(case, OFFER, ACCEPTED),
            flags=conflicts,
        )
    return None


def not_delivered(case: Case, trace: Trace) -> Optional[Outcome]:
    if case.state in NOT_DELIVERED:
        reason = _NOT_DELIVERED_REASON[case.state].format(age=case.stall_age, days=case.stall_days)
        return Outcome(REFUND, HIGH, "R1", reason, [tracking_evidence(case)])

    f = case.facts
    if case.state not in DELIVERED or not case.label_address_delivery:
        return None
    trace.consult(ADDR_CONFIRMED)
    if not f.is_yes(ADDR_CONFIRMED):
        return None

    changed = f.address_change_confirmed.message_date
    shipped = case.tracking.ship_date if case.tracking else None
    evidence = [*_quotes(case, ADDR_REQUEST, ADDR_CONFIRMED), tracking_evidence(case)]
    if changed and shipped and changed < shipped:
        return Outcome(
            REFUND, HIGH, "R1",
            f"Seller confirmed the address change on {changed}, before shipping on {shipped}, but the carrier "
            "delivered to the old address: not the address on file at ship time",
            evidence,
        )
    if changed and shipped and changed > shipped:
        trace.notes.append("address_changed_after_shipping")
        return None
    return Outcome(
        ESCALATE, LOW, "R1-address",
        f"Seller agreed to change the delivery address on {changed or 'an unknown date'}, but the carrier delivered "
        "to the address on file at ship time and the ship date is unknown, so it is unclear whether the change "
        "came before shipping; leans refund if it did",
        evidence,
        flags=["address_timing_unknown"],
        missing_info=["ship_date", "label_address"],
    )


def seller_error(case: Case, trace: Trace) -> Optional[Outcome]:
    trace.consult(ADMITS)
    if case.facts.is_yes(ADMITS):
        return Outcome(
            REFUND, HIGH, "R2",
            "Seller acknowledged a fulfilment or listing error in chat",
            _quotes(case, ADMITS),
        )
    return None


def _receipt_timing(case: Case) -> str:
    """'after' if the receipt message is on/after the delivery date, else 'before' or 'unknown'."""
    said = case.facts.buyer_confirmed_receipt.message_date
    delivered = case.tracking.delivered_date if case.tracking else None
    if said is None or delivered is None:
        return "unknown"
    return "after" if said >= delivered else "before"


def delivery_confirmed(case: Case, trace: Trace) -> Optional[Outcome]:
    if case.category != C.NON_RECEIPT:
        return None
    f = case.facts
    trace.consult(RECEIPT, RETRACTED)

    if f.is_yes(RECEIPT):
        timing = _receipt_timing(case)
        if timing == "after":
            if f.is_yes(RETRACTED):
                return Outcome(
                    ESCALATE, LOW, "R3-conflict",
                    "Buyer confirmed receiving the item, then retracted it with an explanation "
                    "(a different package); delivery cannot be confirmed either way",
                    [*_quotes(case, RECEIPT, RETRACTED), tracking_evidence(case)],
                    flags=["conflicting_buyer_statements"],
                    missing_info=["delivery_photo_or_gps"],
                )
            named = f.is_yes(NAMES_ITEM)
            level = confidence.receipt_admission(named, case.state == S.DELIVERED_SIGNED)
            detail = " and names the item" if named else ""
            return Outcome(
                DENY, level, "R3",
                f"Buyer's own message on or after the delivery date confirms receipt{detail}; "
                "the later non-receipt claim contradicts it",
                [*_quotes(case, RECEIPT, CLAIM), tracking_evidence(case)],
            )
        trace.notes.append("receipt_before_delivery" if timing == "before" else "receipt_timing_unverified")

    if case.state == S.DELIVERED_UNSIGNED and case.unsigned_confirms:
        return Outcome(
            DENY, MEDIUM, "R3",
            "Carrier shows delivered without a signature, which the UNSIGNED_DELIVERY_CONFIRMS policy setting "
            "treats as confirmed delivery",
            [tracking_evidence(case), *_quotes(case, CLAIM)],
            flags=["policy:unsigned_delivery_confirms"],
        )
    if case.state != S.DELIVERED_SIGNED:
        return None
    signer, handle = case.tracking.signed_by, case.order.buyer_handle
    match = signature_match(signer, handle)
    if match == SIGNATURE_MATCH:
        alleges = f.is_yes(OTHER_SIGNER)
        reason = f"Carrier recorded a signature ({signer}) consistent with the buyer handle {handle}"
        if alleges:
            reason += "; the buyer says someone else signed, and matching initials argue against that but cannot rule it out"
        return Outcome(
            DENY, confidence.signature_deny(alleges), "R3", reason,
            [tracking_evidence(case), *_quotes(case, OTHER_SIGNER, CLAIM)],
        )
    flag = "signature_mismatch" if match == SIGNATURE_MISMATCH else "signature_unverified"
    detail = "does not match" if match == SIGNATURE_MISMATCH else "cannot be linked to"
    return Outcome(
        ESCALATE, MEDIUM, "R3-signature",
        f"Signed for by {signer}, which {detail} the buyer handle {handle}; cannot confirm the buyer received it",
        [tracking_evidence(case), *_quotes(case, OTHER_SIGNER, CLAIM)],
        flags=[flag],
        missing_info=["verified_signer_identity"],
    )


def insufficient(case: Case, trace: Trace) -> Outcome:
    cat, state, f = case.category, case.state, case.facts
    evidence = [tracking_evidence(case), *_quotes(case, CLAIM, DISPUTES)]
    disputed = " The seller disputes the claim." if f.is_yes(DISPUTES) else ""

    if cat == C.NON_RECEIPT and state == S.DELIVERED_UNSIGNED:
        if "receipt_before_delivery" in trace.notes:
            why = "the buyer's 'received' message predates the delivery scan, so it cannot confirm this delivery"
        elif "receipt_timing_unverified" in trace.notes:
            why = "the buyer's 'received' message cannot be placed after delivery (date missing)"
        else:
            why = "the buyer denies receipt and nothing in chat confirms it"
        return Outcome(
            ESCALATE, MEDIUM, "R4",
            f"Carrier shows delivered without a signature; {why}",
            [*evidence, *_quotes(case, RECEIPT)],
            missing_info=["delivery_photo_or_gps"],
        )
    if cat in (C.NON_RECEIPT, C.NOT_SHIPPED) and state == S.IN_TRANSIT:
        if case.stall_age is None:
            return Outcome(
                ESCALATE, MEDIUM, "R4",
                "Package is in transit but the last scan or dispute date is missing, so it cannot be judged lost",
                evidence,
                missing_info=["last_scan_date"],
            )
        return Outcome(
            ESCALATE, MEDIUM, "R4",
            f"Package still in transit; last scan {case.stall_age} day(s) before the dispute, below the "
            f"{case.stall_days}-day threshold: too early to call it lost",
            evidence,
            missing_info=["tracking_update"],
        )
    if cat in (C.DAMAGED, C.NOT_AS_DESCRIBED):
        label = "Damage" if cat == C.DAMAGED else "Not-as-described"
        return Outcome(
            ESCALATE, MEDIUM, "R4",
            f"{label} claim with no seller acknowledgement or settlement in chat.{disputed}",
            evidence,
            missing_info=["buyer_photos", "pre_ship_condition_record"],
        )
    if cat == C.COUNTERFEIT:
        return Outcome(
            ESCALATE, HIGH, "R4",
            f"Authenticity cannot be settled from chat or tracking; needs an authenticator.{disputed}",
            evidence,
            missing_info=["authentication", "seller_proof_of_purchase"],
        )

    missing = []
    if cat == C.OTHER:
        missing.append("clear_dispute_reason")
    if cat == C.WRONG_ITEM:
        missing.append("buyer_photos")
    if state == S.UNKNOWN:
        missing.append("tracking_status")
    return Outcome(
        ESCALATE, LOW, "R4",
        f"No rule clearly fits (dispute type {cat.value}, tracking {state.value}).{disputed}",
        evidence,
        missing_info=missing or ["manual_review"],
    )


STEPS: tuple[tuple[str, Callable[[Case, Trace], Optional[Outcome]]], ...] = (
    ("data gate", data_gate),
    ("R5 settlement gate", settlement_gate),
    ("R1 not delivered", not_delivered),
    ("R2 seller error", seller_error),
    ("R3 delivery confirmed", delivery_confirmed),
    ("R4 not enough to decide", insufficient),
)


@dataclass
class Decision:
    verdict: Verdict
    trace: Trace


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _weigh_llm_only_facts(case: Case, outcome: Outcome, facts: list[str], trace: Trace) -> Outcome:
    """The decision used facts only the LLM found. Decide again without them and compare.

    Same verdict: nothing rests on the LLM. Different verdict: keep it at medium confidence at most,
    flagged, unless it is a deny, which is never issued on an LLM reading alone.
    """
    without = {n: Fact(value=FactValue.NO, source="heuristic") for n in facts}
    other = evaluate(replace(case, facts=case.facts.model_copy(update=without), llm_only=frozenset())).verdict
    if other.verdict == outcome.verdict:
        trace.notes.append("extractor_disagreement_no_effect")
        return outcome
    names = ", ".join(facts)
    if outcome.verdict == DENY:
        return Outcome(
            ESCALATE, LOW, "R4-extractors",
            f"Only the AI reader found {names}; on that reading this would be deny under {outcome.rule_id}, "
            f"without it {other.verdict.value} under {other.rule_id}. A deny is not issued on an AI reading alone",
            [*outcome.evidence, *other.evidence],
            flags=[*outcome.flags, "extractor_disagreement"],
            missing_info=_dedupe([*outcome.missing_info, *other.missing_info, "human_read_of_chat"]),
        )
    trace.notes.append("llm_only_evidence")
    return replace(
        outcome,
        confidence=MEDIUM if outcome.confidence == HIGH else outcome.confidence,
        reason=f"{outcome.reason} (relies on {names}, found only by the AI reader; quoted below)",
    )


def evaluate(case: Case) -> Decision:
    trace = Trace()
    outcome: Optional[Outcome] = None
    for name, step in STEPS:
        trace.steps.append(name)
        outcome = step(case, trace)
        if outcome is not None:
            break
    assert outcome is not None  # insufficient() always decides

    relied_on = [n for n in trace.consulted if n in case.llm_only]
    if relied_on:
        outcome = _weigh_llm_only_facts(case, outcome, relied_on, trace)

    note_flags = [n for n in trace.notes if n in ("receipt_before_delivery", "receipt_timing_unverified", "settlement_reopened",
                                                    "llm_only_evidence")]
    verdict = Verdict(
        order_id=case.order.order_id,
        verdict=outcome.verdict,
        confidence=outcome.confidence,
        rule_id=outcome.rule_id,
        reason=outcome.reason,
        evidence=_dedupe(outcome.evidence),
        flags=_dedupe([*case.flags, *outcome.flags, *note_flags]),
        missing_info=outcome.missing_info,
        review_priority=ReviewPriority.NORMAL,
        extractor_used=case.facts.extractor,
    )
    return Decision(verdict=verdict, trace=trace)


def decide(case: Case) -> Verdict:
    return evaluate(case).verdict


def processing_error(order_id: str, error: Exception, extractor: str = "unknown") -> Verdict:
    return Verdict(
        order_id=order_id,
        verdict=ESCALATE,
        confidence=LOW,
        rule_id="ERROR",
        reason=f"Processing error, case not evaluated: {type(error).__name__}: {error}",
        flags=["processing_error"],
        missing_info=["manual_review"],
        extractor_used=extractor,
    )
