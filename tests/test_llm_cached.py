"""LLM extractor and merge, tested without the network.

tests/fixtures/llm/*.json are hand-written stand-ins in the exact shape the model returns under the
structured-output schema; FakeClient serves them in place of the Anthropic client.
"""

import json
from pathlib import Path

import httpx
import pytest

import anthropic
from resolver.cli import _extractor, resolve_dataset
from resolver.extract_llm import (
    FALLBACK_BETA,
    LLMError,
    LLMExtractor,
    locate_quote,
    render_prompt,
    response_schema,
)
from resolver.loaders import Dataset, load_config, load_dataset
from resolver.merge import COMBINED, CrossCheckedExtractor, heuristic_only, merge
from resolver.models import FACT_FIELDS, FACT_SPEAKER, FactValue, Order, SpeakerRole, Tracking

from llm_fakes import answers_from as _answers_json, make_extractor, order_id_of as _order_id, response as _response

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data" / "sample"
RECORDED = ROOT / "tests" / "fixtures" / "llm"
CONFIG = load_config(ROOT / "config.yaml")


def recorded(prompt):
    return (RECORDED / f"{_order_id(prompt)}.json").read_text(encoding="utf-8")


def answers_from(facts, category="non_receipt"):
    return json.loads(_answers_json(facts, category))


@pytest.fixture(scope="module")
def sample():
    return load_dataset(SAMPLE, CONFIG)


def _subset(data, *order_ids):
    return Dataset(
        orders={o: data.orders[o] for o in order_ids},
        tracking={o: data.tracking[o] for o in order_ids if o in data.tracking},
        messages={o: data.messages.get(o, []) for o in order_ids},
    )


def test_schema_is_strict_and_complete():
    schema = response_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"]) == {*FACT_FIELDS, "dispute_category"}
    for name in FACT_FIELDS:
        answer = schema["properties"][name]
        assert answer["additionalProperties"] is False
        assert answer["properties"]["value"]["enum"] == ["yes", "no", "unknown"]


def test_request_shape(sample):
    extractor = make_extractor(recorded)
    extractor.extract(sample.orders["D1009"], sample.messages["D1009"])
    (call,) = extractor.client.calls
    assert call["model"] == "claude-opus-5-5"
    assert "temperature" not in call and "thinking" not in call
    assert call["betas"] == [FALLBACK_BETA] and call["fallbacks"] == "default"
    assert call["output_config"]["format"] == {"type": "json_schema", "schema": response_schema()}
    assert call["output_config"]["effort"] == "medium"
    assert "#2 [2025-01-19] buyer: oh never mind, found it!" in call["messages"][0]["content"]


def test_prompt_lists_item_reason_and_roles(sample):
    prompt = render_prompt(sample.orders["D1015"], sample.messages["D1015"])
    assert "Ordered item: Polaroid Camera" in prompt
    assert "Dispute reason given by the buyer: Never received" in prompt
    assert "#2 [2025-01-30] seller: sure thing, updated the shipping address on the order" in prompt


def test_recorded_answers_become_verified_facts(sample):
    result = make_extractor(recorded).extract(sample.orders["D1009"], sample.messages["D1009"])
    facts = result.facts
    assert result.unverified == []
    assert facts.extractor == "llm"
    assert facts.buyer_confirmed_receipt.value == FactValue.YES
    assert facts.buyer_confirmed_receipt.message_date.isoformat() == "2025-01-19"
    assert facts.buyer_retracted_receipt.message_date.isoformat() == "2025-01-20"
    assert facts.seller_admits_error.value == FactValue.UNKNOWN


@pytest.mark.parametrize("order_id", ["D1001", "D1009", "D1016", "D1018"])
def test_recorded_cases_reach_the_same_verdict_as_heuristic_mode(sample, order_id):
    data = _subset(sample, order_id)
    offline = resolve_dataset(data, CONFIG).verdicts[0]
    with_llm = resolve_dataset(data, CONFIG, CrossCheckedExtractor(make_extractor(recorded))).verdicts[0]
    assert (with_llm.verdict, with_llm.confidence, with_llm.rule_id) == (offline.verdict, offline.confidence, offline.rule_id)
    assert with_llm.extractor_used == COMBINED
    assert "extractor_disagreement" not in with_llm.flags


def test_invented_quote_drops_to_unknown(sample):
    def invented(prompt):
        data = json.loads(recorded(prompt))
        data["buyer_retracted_receipt"]["quote"] = "that box belonged to my neighbour"
        return json.dumps(data)

    result = make_extractor(invented).extract(sample.orders["D1009"], sample.messages["D1009"])
    assert result.facts.buyer_retracted_receipt.value == FactValue.UNKNOWN
    assert result.unverified == ["buyer_retracted_receipt"]


