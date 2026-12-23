from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from investor import store


@pytest.fixture
def con():
    c = store.connect(":memory:")
    yield c
    c.close()


def test_upsert_is_idempotent(con):
    df = pd.DataFrame([
        {"date": dt.date(2026, 12, 18), "code": "AAL", "price": 3.86, "shares": 1.0, "investors": 10, "aum": 5.0},
        {"date": dt.date(2026, 12, 19), "code": "AAL", "price": 3.87, "shares": 1.0, "investors": 10, "aum": 5.0},
    ])
    store.upsert(con, "fund_prices", df)
    store.upsert(con, "fund_prices", df)
    assert con.execute("SELECT count(*) FROM fund_prices").fetchall()[0][0] == 2


def test_upsert_updates_existing_row(con):
    row = {"date": dt.date(2026, 12, 18), "series": "TP.X", "value": 1.0}
    store.upsert(con, "macro", pd.DataFrame([row]))
    store.upsert(con, "macro", pd.DataFrame([{**row, "value": 2.0}]))
    assert con.execute("SELECT value FROM macro").fetchall()[0][0] == 2.0


def test_upsert_rejects_missing_columns(con):
    with pytest.raises(ValueError):
        store.upsert(con, "macro", pd.DataFrame([{"date": dt.date(2026, 1, 1), "value": 1.0}]))


def test_max_date_and_log(con):
    assert store.max_date(con, "macro") is None
    store.upsert(con, "macro", pd.DataFrame([{"date": dt.date(2026, 12, 1), "series": "A", "value": 1.0}]))
    assert store.max_date(con, "macro") == dt.date(2026, 12, 1)
    store.log_fetch(con, "macro", dt.datetime.now(), "ok", 1, "test")
    assert con.execute("SELECT status FROM fetch_log").fetchall()[0][0] == "ok"
