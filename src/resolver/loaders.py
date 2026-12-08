"""Tolerant loading of orders.csv, carrier_tracking.csv and support_chat.txt."""

import csv
import datetime as dt
import io
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from .chat_parser import parse_chat
from .models import Message, Order, Tracking
from .values import canonical_order_id, clean, parse_bool, parse_date, parse_price

log = logging.getLogger(__name__)

DEFAULT_CONFIG = {"STALL_DAYS": 7, "PATTERN_MIN": 3, "DATE_DAYFIRST": True, "UNSIGNED_DELIVERY_CONFIRMS": False}

ORDER_FIELDS = (
    "order_id",
    "buyer_handle",
    "seller_handle",
    "item",
    "price_usd",
    "dispute_reason",
    "dispute_filed_date",
)
TRACKING_FIELDS = (
    "order_id",
    "carrier",
    "signature_required",
    "signed_by",
    "delivery_status",
    "last_scan_date",
    "last_scan_location",
    "delivered_date",
    "delivery_notes",
    "ship_date",
)

_ID_ALIASES = {
    "id": "order_id",
    "order": "order_id",
    "order_no": "order_id",
    "order_number": "order_id",
    "dispute_id": "order_id",
    "case_id": "order_id",
}
ORDER_ALIASES = {
    **_ID_ALIASES,
    "buyer": "buyer_handle",
    "buyer_id": "buyer_handle",
    "buyer_name": "buyer_handle",
    "seller": "seller_handle",
    "seller_id": "seller_handle",
    "seller_name": "seller_handle",
    "item_name": "item",
    "product": "item",
    "title": "item",
    "price": "price_usd",
    "amount": "price_usd",
    "amount_usd": "price_usd",
    "reason": "dispute_reason",
    "dispute": "dispute_reason",
    "dispute_type": "dispute_reason",
    "filed_date": "dispute_filed_date",
    "filed_on": "dispute_filed_date",
    "date_filed": "dispute_filed_date",
    "dispute_date": "dispute_filed_date",
}
TRACKING_ALIASES = {
    **_ID_ALIASES,
    "courier": "carrier",
    "carrier_name": "carrier",
    "signature": "signature_required",
    "sig_required": "signature_required",
    "signer": "signed_by",
    "signed": "signed_by",
    "signature_name": "signed_by",
    "status": "delivery_status",
    "tracking_status": "delivery_status",
    "last_scan": "last_scan_date",
    "scan_date": "last_scan_date",
    "last_location": "last_scan_location",
    "scan_location": "last_scan_location",
    "delivered": "delivered_date",
    "delivery_date": "delivered_date",
    "delivered_on": "delivered_date",
    "notes": "delivery_notes",
    "note": "delivery_notes",
    "delivery_note": "delivery_notes",
    "comments": "delivery_notes",
    "shipped_date": "ship_date",
    "shipped_on": "ship_date",
    "date_shipped": "ship_date",
    "shipped": "ship_date",
}

_FILE_NAMES = {
    "orders": ("orders.csv",),
    "tracking": ("carrier_tracking.csv", "tracking.csv"),
    "chat": ("support_chat.txt", "chat.txt"),
}


class DataError(Exception):
    """Input that cannot be processed at all, such as a missing required column."""


@dataclass
class LoadIssues:
    warnings: list[str] = field(default_factory=list)
    flags: dict[str, list[str]] = field(default_factory=dict)

    def warn(self, message: str) -> None:
        log.warning(message)
        self.warnings.append(message)

    def flag(self, order_id: str, flag: str) -> None:
        flags = self.flags.setdefault(order_id, [])
        if flag not in flags:
            flags.append(flag)


@dataclass
class Dataset:
    orders: dict[str, Order]
    tracking: dict[str, Tracking]
    messages: dict[str, list[Message]]
    issues: LoadIssues = field(default_factory=LoadIssues)


def load_config(path: Optional[Path | str] = None) -> dict:
    config = dict(DEFAULT_CONFIG)
    if path is None:
        return config
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise DataError(f"{path}: expected a mapping of settings")
    config.update(data)
    return config


def normalize_header(header: str) -> str:
    text = header.replace("﻿", "").strip()
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _read_rows(path: Path, aliases: dict, fields: tuple, issues: LoadIssues) -> list[tuple[int, dict]]:
    rows = [row for row in csv.reader(io.StringIO(_read_text(path))) if any(c.strip() for c in row)]
    if not rows:
        raise DataError(f"{path.name} is empty: expected a header row with an 'order_id' column")

    header, body = rows[0], rows[1:]
    columns: dict[str, int] = {}
    for index, raw in enumerate(header):
        key = normalize_header(raw)
        key = aliases.get(key, key)
        if key not in fields:
            continue
        if key in columns:
            issues.warn(f"{path.name}: second column for '{key}' ({raw.strip()!r}) ignored")
            continue
        columns[key] = index

    if "order_id" not in columns:
        found = ", ".join(repr(h.strip()) for h in header)
        raise DataError(f"{path.name}: required column 'order_id' is missing (found columns: {found})")

    return [
        (number, {key: row[i] if i < len(row) else None for key, i in columns.items()})
        for number, row in enumerate(body, start=2)
    ]


