"""Never crash, always decide, same bytes every run, and nothing case-specific in the source."""

import csv
import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from resolver.chat_parser import parse_chat
from resolver.extract_heuristic import extract_facts
from resolver.history import apply_history
from resolver.models import Order, Tracking
from resolver.rules import build_case, decide
from resolver.values import parse_bool, parse_date, parse_price

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "resolver"
CONFIG = {"STALL_DAYS": 7, "PATTERN_MIN": 3}
VERDICTS = {"refund", "deny", "escalate"}

PHRASES = [
    "never got it", "just got the lamp, love it", "found it!", "I mixed this up with another package",
    "refunding you now", "want a refund?", "partial refund is fine", "actually I want a full refund",
    "it was fine when shipped", "sorry, I sent the wrong item", "someone else signed for it",
    "can you send it to my office instead?", "sure, updated the address", "I didn't say I got it",
    "bhai item nahi mila", "ok got it", "has it arrived?",
]
STATUSES = ["Delivered", "delivered", "In Transit", "Out for Delivery", "Label Created", "Lost",
            "Returned to Sender", "Exception", "", "unknown", "Held at customs", "DELIVERED TO MAILBOX"]
NOTES = ["left at door", "delivered to neighbour", "signed by recipient", "never picked up",
         "delivered to street address on file at ship time", "package lost"]
REASONS = ["Never received", "Wrong item received", "Damaged on arrival", "Not as described",
           "Suspected counterfeit", "Seller unresponsive - never shipped", "Changed my mind", ""]
# Mostly a narrow window so message and delivery dates interleave the way real disputes do.
DATES = st.one_of(
    st.dates(min_value=dt.date(2025, 3, 1), max_value=dt.date(2025, 3, 15)),
    st.dates(min_value=dt.date(2025, 3, 1), max_value=dt.date(2025, 3, 15)),
    st.dates(min_value=dt.date(2024, 1, 1), max_value=dt.date(2025, 12, 31)),
    st.none(),
)
TEXT = st.text(max_size=60)
SAID = st.one_of(st.sampled_from(PHRASES), st.sampled_from(PHRASES), TEXT)


@st.composite
def cases(draw, order_id="P1", buyer=None):
    buyer = buyer or draw(st.sampled_from(["pat_q", "lee_m", "unknown", "x"]))
    order = Order(
        order_id=order_id,
        buyer_handle=buyer,
        seller_handle=draw(st.sampled_from(["shop_a", "shop_b", "unknown"])),
        item=draw(st.one_of(st.sampled_from(["Desk Lamp", "Weight Plates", "unknown"]), TEXT)),
        dispute_reason=draw(st.one_of(st.sampled_from(REASONS), st.sampled_from(REASONS), TEXT)),
        dispute_filed_date=draw(DATES),
    )
    tracking = None
    if draw(st.integers(min_value=0, max_value=4)):
        tracking = Tracking(
            order_id=order_id,
            carrier=draw(st.sampled_from(["QuickPost", "ZoomPost", "unknown"])),
            delivery_status=draw(st.one_of(st.sampled_from(STATUSES), TEXT)),
            signed_by=draw(st.one_of(st.none(), st.none(), st.sampled_from(["P.QUINN", "J.SMITH", "FRONT DESK", ""]), TEXT)),
            delivery_notes=draw(st.one_of(st.none(), st.sampled_from(NOTES), st.sampled_from(NOTES), TEXT)),
            last_scan_date=draw(DATES),
            delivered_date=draw(DATES),
            ship_date=draw(DATES),
        )
    lines = draw(st.lists(
        st.tuples(
            st.sampled_from(["Buyer", "Buyer", "Seller", "Seller", "Support", buyer, "Mike", ""]),
            DATES,
            SAID,
        ),
        max_size=6,
    ))
    chat = "\n".join(
        (f"[{when.isoformat()}] " if when else "") + (f"{who}: " if who else "") + text.replace("\n", " ")
        for who, when, text in lines
    )
    blocks, _ = parse_chat(f"=== {order_id} ===\n{chat}", {order_id: (order.buyer_handle, order.seller_handle)})
    facts = extract_facts(order, blocks.get(order_id, []))
    return build_case(order, tracking, facts, CONFIG)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases())
