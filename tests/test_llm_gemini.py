"""Gemini provider path, tested without the network through a fake google.genai client."""

import json
from pathlib import Path

import httpx
import pytest
from google.genai import errors

from llm_fakes import answers_from, gemini_response, make_extractor, order_id_of
from resolver.cli import _extractor, resolve_dataset
from resolver.extract_llm import SYSTEM_PROMPT, LLMError, LLMExtractor, detect_provider, render_prompt
from resolver.loaders import Dataset, DataError, load_config, load_dataset
from resolver.merge import COMBINED, CrossCheckedExtractor, heuristic_only

ROOT = Path(__file__).resolve().parents[1]
RECORDED = ROOT / "tests" / "fixtures" / "llm"
CONFIG = load_config(ROOT / "config.yaml")
KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY", "GOOGLE_API_KEY")


@pytest.fixture(scope="module")
def sample():
    return load_dataset(ROOT / "data" / "sample", CONFIG)


def recorded(prompt):
    return (RECORDED / f"{order_id_of(prompt)}.json").read_text(encoding="utf-8")


def _subset(data, *order_ids):
    return Dataset(
        orders={o: data.orders[o] for o in order_ids},
        tracking={o: data.tracking[o] for o in order_ids},
        messages={o: data.messages.get(o, []) for o in order_ids},
    )


def _gemini(reply):
    return make_extractor(reply, provider="gemini")


def test_request_shape(sample):
    extractor = _gemini(recorded)
    extractor.extract(sample.orders["D1009"], sample.messages["D1009"])
    (call,) = extractor.client.calls
    config = call["config"]
    assert call["model"] == "gemini-3.5-flash-lite"
    assert call["contents"] == render_prompt(sample.orders["D1009"], sample.messages["D1009"])
    assert config.temperature == 0
    assert config.system_instruction == SYSTEM_PROMPT
    assert config.response_mime_type == "application/json"
    schema = json.dumps(config.response_json_schema)
    assert "additionalProperties" not in schema and '"enum"' in schema


@pytest.mark.parametrize("order_id", ["D1001", "D1009", "D1016", "D1018"])
def test_recorded_cases_match_offline_verdicts(sample, order_id):
    data = _subset(sample, order_id)
    offline = resolve_dataset(data, CONFIG).verdicts[0]
    online = resolve_dataset(data, CONFIG, CrossCheckedExtractor(_gemini(recorded))).verdicts[0]
    assert (online.verdict, online.confidence, online.rule_id) == (offline.verdict, offline.confidence, offline.rule_id)
    assert online.extractor_used == COMBINED


def test_agreeing_gemini_reproduces_all_20_verdicts(sample):
    offline = {v.order_id: v for v in resolve_dataset(sample, CONFIG).verdicts}
    heuristic = {o: heuristic_only(sample.orders[o], sample.messages.get(o, [])).facts for o in sample.orders}
    reply = lambda prompt: answers_from(heuristic[order_id_of(prompt)])  # noqa: E731
    for verdict in resolve_dataset(sample, CONFIG, CrossCheckedExtractor(_gemini(reply))).verdicts:
        expected = offline[verdict.order_id]
        assert (verdict.verdict, verdict.rule_id, verdict.flags) == (expected.verdict, expected.rule_id, expected.flags)


@pytest.mark.parametrize(
    "response, message",
    [
        (gemini_response("", block="SAFETY"), "blocked the prompt"),
        (gemini_response("", finish="SAFETY"), "declined"),
        (gemini_response("", finish="LANGUAGE"), "declined"),
    ],
    ids=["prompt-blocked", "safety-stop", "unsupported-language"],
)
def test_declined_output_is_an_error(sample, response, message):
    with pytest.raises(LLMError, match=message):
        _gemini(lambda prompt: response).extract(sample.orders["D1009"], sample.messages["D1009"])


def test_truncated_json_is_retried_then_reported(sample):
    extractor = _gemini(lambda prompt: gemini_response('{"dispute_category": "non_', finish="MAX_TOKENS"))
    with pytest.raises(LLMError, match="unusable JSON twice.*MAX_TOKENS"):
        extractor.extract(sample.orders["D1009"], sample.messages["D1009"])
    assert len(extractor.client.calls) == 2


def _raises(exc):
    def reply(prompt):
        raise exc

    return reply


