"""LLM fact extractor: fills the Facts schema from chat. It never produces a verdict.

Every "yes" must quote a message by the right speaker, verbatim, or it drops to "unknown".
Responses are cached on disk keyed on a hash of the prompt inputs, so reruns are repeatable
(the configured model does not accept a temperature setting).
"""

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, ValidationError

from .models import (
    FACT_FIELDS,
    FACT_SPEAKER,
    DisputeCategory,
    Fact,
    Facts,
    FactValue,
    Message,
    Order,
    SpeakerRole,
)

SOURCE = "llm"
PROMPT_VERSION = "facts-v1"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
DEFAULTS = {"model": "claude-opus-5-5", "effort": "medium", "max_tokens": 16000, "cache_dir": ".cache"}

SYSTEM_PROMPT = """\
You read the support chat for one disputed marketplace order and answer fixed questions about what \
the buyer and the seller said. You do not decide the dispute; separate code does that from your answers.

Answer every question with a value and a quote:
- "yes": the chat clearly shows it. The quote must be copied exactly, character for character, from a \
single message by the speaker the question names. Use the shortest stretch that proves the point, with \
no ellipses, edits or added words.
- "no": that speaker wrote messages but none of them shows it. Quote "".
- "unknown": that speaker wrote nothing, or the question depends on something that did not happen \
(for example, acceptance when nothing was offered). Quote "".
Only messages labelled buyer or seller count; ignore support, system and unknown speakers. Messages can be \
in any language or a mix (for example Hinglish); quote them as written.
Judge meaning, not keywords: negations, questions, hypotheticals and sarcasm do not state a fact. \
"After" means a later message, or later in the same message.

Questions (speaker in brackets), each with an example that is a yes and one that is not:
buyer_confirmed_receipt [buyer]: the buyer says they have the item now (received it, found it, are using it).
  yes: "just got the camera, looks great!"   not: "has it arrived?", "I didn't say I got it", "ok got it" meaning understood
receipt_names_item [buyer]: the buyer's receipt message names the ordered item or a clear synonym. Unknown if there is no receipt message.
  yes: "love the jacket!" for a Denim Jacket   not: "found it!"
buyer_retracted_receipt [buyer]: after confirming receipt, the buyer takes it back with an explanation (mixed it up with another package, it was not theirs). A later bare "I never received it" is not a retraction. Unknown if there is no receipt message.
  yes: "I think I mixed this up with a different package"   not: "actually I never received this, I need a refund"
buyer_claims_non_receipt [buyer]: the buyer says they do not have the item.
  yes: "never got this, need a refund"   not: "the lamp arrived cracked"
seller_admits_error [seller]: the seller acknowledges their own fulfilment or listing error: wrong item, size or colour, mislabelling, poor packaging, a confirmed fault, or a mix-up.
  yes: "grabbed the wrong one off the shelf"   not: "it was fine when I shipped it", "did I send the wrong size?"
seller_granted_full_refund [seller]: the seller states they are refunding, or have refunded, in full and unconditionally. An offer, a question, a partial refund or a refund that depends on a return is not a grant.
  yes: "refunding you now"   not: "want a refund?", "I'll refund once you send it back"
remedy_offered [seller]: the seller offers a partial refund, exchange, replacement, discount or letting the buyer keep the item, or asks whether the buyer wants a refund.
  yes: "want a partial refund or an exchange?"   not: "let me check with the carrier"
buyer_accepted_remedy [buyer]: after a remedy was offered, the buyer accepts it without asking for more. Unknown if nothing was offered.
  yes: "partial refund is fine, thanks"   not: "ok but I want a full refund"
buyer_reopened_after_remedy [buyer]: after accepting a remedy or being granted a refund, the buyer asks for more or reopens the dispute. Unknown if no remedy was accepted and no refund was granted.
  yes: "actually I want a full refund"   not: "thanks!"
seller_disputes_claim [seller]: the seller pushes back on the buyer's claim (it was fine when shipped, it is genuine, tracking shows it delivered or signed).
  yes: "the tracking shows a signature at your address"   not: "so sorry about that"
address_change_requested [buyer]: the buyer asks for the order to go to a different address.
  yes: "can you ship this to my PO box instead?"   not: "what address do you have on file?"
address_change_confirmed [seller]: the seller confirms the delivery address was changed or will be used.
  yes: "sure thing, updated the shipping address on the order"   not: "sorry, it already shipped"
buyer_alleges_other_signer [buyer]: the buyer says someone else signed for the package.
  yes: "someone else must have signed for it"   not: "I never got it"

Also give dispute_category: your reading of the buyer's dispute reason, one of non_receipt, not_shipped, \
wrong_item, damaged, not_as_described, counterfeit, other.
"""


class LLMError(Exception):
    """The LLM could not produce usable facts for this case. fatal: stop trying for the rest of the run."""

    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


class FactAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: Literal["yes", "no", "unknown"]
    quote: str


class LLMAnswers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispute_category: DisputeCategory
    buyer_confirmed_receipt: FactAnswer
    receipt_names_item: FactAnswer
    buyer_retracted_receipt: FactAnswer
    buyer_claims_non_receipt: FactAnswer
    seller_admits_error: FactAnswer
    seller_granted_full_refund: FactAnswer
    remedy_offered: FactAnswer
    buyer_accepted_remedy: FactAnswer
    buyer_reopened_after_remedy: FactAnswer
    seller_disputes_claim: FactAnswer
    address_change_requested: FactAnswer
    address_change_confirmed: FactAnswer
    buyer_alleges_other_signer: FactAnswer


