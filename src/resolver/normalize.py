"""Map raw dispute reasons and carrier records onto the enums the rule engine reads."""

import datetime as dt
import re
from typing import Optional

from .models import DisputeCategory, Tracking, TrackingState

DEFAULT_STALL_DAYS = 7


def _text(value: Optional[str]) -> str:
    if not value:
        return ""
    text = value.lower().replace("’", "'").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", text).strip()


def _any(patterns: tuple[str, ...], text: str) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


# Checked in this order: the first category with a match wins.
_CATEGORY_PATTERNS: tuple[tuple[DisputeCategory, tuple[str, ...]], ...] = (
    (
        DisputeCategory.COUNTERFEIT,
        (r"counterfeit", r"\bfake\b", r"not (?:authentic|genuine)", r"inauthentic", r"replica",
         r"knock-?off", r"\bbootleg\b"),
    ),
    (
        DisputeCategory.NOT_SHIPPED,
        (r"(?:never|not|hasn't|has not|didn't|did not|wasn't|was not) (?:been )?(?:shipped|dispatched|sent)",
         r"unshipped", r"seller (?:is )?unresponsive", r"no tracking", r"tracking (?:never|hasn't|has not) (?:moved|updated)"),
    ),
    (
        DisputeCategory.NON_RECEIPT,
        (r"(?:never|not|haven't|have not|didn't|did not) (?:yet )?(?:received|arrived|arrive|delivered|got|get|receive)",
         r"never came", r"(?:package|parcel|item|order|shipment) (?:is )?(?:missing|lost|stolen)",
         r"(?:missing|lost|stolen) (?:package|parcel|item|order|shipment)", r"lost in transit",
         r"(?:wrong|different) address", r"\bnon-?receipt\b", r"\bnot delivered\b", r"\binr\b"),
    ),
    (
        DisputeCategory.WRONG_ITEM,
        (r"\bwrong\b", r"\bincorrect\b", r"different (?:item|product|model|size|colou?r)",
         r"not what i ordered", r"\bmismatch"),
    ),
    (
        DisputeCategory.DAMAGED,
        (r"damage", r"\bbroken\b", r"\bbroke\b", r"crack", r"shatter", r"snapped", r"defective", r"faulty",
         r"(?:does not|doesn't|won't|will not|did not|didn't) (?:power|turn|switch|work|start|boot)",
         r"not (?:working|functioning)", r"stopped working", r"dead on arrival", r"\bdoa\b", r"malfunction",
         r"\bdead\b"),
    ),
    (
        DisputeCategory.NOT_AS_DESCRIBED,
        (r"as described", r"as pictured", r"as listed", r"\bcondition\b", r"worse than", r"misrepresent",
         r"different from (?:the )?(?:listing|description|photos?)", r"\bused\b", r"scratch", r"stain",
         r"missing (?:parts|pieces|accessories)", r"incomplete",
         r"\bempty\b", r"nothing (?:was )?inside", r"(?:missing|no) (?:contents|item) (?:in|from|inside)"),
    ),
)


def categorize_dispute(reason: Optional[str]) -> DisputeCategory:
    text = _text(reason)
    for category, patterns in _CATEGORY_PATTERNS:
        if _any(patterns, text):
            return category
    return DisputeCategory.OTHER


_MISDELIVERED = (
    r"(?:wrong|different|incorrect) (?:address|house|unit|apartment|apt|building|recipient|door)",
    r"misdeliver", r"mis-deliver", r"neighbou?r", r"next door",
)
_CONSENTED = (r"with (?:buyer'?s? |recipient'?s? )?(?:consent|permission)", r"as requested", r"per (?:buyer|recipient)",
              r"buyer (?:asked|requested)")
_LOST = (
    r"\blost\b", r"return(?:ed|ing)? to sender", r"\brts\b", r"undeliverable", r"destroyed", r"disposed",
)
_NEVER_SHIPPED = (
    r"label (?:created|printed)", r"pre-?transit", r"shipment information received", r"information received",
    r"awaiting (?:carrier )?pick-?up", r"(?:never|not yet|not) picked up", r"no scans? after label",
)
_IN_TRANSIT = (
    r"in[ -]?transit", r"out for delivery", r"on (?:its|the) way", r"arrived at", r"departed", r"\bpicked up\b",
    r"accepted", r"at (?:a )?(?:facility|hub|depot)", r"processing", r"delivery attempted",
    r"attempted delivery", r"\bdelayed\b", r"held at", r"\bshipped\b",
)
_DELIVERED = r"\bdelivered\b"
_NOT_DELIVERED = r"(?:\bnot|\bnever|\bun) ?(?:yet )?delivered|out for delivery|attempted"
_LABEL_ADDRESS = (
    r"address on file", r"on file at (?:ship|shipping|label)", r"original (?:shipping )?address",
    r"label address", r"address (?:on|from) (?:the )?label", r"previous address", r"old address",
)


