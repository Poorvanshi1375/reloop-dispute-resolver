"""Spec cases A01-A22: each folder holds the three input files and expected.json.

Every case runs offline (heuristic). Cases with an "llm" section run again through the
LLM path, served by a fake client that agrees with the heuristic except for the listed overrides.
"""

import json
from pathlib import Path

import pytest

from llm_fakes import answers_from, make_extractor, order_id_of
from resolver.cli import resolve_dataset
from resolver.loaders import load_config, load_dataset
from resolver.merge import CrossCheckedExtractor, heuristic_only

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "adversarial"
CONFIG = load_config(ROOT / "config.yaml")
FOLDERS = sorted(p for p in FIXTURES.iterdir() if p.is_dir())
LLM_FOLDERS = [p for p in FOLDERS if "llm" in json.loads((p / "expected.json").read_text(encoding="utf-8"))]


def _expected(folder: Path) -> dict:
    return json.loads((folder / "expected.json").read_text(encoding="utf-8"))


def _check(verdict, expected: dict) -> None:
    where = f"{verdict.order_id}: {verdict.verdict.value}/{verdict.confidence.value}/{verdict.rule_id} {verdict.flags}"
    assert verdict.verdict.value == expected["verdict"], where
    if "confidence" in expected:
        assert verdict.confidence.value == expected["confidence"], where
    if "rule_id" in expected:
        assert verdict.rule_id == expected["rule_id"], where
    assert set(expected.get("flags_include", [])) <= set(verdict.flags), where
    assert not set(expected.get("flags_exclude", [])) & set(verdict.flags), where
    assert set(expected.get("missing_include", [])) <= set(verdict.missing_info), where
    if "reason_include" in expected:
        assert expected["reason_include"].lower() in verdict.reason.lower(), verdict.reason
    if "extractor_used" in expected:
        assert verdict.extractor_used == expected["extractor_used"], where
    assert verdict.reason and verdict.evidence, where


def test_every_spec_case_has_a_fixture():
    assert [p.name for p in FOLDERS] == [f"A{n:02d}" for n in range(1, 23)]


@pytest.mark.parametrize("folder", FOLDERS, ids=[p.name for p in FOLDERS])
def test_adversarial_case_offline(folder):
    expected = _expected(folder)
    data = load_dataset(folder, CONFIG)
    verdicts = {v.order_id: v for v in resolve_dataset(data, CONFIG).verdicts}
    for order_id, case in expected["expected"].items():
        _check(verdicts[order_id], case)
    for fragment in expected.get("warnings_include", []):
        assert any(fragment in w for w in data.issues.warnings), data.issues.warnings


@pytest.mark.parametrize("folder", LLM_FOLDERS, ids=[p.name for p in LLM_FOLDERS])
def test_adversarial_case_with_llm(folder):
    spec = _expected(folder)["llm"]
    data = load_dataset(folder, CONFIG)

    def reply(prompt):
        order_id = order_id_of(prompt)
        facts = heuristic_only(data.orders[order_id], data.messages.get(order_id, [])).facts
        return answers_from(facts, overrides=spec["overrides"].get(order_id))

    verdicts = {v.order_id: v for v in resolve_dataset(data, CONFIG, CrossCheckedExtractor(make_extractor(reply))).verdicts}
    for order_id, case in spec["expected"].items():
        _check(verdicts[order_id], case)