def _date(row: dict, key: str, where: str, dayfirst: bool, issues: LoadIssues) -> Optional[dt.date]:
    raw = clean(row.get(key))
    value = parse_date(raw, dayfirst)
    if raw is not None and value is None:
        issues.warn(f"{where}: could not read {key} {raw!r}, treated as unknown")
    return value


def _without_none(values: dict) -> dict:
    return {key: value for key, value in values.items() if value is not None}


def canonical_row(raw: dict, aliases: dict, fields: tuple) -> dict:
    """Map arbitrary keys (e.g. from a JSON case) onto canonical field names."""
    row = {}
    for key, value in raw.items():
        name = normalize_header(str(key))
        name = aliases.get(name, name)
        if name in fields and name not in row:
            row[name] = value
    return row


def order_from_row(row: dict, where: str, dayfirst: bool, issues: LoadIssues) -> Optional[Order]:
    order_id = canonical_order_id(row.get("order_id"))
    if order_id is None:
        issues.warn(f"{where}: blank order_id, row skipped")
        return None

    raw_price = clean(row.get("price_usd"))
    price = parse_price(raw_price)
    if raw_price is not None and price is None:
        issues.warn(f"{where}: could not read price_usd {raw_price!r}, treated as unknown")

    return Order(
        order_id=order_id,
        **_without_none(
            {
                "buyer_handle": clean(row.get("buyer_handle")),
                "seller_handle": clean(row.get("seller_handle")),
                "item": clean(row.get("item")),
                "price_usd": price,
                "dispute_reason": clean(row.get("dispute_reason")),
                "dispute_filed_date": _date(row, "dispute_filed_date", where, dayfirst, issues),
            }
        ),
    )


def tracking_from_row(row: dict, where: str, dayfirst: bool, issues: LoadIssues) -> Optional[Tracking]:
    order_id = canonical_order_id(row.get("order_id"))
    if order_id is None:
        issues.warn(f"{where}: blank order_id, row skipped")
        return None

    raw_signature = clean(row.get("signature_required"))
    signature_required = parse_bool(raw_signature)
    if raw_signature is not None and signature_required is None:
        issues.warn(f"{where}: could not read signature_required {raw_signature!r}, treated as unknown")

    return Tracking(
        order_id=order_id,
        **_without_none(
            {
                "carrier": clean(row.get("carrier")),
                "signature_required": signature_required,
                "signed_by": clean(row.get("signed_by")),
                "delivery_status": clean(row.get("delivery_status")),
                "last_scan_date": _date(row, "last_scan_date", where, dayfirst, issues),
                "last_scan_location": clean(row.get("last_scan_location")),
                "delivered_date": _date(row, "delivered_date", where, dayfirst, issues),
                "delivery_notes": clean(row.get("delivery_notes")),
                "ship_date": _date(row, "ship_date", where, dayfirst, issues),
            }
        ),
    )


def load_orders(path: Path | str, dayfirst: bool = True, issues: Optional[LoadIssues] = None) -> dict[str, Order]:
    path = Path(path)
    issues = issues if issues is not None else LoadIssues()
    orders: dict[str, Order] = {}
    for number, row in _read_rows(path, ORDER_ALIASES, ORDER_FIELDS, issues):
        where = f"{path.name} row {number}"
        order = order_from_row(row, where, dayfirst, issues)
        if order is None:
            continue
        if order.order_id in orders:
            issues.warn(f"{where}: duplicate order {order.order_id}, first row kept")
            issues.flag(order.order_id, "duplicate_order")
            continue
        orders[order.order_id] = order
    return orders


def load_tracking(
    path: Path | str, dayfirst: bool = True, issues: Optional[LoadIssues] = None
) -> dict[str, Tracking]:
    path = Path(path)
    issues = issues if issues is not None else LoadIssues()
    tracking: dict[str, Tracking] = {}
    for number, row in _read_rows(path, TRACKING_ALIASES, TRACKING_FIELDS, issues):
        where = f"{path.name} row {number}"
        record = tracking_from_row(row, where, dayfirst, issues)
        if record is None:
            continue
        order_id = record.order_id
        existing = tracking.get(order_id)
        if existing is None:
            tracking[order_id] = record
            continue
        issues.warn(f"{where}: duplicate tracking for {order_id}, the latest last_scan_date is kept")
        issues.flag(order_id, "duplicate_tracking")
        if (record.last_scan_date or dt.date.min) >= (existing.last_scan_date or dt.date.min):
            tracking[order_id] = record
    return tracking


