import datetime as dt
from pathlib import Path

import pytest

from resolver.loaders import load_dataset
from resolver.models import DisputeCategory as C
from resolver.models import Tracking
from resolver.models import TrackingState as S
from resolver.normalize import (
    categorize_dispute,
    delivered_to_label_address,
    stall_age_days,
    tracking_state,
)

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample"
FILED = dt.date(2025, 3, 20)


@pytest.mark.parametrize(
    "reason, expected",
    [
        ("Never received", C.NON_RECEIPT),
        ("not delivered", C.NON_RECEIPT),
        ("Package missing", C.NON_RECEIPT),
        ("Item never arrived", C.NON_RECEIPT),
        ("Haven't received my order", C.NON_RECEIPT),
        ("Delivered to wrong address", C.NON_RECEIPT),
        ("Seller unresponsive - never shipped", C.NOT_SHIPPED),
        ("Item not shipped yet", C.NOT_SHIPPED),
        ("No tracking movement", C.NOT_SHIPPED),
        ("Wrong item received", C.WRONG_ITEM),
        ("Wrong size shipped", C.WRONG_ITEM),
        ("Wrong color", C.WRONG_ITEM),
        ("wrong colour", C.WRONG_ITEM),
        ("Not what I ordered", C.WRONG_ITEM),
        ("Damaged on arrival", C.DAMAGED),
        ("Arrived broken", C.DAMAGED),
        ("Arrived - does not power on", C.DAMAGED),
        ("Arrived – doesn’t turn on", C.DAMAGED),
        ("Defective", C.DAMAGED),
        ("Not as described", C.NOT_AS_DESCRIBED),
        ("Condition worse than listed", C.NOT_AS_DESCRIBED),
        ("Suspected counterfeit", C.COUNTERFEIT),
        ("Fake", C.COUNTERFEIT),
        ("Not authentic", C.COUNTERFEIT),
        ("Changed my mind", C.OTHER),
        ("unknown", C.OTHER),
        ("", C.OTHER),
        (None, C.OTHER),
    ],
)
def test_categorize_dispute(reason, expected):
    assert categorize_dispute(reason) == expected


def _tracking(status, notes=None, signed_by=None, last_scan=None):
    return Tracking(
        order_id="T1",
        delivery_status=status,
        delivery_notes=notes,
        signed_by=signed_by,
        last_scan_date=last_scan,
    )


def _days_before(days):
    return FILED - dt.timedelta(days=days)


@pytest.mark.parametrize(
    "tracking, expected",
    [
        (None, S.UNKNOWN),
        (_tracking("unknown"), S.UNKNOWN),
        (_tracking(""), S.UNKNOWN),
        (_tracking("Exception"), S.UNKNOWN),
        (_tracking("Customs review"), S.UNKNOWN),
        (_tracking("Label Created", "never picked up by carrier"), S.NEVER_SHIPPED),
        (_tracking("Pre-Transit"), S.NEVER_SHIPPED),
        (_tracking("Awaiting pickup"), S.NEVER_SHIPPED),
        (_tracking("Shipping info sent", "no scans after label creation"), S.NEVER_SHIPPED),
        (_tracking("Lost"), S.LOST),
        (_tracking("Returned to Sender"), S.LOST),
        (_tracking("Exception", "package lost in network"), S.LOST),
        (_tracking("In Transit", "possibly lost", last_scan=_days_before(2)), S.IN_TRANSIT),
        (_tracking("In Transit", "never picked up", last_scan=_days_before(2)), S.IN_TRANSIT),
        (_tracking("In Transit", last_scan=_days_before(10)), S.STALLED),
        (_tracking("In Transit", last_scan=_days_before(7)), S.STALLED),
        (_tracking("In Transit", last_scan=_days_before(6)), S.IN_TRANSIT),
        (_tracking("In Transit"), S.IN_TRANSIT),
        (_tracking("Out for Delivery", last_scan=_days_before(1)), S.IN_TRANSIT),
        (_tracking("Delivered", "delivered to neighbour at 14B"), S.MISDELIVERED),
        (_tracking("Delivered", "left at wrong address"), S.MISDELIVERED),
        (_tracking("Delivered", "left with neighbor as requested by buyer"), S.DELIVERED_UNSIGNED),
        (_tracking("Delivered", "signed by recipient", signed_by="O.DAVIS"), S.DELIVERED_SIGNED),
        (_tracking("delivered", "left at door"), S.DELIVERED_UNSIGNED),
        (_tracking("DELIVERED", "in mailbox"), S.DELIVERED_UNSIGNED),
        (_tracking("Delivered", signed_by="  "), S.DELIVERED_UNSIGNED),
        (_tracking("Undelivered"), S.UNKNOWN),
        (_tracking("Not delivered", last_scan=_days_before(1)), S.UNKNOWN),
    ],
)
def test_tracking_state(tracking, expected):
    assert tracking_state(tracking, FILED) == expected


