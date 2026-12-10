import datetime as dt

import pytest

from resolver import confidence
from resolver.chat_parser import parse_chat
from resolver.cli import resolve_dataset
from resolver.extract_heuristic import extract_facts
from resolver.history import apply_history
from resolver.loaders import Dataset
from resolver.merge import heuristic_only
from resolver.models import ConfidenceLevel, Order, Tracking
from resolver.rules import build_case, decide, evaluate

DELIVERED = dt.date(2025, 3, 5)
FILED = dt.date(2025, 3, 10)
CONFIG = {"STALL_DAYS": 7, "PATTERN_MIN": 3}


def make_order(order_id="N1", reason="Never received", buyer="priya_s", seller="shop_a", item="Desk Lamp"):
    return Order(
        order_id=order_id, buyer_handle=buyer, seller_handle=seller, item=item,
        dispute_reason=reason, dispute_filed_date=FILED,
    )


def make_tracking(order_id="N1", status="Delivered", signed_by=None, notes="left at door", delivered=DELIVERED,
                  last_scan=None, ship_date=None, carrier="ParcelEx"):
    return Tracking(
        order_id=order_id, carrier=carrier, delivery_status=status, signed_by=signed_by,
        delivery_notes=notes, delivered_date=delivered, last_scan_date=last_scan or delivered,
        ship_date=ship_date,
    )


def make_case(chat="", order=None, tracking="default", llm_only=()):
    order = order or make_order()
    tracking = make_tracking(order.order_id) if tracking == "default" else tracking
    blocks, _ = parse_chat(f"=== {order.order_id} ===\n{chat}", {order.order_id: (order.buyer_handle, order.seller_handle)})
    facts = extract_facts(order, blocks.get(order.order_id, []))
    return build_case(order, tracking, facts, CONFIG, disagreements=frozenset(llm_only), llm_only=frozenset(llm_only))


def check(case, verdict, conf=None, rule=None):
    v = decide(case)
    assert v.verdict.value == verdict, v
    if conf:
        assert v.confidence.value == conf, v
    if rule:
        assert v.rule_id == rule, v
    return v


def test_a01_unsigned_delivery_no_chat():
    v = check(make_case(), "escalate", "medium", "R4")
    assert v.missing_info == ["delivery_photo_or_gps"]


def test_a02_no_tracking_for_non_receipt():
    v = check(make_case("[2025-03-10] Buyer: never got it", tracking=None), "escalate", "medium", "R0-data")
    assert v.missing_info == ["tracking"]


def test_no_tracking_is_not_a_gate_for_damage_claims():
    order = make_order(reason="Arrived broken")
    check(make_case(order=order, tracking=None), "escalate", "medium", "R4")


@pytest.mark.parametrize(
    "tracking",
    [
        make_tracking(notes="delivered to neighbour at 14B"),
        make_tracking(status="Returned to Sender", delivered=None, notes=None),
        make_tracking(status="Label Created", delivered=None, notes="never picked up", last_scan=dt.date(2025, 3, 1)),
    ],
    ids=["a03-misdelivered", "a04-returned", "never-shipped"],
)
def test_r1_not_delivered(tracking):
    check(make_case(tracking=tracking), "refund", "high", "R1")


def test_a05_stalled_is_refund_and_says_how_long():
    tracking = make_tracking(status="In Transit", delivered=None, notes=None, last_scan=FILED - dt.timedelta(days=10))
    v = check(make_case(tracking=tracking), "refund", "high", "R1")
    assert "10 days" in v.reason


def test_a06_recent_in_transit_is_too_early():
    tracking = make_tracking(status="In Transit", delivered=None, notes=None, last_scan=FILED - dt.timedelta(days=2))
    v = check(make_case("[2025-03-10] Buyer: where is my lamp?", tracking=tracking), "escalate", "medium", "R4")
    assert "too early to call it lost" in v.reason


def test_a17_new_carrier_out_for_delivery():
    tracking = make_tracking(status="Out for Delivery", delivered=None, notes=None, carrier="ZoomPost",
                             last_scan=FILED - dt.timedelta(days=1))
    check(make_case(tracking=tracking), "escalate", "medium", "R4")


def test_a07_seller_admits_in_new_wording():
    order = make_order(reason="Wrong color")
    check(make_case("[2025-03-10] Seller: my bad, packed the wrong colourway", order=order), "refund", "high", "R2")


def test_a08_receipt_after_delivery_then_bare_claim():
    chat = "[2025-03-06] Buyer: received it yesterday, thanks!\n[2025-03-10] Buyer: I never received it"
    v = check(make_case(chat), "deny", "medium", "R3")
    assert any("received it yesterday" in e for e in v.evidence)


def test_receipt_naming_the_item_is_high_confidence():
    check(make_case("[2025-03-06] Buyer: love the lamp!\n[2025-03-10] Buyer: never received"), "deny", "high", "R3")