def load_chat(
    path: Path | str,
    orders: dict[str, Order],
    dayfirst: bool = True,
    issues: Optional[LoadIssues] = None,
) -> dict[str, list[Message]]:
    issues = issues if issues is not None else LoadIssues()
    participants = {
        order_id: tuple(h if h != "unknown" else None for h in (o.buyer_handle, o.seller_handle))
        for order_id, o in orders.items()
    }
    messages, warnings = parse_chat(_read_text(Path(path)), participants, dayfirst)
    for warning in warnings:
        issues.warn(f"{Path(path).name}: {warning}")
    for order_id in sorted(set(messages) - set(orders)):
        issues.warn(f"{Path(path).name}: chat block for {order_id} has no matching order, ignored")
        del messages[order_id]
    return messages


def _find_file(data_dir: Path, kind: str) -> Optional[Path]:
    present = {p.name.lower(): p for p in data_dir.iterdir() if p.is_file()}
    for name in _FILE_NAMES[kind]:
        if name in present:
            return present[name]
    return None


def load_dataset(data_dir: Path | str, config: Optional[dict] = None) -> Dataset:
    config = config or DEFAULT_CONFIG
    dayfirst = bool(config.get("DATE_DAYFIRST", True))
    data_dir = Path(data_dir)
    if not data_dir.is_dir():
        raise DataError(f"data directory not found: {data_dir}")

    issues = LoadIssues()
    orders_path = _find_file(data_dir, "orders")
    if orders_path is None:
        raise DataError(f"{data_dir}: orders.csv not found")
    orders = load_orders(orders_path, dayfirst, issues)

    tracking: dict[str, Tracking] = {}
    tracking_path = _find_file(data_dir, "tracking")
    if tracking_path is None:
        issues.warn(f"{data_dir}: carrier_tracking.csv not found, tracking treated as unknown")
    else:
        tracking = load_tracking(tracking_path, dayfirst, issues)
        for order_id in sorted(set(tracking) - set(orders)):
            issues.warn(f"{tracking_path.name}: tracking for {order_id} has no matching order, ignored")
            del tracking[order_id]

    messages: dict[str, list[Message]] = {}
    chat_path = _find_file(data_dir, "chat")
    if chat_path is None:
        issues.warn(f"{data_dir}: support_chat.txt not found, chat treated as empty")
    else:
        messages = load_chat(chat_path, orders, dayfirst, issues)

    return Dataset(orders=orders, tracking=tracking, messages=messages, issues=issues)


def load_case_json(
    path: Path | str, config: Optional[dict] = None, base: Optional[Dataset] = None
) -> tuple[Dataset, str]:
    """Read one dispute: {"order": {...}, "tracking": {...} or null, "chat": "text" or [lines]}.

    With base, the case is added to that dataset so Rule 6 history can see it.
    Returns the dataset and the case's order_id.
    """
    config = config or DEFAULT_CONFIG
    dayfirst = bool(config.get("DATE_DAYFIRST", True))
    path = Path(path)
    try:
        raw = json.loads(_read_text(path))
    except json.JSONDecodeError as exc:
        raise DataError(f"{path.name}: not valid JSON ({exc})") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("order"), dict):
        raise DataError(f"{path.name}: expected an object with an 'order' object")

    issues = LoadIssues(
        warnings=list(base.issues.warnings) if base else [],
        flags={k: list(v) for k, v in base.issues.flags.items()} if base else {},
    )
    order = order_from_row(canonical_row(raw["order"], ORDER_ALIASES, ORDER_FIELDS), path.name, dayfirst, issues)
    if order is None:
        raise DataError(f"{path.name}: the order has no order_id")
    order_id = order.order_id

    tracking = None
    if isinstance(raw.get("tracking"), dict):
        row = canonical_row(raw["tracking"], TRACKING_ALIASES, TRACKING_FIELDS)
        row["order_id"] = order_id
        tracking = tracking_from_row(row, f"{path.name} tracking", dayfirst, issues)

    chat = raw.get("chat") or ""
    if isinstance(chat, list):
        chat = "\n".join(str(line) for line in chat)
    participants = {
        order_id: tuple(h if h != "unknown" else None for h in (order.buyer_handle, order.seller_handle))
    }
    blocks, warnings = parse_chat(str(chat), participants, dayfirst)
    if order_id not in blocks:
        blocks, warnings = parse_chat(f"=== {order_id} ===\n{chat}", participants, dayfirst)
    for warning in warnings:
        issues.warn(f"{path.name}: {warning}")

    orders = dict(base.orders) if base else {}
    tracking_map = dict(base.tracking) if base else {}
    messages = dict(base.messages) if base else {}
    if order_id in orders:
        issues.warn(f"{path.name}: {order_id} replaces the order of the same id in the data directory")
    orders[order_id] = order
    tracking_map.pop(order_id, None)
    if tracking is not None:
        tracking_map[order_id] = tracking
    messages[order_id] = blocks.get(order_id, [])
    return Dataset(orders=orders, tracking=tracking_map, messages=messages, issues=issues), order_id
