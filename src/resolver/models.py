"""Pydantic models for ReLoop Dispute Resolver."""

import datetime as dt
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class DisputeCategory(str, Enum):
    NON_RECEIPT = "non_receipt"
    NOT_SHIPPED = "not_shipped"
    WRONG_ITEM = "wrong_item"
    DAMAGED = "damaged"
    NOT_AS_DESCRIBED = "not_as_described"
    COUNTERFEIT = "counterfeit"
    OTHER = "other"


class TrackingState(str, Enum):
    NEVER_SHIPPED = "never_shipped"
    LOST = "lost"
    STALLED = "stalled"
    IN_TRANSIT = "in_transit"
    MISDELIVERED = "misdelivered"
    DELIVERED_SIGNED = "delivered_signed"
    DELIVERED_UNSIGNED = "delivered_unsigned"
    UNKNOWN = "unknown"


class FactValue(str, Enum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class VerdictType(str, Enum):
    REFUND = "refund"
    DENY = "deny"
    ESCALATE = "escalate"


class ConfidenceLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ReviewPriority(str, Enum):
    NORMAL = "normal"
    HIGH = "high"


class SpeakerRole(str, Enum):
    BUYER = "buyer"
    SELLER = "seller"
    SUPPORT = "support"
    SYSTEM = "system"
    UNKNOWN = "unknown"


class Order(BaseModel):
    order_id: str
    buyer_handle: str = "unknown"
    seller_handle: str = "unknown"
    item: str = "unknown"
    price_usd: Optional[float] = None
    dispute_reason: str = "unknown"
    dispute_filed_date: Optional[dt.date] = None


class Tracking(BaseModel):
    order_id: str
    carrier: str = "unknown"
    signature_required: Optional[bool] = None
    signed_by: Optional[str] = None
    delivery_status: str = "unknown"
    last_scan_date: Optional[dt.date] = None
    last_scan_location: Optional[str] = None
    delivered_date: Optional[dt.date] = None
    delivery_notes: Optional[str] = None
    ship_date: Optional[dt.date] = None  # optional column; resolves the Rule 1 address-change timing


class Message(BaseModel):
    order_id: str
    date: Optional[dt.date] = None
    speaker: Optional[str] = None  # name as written in the chat, e.g. "Buyer" or a handle
    speaker_role: SpeakerRole = SpeakerRole.UNKNOWN
    text: str
    raw: str
    index: int = 0  # position in file, used as a tie-breaker when ordering by date


class Fact(BaseModel):
    value: FactValue = FactValue.UNKNOWN
    quote: Optional[str] = None
    message_date: Optional[dt.date] = None
    source: str = "unknown"


FACT_FIELDS: tuple[str, ...] = (
    "buyer_confirmed_receipt",
    "receipt_names_item",
    "buyer_retracted_receipt",
    "buyer_claims_non_receipt",
    "seller_admits_error",
    "seller_granted_full_refund",
    "remedy_offered",
    "buyer_accepted_remedy",
    "buyer_reopened_after_remedy",
    "seller_disputes_claim",
    "address_change_requested",
    "address_change_confirmed",
    "buyer_alleges_other_signer",
)


FACT_SPEAKER: dict[str, SpeakerRole] = {
    name: SpeakerRole.SELLER
    if name
    in (
        "seller_admits_error",
        "seller_granted_full_refund",
        "remedy_offered",
        "seller_disputes_claim",
        "address_change_confirmed",
    )
    else SpeakerRole.BUYER
    for name in FACT_FIELDS
}


class Facts(BaseModel):
    """Common output contract of every extractor; rules never know which one ran."""

    order_id: str
    buyer_confirmed_receipt: Fact = Field(default_factory=Fact)
    receipt_names_item: Fact = Field(default_factory=Fact)
    buyer_retracted_receipt: Fact = Field(default_factory=Fact)
    buyer_claims_non_receipt: Fact = Field(default_factory=Fact)
    seller_admits_error: Fact = Field(default_factory=Fact)
    seller_granted_full_refund: Fact = Field(default_factory=Fact)
    remedy_offered: Fact = Field(default_factory=Fact)
    buyer_accepted_remedy: Fact = Field(default_factory=Fact)
    buyer_reopened_after_remedy: Fact = Field(default_factory=Fact)
    seller_disputes_claim: Fact = Field(default_factory=Fact)
    address_change_requested: Fact = Field(default_factory=Fact)
    address_change_confirmed: Fact = Field(default_factory=Fact)
    buyer_alleges_other_signer: Fact = Field(default_factory=Fact)
    extractor: str = "unknown"
    # The LLM's reading of the dispute reason; used only when the keyword map finds no category.
    dispute_category: Optional[DisputeCategory] = None

    def is_yes(self, name: str) -> bool:
        return getattr(self, name).value == FactValue.YES


class Verdict(BaseModel):
    order_id: str
    verdict: VerdictType
    confidence: ConfidenceLevel
    rule_id: str
    reason: str
    evidence: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    review_priority: ReviewPriority = ReviewPriority.NORMAL
    extractor_used: str = "unknown"