def test_a09_receipt_message_before_delivery_does_not_count():
    v = check(make_case("[2025-03-01] Buyer: got the lamp, thanks"), "escalate", "medium", "R4")
    assert "receipt_before_delivery" in v.flags
    assert "predates the delivery scan" in v.reason


def test_undated_receipt_message_cannot_be_placed_after_delivery():
    v = check(make_case("Buyer: got the lamp, thanks"), "escalate", "medium", "R4")
    assert "receipt_timing_unverified" in v.flags


def test_retracted_receipt_is_a_conflict():
    chat = ("[2025-03-06] Buyer: found it, thanks\n"
            "[2025-03-07] Buyer: sorry, that was a different package, still no lamp")
    v = check(make_case(chat), "escalate", "low", "R3-conflict")
    assert v.flags == ["conflicting_buyer_statements"]


@pytest.mark.parametrize(
    "signer, verdict, conf, flag",
    [
        ("P.SHAH", "deny", "high", None),
        ("J.SMITH", "escalate", "medium", "signature_mismatch"),
        ("FRONT DESK", "escalate", "medium", "signature_unverified"),
    ],
    ids=["match", "a10-mismatch", "unclear"],
)
def test_signed_delivery(signer, verdict, conf, flag):
    tracking = make_tracking(signed_by=signer, notes="signed by recipient")
    v = check(make_case("[2025-03-10] Buyer: never received", tracking=tracking), verdict, conf)
    if flag:
        assert v.flags == [flag] and v.rule_id == "R3-signature"


def test_signature_match_with_other_signer_allegation_is_medium():
    tracking = make_tracking(signed_by="P.SHAH", notes="signed by recipient")
    chat = "[2025-03-10] Buyer: I never got this, someone else must have signed for it"
    check(make_case(chat, tracking=tracking), "deny", "medium", "R3")


def test_signature_is_irrelevant_when_dispute_is_not_non_receipt():
    order = make_order(reason="Wrong item received")
    tracking = make_tracking(signed_by="P.SHAH")
    check(make_case("[2025-03-06] Seller: sorry, I sent the wrong item", order=order, tracking=tracking),
          "refund", "high", "R2")


def test_full_refund_grant_settles():
    check(make_case("[2025-03-10] Seller: refunding you now"), "refund", "high", "R5")


def test_a15_counterfeit_with_seller_refund():
    order = make_order(reason="Suspected counterfeit")
    check(make_case("[2025-03-10] Seller: you're right, I'll refund", order=order), "refund", "high", "R5")


def test_partial_settlement_flags_the_rule_conflict():
    order = make_order(reason="Wrong color")
    chat = ("[2025-03-10] Seller: sorry for the mix-up, want a partial refund?\n"
            "[2025-03-10] Buyer: partial refund is fine")
    v = check(make_case(chat, order=order), "deny", "medium", "R5")
    assert v.flags == ["rule_conflict:R2_vs_R5"]


def test_a11_reopened_settlement_falls_through_to_r2():
    order = make_order(reason="Wrong size shipped")
    chat = ("[2025-03-10] Buyer: wrong size\n"
            "[2025-03-10] Seller: sorry, I sent the wrong size. want a partial refund or an exchange?\n"
            "[2025-03-10] Buyer: partial refund is fine\n"
            "[2025-03-12] Buyer: actually I want a full refund")
    v = check(make_case(chat, order=order), "refund", "high", "R2")
    assert "settlement_reopened" in v.flags


def test_a12_offer_without_reply_is_not_a_settlement():
    order = make_order(reason="Wrong item received")
    check(make_case("[2025-03-10] Seller: want a refund?", order=order), "escalate", "low", "R4")


def test_a14_damage_disputed_by_seller():
    order = make_order(reason="Damaged on arrival")
    v = check(make_case("[2025-03-10] Seller: it was fine when shipped", order=order), "escalate", "medium", "R4")
    assert "seller disputes" in v.reason.lower()
    assert v.missing_info == ["buyer_photos", "pre_ship_condition_record"]


def test_counterfeit_needs_an_authenticator():
    order = make_order(reason="Not authentic")
    v = check(make_case(order=order), "escalate", "high", "R4")
    assert "authentication" in v.missing_info


def test_a16_unknown_reason():
    v = check(make_case(order=make_order(reason="Changed my mind")), "escalate", "low", "R4")
    assert "clear_dispute_reason" in v.missing_info


ADDRESS_CHAT = ("[2025-02-20] Buyer: can you ship this to my PO box instead?\n"
                "[2025-02-20] Seller: sure, updated the address\n"
                "[2025-03-10] Buyer: never got this")
LABEL_NOTE = "left at door - delivered to street address on file at ship time"


