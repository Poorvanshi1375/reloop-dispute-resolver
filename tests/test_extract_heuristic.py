import datetime as dt
from pathlib import Path

import pytest

from resolver.chat_parser import parse_chat
from resolver.extract_heuristic import extract_facts, item_tokens, mentions_item
from resolver.loaders import load_dataset
from resolver.models import FACT_FIELDS, FactValue, Order

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample"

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
ADDR_REQ = "address_change_requested"
ADDR_OK = "address_change_confirmed"
OTHER_SIGNER = "buyer_alleges_other_signer"

SAMPLE_YES = {
    "D1001": {RECEIPT, NAMES_ITEM, CLAIM},
    "D1002": {ADMITS},
    "D1003": {CLAIM},
    "D1004": {RECEIPT, NAMES_ITEM, GRANT},
    "D1005": {GRANT},
    "D1006": {DISPUTES},
    "D1007": {RECEIPT, ADMITS, GRANT},
    "D1008": {CLAIM},
    "D1009": {RECEIPT, RETRACTED, CLAIM},
    "D1010": {CLAIM, DISPUTES, OTHER_SIGNER},
    "D1011": {ADMITS, GRANT},
    "D1012": set(),
    "D1013": {CLAIM},
    "D1014": {DISPUTES},
    "D1015": {CLAIM, ADDR_REQ, ADDR_OK},
    "D1016": {RECEIPT, ADMITS, OFFER, ACCEPTED},
    "D1017": {CLAIM},
    "D1018": {RECEIPT, NAMES_ITEM, CLAIM},
    "D1019": {ADMITS, GRANT},
    "D1020": {ADMITS, GRANT, OFFER},
}


@pytest.fixture(scope="module")
def sample():
    data = load_dataset(SAMPLE)
    return {oid: extract_facts(order, data.messages[oid]) for oid, order in data.orders.items()}


def _yes(facts):
    return {name for name in FACT_FIELDS if facts.is_yes(name)}


@pytest.mark.parametrize("order_id", sorted(SAMPLE_YES))
def test_sample_yes_facts(sample, order_id):
    assert _yes(sample[order_id]) == SAMPLE_YES[order_id]


def test_every_yes_fact_quotes_the_chat_verbatim(sample):
    chat = (SAMPLE / "support_chat.txt").read_text(encoding="utf-8")
    for facts in sample.values():
        assert facts.extractor == "heuristic"
        for name in FACT_FIELDS:
            fact = getattr(facts, name)
            if fact.value == FactValue.YES:
                assert fact.quote and fact.quote in chat, (facts.order_id, name)
                assert fact.message_date is not None
                assert fact.source == "heuristic"
            else:
                assert fact.quote is None


def test_sample_dates_and_quotes_that_rules_depend_on(sample):
    d1001 = sample["D1001"].buyer_confirmed_receipt
    assert d1001.message_date == dt.date(2025, 1, 5)
    assert d1001.quote == "just got the camera, looks great!"

    d1009 = sample["D1009"]
    assert d1009.buyer_confirmed_receipt.message_date == dt.date(2025, 1, 19)
    assert d1009.buyer_retracted_receipt.message_date == dt.date(2025, 1, 20)
    assert "different package" in d1009.buyer_retracted_receipt.quote

    assert sample["D1018"].buyer_confirmed_receipt.message_date == dt.date(2025, 2, 13)
    assert sample["D1015"].address_change_confirmed.message_date == dt.date(2025, 1, 30)


def test_no_versus_unknown(sample):
    d1003 = sample["D1003"]  # buyer spoke, seller never did
    assert d1003.buyer_confirmed_receipt.value == FactValue.NO
    assert d1003.seller_admits_error.value == FactValue.UNKNOWN
    assert d1003.receipt_names_item.value == FactValue.UNKNOWN  # no admission to inspect
    assert d1003.buyer_accepted_remedy.value == FactValue.UNKNOWN  # nothing was offered

    d1016 = sample["D1016"]
    assert d1016.buyer_reopened_after_remedy.value == FactValue.NO
    assert d1016.seller_granted_full_refund.value == FactValue.NO

    d1001 = sample["D1001"]
    assert d1001.buyer_retracted_receipt.value == FactValue.NO


def test_no_chat_means_everything_unknown():
    facts = extract_facts(Order(order_id="X1", item="Lamp"), [])
    assert all(getattr(facts, name).value == FactValue.UNKNOWN for name in FACT_FIELDS)