def test_stall_threshold_is_configurable():
    tracking = _tracking("In Transit", last_scan=_days_before(5))
    assert tracking_state(tracking, FILED, stall_days=7) == S.IN_TRANSIT
    assert tracking_state(tracking, FILED, stall_days=5) == S.STALLED


def test_stall_age_is_measured_against_dispute_date_not_today():
    old = _tracking("In Transit", last_scan=dt.date(2019, 1, 1))
    assert stall_age_days(old, dt.date(2019, 1, 3)) == 2
    assert tracking_state(old, dt.date(2019, 1, 3)) == S.IN_TRANSIT


def test_stall_age_unknown_without_dates():
    assert stall_age_days(_tracking("In Transit"), FILED) is None
    assert stall_age_days(_tracking("In Transit", last_scan=FILED), None) is None
    assert stall_age_days(None, FILED) is None
    assert tracking_state(_tracking("In Transit", last_scan=_days_before(30)), None) == S.IN_TRANSIT


@pytest.mark.parametrize(
    "notes, expected",
    [
        ("left at door no signature - delivered to street address on file at ship time", True),
        ("delivered to original shipping address", True),
        ("left at door", False),
        (None, False),
    ],
)
def test_delivered_to_label_address(notes, expected):
    assert delivered_to_label_address(_tracking("Delivered", notes)) is expected


def test_sample_categories_and_states():
    data = load_dataset(SAMPLE)
    observed = {
        oid: (
            categorize_dispute(order.dispute_reason).value,
            tracking_state(data.tracking.get(oid), order.dispute_filed_date).value,
        )
        for oid, order in data.orders.items()
    }
    unsigned, signed = "delivered_unsigned", "delivered_signed"
    assert observed == {
        "D1001": ("non_receipt", unsigned),
        "D1002": ("wrong_item", signed),
        "D1003": ("non_receipt", unsigned),
        "D1004": ("damaged", unsigned),
        "D1005": ("non_receipt", "in_transit"),
        "D1006": ("not_as_described", unsigned),
        "D1007": ("wrong_item", signed),
        "D1008": ("non_receipt", unsigned),
        "D1009": ("non_receipt", unsigned),
        "D1010": ("non_receipt", signed),
        "D1011": ("damaged", unsigned),
        "D1012": ("not_shipped", "never_shipped"),
        "D1013": ("non_receipt", unsigned),
        "D1014": ("counterfeit", signed),
        "D1015": ("non_receipt", unsigned),
        "D1016": ("wrong_item", unsigned),
        "D1017": ("non_receipt", unsigned),
        "D1018": ("non_receipt", signed),
        "D1019": ("damaged", signed),
        "D1020": ("wrong_item", unsigned),
    }
    assert stall_age_days(data.tracking["D1005"], data.orders["D1005"].dispute_filed_date) == 2
    label_address = [oid for oid, t in data.tracking.items() if delivered_to_label_address(t)]
    assert label_address == ["D1015"]


@pytest.mark.parametrize(
    "signer, handle, expected",
    [
        ("S.KAPOOR", "sam_k", "match"),
        ("O.DAVIS", "owen_d", "match"),
        ("D.W.", "derek_w", "match"),
        ("L.C.", "liang_c", "match"),
        ("S.KAPOOR", "skapoor", "match"),
        ("KAPOOR", "sam_kapoor", "match"),
        ("J.SMITH", "priya_s", "mismatch"),
        ("M.JONES", "sam_k", "mismatch"),
        ("S.JONES", "sam_k", "unclear"),
        ("J.KAPOOR", "sam_kapoor", "unclear"),
        ("KAPOOR", "sam_k", "unclear"),
        ("FRONT DESK", "sam_k", "unclear"),
        ("S.KAPOOR", "unknown", "unclear"),
        ("", "sam_k", "unclear"),
    ],
)
def test_signature_match(signer, handle, expected):
    from resolver.normalize import signature_match

    assert signature_match(signer, handle) == expected


@pytest.mark.parametrize("signed_by", ["LEFT AT DOOR", "left in mailbox", "No signature", "SAFE PLACE"])
def test_drop_off_note_in_signature_field_is_not_a_signature(signed_by):
    from resolver.normalize import real_signer

    tracking = _tracking("Delivered", signed_by=signed_by)
    assert real_signer(tracking) is None
    assert tracking_state(tracking, FILED) == S.DELIVERED_UNSIGNED


@pytest.mark.parametrize("reason", ["Package arrived empty", "Empty box", "Nothing inside the parcel"])
def test_empty_package_is_not_as_described_not_non_receipt(reason):
    assert categorize_dispute(reason) == C.NOT_AS_DESCRIBED
