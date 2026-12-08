"""Evidence-based confidence, never a model probability.

high   = a hard signal with no contradiction
medium = one weak or contested signal
low    = sources conflict
For an escalation, confidence says how clearly the case needs a human.
"""

from .models import ConfidenceLevel

HIGH, MEDIUM, LOW = ConfidenceLevel.HIGH, ConfidenceLevel.MEDIUM, ConfidenceLevel.LOW
_ORDER = (LOW, MEDIUM, HIGH)


def lower(level: ConfidenceLevel, steps: int = 1) -> ConfidenceLevel:
    return _ORDER[max(0, _ORDER.index(level) - steps)]


def receipt_admission(names_item: bool, signed: bool) -> ConfidenceLevel:
    """Buyer's own receipt message: item-specific or backed by a signature is a hard signal."""
    return HIGH if names_item or signed else MEDIUM


def signature_deny(buyer_alleges_other_signer: bool) -> ConfidenceLevel:
    """A matching signature confirms delivery, but an initials match is weak against a contrary claim."""
    return MEDIUM if buyer_alleges_other_signer else HIGH