def _facts(chat: str, item: str = "Blue Kettle"):
    blocks, _ = parse_chat(f"=== X1 ===\n{chat}")
    return extract_facts(Order(order_id="X1", item=item), blocks.get("X1", []))


def test_a07_new_wording_for_seller_fault():
    facts = _facts(
        "[2025-03-01] Buyer: these are the red ones, I ordered green\n"
        "[2025-03-01] Seller: my bad, packed the wrong colourway\n",
        item="Running Shoes",
    )
    assert facts.is_yes(ADMITS)
    assert not facts.is_yes(GRANT)


def test_a08_receipt_then_bare_claim_is_not_a_retraction():
    facts = _facts(
        "[2025-03-02] Buyer: received it yesterday, thanks!\n"
        "[2025-03-05] Buyer: I never received my order, I want a refund\n"
    )
    assert facts.is_yes(RECEIPT)
    assert facts.buyer_confirmed_receipt.message_date == dt.date(2025, 3, 2)
    assert facts.is_yes(CLAIM)
    assert facts.buyer_retracted_receipt.value == FactValue.NO


def test_a11_accepted_partial_refund_then_reopened():
    facts = _facts(
        "[2025-03-01] Buyer: wrong size\n"
        "[2025-03-01] Seller: sorry! want a partial refund or an exchange?\n"
        "[2025-03-01] Buyer: partial refund is fine\n"
        "[2025-03-03] Buyer: actually I want a full refund\n"
    )
    assert facts.is_yes(OFFER) and facts.is_yes(ACCEPTED) and facts.is_yes(REOPENED)
    assert not facts.is_yes(GRANT)


def test_a12_refund_offered_as_question_is_not_a_grant():
    facts = _facts(
        "[2025-03-01] Buyer: the kettle leaks\n"
        "[2025-03-01] Seller: want a refund?\n"
    )
    assert facts.is_yes(OFFER)
    assert facts.seller_granted_full_refund.value == FactValue.NO
    assert facts.buyer_accepted_remedy.value == FactValue.NO
    assert facts.buyer_reopened_after_remedy.value == FactValue.UNKNOWN


def test_a13_negation_traps():
    facts = _facts(
        "[2025-03-01] Buyer: I didn't say I got it\n"
        "[2025-03-02] Buyer: not received yet\n"
    )
    assert facts.buyer_confirmed_receipt.value == FactValue.NO
    assert facts.is_yes(CLAIM)


@pytest.mark.parametrize(
    "line",
    [
        "Buyer: has it arrived?",
        "Buyer: did you get my message?",
        "Buyer: received your message, will wait",
        "Buyer: ok got it, thanks for explaining",
        "Buyer: I'll let you know if it arrives",
        "Buyer: will tell you once I've received it",
        "Buyer: haven't gotten anything",
        "Buyer: it never showed up",
        "Buyer: nothing arrived",
        "Seller: glad it arrived!",
    ],
)
def test_not_a_receipt_admission(line):
    assert not _facts(line).is_yes(RECEIPT)


@pytest.mark.parametrize(
    "line",
    [
        "Buyer: No, I got it",
        "Buyer: oh never mind, found it",
        "Buyer: just got the kettle",
        "Buyer: it came today",
        "Buyer: package showed up this morning",
        "Buyer: received, thanks",
        "Buyer: picked it up from the locker",
    ],
)
def test_receipt_admission(line):
    assert _facts(line).is_yes(RECEIPT)


def test_receipt_names_item_singular_plural_and_absent():
    assert _facts("Buyer: love the kettles", item="Blue Kettle").is_yes(NAMES_ITEM)
    assert _facts("Buyer: got the plate today", item="Weight Plates").is_yes(NAMES_ITEM)
    no_item = _facts("Buyer: just got it", item="Blue Kettle")
    assert no_item.receipt_names_item.value == FactValue.NO


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Seller: it's not my fault, it shipped fine", False),
        ("Seller: I didn't send the wrong item", False),
        ("Seller: did I send the wrong size?", False),
        ("Seller: you're right, I sent the wrong size", True),
        ("Seller: mislabelled it, sorry", True),
        ("Seller: that's on us", True),
    ],
)
def test_seller_admission(line, expected):
    assert _facts(line).is_yes(ADMITS) is expected