def test_quote_from_the_wrong_speaker_does_not_count(sample):
    messages = sample.messages["D1016"]
    assert locate_quote("partial refund is fine", messages, SpeakerRole.BUYER) is not None
    assert locate_quote("partial refund is fine", messages, SpeakerRole.SELLER) is None
    assert locate_quote("PARTIAL   refund is fine", messages, SpeakerRole.BUYER) is not None
    assert locate_quote("", messages, SpeakerRole.BUYER) is None
    assert all(role in (SpeakerRole.BUYER, SpeakerRole.SELLER) for role in FACT_SPEAKER.values())


def test_invalid_json_is_retried_once(sample):
    replies = iter(["not json", recorded("Order: D1009")])
    extractor = make_extractor(lambda prompt: next(replies))
    extractor.extract(sample.orders["D1009"], sample.messages["D1009"])
    assert len(extractor.client.calls) == 2


def test_invalid_json_twice_is_an_error(sample):
    extractor = make_extractor(lambda prompt: '{"dispute_category": "other"}')
    with pytest.raises(LLMError, match="unusable JSON twice"):
        extractor.extract(sample.orders["D1009"], sample.messages["D1009"])
    assert len(extractor.client.calls) == 2


def test_refusal_is_an_error(sample):
    extractor = make_extractor(lambda prompt: _response("", stop_reason="refusal"))
    with pytest.raises(LLMError, match="declined"):
        extractor.extract(sample.orders["D1009"], sample.messages["D1009"])


def test_cache_makes_reruns_repeatable_and_offline(sample, tmp_path):
    order, messages = sample.orders["D1018"], sample.messages["D1018"]
    first = make_extractor(recorded, tmp_path)
    facts = first.extract(order, messages).facts
    first.extract(order, messages)
    assert len(first.client.calls) == 1
    assert len(list((tmp_path / "llm").glob("*.json"))) == 1

    def no_network(prompt):
        raise AssertionError("cache should have answered")

    assert make_extractor(no_network, tmp_path).extract(order, messages).facts == facts


def test_cache_key_covers_prompt_model_and_effort(sample):
    prompt = render_prompt(sample.orders["D1001"], sample.messages["D1001"])
    base = LLMExtractor(cache_dir=None)
    assert base.cache_key(prompt) == LLMExtractor(cache_dir=None).cache_key(prompt)
    assert base.cache_key(prompt) != LLMExtractor(cache_dir=None, effort="low").cache_key(prompt)
    assert base.cache_key(prompt) != LLMExtractor(cache_dir=None, model="claude-sonnet-5-5").cache_key(prompt)
    assert base.cache_key(prompt) != base.cache_key(prompt + " ")


def test_no_chat_means_no_call():
    extractor = make_extractor(recorded)
    facts = extractor.extract(Order(order_id="Z1"), []).facts
    assert extractor.client.calls == []
    assert all(getattr(facts, n).value == FactValue.UNKNOWN for n in FACT_FIELDS)


def test_agreeing_llm_reproduces_all_20_golden_verdicts(sample):
    offline = {v.order_id: v for v in resolve_dataset(sample, CONFIG).verdicts}
    heuristic = {o: heuristic_only(sample.orders[o], sample.messages.get(o, [])).facts for o in sample.orders}

    def agreeing(prompt):
        return json.dumps(answers_from(heuristic[_order_id(prompt)]))

    result = resolve_dataset(sample, CONFIG, CrossCheckedExtractor(make_extractor(agreeing)))
    for verdict in result.verdicts:
        expected = offline[verdict.order_id]
        assert (verdict.verdict, verdict.confidence, verdict.rule_id, verdict.flags) == (
            expected.verdict, expected.confidence, expected.rule_id, expected.flags
        ), verdict.order_id
        assert verdict.extractor_used == COMBINED


def test_a22_a_receipt_the_offline_reader_quotes_stands_when_the_llm_misses_it(sample):
    def denies_receipt(prompt):
        data = json.loads(recorded(prompt))
        data["buyer_confirmed_receipt"] = {"value": "no", "quote": ""}
        return json.dumps(data)

    verdict = resolve_dataset(_subset(sample, "D1001"), CONFIG, CrossCheckedExtractor(make_extractor(denies_receipt))).verdicts[0]
    assert (verdict.verdict.value, verdict.confidence.value, verdict.rule_id) == ("deny", "high", "R3")
    assert not {"extractor_disagreement", "llm_only_evidence"} & set(verdict.flags)