def test_address_change_with_unknown_ship_date_escalates():
    v = check(make_case(ADDRESS_CHAT, tracking=make_tracking(notes=LABEL_NOTE)), "escalate", "low", "R1-address")
    assert v.missing_info == ["ship_date", "label_address"]


def test_address_change_before_shipping_is_a_misdelivery():
    tracking = make_tracking(notes=LABEL_NOTE, ship_date=dt.date(2025, 2, 25))
    check(make_case(ADDRESS_CHAT, tracking=tracking), "refund", "high", "R1")


def test_address_change_after_shipping_does_not_trigger_rule_1():
    tracking = make_tracking(notes=LABEL_NOTE, ship_date=dt.date(2025, 2, 18))
    check(make_case(ADDRESS_CHAT, tracking=tracking), "escalate", "medium", "R4")


def test_a_deny_is_never_issued_on_an_ai_only_fact():
    chat = "[2025-03-06] Buyer: love the lamp!\n[2025-03-10] Buyer: never received"
    v = check(make_case(chat, llm_only={"buyer_confirmed_receipt"}), "escalate", "low", "R4-extractors")
    assert "extractor_disagreement" in v.flags
    assert "Only the AI reader found buyer_confirmed_receipt" in v.reason
    assert "would be deny under R3" in v.reason


def test_an_ai_only_fact_can_decide_a_refund_at_medium_confidence():
    order = make_order(reason="Wrong item received")
    case = make_case("[2025-03-06] Seller: I sent the wrong item", order=order, llm_only={"seller_admits_error"})
    v = check(case, "refund", "medium", "R2")
    assert "llm_only_evidence" in v.flags
    assert "found only by the AI reader" in v.reason


def test_disagreement_on_an_unused_fact_changes_nothing():
    order = make_order(reason="Wrong item received")
    case = make_case("[2025-03-06] Seller: I sent the wrong item", order=order,
                     llm_only={"address_change_requested", "buyer_confirmed_receipt"})
    check(case, "refund", "high", "R2")


def test_trace_records_the_rule_path():
    decision = evaluate(make_case())
    assert decision.trace.steps[-1] == "R4 not enough to decide"
    assert decision.trace.steps[0] == "data gate"


def _wrong_item_case(order_id):
    order = make_order(order_id=order_id, reason="Wrong item received", buyer="repeat_buyer")
    return make_case("[2025-03-06] Seller: sorry, I sent the wrong item",
                     order=order, tracking=make_tracking(order_id))


def test_a21_history_lowers_refund_confidence_but_keeps_the_refund():
    cases = [_wrong_item_case(f"N{i}") for i in range(3)]
    verdicts = apply_history(cases, {c.order.order_id: decide(c) for c in cases}, pattern_min=3)
    for verdict in verdicts.values():
        assert verdict.verdict.value == "refund"
        assert verdict.confidence == ConfidenceLevel.MEDIUM
        assert "buyer_pattern" in verdict.flags
        assert "Rule 6" in verdict.reason


def test_history_never_produces_a_deny():
    cases = [make_case(order=make_order(order_id=f"N{i}", buyer="flipper"), tracking=make_tracking(f"N{i}"))
             for i in range(5)]
    verdicts = apply_history(cases, {c.order.order_id: decide(c) for c in cases}, pattern_min=3)
    assert {v.verdict.value for v in verdicts.values()} == {"escalate"}
    assert all(v.review_priority.value == "high" for v in verdicts.values())
    assert all({"buyer_pattern", "carrier_pattern"} <= set(v.flags) for v in verdicts.values())


def test_history_respects_pattern_minimum():
    cases = [_wrong_item_case(f"N{i}") for i in range(3)]
    verdicts = apply_history(cases, {c.order.order_id: decide(c) for c in cases}, pattern_min=4)
    assert all(v.flags == [] for v in verdicts.values())


def test_one_failing_case_does_not_stop_the_run():
    orders = {oid: make_order(order_id=oid) for oid in ("N1", "N2")}
    data = Dataset(orders=orders, tracking={"N2": make_tracking("N2")}, messages={})

    def flaky(order, messages):
        if order.order_id == "N1":
            raise ValueError("bad chat")
        return heuristic_only(order, messages)

    result = resolve_dataset(data, CONFIG, flaky)
    failed, ok = result.verdicts
    assert failed.verdict.value == "escalate" and failed.rule_id == "ERROR"
    assert failed.flags == ["processing_error"] and "bad chat" in failed.reason
    assert ok.verdict.value == "escalate" and ok.rule_id == "R4"


def test_confidence_lower():
    assert confidence.lower(ConfidenceLevel.HIGH) == ConfidenceLevel.MEDIUM
    assert confidence.lower(ConfidenceLevel.LOW) == ConfidenceLevel.LOW
    assert confidence.lower(ConfidenceLevel.HIGH, 2) == ConfidenceLevel.LOW
