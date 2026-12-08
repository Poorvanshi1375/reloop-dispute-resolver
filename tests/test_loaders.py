import datetime as dt
import shutil
from pathlib import Path

import pytest

from resolver.loaders import (
    DataError,
    LoadIssues,
    load_config,
    load_dataset,
    load_orders,
    load_tracking,
    normalize_header,
)
from resolver.values import parse_bool, parse_date, parse_price

ROOT = Path(__file__).resolve().parents[1]
FORMATS = ROOT / "tests" / "fixtures" / "formats"
SAMPLE = ROOT / "data" / "sample"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("order_id", "order_id"),
        ("Order ID", "order_id"),
        ("orderId", "order_id"),
        ("OrderID", "order_id"),
        ("ORDER_ID", "order_id"),
        ("﻿Order ID ", "order_id"),
        ("Price (USD)", "price_usd"),
        ("Buyer Handle ", "buyer_handle"),
        ("sellerHandle", "seller_handle"),
    ],
)
def test_normalize_header(raw, expected):
    assert normalize_header(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2025-01-05", dt.date(2025, 1, 5)),
        ("05/01/2025", dt.date(2025, 1, 5)),
        ("Jan 5 2025", dt.date(2025, 1, 5)),
        ("5 January, 2025", dt.date(2025, 1, 5)),
        ("2025/01/05", dt.date(2025, 1, 5)),
        ("2025-01-05T14:30:00", dt.date(2025, 1, 5)),
        ("  2025-01-05  ", dt.date(2025, 1, 5)),
        ("", None),
        (None, None),
        ("not a date", None),
        ("10:45", None),
        ("Jan 5", None),
        ("2025-13-45", None),
    ],
)
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_parse_date_month_first_when_configured():
    assert parse_date("05/01/2025", dayfirst=False) == dt.date(2025, 5, 1)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("95", 95.0),
        ("$95", 95.0),
        ("95.00", 95.0),
        ("USD 40", 40.0),
        ("1,200.50", 1200.5),
        ("95,00", 95.0),
        ("", None),
        ("free", None),
    ],
)
def test_parse_price(raw, expected):
    assert parse_price(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Yes", True), ("Y", True), ("true", True), ("1", True), ("T", True),
        ("No", False), ("n", False), ("FALSE", False), ("0", False),
        ("", None), ("maybe", None), (None, None),
    ],
)
def test_parse_bool(raw, expected):
    assert parse_bool(raw) == expected


def test_orders_drift():
    issues = LoadIssues()
    orders = load_orders(FORMATS / "orders_drift.csv", issues=issues)

    assert sorted(orders) == ["T2001", "T2002", "T2003", "T2004", "T2005"]
    first = orders["T2001"]
    assert first.buyer_handle == "buyer_one"
    assert first.price_usd == 95.0
    assert first.dispute_filed_date == dt.date(2025, 1, 5)

    second = orders["T2002"]
    assert second.buyer_handle == "buyer_two"
    assert second.dispute_filed_date == dt.date(2025, 1, 5)
    assert orders["T2003"].price_usd == 1200.5
    assert orders["T2003"].dispute_filed_date == dt.date(2025, 1, 5)
    assert orders["T2005"].dispute_filed_date == dt.date(2025, 1, 8)

    lowercase_id = orders["T2004"]
    assert lowercase_id.price_usd is None
    assert lowercase_id.dispute_filed_date is None

    assert issues.flags == {"T2001": ["duplicate_order"]}
    assert first.item == "Blue Kettle"  # first row kept
    assert any("blank order_id" in w for w in issues.warnings)
    assert any("not a date" in w for w in issues.warnings)


def test_orders_missing_optional_columns_default_to_unknown():
    orders = load_orders(FORMATS / "orders_minimal.csv")
    order = orders["T3001"]
    assert order.item == "Widget"
    assert order.buyer_handle == "unknown"
    assert order.dispute_reason == "unknown"
    assert order.price_usd is None
    assert order.dispute_filed_date is None


def test_missing_order_id_column_names_the_column():
    with pytest.raises(DataError, match="required column 'order_id' is missing"):
        load_orders(FORMATS / "orders_missing_id.csv")


def test_empty_file_is_a_clear_error(tmp_path):
    empty = tmp_path / "orders.csv"
    empty.write_text("\n\n", encoding="utf-8")
    with pytest.raises(DataError, match="empty"):
        load_orders(empty)


def test_tracking_drift():
    issues = LoadIssues()
    tracking = load_tracking(FORMATS / "tracking_drift.csv", issues=issues)

    assert tracking["T2001"].signature_required is True
    assert tracking["T2001"].delivery_status == "delivered"
    assert tracking["T2001"].last_scan_location is None  # column absent

    signed = tracking["T2002"]
    assert signed.signed_by == "J.SMITH"
    assert signed.delivered_date == dt.date(2025, 1, 5)

    unknown = tracking["T2004"]
    assert unknown.signature_required is None
    assert unknown.delivery_status == "unknown"
    assert unknown.carrier == "SwiftShip"