def stall_age_days(tracking: Optional[Tracking], dispute_filed_date: Optional[dt.date]) -> Optional[int]:
    """Days between the last carrier scan and the dispute date; never measured against today."""
    if tracking is None or tracking.last_scan_date is None or dispute_filed_date is None:
        return None
    return (dispute_filed_date - tracking.last_scan_date).days


# A signature field that records how the parcel was left, not who signed, is not a signature.
_DROP_OFF_NOTE = re.compile(
    r"\b(?:left|door|porch|mailbox|letterbox|safe ?place|garage|locker|doorstep|no signature|unsigned|"
    r"contactless|not required|signature waived)\b",
    re.IGNORECASE,
)


def real_signer(tracking: Optional[Tracking]) -> Optional[str]:
    if tracking is None or not tracking.signed_by or not tracking.signed_by.strip():
        return None
    if _DROP_OFF_NOTE.search(tracking.signed_by):
        return None
    return tracking.signed_by.strip()


def _is_delivered(status: str) -> bool:
    return bool(re.search(_DELIVERED, status)) and not re.search(_NOT_DELIVERED, status)


def tracking_state(
    tracking: Optional[Tracking],
    dispute_filed_date: Optional[dt.date] = None,
    stall_days: int = DEFAULT_STALL_DAYS,
) -> TrackingState:
    if tracking is None:
        return TrackingState.UNKNOWN
    status = _text(tracking.delivery_status)
    notes = _text(tracking.delivery_notes)
    if status in ("", "unknown"):
        return TrackingState.UNKNOWN

    if _is_delivered(status):
        combined = f"{status} {notes}"
        if _any(_MISDELIVERED, combined) and not _any(_CONSENTED, combined):
            return TrackingState.MISDELIVERED
        if real_signer(tracking):
            return TrackingState.DELIVERED_SIGNED
        return TrackingState.DELIVERED_UNSIGNED

    if _any(_LOST, status) or (re.search(r"exception|alert|problem", status) and _any(_LOST, notes)):
        return TrackingState.LOST
    moving = _any(_IN_TRANSIT, status)
    if _any(_NEVER_SHIPPED, status) or (not moving and _any(_NEVER_SHIPPED, notes)):
        return TrackingState.NEVER_SHIPPED
    if moving:
        age = stall_age_days(tracking, dispute_filed_date)
        if age is not None and age >= stall_days:
            return TrackingState.STALLED
        return TrackingState.IN_TRANSIT
    return TrackingState.UNKNOWN


SIGNATURE_MATCH, SIGNATURE_MISMATCH, SIGNATURE_UNCLEAR = "match", "mismatch", "unclear"
_GENERIC_SIGNERS = frozenset(
    "recipient resident occupant front desk frontdesk mailroom reception concierge neighbor neighbour staff "
    "building office manager security".split()
)


def signature_match(signed_by: Optional[str], buyer_handle: Optional[str]) -> str:
    """Weak check of a carrier signature against the buyer handle: match, mismatch or unclear.

    Compares the signer's first initial with the handle's first part, and the signer's surname (or its
    initial) with the rest of the handle. Never treated as proof of identity.
    """
    signer = [p for p in re.split(r"[^a-z]+", (signed_by or "").lower()) if p]
    handle = [p for p in re.split(r"[^a-z]+", (buyer_handle or "").lower()) if p]
    if not signer or not handle or buyer_handle == "unknown" or _GENERIC_SIGNERS.intersection(signer):
        return SIGNATURE_UNCLEAR

    joined = "".join(handle)
    first, last = signer[0], (signer[-1] if len(signer) > 1 else None)
    if last is None:
        return SIGNATURE_MATCH if len(first) >= 3 and first in joined else SIGNATURE_UNCLEAR

    first_ok = first[0] == handle[0][0]
    surname_in_handle = len(last) >= 3 and last in joined
    surname_initial_ok = len(handle) > 1 and last[0] == handle[1][0]
    if first_ok and (surname_initial_ok or surname_in_handle):
        return SIGNATURE_MATCH
    if not first_ok and not surname_in_handle:
        return SIGNATURE_MISMATCH
    return SIGNATURE_UNCLEAR


def delivered_to_label_address(tracking: Optional[Tracking]) -> bool:
    """True when the carrier says it delivered to the address printed at ship time, not a later one."""
    if tracking is None:
        return False
    return _any(_LABEL_ADDRESS, _text(tracking.delivery_notes))
