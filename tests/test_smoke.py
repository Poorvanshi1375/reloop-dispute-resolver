import datetime as dt

import pytest
from pydantic import ValidationError

from resolver import models
from resolver.models import (
    FACT_FIELDS,
    ConfidenceLevel,
    Fact,
    Facts,
    FactValue,
    Message,
    Order,
    SpeakerRole,
    Tracking,
    Verdict,
    VerdictType,
)


def test_package_imports():
    import resolver

    assert resolver.__version__


def test_order_from_csv_like_row():
    order = Order(
        order_id="X1",
        buyer_handle="buyer_a",
        seller_handle="seller_b",
        item="Widget",
        price_usd="95.00",
        dispute_reason="Never received",
        dispute_filed_date="2025-01-07",
    )
    assert order.price_usd == 95.0
    assert order.dispute_filed_date == dt.date(2025, 1, 7)


def test_tracking_optional_fields_default_to_none():
    t = Tracking(order_id="X1", delivery_status="Delivered")
    assert t.signed_by is None
    assert t.delivered_date is None
    assert t.signature_required is None


def test_message_without_date():
    m = Message(order_id="X1", speaker_role="buyer", text="hi", raw="Buyer: hi")
    assert m.date is None
    assert m.speaker_role == SpeakerRole.BUYER


def test_facts_default_to_unknown_and_match_spec_fields():
    facts = Facts(order_id="X1")
    for name in FACT_FIELDS:
        assert getattr(facts, name).value == FactValue.UNKNOWN
    spec_fields = set(Facts.model_fields) - {"order_id", "extractor", "dispute_category"}
    assert spec_fields == set(FACT_FIELDS)


def test_facts_is_yes():
    facts = Facts(
        order_id="X1",
        buyer_confirmed_receipt=Fact(value="yes", quote="got it", message_date="2025-01-05"),
    )
    assert facts.is_yes("buyer_confirmed_receipt")
    assert not facts.is_yes("seller_admits_error")


def test_verdict_roundtrip_json():
    v = Verdict(
        order_id="X1",
        verdict="escalate",
        confidence="low",
        rule_id="R3-conflict",
        reason="Conflicting buyer statements",
        evidence=["[2025-01-19] found it!"],
        flags=["conflicting_buyer_statements"],
        missing_info=["delivery_photo_or_gps"],
    )
    assert v.verdict == VerdictType.ESCALATE
    assert v.confidence == ConfidenceLevel.LOW
    assert Verdict.model_validate_json(v.model_dump_json()) == v


def test_invalid_enum_rejected():
    with pytest.raises(ValidationError):
        Fact(value="maybe")
    with pytest.raises(ValidationError):
        Verdict(order_id="X1", verdict="partial", confidence="high", rule_id="R1", reason="x")


def test_models_module_exports():
    for name in ("Order", "Tracking", "Message", "Fact", "Facts", "Verdict"):
        assert hasattr(models, name)
