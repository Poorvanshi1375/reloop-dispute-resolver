"""Split support_chat.txt into per-order blocks of Messages ordered by date, then file order."""

import datetime as dt
import re
from collections.abc import Mapping
from typing import Optional

from .models import Message, SpeakerRole
from .values import canonical_order_id, parse_date

_ID = r"#?\s*([A-Za-z0-9][A-Za-z0-9_\-]*)"
_HEADER_PATTERNS = (
    re.compile(
        rf"^[=\-*#~]{{2,}}\s*(?:(?:order|case|dispute)\s*(?:id)?\s*[:#]?\s*)?{_ID}\s*[=\-*#~]{{2,}}$",
        re.I,
    ),
    re.compile(rf"^(?:order|case|dispute)\s*(?:id)?\s*[:#]?\s*{_ID}\s*:?$", re.I),
    re.compile(r"^#+\s*([A-Za-z0-9][A-Za-z0-9_\-]*)\s*:?$"),
)
_BRACKET_PREFIX = re.compile(r"^\[([^\]]*)\]\s*(.*)$")
_BARE_DATE_PREFIX = re.compile(
    r"^(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?)\s*[-|]?\s+(.*)$"
)
_SPEAKER = re.compile(r"^([A-Za-z@][\w.@' \-]{0,40}?)\s*(?:\([^)]{0,60}\))?\s*:\s*(.*)$")

_ROLE_WORDS = {
    "buyer": SpeakerRole.BUYER,
    "customer": SpeakerRole.BUYER,
    "purchaser": SpeakerRole.BUYER,
    "seller": SpeakerRole.SELLER,
    "vendor": SpeakerRole.SELLER,
    "merchant": SpeakerRole.SELLER,
    "support": SpeakerRole.SUPPORT,
    "agent": SpeakerRole.SUPPORT,
    "cs": SpeakerRole.SUPPORT,
    "admin": SpeakerRole.SUPPORT,
    "moderator": SpeakerRole.SUPPORT,
    "system": SpeakerRole.SYSTEM,
    "bot": SpeakerRole.SYSTEM,
    "automated": SpeakerRole.SYSTEM,
    "notification": SpeakerRole.SYSTEM,
}
_SUPPORT_WORDS = {"support", "agent", "admin", "moderator"}
_SYSTEM_WORDS = {"system", "bot", "automated"}


def _header_id(line: str) -> Optional[str]:
    for pattern in _HEADER_PATTERNS:
        match = pattern.match(line)
        if match:
            candidate = match.group(1).strip("-_")
            # Requiring a digit keeps lines such as "Order arrived:" from opening a new block.
            if any(ch.isdigit() for ch in candidate):
                return canonical_order_id(candidate)
    return None


def _role_for(name: str, buyer: Optional[str], seller: Optional[str]) -> Optional[SpeakerRole]:
    key = name.strip().lstrip("@").lower()
    if buyer and key == buyer.lower():
        return SpeakerRole.BUYER
    if seller and key == seller.lower():
        return SpeakerRole.SELLER
    if key in _ROLE_WORDS:
        return _ROLE_WORDS[key]
    words = set(re.split(r"[\s_\-]+", key))
    if words & _SUPPORT_WORDS:
        return SpeakerRole.SUPPORT
    if words & _SYSTEM_WORDS:
        return SpeakerRole.SYSTEM
    return None


def _split_line(line: str, buyer: Optional[str], seller: Optional[str], dayfirst: bool):
    """Return (date, speaker, role, text) for a line that starts a message, or None for a continuation."""
    prefix = _BRACKET_PREFIX.match(line) or _BARE_DATE_PREFIX.match(line)
    date = parse_date(prefix[1], dayfirst) if prefix else None
    rest = prefix[2] if prefix else line

    speaker = _SPEAKER.match(rest)
    name = speaker[1].strip() if speaker and not speaker[2].startswith("//") else None
    role = _role_for(name, buyer, seller) if name else None
    if role is not None:
        return date, name, role, speaker[2].strip()
    if date is None:
        return None
    if name is not None and len(name.split()) <= 3:
        return date, name, SpeakerRole.UNKNOWN, speaker[2].strip()
    return date, None, SpeakerRole.UNKNOWN, rest.strip()


def _ordered(messages: list[Message]) -> list[Message]:
    # An undated message sorts with the last dated message before it, so it keeps its place.
    keyed = []
    last_date: Optional[dt.date] = None
    for message in messages:
        last_date = message.date or last_date
        keyed.append(((last_date or dt.date.min), message.index, message))
    keyed.sort(key=lambda item: (item[0], item[1]))
    return [message for _, _, message in keyed]


def parse_chat(
    text: str,
    participants: Optional[Mapping[str, tuple[Optional[str], Optional[str]]]] = None,
    dayfirst: bool = True,
) -> tuple[dict[str, list[Message]], list[str]]:
    """Parse a chat export. participants maps order_id -> (buyer_handle, seller_handle)."""
    participants = participants or {}
    blocks: dict[str, list[Message]] = {}
    warnings: list[str] = []
    current: Optional[str] = None
    preamble_lines = 0

    for line_no, raw_line in enumerate(text.lstrip("﻿").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        order_id = _header_id(line)
        if order_id:
            if order_id in blocks:
                warnings.append(
                    f"chat block for {order_id} appears more than once (line {line_no}); messages merged"
                )
            blocks.setdefault(order_id, [])
            current = order_id
            continue

        if current is None:
            preamble_lines += 1
            continue

        buyer, seller = participants.get(current, (None, None))
        parsed = _split_line(line, buyer, seller, dayfirst)
        block = blocks[current]
        if parsed is None:
            if block:
                block[-1].text = f"{block[-1].text} {line}".strip()
                block[-1].raw += "\n" + raw_line.rstrip()
            else:
                block.append(Message(order_id=current, text=line, raw=raw_line.rstrip(), index=line_no))
            continue

        date, speaker, role, body = parsed
        block.append(
            Message(
                order_id=current,
                date=date,
                speaker=speaker,
                speaker_role=role,
                text=body,
                raw=raw_line.rstrip(),
                index=line_no,
            )
        )

    if preamble_lines:
        warnings.append(f"ignored {preamble_lines} line(s) before the first order header")
    return {order_id: _ordered(messages) for order_id, messages in blocks.items()}, warnings
