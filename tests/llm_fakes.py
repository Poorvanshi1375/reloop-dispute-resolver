"""Offline stand-ins for the Anthropic client, shared by the LLM tests."""

import json
from types import SimpleNamespace

from resolver.extract_llm import LLMExtractor
from resolver.models import FACT_FIELDS


def response(text, stop_reason="end_turn"):
    return SimpleNamespace(stop_reason=stop_reason, stop_details=None, content=[SimpleNamespace(type="text", text=text)])


class FakeClient:
    """Stands in for anthropic.Anthropic(); `reply(prompt)` returns JSON text, a response, or raises."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        result = self.reply(kwargs["messages"][0]["content"])
        return result if isinstance(result, SimpleNamespace) else response(result)


def order_id_of(prompt):
    return prompt.splitlines()[0].removeprefix("Order: ").strip()


def answers_from(facts, category="non_receipt", overrides=None):
    """Serialise Facts into the model's answer shape: an LLM that agrees with the given facts."""
    data = {"dispute_category": category}
    for name in FACT_FIELDS:
        fact = getattr(facts, name)
        data[name] = {"value": fact.value.value, "quote": fact.quote or ""}
    data.update(overrides or {})
    return json.dumps(data)


def make_extractor(reply, cache_dir=None):
    return LLMExtractor(cache_dir=cache_dir, client=FakeClient(reply))