@pytest.mark.parametrize(
    "line, grant, offer",
    [
        ("Seller: I've refunded you", True, False),
        ("Seller: refund is on its way", True, False),
        ("Seller: I'll refund you once you send it back", False, True),
        ("Seller: I can't refund this", False, False),
        ("Seller: not refunding, sorry", False, False),
        ("Seller: I can offer a 20% discount", False, True),
        ("Seller: I'll send you a replacement", False, True),
        ("Seller: no exchange possible", False, False),
    ],
)
def test_grant_versus_offer(line, grant, offer):
    facts = _facts(line)
    assert facts.is_yes(GRANT) is grant
    assert facts.is_yes(OFFER) is offer


def test_acceptance_that_also_reopens_is_not_acceptance():
    facts = _facts(
        "[2025-03-01] Seller: how about a partial refund?\n"
        "[2025-03-01] Buyer: ok but I want a full refund\n"
    )
    assert facts.buyer_accepted_remedy.value == FactValue.NO
    assert facts.buyer_reopened_after_remedy.value == FactValue.UNKNOWN


def test_acceptance_must_follow_the_offer():
    facts = _facts(
        "[2025-03-01] Buyer: sounds good\n"
        "[2025-03-02] Seller: want an exchange?\n"
    )
    assert facts.is_yes(OFFER)
    assert facts.buyer_accepted_remedy.value == FactValue.NO


def test_retraction_must_follow_the_admission():
    facts = _facts(
        "[2025-03-01] Buyer: I think I mixed up two orders\n"
        "[2025-03-02] Buyer: found it on the porch\n"
    )
    assert facts.is_yes(RECEIPT)
    assert facts.buyer_retracted_receipt.value == FactValue.NO


def test_address_change_refused():
    facts = _facts(
        "[2025-03-01] Buyer: can you send it to my office instead?\n"
        "[2025-03-01] Seller: sorry, it already shipped\n"
    )
    assert facts.is_yes(ADDR_REQ)
    assert facts.address_change_confirmed.value == FactValue.NO


def test_unknown_speakers_are_ignored():
    facts = _facts("[2025-03-01] Mike: I got it, thanks\nSupport: we refunded you\n")
    assert all(getattr(facts, name).value == FactValue.UNKNOWN for name in FACT_FIELDS)


def test_hinglish_stays_unknown_offline():
    facts = _facts("[2025-03-01] Buyer: bhai item nahi mila abhi tak\n")
    assert facts.buyer_confirmed_receipt.value == FactValue.NO
    assert not facts.is_yes(CLAIM)


def test_item_tokens():
    assert item_tokens("Vintage Camera") == ["camera"]
    assert item_tokens("Comic Book Lot") == ["comic", "book"]
    assert item_tokens("unknown") == []
    assert not mentions_item("does it come with a case?", "Phone Case")


@pytest.mark.parametrize("line", [
    "Seller: I packed it myself and the lens was definitely in there when it left",
    "Seller: it was in the box when I sealed it",
])
def test_seller_pushback_on_empty_box(line):
    assert _facts(line).is_yes(DISPUTES)


def test_talking_about_fit_implies_receipt():
    assert _facts("Buyer: the coat fits perfectly, thanks!", item="Wool Coat").is_yes(NAMES_ITEM)
    assert not _facts("Buyer: hope it fits well").is_yes(RECEIPT)


@pytest.mark.parametrize(
    "fact, quote, rejected",
    [
        ("buyer_retracted_receipt", "wait, actually I never received this order, I need a refund", True),
        ("buyer_retracted_receipt", "sorry, that was my neighbour's parcel, mine never came", False),
        ("buyer_confirmed_receipt", "has it arrived?", True),
        ("buyer_confirmed_receipt", "I never got this", True),
        ("buyer_confirmed_receipt", "parcel's here, cheers", False),
        ("seller_granted_full_refund", "want a refund?", True),
        ("seller_granted_full_refund", "I'll refund once you send it back", True),
        ("seller_granted_full_refund", "refunding you now", False),
        ("buyer_accepted_remedy", "ok but I want a full refund", True),
        ("buyer_accepted_remedy", "20% off works for me", False),
        ("seller_admits_error", "anything at all", False),
    ],
)
def test_definition_conflict(fact, quote, rejected):
    from resolver.extract_heuristic import definition_conflict

    assert (definition_conflict(fact, quote) is not None) is rejected