@pytest.mark.parametrize(
    "exc, fatal",
    [
        (errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid", "status": "INVALID_ARGUMENT"}}), True),
        (errors.ClientError(403, {"error": {"code": 403, "message": "denied", "status": "PERMISSION_DENIED"}}), True),
        (errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}), False),
        (errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message":
                                            "Generate content requests per day limit exceeded on Free Tier."}}), True),
        (errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}}), False),
        (httpx.ConnectError("no route"), False),
    ],
    ids=["bad-key", "forbidden", "per-minute-limit", "daily-quota", "server-busy", "offline"],
)
def test_api_errors_map_to_fatal_or_per_case(sample, exc, fatal):
    with pytest.raises(LLMError) as raised:
        _gemini(_raises(exc)).extract(sample.orders["D1009"], sample.messages["D1009"])
    assert raised.value.fatal is fatal


def test_bad_key_falls_back_to_offline_and_stops_calling(sample):
    bad_key = errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid", "status": "INVALID_ARGUMENT"}})
    llm = _gemini(_raises(bad_key))
    result = resolve_dataset(_subset(sample, "D1001", "D1009"), CONFIG, CrossCheckedExtractor(llm))
    assert len(llm.client.calls) == 1
    assert [v.rule_id for v in result.verdicts] == ["R3", "R3-conflict"]
    assert all("llm_error" in v.flags and v.extractor_used == "heuristic" for v in result.verdicts)


def test_provider_and_model_come_from_config():
    assert LLMExtractor.from_config(CONFIG).provider == "gemini"
    assert LLMExtractor.from_config(CONFIG).model == "gemini-3.5-flash-lite"
    assert LLMExtractor.from_config(CONFIG, provider="anthropic").model == "claude-opus-5-5"
    custom = {"llm": {"provider": "gemini", "models": {"gemini": "gemini-3.8-flash"}}}
    assert LLMExtractor.from_config(custom).model == "gemini-3.8-flash"
    with pytest.raises(ValueError, match="unknown LLM provider"):
        LLMExtractor(provider="openai")


def test_cache_is_kept_apart_per_provider(sample):
    prompt = render_prompt(sample.orders["D1001"], sample.messages["D1001"])
    assert LLMExtractor(provider="gemini").cache_key(prompt) != LLMExtractor(provider="anthropic").cache_key(prompt)


def test_auto_mode_uses_whichever_provider_has_a_key(monkeypatch):
    for name in KEYS:
        monkeypatch.delenv(name, raising=False)
    assert detect_provider("gemini") is None
    assert _extractor("auto", CONFIG) is heuristic_only

    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-used")
    assert detect_provider("anthropic") == "gemini"
    assert _extractor("auto", CONFIG).llm.provider == "gemini"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    assert _extractor("auto", CONFIG).llm.provider == "gemini"  # configured provider wins when both are set
    assert _extractor("auto", CONFIG, "anthropic").llm.provider == "anthropic"
    with pytest.raises(DataError, match="unknown LLM provider"):
        _extractor("llm", CONFIG, "openai")


def test_real_client_is_built_without_a_network_call(monkeypatch):
    from google import genai

    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-used")
    extractor = LLMExtractor(provider="gemini", cache_dir=None)
    assert isinstance(extractor._client(), genai.Client)


def test_explicit_llm_mode_refuses_to_run_without_what_it_needs(monkeypatch):
    for name in KEYS:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(DataError, match="needs GEMINI_API_KEY"):
        _extractor("llm", CONFIG, "gemini")

    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-used")
    assert isinstance(_extractor("llm", CONFIG, "gemini"), CrossCheckedExtractor)

    import resolver.extract_llm as extract_llm

    monkeypatch.setitem(extract_llm._PACKAGES, "gemini", "package_that_is_not_installed")
    with pytest.raises(DataError, match=r"needs its SDK: pip install -e \.\[gemini\]"):
        _extractor("llm", CONFIG, "gemini")
    assert _extractor("auto", CONFIG, "gemini") is heuristic_only  # auto still falls back quietly


def test_cli_reports_a_missing_key_cleanly(monkeypatch, capsys):
    from resolver.cli import main

    for name in KEYS:
        monkeypatch.delenv(name, raising=False)
    code = main(["run", "--data-dir", str(ROOT / "data" / "sample"), "--out", "unused", "--extractor", "llm",
                 "--config", str(ROOT / "config.yaml")])
    assert code == 2
    assert "needs GEMINI_API_KEY" in capsys.readouterr().err