def test_live_d1001_mistake_bare_denial_read_as_retraction_is_rejected(sample):
    """Reproduces what the free Gemini model actually answered for D1001."""

    def misreads(prompt):
        data = json.loads(recorded(prompt))
        data["buyer_retracted_receipt"] = {"value": "yes", "quote": "wait, actually I never received this order, I need a refund"}
        return json.dumps(data)

    verdict = resolve_dataset(_subset(sample, "D1001"), CONFIG, CrossCheckedExtractor(make_extractor(misreads))).verdicts[0]
    assert (verdict.verdict.value, verdict.confidence.value, verdict.rule_id) == ("deny", "high", "R3")
    assert "llm_answer_rejected" in verdict.flags


def test_an_llm_only_fact_that_changes_nothing_adds_no_flags(sample):
    order, messages = sample.orders["D1002"], sample.messages["D1002"]
    heuristic = heuristic_only(order, messages).facts

    def reads_a_grant(prompt):
        answer = answers_from(heuristic, category="wrong_item")
        answer["seller_granted_full_refund"] = {"value": "yes", "quote": "I think I mixed up your order"}
        return json.dumps(answer)

    verdict = resolve_dataset(_subset(sample, "D1002"), CONFIG, CrossCheckedExtractor(make_extractor(reads_a_grant))).verdicts[0]
    assert (verdict.verdict.value, verdict.confidence.value) == ("refund", "high")
    assert verdict.flags == []


def _one_case(order_id, reason, chat, tracking=None):
    from resolver.chat_parser import parse_chat

    order = Order(order_id=order_id, buyer_handle="amy_b", seller_handle="shop_z", item="Desk Lamp",
                  dispute_reason=reason, dispute_filed_date="2025-03-10")
    tracking = tracking or Tracking(order_id=order_id, carrier="QuickPost", delivery_status="Delivered",
                                    delivered_date="2025-03-05", delivery_notes="left at door")
    blocks, _ = parse_chat(f"=== {order_id} ===\n{chat}", {order_id: ("amy_b", "shop_z")})
    return order, blocks[order_id], Dataset(orders={order_id: order}, tracking={order_id: tracking}, messages=blocks)


def test_llm_resolves_new_wording_into_a_refund(sample):
    order, messages, data = _one_case("W1", "Wrong item received",
                                      "[2025-03-06] Buyer: this isn't the lamp I picked\n"
                                      "[2025-03-06] Seller: ugh, that one's on my end, sorry")
    assert resolve_dataset(data, CONFIG).verdicts[0].rule_id == "R4"  # offline reader cannot read it

    def reads_admission(prompt):
        return _answers_json(heuristic_only(order, messages).facts, category="wrong_item",
                             overrides={"seller_admits_error": {"value": "yes", "quote": "that one's on my end"}})

    verdict = resolve_dataset(data, CONFIG, CrossCheckedExtractor(make_extractor(reads_admission))).verdicts[0]
    assert (verdict.verdict.value, verdict.confidence.value, verdict.rule_id) == ("refund", "medium", "R2")
    assert "llm_only_evidence" in verdict.flags
    assert any("that one's on my end" in e for e in verdict.evidence)


def test_llm_only_receipt_does_not_deny_the_buyer(sample):
    order, messages, data = _one_case("W2", "Never received",
                                      "[2025-03-06] Buyer: parcel's here, cheers\n[2025-03-10] Buyer: I don't have it")

    def reads_receipt(prompt):
        return _answers_json(heuristic_only(order, messages).facts,
                             overrides={"buyer_confirmed_receipt": {"value": "yes", "quote": "parcel's here, cheers"}})

    verdict = resolve_dataset(data, CONFIG, CrossCheckedExtractor(make_extractor(reads_receipt))).verdicts[0]
    assert (verdict.verdict.value, verdict.rule_id) == ("escalate", "R4-extractors")
    assert "A deny is not issued on an AI reading alone" in verdict.reason
    assert any("parcel's here" in e for e in verdict.evidence)


def test_a18_hinglish_claim_is_read_by_the_llm_without_changing_the_verdict():
    order = Order(order_id="H1", buyer_handle="ravi_k", seller_handle="shop", item="Kurta",
                  dispute_reason="Never received")
    tracking = Tracking(order_id="H1", carrier="ParcelEx", delivery_status="Delivered",
                        delivery_notes="left at door")
    from resolver.chat_parser import parse_chat

    blocks, _ = parse_chat("=== H1 ===\n[2025-03-10] Buyer: bhai item nahi mila abhi tak", {"H1": ("ravi_k", "shop")})
    data = Dataset(orders={"H1": order}, tracking={"H1": tracking}, messages=blocks)

    def reads_hinglish(prompt):
        facts = heuristic_only(order, blocks["H1"]).facts
        answer = answers_from(facts)
        answer["buyer_claims_non_receipt"] = {"value": "yes", "quote": "item nahi mila abhi tak"}
        return json.dumps(answer)

    extractor = CrossCheckedExtractor(make_extractor(reads_hinglish))
    extraction = extractor(order, blocks["H1"])
    assert extraction.facts.buyer_claims_non_receipt.value == FactValue.YES
    assert extraction.disagreements == {"buyer_claims_non_receipt"}

    verdict = resolve_dataset(data, CONFIG, CrossCheckedExtractor(make_extractor(reads_hinglish))).verdicts[0]
    assert (verdict.verdict.value, verdict.rule_id) == ("escalate", "R4")
    assert "extractor_disagreement" not in verdict.flags


