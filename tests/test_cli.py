import json
import shutil
from pathlib import Path

import pytest

from resolver.cli import main
from resolver.report import CSV_COLUMNS

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data" / "sample"
CONFIG = ROOT / "config.yaml"


def run(*args):
    if "--extractor" not in args:
        args = (*args, "--extractor", "heuristic")
    return main([*args, "--config", str(CONFIG)])


def test_run_writes_three_deterministic_files(tmp_path, capsys):
    first, second = tmp_path / "a", tmp_path / "b"
    assert run("run", "--data-dir", str(SAMPLE), "--out", str(first), "--extractor", "heuristic") == 0
    assert run("run", "--data-dir", str(SAMPLE), "--out", str(second), "--extractor", "heuristic") == 0
    assert "20 disputes: 8 refund, 4 deny, 8 escalate" in capsys.readouterr().out

    for name in ("verdicts.csv", "verdicts.json", "report.md"):
        assert (first / name).read_bytes() == (second / name).read_bytes()

    header = (first / "verdicts.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header == ",".join(CSV_COLUMNS)
    payload = json.loads((first / "verdicts.json").read_text(encoding="utf-8"))
    assert [v["order_id"] for v in payload["verdicts"]] == sorted(v["order_id"] for v in payload["verdicts"])
    assert payload["summary"]["verdicts"] == {"refund": 8, "deny": 4, "escalate": 8}


def _write_case(tmp_path, **overrides):
    case = {
        "order": {"Order ID": "n77", "buyer": "quick_flip99", "seller": "audio_attic", "item": "Mixer",
                  "price": "$120", "reason": "Never received", "filed": "2025-03-10"},
        "tracking": None,
        "chat": ["[2025-03-10] Buyer: never got it"],
    }
    case.update(overrides)
    path = tmp_path / "case.json"
    path.write_text(json.dumps(case), encoding="utf-8")
    return path


def test_case_without_tracking(tmp_path, capsys):
    assert run("case", "--json", str(_write_case(tmp_path))) == 0
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["order_id"] == "N77"
    assert (verdict["verdict"], verdict["rule_id"], verdict["missing_info"]) == ("escalate", "R0-data", ["tracking"])


def test_case_with_history_context(tmp_path, capsys):
    tracking = {"carrier": "SwiftShip", "status": "Delivered", "delivered": "2025-03-08",
                "notes": "left at door no signature"}
    path = _write_case(tmp_path, tracking=tracking, chat="Buyer: never received")
    assert run("case", "--json", str(path), "--data-dir", str(SAMPLE)) == 0
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["verdict"] == "escalate"
    assert {"buyer_pattern", "carrier_pattern"} <= set(verdict["flags"])
    assert verdict["review_priority"] == "high"


def test_explain_shows_the_decision(capsys):
    assert run("explain", "d1009", "--data-dir", str(SAMPLE)) == 0
    out = capsys.readouterr().out
    assert "Rule path: data gate -> R5 settlement gate" in out
    assert "under R3-conflict" in out
    assert '"oh never mind, found it!"' in out


def test_explain_unknown_order(capsys):
    assert run("explain", "NOPE1", "--data-dir", str(SAMPLE)) == 2
    assert "NOPE1 is not in" in capsys.readouterr().err


def test_missing_required_column_is_a_clean_error(tmp_path, capsys):
    shutil.copy(ROOT / "tests" / "fixtures" / "formats" / "orders_missing_id.csv", tmp_path / "orders.csv")
    assert run("run", "--data-dir", str(tmp_path), "--out", str(tmp_path / "out")) == 2
    err = capsys.readouterr().err
    assert "required column 'order_id' is missing" in err
    assert "Traceback" not in err


def test_bad_json_case(tmp_path, capsys):
    path = tmp_path / "case.json"
    path.write_text("{not json", encoding="utf-8")
    assert run("case", "--json", str(path)) == 2
    assert "not valid JSON" in capsys.readouterr().err


def test_unknown_command_exits_nonzero():
    with pytest.raises(SystemExit):
        main(["bogus"])