def response_schema() -> dict:
    answer = {
        "type": "object",
        "properties": {
            "value": {"type": "string", "enum": ["yes", "no", "unknown"]},
            "quote": {"type": "string"},
        },
        "required": ["value", "quote"],
        "additionalProperties": False,
    }
    properties = {"dispute_category": {"type": "string", "enum": [c.value for c in DisputeCategory]}}
    properties.update({name: answer for name in FACT_FIELDS})
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def render_prompt(order: Order, messages: list[Message]) -> str:
    lines = [
        f"Order: {order.order_id}",
        f"Ordered item: {order.item}",
        f"Dispute reason given by the buyer: {order.dispute_reason}",
        "",
        "Chat, oldest first:",
    ]
    for number, message in enumerate(messages, start=1):
        when = message.date.isoformat() if message.date else "undated"
        lines.append(f"#{number} [{when}] {message.speaker_role.value}: {message.text}")
    return "\n".join(lines)


def _normalize(text: str) -> str:
    text = text.translate(str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'}))
    return re.sub(r"\s+", " ", text).strip().lower()


def locate_quote(quote: str, messages: list[Message], role: SpeakerRole) -> Optional[Message]:
    """The first message by `role` that contains `quote` (ignoring case, whitespace and curly quotes)."""
    needle = _normalize(quote).strip("\"'")
    if not needle:
        return None
    return next((m for m in messages if m.speaker_role == role and needle in _normalize(m.text)), None)


def llm_available() -> bool:
    """For --extractor auto: an API credential is in the environment and the SDK is installed."""
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass
class LLMResult:
    facts: Facts
    unverified: list[str] = field(default_factory=list)


@dataclass
class LLMExtractor:
    model: str = DEFAULTS["model"]
    effort: str = DEFAULTS["effort"]
    max_tokens: int = DEFAULTS["max_tokens"]
    cache_dir: Optional[Path] = Path(DEFAULTS["cache_dir"])
    client: Any = None

    @classmethod
    def from_config(cls, config: dict, client: Any = None) -> "LLMExtractor":
        settings = {**DEFAULTS, **(config.get("llm") or {})}
        cache_dir = settings.get("cache_dir")
        return cls(
            model=str(settings["model"]),
            effort=str(settings["effort"]),
            max_tokens=int(settings["max_tokens"]),
            cache_dir=Path(cache_dir) if cache_dir else None,
            client=client,
        )

    def cache_key(self, prompt: str) -> str:
        material = json.dumps(
            {"version": PROMPT_VERSION, "model": self.model, "effort": self.effort, "prompt": prompt},
            sort_keys=True,
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def extract(self, order: Order, messages: list[Message]) -> LLMResult:
        if not messages:
            return LLMResult(Facts(order_id=order.order_id, extractor=SOURCE))
        prompt = render_prompt(order, messages)
        answers = self._cached_answers(prompt)
        return self._to_facts(order, messages, answers)

    def _cached_answers(self, prompt: str) -> LLMAnswers:
        path = self.cache_dir / "llm" / f"{self.cache_key(prompt)}.json" if self.cache_dir else None
        if path is not None and path.is_file():
            try:
                return LLMAnswers.model_validate_json(path.read_text(encoding="utf-8"))
            except ValidationError:
                pass  # a stale or damaged cache entry is refetched
        answers = self._call(prompt)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(answers.model_dump_json(indent=2), encoding="utf-8")
        return answers

    def _client(self):
        if self.client is None:
            try:
                import anthropic
            except ImportError as exc:
                raise LLMError("the anthropic package is not installed (pip install -e .[llm])", fatal=True) from exc
            self.client = anthropic.Anthropic()
        return self.client

    def _call(self, prompt: str) -> LLMAnswers:
        client = self._client()
        problem = "no response"
        for _attempt in range(2):  # one retry on unusable output
            response = self._request(client, prompt)
            if response.stop_reason == "refusal":
                details = getattr(response, "stop_details", None)
                category = getattr(details, "category", None) if details else None
                raise LLMError(f"the model declined the request (category: {category})")
            text = next((b.text for b in response.content if b.type == "text"), "")
            try:
                return LLMAnswers.model_validate_json(text)
            except ValidationError as exc:
                problem = f"stop_reason={response.stop_reason}, {exc.error_count()} validation error(s)"
        raise LLMError(f"the model returned unusable JSON twice ({problem})")

    def _request(self, client, prompt: str):
        import anthropic

        try:
            return client.beta.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": response_schema()},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError) as exc:
            raise LLMError(f"{type(exc).__name__}: {exc}", fatal=True) from exc
        except anthropic.RateLimitError as exc:
            raise LLMError(f"rate limited after retries: {exc}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"API error {exc.status_code}: {exc}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"cannot reach the API: {exc}") from exc

    def _to_facts(self, order: Order, messages: list[Message], answers: LLMAnswers) -> LLMResult:
        facts: dict[str, Fact] = {}
        unverified: list[str] = []
        for name in FACT_FIELDS:
            answer: FactAnswer = getattr(answers, name)
            if answer.value != "yes":
                facts[name] = Fact(value=FactValue(answer.value), source=SOURCE)
                continue
            message = locate_quote(answer.quote, messages, FACT_SPEAKER[name])
            if message is None:
                facts[name] = Fact(value=FactValue.UNKNOWN, source=SOURCE)
                unverified.append(name)
                continue
            facts[name] = Fact(
                value=FactValue.YES,
                quote=answer.quote.strip(),
                message_date=message.date,
                source=SOURCE,
            )
        return LLMResult(
            Facts(order_id=order.order_id, extractor=SOURCE, dispute_category=answers.dispute_category, **facts),
            unverified,
        )