def test_duplicate_tracking_keeps_latest_scan_regardless_of_row_order():
    issues = LoadIssues()
    tracking = load_tracking(FORMATS / "tracking_drift.csv", issues=issues)

    assert tracking["T2003"].delivery_status == "Delivered"  # later row, later scan
    assert tracking["T2005"].delivery_status == "Label Created"  # earlier row, later scan
    assert issues.flags["T2003"] == ["duplicate_tracking"]
    assert issues.flags["T2005"] == ["duplicate_tracking"]


def _drift_dataset(tmp_path: Path) -> Path:
    shutil.copy(FORMATS / "orders_drift.csv", tmp_path / "Orders.CSV")
    shutil.copy(FORMATS / "tracking_drift.csv", tmp_path / "carrier_tracking.csv")
    shutil.copy(FORMATS / "chat_drift.txt", tmp_path / "support_chat.txt")
    return tmp_path


def test_load_dataset_with_drifted_files(tmp_path):
    data = load_dataset(_drift_dataset(tmp_path))

    assert sorted(data.orders) == ["T2001", "T2002", "T2003", "T2004", "T2005"]
    assert "T9999" not in data.messages
    assert any("T9999" in w and "no matching order" in w for w in data.issues.warnings)

    lamp = data.messages["T2002"]
    assert [m.speaker_role.value for m in lamp] == ["buyer", "seller", "support"]
    assert data.issues.flags["T2003"] == ["duplicate_tracking"]


def test_load_dataset_without_chat_or_tracking(tmp_path):
    shutil.copy(FORMATS / "orders_minimal.csv", tmp_path / "orders.csv")
    data = load_dataset(tmp_path)
    assert list(data.orders) == ["T3001"]
    assert data.tracking == {}
    assert data.messages == {}
    assert len(data.issues.warnings) == 2


def test_load_dataset_requires_orders(tmp_path):
    with pytest.raises(DataError, match="orders.csv not found"):
        load_dataset(tmp_path)
    with pytest.raises(DataError, match="not found"):
        load_dataset(tmp_path / "missing")


def test_sample_dataset_loads_cleanly():
    data = load_dataset(SAMPLE)

    assert len(data.orders) == 20
    assert set(data.tracking) == set(data.orders)
    assert set(data.messages) == set(data.orders)
    assert data.issues.warnings == []
    assert data.issues.flags == {}

    first = data.orders["D1001"]
    assert first.price_usd == 145.0
    assert first.dispute_filed_date == dt.date(2025, 1, 7)

    stalled = data.tracking["D1005"]
    assert stalled.delivery_status == "In Transit"
    assert stalled.delivered_date is None
    assert stalled.last_scan_date == dt.date(2025, 1, 10)
    assert data.tracking["D1010"].signed_by == "S.KAPOOR"
    assert data.tracking["D1010"].signature_required is True


def test_load_config_defaults_and_file(tmp_path):
    assert load_config()["STALL_DAYS"] == 7
    custom = tmp_path / "config.yaml"
    custom.write_text("STALL_DAYS: 10\n", encoding="utf-8")
    config = load_config(custom)
    assert config["STALL_DAYS"] == 10
    assert config["PATTERN_MIN"] == 3
    assert load_config(ROOT / "config.yaml")["DATE_DAYFIRST"] is True


def test_ship_date_column_is_optional_and_aliased(tmp_path):
    path = tmp_path / "tracking.csv"
    path.write_text("order_id,status,Shipped On\nA1,Delivered,2025-02-01\nA2,Delivered,\n", encoding="utf-8")
    tracking = load_tracking(path)
    assert tracking["A1"].ship_date == dt.date(2025, 2, 1)
    assert tracking["A2"].ship_date is None


def test_case_json_with_aliases_and_headerless_chat(tmp_path):
    import json

    from resolver.loaders import load_case_json

    path = tmp_path / "case.json"
    path.write_text(json.dumps({
        "order": {"orderId": "x9", "buyer": "amy_b", "seller": "shop", "price": 30, "reason": "Never received"},
        "tracking": {"order_id": "OTHER", "status": "Delivered", "signature_required": True},
        "chat": "[2025-03-01] amy_b: still nothing\nshop: checking",
    }), encoding="utf-8")
    data, order_id = load_case_json(path)
    assert order_id == "X9"
    assert data.orders["X9"].price_usd == 30.0
    assert data.tracking["X9"].order_id == "X9"
    assert data.tracking["X9"].signature_required is True
    assert [m.speaker_role.value for m in data.messages["X9"]] == ["buyer", "seller"]


def test_case_json_joins_a_base_dataset_without_mutating_it(tmp_path):
    import json

    from resolver.loaders import load_case_json

    base = load_dataset(SAMPLE)
    path = tmp_path / "case.json"
    path.write_text(json.dumps({"order": {"order_id": "Z1"}, "tracking": None, "chat": []}), encoding="utf-8")
    data, order_id = load_case_json(path, base=base)
    assert len(data.orders) == 21 and "Z1" not in base.orders
    assert data.messages["Z1"] == []
    assert "Z1" not in data.tracking
