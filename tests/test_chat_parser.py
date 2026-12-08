import datetime as dt
from pathlib import Path

import pytest

from resolver.chat_parser import parse_chat
from resolver.models import SpeakerRole

ROOT = Path(__file__).resolve().parents[1]
FORMATS = ROOT / "tests" / "fixtures" / "formats"
SAMPLE_CHAT = ROOT / "data" / "sample" / "support_chat.txt"

BUYER, SELLER = SpeakerRole.BUYER, SpeakerRole.SELLER
PARTICIPANTS = {
    "T2001": ("buyer_one", "seller_one"),
    "T2002": ("buyer_two", "seller_two"),
    "T2005": ("buyer_five", "seller_one"),
}


@pytest.fixture(scope="module")
def drift():
    text = (FORMATS / "chat_drift.txt").read_bytes().decode("utf-8")
    assert "\r\n" in text
    return parse_chat(text, PARTICIPANTS)


@pytest.fixture(scope="module")
def sample():
    blocks, warnings = parse_chat(SAMPLE_CHAT.read_text(encoding="utf-8"))
    assert warnings == []
    return blocks


def test_sample_has_every_block(sample):
    assert len(sample) == 20
    assert all(sample[oid] for oid in sample)
    assert sum(len(messages) for messages in sample.values()) == 41


def test_sample_messages_are_dated_and_roled(sample):
    for messages in sample.values():
        for message in messages:
            assert message.date is not None
            assert message.speaker_role in (BUYER, SELLER)


def test_sample_retraction_sequence_kept_in_order(sample):
    messages = sample["D1009"]
    assert [m.date for m in messages] == [
        dt.date(2025, 1, 18),
        dt.date(2025, 1, 19),
        dt.date(2025, 1, 20),
    ]
    assert messages[1].text.startswith("oh never mind, found it!")
    assert all(m.speaker_role == BUYER for m in messages)


def test_mid_line_brackets_are_text_not_dates(sample):
    first = sample["D1015"][0]
    assert first.date == dt.date(2025, 1, 30)
    assert first.text.endswith("[PO Box 4471]")
    assert sample["D1015"][1].speaker_role == SELLER


def test_text_and_raw(sample):
    message = sample["D1002"][1]
    assert message.raw.startswith("[2025-01-08] Seller:")
    assert message.text.startswith("oh no, I think I mixed up your order")
    assert message.speaker == "Seller"


def test_all_header_styles(drift):
    blocks, _ = drift
    assert list(blocks) == ["T2001", "T2002", "T2003", "T2004", "T2005", "T9999"]


def test_blank_block_is_kept_empty(drift):
    blocks, _ = drift
    assert blocks["T2004"] == []


def test_handles_resolve_to_roles_and_lines_wrap(drift):
    blocks, _ = drift
    buyer, seller, support = blocks["T2002"]
    assert buyer.speaker == "buyer_two" and buyer.speaker_role == BUYER
    assert buyer.date == dt.date(2025, 1, 5)
    assert buyer.text == "this lamp is the wrong one, it is a floor lamp not a desk lamp"
    assert buyer.raw.count("\n") == 1
    assert seller.speaker_role == SELLER
    assert support.speaker_role == SpeakerRole.SUPPORT and support.date is None


def test_undated_lines_and_non_header_order_line(drift):
    blocks, _ = drift
    messages = blocks["T2003"]
    assert [m.speaker_role for m in messages] == [BUYER, SELLER, SpeakerRole.SYSTEM]
    assert all(m.date is None for m in messages)
    assert messages[1].text == "still no dates Order arrived: this is not a header"


def test_messages_ordered_by_date_then_file_order(drift):
    blocks, _ = drift
    texts = [m.text for m in blocks["T2005"]]
    assert texts == [
        "first message by date",
        "second message by date",
        "third",
        "tracking: says delivered",
        "time only, no date",
    ]
    third = blocks["T2005"][2]
    assert third.speaker == "BUYER" and third.speaker_role == BUYER
    time_only = blocks["T2005"][4]
    assert time_only.date is None and time_only.speaker_role == SELLER


def test_repeated_block_is_merged_with_warning(drift):
    blocks, warnings = drift
    assert [m.text for m in blocks["T2001"]] == [
        "just got it",
        "great",
        "a later block for the same order",
    ]
    assert any("T2001" in w and "more than once" in w for w in warnings)
    assert any("before the first order header" in w for w in warnings)


@pytest.mark.parametrize("header", ["=== A1 ===", "--- A1 ---", "Order A1:", "#A1", "Order #A1", "Case ID: A1"])
def test_header_variants(header):
    blocks, _ = parse_chat(f"{header}\nBuyer: hello\n")
    assert list(blocks) == ["A1"]
    assert blocks["A1"][0].text == "hello"


def test_unknown_speaker_on_dated_line():
    blocks, _ = parse_chat("=== A1 ===\n[2025-01-05] Mike: hello there\n")
    message = blocks["A1"][0]
    assert message.speaker == "Mike"
    assert message.speaker_role == SpeakerRole.UNKNOWN


def test_dated_line_without_speaker():
    blocks, _ = parse_chat("=== A1 ===\n[2025-01-05] package scanned at hub\n")
    message = blocks["A1"][0]
    assert message.speaker is None
    assert message.text == "package scanned at hub"


def test_bom_and_empty_input():
    blocks, _ = parse_chat("﻿=== A1 ===\r\nSeller: hi\r\n")
    assert blocks["A1"][0].speaker_role == SELLER
    assert parse_chat("") == ({}, [])