def test_merge_keeps_offline_proof_and_adds_llm_only_facts(sample):
    heuristic = heuristic_only(sample.orders["D1009"], sample.messages["D1009"]).facts
    llm = make_extractor(recorded).extract(sample.orders["D1009"], sample.messages["D1009"]).facts
    llm = llm.model_copy(update={
        "buyer_retracted_receipt": llm.buyer_retracted_receipt.model_copy(update={"value": FactValue.NO, "quote": None}),
        "buyer_alleges_other_signer": llm.buyer_confirmed_receipt.model_copy(),
    })
    merged = merge(llm, heuristic)
    assert merged.facts.buyer_retracted_receipt == heuristic.buyer_retracted_receipt  # offline proof stands
    assert merged.facts.buyer_confirmed_receipt == heuristic.buyer_confirmed_receipt  # both found it: offline quote
    assert merged.facts.buyer_alleges_other_signer.source == "llm"
    assert merged.llm_only == {"buyer_alleges_other_signer"}
    assert merged.disagreements == {"buyer_retracted_receipt", "buyer_alleges_other_signer"}


def _request():
    return httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def test_api_failure_falls_back_to_heuristic_for_that_case(sample):
    def offline(prompt):
        raise anthropic.APIConnectionError(request=_request())

    extractor = CrossCheckedExtractor(make_extractor(offline))
    verdict = resolve_dataset(_subset(sample, "D1009"), CONFIG, extractor).verdicts[0]
    assert verdict.rule_id == "R3-conflict" and verdict.extractor_used == "heuristic"
    assert "llm_error" in verdict.flags
    assert extractor.errors and not extractor.disabled_reason


def test_authentication_failure_stops_further_calls(sample):
    def unauthorised(prompt):
        response = httpx.Response(401, request=_request())
        raise anthropic.AuthenticationError("invalid x-api-key", response=response, body=None)

    llm = make_extractor(unauthorised)
    result = resolve_dataset(_subset(sample, "D1001", "D1009"), CONFIG, CrossCheckedExtractor(llm))
    assert len(llm.client.calls) == 1
    assert all("llm_error" in v.flags for v in result.verdicts)


def test_unverified_quote_is_flagged_on_the_verdict(sample):
    def invented(prompt):
        data = json.loads(recorded(prompt))
        data["seller_disputes_claim"] = {"value": "yes", "quote": "it was perfect when I shipped it"}
        return json.dumps(data)

    verdict = resolve_dataset(_subset(sample, "D1001"), CONFIG, CrossCheckedExtractor(make_extractor(invented))).verdicts[0]
    assert "llm_quote_unverified" in verdict.flags
    assert verdict.rule_id == "R3"


def test_llm_category_is_used_only_when_keywords_find_none():
    order = Order(order_id="C1", buyer_handle="amy_b", item="Lamp", dispute_reason="Parcel vanished")
    tracking = Tracking(order_id="C1", carrier="ParcelEx", delivery_status="Delivered", delivery_notes="left at door")
    from resolver.chat_parser import parse_chat

    blocks, _ = parse_chat("=== C1 ===\n[2025-03-10] Buyer: still nothing here")
    data = Dataset(orders={"C1": order}, tracking={"C1": tracking}, messages=blocks)

    def says_non_receipt(prompt):
        return json.dumps(answers_from(heuristic_only(order, blocks["C1"]).facts, category="non_receipt"))

    verdict = resolve_dataset(data, CONFIG, CrossCheckedExtractor(make_extractor(says_non_receipt))).verdicts[0]
    assert "category_from_llm" in verdict.flags
    assert verdict.rule_id == "R4" and verdict.confidence.value == "medium"
    assert resolve_dataset(data, CONFIG).verdicts[0].confidence.value == "low"


def test_auto_mode_picks_the_llm_only_with_a_credential(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert _extractor("auto", CONFIG) is heuristic_only
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    assert isinstance(_extractor("auto", CONFIG), CrossCheckedExtractor)
    assert _extractor("heuristic", CONFIG) is heuristic_only
    assert isinstance(_extractor("llm", CONFIG, "anthropic"), CrossCheckedExtractor)
