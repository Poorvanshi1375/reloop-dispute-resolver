"""The 20 provided disputes must produce the golden verdicts in offline heuristic mode."""

import csv
from collections import Counter
from pathlib import Path

import pytest

from resolver.cli import resolve_dataset
from resolver.loaders import load_config, load_dataset

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = list(csv.DictReader((ROOT / "tests" / "golden" / "expected.csv").open(encoding="utf-8")))


@pytest.fixture(scope="module")
def verdicts():
    config = load_config(ROOT / "config.yaml")
    result = resolve_dataset(load_dataset(ROOT / "data" / "sample", config), config)
    return {v.order_id: v for v in result.verdicts}


def test_every_case_is_decided(verdicts):
    assert sorted(verdicts) == [row["order_id"] for row in EXPECTED]


@pytest.mark.parametrize("row", EXPECTED, ids=[row["order_id"] for row in EXPECTED])
def test_golden_case(verdicts, row):
    verdict = verdicts[row["order_id"]]
    assert verdict.verdict.value == row["verdict"]
    assert verdict.confidence.value == row["confidence"]
    assert verdict.rule_id == row["rule_id"]
    assert set(verdict.flags) == set(filter(None, row["flags"].split(";")))


def test_totals(verdicts):
    assert Counter(v.verdict.value for v in verdicts.values()) == {"refund": 8, "deny": 4, "escalate": 8}


def test_every_verdict_is_defensible(verdicts):
    for verdict in verdicts.values():
        assert verdict.reason
        assert verdict.evidence, verdict.order_id
        assert verdict.extractor_used == "heuristic"
        if verdict.verdict.value == "escalate" and verdict.rule_id != "R1-address":
            assert verdict.missing_info, verdict.order_id


def test_partial_settlement_reason_says_no_further_refund(verdicts):
    assert "no refund beyond what was already agreed" in verdicts["D1016"].reason


def test_history_raises_priority_only_on_escalations(verdicts):
    for verdict in verdicts.values():
        patterned = {"buyer_pattern", "carrier_pattern", "seller_pattern"} & set(verdict.flags)
        expected = "high" if patterned and verdict.verdict.value == "escalate" else "normal"
        assert verdict.review_priority.value == expected, verdict.order_id


def test_unsigned_delivery_policy_switch_flips_exactly_the_four_pattern_cases(verdicts):
    config = {**load_config(ROOT / "config.yaml"), "UNSIGNED_DELIVERY_CONFIRMS": True}
    switched = {v.order_id: v for v in resolve_dataset(load_dataset(ROOT / "data" / "sample", config), config).verdicts}
    flipped = sorted(o for o in verdicts if switched[o].verdict != verdicts[o].verdict)
    assert flipped == ["D1003", "D1008", "D1013", "D1017"]
    for order_id in flipped:
        assert (switched[order_id].verdict.value, switched[order_id].confidence.value) == ("deny", "medium")
        assert "policy:unsigned_delivery_confirms" in switched[order_id].flags
    assert switched["D1009"].rule_id == "R3-conflict"
    assert switched["D1015"].rule_id == "R1-address"
