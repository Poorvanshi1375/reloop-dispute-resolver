"""Tolerant coercion of raw text values shared by the CSV loaders and the chat parser."""

import datetime as dt
import re
from typing import Optional

from dateutil import parser as date_parser

NULL_TOKENS = {"", "nan", "none", "null", "n/a", "na", "-", "--"}
TRUE_TOKENS = {"yes", "y", "true", "t", "1"}
FALSE_TOKENS = {"no", "n", "false", "f", "0"}

_YEAR_FIRST = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:$|[ T])")
# Without an explicit year dateutil would fill in the current year, making output depend on today.
_HAS_YEAR = re.compile(r"\b\d{4}\b|\b\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2}\b")
_DEFAULT = dt.datetime(2000, 1, 1)


def clean(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).replace("﻿", "").strip()
    return None if text.lower() in NULL_TOKENS else text


def canonical_order_id(value) -> Optional[str]:
    text = clean(value)
    if text is None:
        return None
    text = text.lstrip("#").strip().upper()
    return text or None


def parse_date(value, dayfirst: bool = True) -> Optional[dt.date]:
    text = clean(value)
    if text is None:
        return None
    try:
        year_first = _YEAR_FIRST.match(text)
        if year_first:
            parsed = dt.date(int(year_first[1]), int(year_first[2]), int(year_first[3]))
        elif _HAS_YEAR.search(text):
            parsed = date_parser.parse(text, dayfirst=dayfirst, default=_DEFAULT).date()
        else:
            return None
    except (ValueError, OverflowError):
        return None
    return parsed if 1990 <= parsed.year <= 2100 else None


def parse_bool(value) -> Optional[bool]:
    text = clean(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in TRUE_TOKENS:
        return True
    if lowered in FALSE_TOKENS:
        return False
    return None


def parse_price(value) -> Optional[float]:
    text = clean(value)
    if text is None:
        return None
    compact = text.replace(" ", "")
    if re.fullmatch(r"\D*\d+,\d{2}\D*", compact):
        compact = compact.replace(",", ".")
    else:
        compact = compact.replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", compact)
    return float(match.group()) if match else None