def test_any_case_gets_a_defensible_verdict(case):
    verdict = decide(case)
    assert verdict.verdict.value in VERDICTS
    assert verdict.confidence.value in {"high", "medium", "low"}
    assert verdict.rule_id and verdict.reason
    assert verdict.evidence
    if verdict.verdict.value == "escalate":
        assert verdict.missing_info or verdict.rule_id == "R1-address"


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.integers(min_value=0, max_value=3), min_size=1, max_size=6).flatmap(
    lambda ids: st.tuples(*[cases(order_id=f"P{i}", buyer="same_buyer") for i, _ in enumerate(ids)])
))
def test_history_never_changes_a_verdict(batch):
    before = {c.order.order_id: decide(c) for c in batch}
    after = apply_history(list(batch), before, pattern_min=2)
    for order_id, verdict in after.items():
        assert verdict.verdict == before[order_id].verdict


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=400))
def test_chat_parser_never_crashes(text):
    blocks, warnings = parse_chat(text)
    assert isinstance(blocks, dict) and isinstance(warnings, list)


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.none(), st.text(max_size=40), st.integers(), st.floats(allow_nan=True), st.booleans()))
def test_value_parsers_never_crash(value):
    parse_date(value)
    parse_price(value)
    parse_bool(value)


def _run(data_dir: Path, out: Path, seed: str) -> None:
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT / "src")}
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)
    subprocess.run(
        [sys.executable, "-m", "resolver", "run", "--data-dir", str(data_dir), "--out", str(out),
         "--extractor", "heuristic", "--config", str(ROOT / "config.yaml")],
        check=True, capture_output=True, cwd=ROOT, env=env,
    )


def test_runs_are_byte_identical_across_processes_and_hash_seeds(tmp_path):
    for name, data_dir in (("sample", ROOT / "data" / "sample"), ("a21", ROOT / "tests" / "fixtures" / "adversarial" / "A21")):
        first, second = tmp_path / name / "1", tmp_path / name / "2"
        _run(data_dir, first, "1")
        _run(data_dir, second, "2")
        for file in ("verdicts.csv", "verdicts.json", "report.md"):
            assert (first / file).read_bytes() == (second / file).read_bytes(), f"{name}/{file}"


def _source() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(SRC.glob("*.py")))


def _dataset_values() -> dict[str, set[str]]:
    values = {"order_id": set(), "buyer_handle": set(), "seller_handle": set(), "item": set(), "carrier": set()}
    folders = [ROOT / "data" / "sample", ROOT / "data" / "rehearsal",
               *sorted((ROOT / "tests" / "fixtures" / "adversarial").iterdir())]
    for folder in folders:
        for name in ("orders.csv", "carrier_tracking.csv"):
            path = folder / name
            if not path.is_file():
                continue
            for row in csv.DictReader(path.open(encoding="utf-8")):
                for key, found in values.items():
                    if row.get(key) and row[key] != "unknown":
                        found.add(row[key])
    return values


def test_no_case_ids_handles_items_or_carriers_in_source():
    source = _source()
    assert not re.search(r"\bD10\d{2}\b", source)
    for kind, found in _dataset_values().items():
        for value in sorted(found):
            assert not re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", source, re.IGNORECASE), f"{kind} {value!r}"


def test_no_sample_chat_sentence_is_copied_into_source():
    """Six-word runs from the provided chats must not appear in code or the LLM prompt."""

    def grams(text):
        tokens = re.findall(r"[a-z0-9']+", text.lower())
        return {" ".join(tokens[i:i + 6]) for i in range(len(tokens) - 5)}

    chat = (ROOT / "data" / "sample" / "support_chat.txt").read_text(encoding="utf-8")
    sample = set().union(*(grams(m[1]) for m in re.finditer(r"^\[[^\]]*\]\s*\w+:\s*(.*)$", chat, re.MULTILINE)))
    assert sample, "sample chat produced no phrases to check"
    assert not grams(_source()) & sample
