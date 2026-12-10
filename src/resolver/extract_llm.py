"""LLM fact extractor: fills the Facts schema from chat. It never produces a verdict.

Every "yes" must quote a message by the right speaker, verbatim, or it drops to "unknown".
Responses are cached on disk keyed on a hash of the prompt inputs, so reruns are repeatable
(Claude Opus 5.5 takes no temperature setting; Gemini runs at temperature 0).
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
PROMPT_VERSION = "facts-v2"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
PROVIDERS = ("anthropic", "gemini")
DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "gemini": "gemini-3.5-flash-lite"}
DEFAULTS = {"provider": "anthropic", "effort": "medium", "max_tokens": 16000, "cache_dir": ".cache"}
_CREDENTIALS = {"anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"), "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
_PACKAGES = {"anthropic": "anthropic", "gemini": "google.genai"}
_INSTALL = {"anthropic": "pip install -e .[llm]", "gemini": "pip install -e .[gemini]"}
# Gemini finish reasons that mean the model declined or was stopped, not that it ran out of room.
_GEMINI_DECLINED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "LANGUAGE", "MODEL_ARMOR"}
_GEMINI_RETRY_STATUS = [429, 500, 502, 503, 504]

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
  yes: "the kettle came this morning, works fine"   not: "is it out for delivery yet?", "I never said it arrived", "ok got it" meaning understood
receipt_names_item [buyer]: the buyer's receipt message names the ordered item or a clear synonym. Unknown if there is no receipt message.
  yes: "the speaker showed up today" for a Bluetooth Speaker   not: "it's here!"
buyer_retracted_receipt [buyer]: after confirming receipt, the buyer takes it back with an explanation (it was another parcel, it belonged to someone else). A later bare "I don't have it" is not a retraction. Unknown if there is no receipt message.
  yes: "sorry, that box was my roommate's order, mine still isn't here"   not: "wait, I don't actually have it, refund please"
buyer_claims_non_receipt [buyer]: the buyer says they do not have the item.
  yes: "nothing has shown up yet"   not: "the mug came chipped"
seller_admits_error [seller]: the seller acknowledges their own fulfilment or listing error: wrong item, size or colour, mislabelling, poor packaging, a confirmed fault, or a mix-up.
  yes: "my mistake, I packed the medium instead of the large"   not: "it left here in perfect shape", "is it the wrong shade?"
seller_granted_full_refund [seller]: the seller states they are refunding, or have refunded, in full and unconditionally. An offer, a question, a partial refund or a refund that depends on a return is not a grant.
  yes: "I've issued your refund"   not: "should I refund you?", "refund once it's back with me"
remedy_offered [seller]: the seller offers a partial refund, exchange, replacement, discount or letting the buyer keep the item, or asks whether the buyer wants a refund.
  yes: "I can knock 20% off or swap it for the right one"   not: "I'll ask the courier"
buyer_accepted_remedy [buyer]: after a remedy was offered, the buyer accepts it without asking for more. Unknown if nothing was offered.
  yes: "20% off works for me"   not: "fine, but I still want my money back"
buyer_reopened_after_remedy [buyer]: after accepting a remedy or being granted a refund, the buyer asks for more or reopens the dispute. Unknown if no remedy was accepted and no refund was granted.
  yes: "on second thought I'd like a full refund"   not: "great, thank you"
seller_disputes_claim [seller]: the seller pushes back on the buyer's claim (it was fine when shipped, it is genuine, the courier shows it delivered or signed).
  yes: "the courier has a photo of it at your door"   not: "really sorry about this"
address_change_requested [buyer]: the buyer asks for the order to go to a different address.
  yes: "please send it to my office address instead"   not: "which address is on the order?"
address_change_confirmed [seller]: the seller confirms the delivery address was changed or will be used.
  yes: "done, the label now has your office address"   not: "too late, it's already with the courier"
buyer_alleges_other_signer [buyer]: the buyer says someone else signed for the package.
  yes: "that signature isn't mine, someone else took it"   not: "it never arrived"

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


def response_schema(closed: bool = True) -> dict:
    """The answer schema. closed=False leaves out additionalProperties, which not every provider documents;
    extra keys are still rejected when the answer is validated."""
    extra = {"additionalProperties": False} if closed else {}
    answer = {
        "type": "object",
        "properties": {
            "value": {"type": "string", "enum": ["yes", "no", "unknown"]},
            "quote": {"type": "string"},
        },
        "required": ["value", "quote"],
        **extra,
    }
    properties = {"dispute_category": {"type": "string", "enum": [c.value for c in DisputeCategory]}}
    properties.update({name: answer for name in FACT_FIELDS})
    return {"type": "object", "properties": properties, "required": list(properties), **extra}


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


def llm_available(provider: str) -> bool:
    """A credential for the provider is in the environment and its SDK is installed."""
    if not any(os.environ.get(name) for name in _CREDENTIALS[provider]):
        return False
    try:
        __import__(_PACKAGES[provider])
    except ImportError:
        return False
    return True


def missing_requirement(provider: str) -> Optional[str]:
    """Why an explicit --extractor llm cannot work with this provider, or None if it can."""
    try:
        __import__(_PACKAGES[provider])
    except ImportError:
        return f"--extractor llm with provider {provider} needs its SDK: {_INSTALL[provider]}"
    # The Anthropic SDK can also use an `ant auth login` profile, so only Gemini strictly needs the variable.
    if provider == "gemini" and not any(os.environ.get(name) for name in _CREDENTIALS[provider]):
        return "--extractor llm with provider gemini needs GEMINI_API_KEY set in the environment"
    return None


def detect_provider(preferred: str) -> Optional[str]:
    """For --extractor auto: the preferred provider if usable, else any other usable one, else None."""
    for provider in (preferred, *[p for p in PROVIDERS if p != preferred]):
        if llm_available(provider):
            return provider
    return None


@dataclass
class LLMResult:
    facts: Facts
    unverified: list[str] = field(default_factory=list)


@dataclass
class LLMExtractor:
    provider: str = DEFAULTS["provider"]
    model: str = ""
    effort: str = DEFAULTS["effort"]
    max_tokens: int = DEFAULTS["max_tokens"]
    cache_dir: Optional[Path] = Path(DEFAULTS["cache_dir"])
    client: Any = None

    def __post_init__(self):
        if self.provider not in PROVIDERS:
            raise ValueError(f"unknown LLM provider {self.provider!r}; use one of {', '.join(PROVIDERS)}")
        self.model = self.model or DEFAULT_MODELS[self.provider]

    @classmethod
    def from_config(cls, config: dict, client: Any = None, provider: Optional[str] = None) -> "LLMExtractor":
        settings = {**DEFAULTS, **(config.get("llm") or {})}
        provider = provider or str(settings["provider"])
        models = {**DEFAULT_MODELS, **(settings.get("models") or {})}
        cache_dir = settings.get("cache_dir")
        return cls(
            provider=provider,
            model=str(models.get(provider, "")),
            effort=str(settings["effort"]),
            max_tokens=int(settings["max_tokens"]),
            cache_dir=Path(cache_dir) if cache_dir else None,
            client=client,
        )

    def cache_key(self, prompt: str) -> str:
        material = json.dumps(
            {"version": PROMPT_VERSION, "provider": self.provider, "model": self.model, "effort": self.effort,
             "prompt": prompt},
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
        if self.client is not None:
            return self.client
        try:
            if self.provider == "anthropic":
                import anthropic

                self.client = anthropic.Anthropic()
            else:
                from google import genai
                from google.genai import types

                retry = types.HttpRetryOptions(
                    attempts=5, initial_delay=2.0, max_delay=60.0, http_status_codes=_GEMINI_RETRY_STATUS
                )
                self.client = genai.Client(http_options=types.HttpOptions(timeout=120_000, retry_options=retry))
        except ImportError as exc:
            raise LLMError(f"the {self.provider} SDK is not installed ({_INSTALL[self.provider]})", fatal=True) from exc
        return self.client

    def _call(self, prompt: str) -> LLMAnswers:
        client = self._client()
        send = self._send_anthropic if self.provider == "anthropic" else self._send_gemini
        problem = "no response"
        for _attempt in range(2):  # one retry on unusable output
            text, ending = send(client, prompt)
            try:
                return LLMAnswers.model_validate_json(text)
            except ValidationError as exc:
                problem = f"{ending}, {exc.error_count()} validation error(s)"
        raise LLMError(f"the model returned unusable JSON twice ({problem})")

    def _send_anthropic(self, client, prompt: str) -> tuple[str, str]:
        import anthropic

        try:
            response = client.beta.messages.create(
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

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise LLMError(f"the model declined the request (category: {category})")
        text = next((b.text for b in response.content if b.type == "text"), "")
        return text, f"stop_reason={response.stop_reason}"

    def _send_gemini(self, client, prompt: str) -> tuple[str, str]:
        import httpx
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0,
            max_output_tokens=self.max_tokens,
            response_mime_type="application/json",
            response_json_schema=response_schema(closed=False),
        )
        try:
            response = client.models.generate_content(model=self.model, contents=prompt, config=config)
        except errors.ClientError as exc:
            # 400 is how Gemini reports a bad key or a rejected request; both repeat on every case.
            # A daily quota will not recover during this run either, unlike a per-minute limit.
            daily_quota = exc.code == 429 and bool(re.search(r"per ?day", exc.message or "", re.IGNORECASE))
            fatal = exc.code in (400, 401, 403, 404) or daily_quota
            label = "quota or rate limit reached after retries" if exc.code == 429 else f"API error {exc.code}"
            raise LLMError(f"{label}: {exc.message}", fatal=fatal) from exc
        except errors.APIError as exc:
            raise LLMError(f"API error {exc.code}: {exc.message}") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"cannot reach the API: {exc}") from exc

        feedback = getattr(response, "prompt_feedback", None)
        blocked = getattr(feedback, "block_reason", None) if feedback else None
        if blocked:
            raise LLMError(f"the model blocked the prompt ({getattr(blocked, 'name', blocked)})")
        candidates = getattr(response, "candidates", None) or []
        reason = getattr(candidates[0], "finish_reason", None) if candidates else None
        reason = getattr(reason, "name", reason)
        if reason in _GEMINI_DECLINED:
            raise LLMError(f"the model declined the request (finish_reason {reason})")
        return response.text or "", f"finish_reason={reason}"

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
