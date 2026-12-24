"""Canlı kaynak testleri: python -m pytest -m live

Kaynaklar gayriresmî olduğu için bu testler, bir kaynağın biçimini değiştirip değiştirmediğini
erken fark etmek içindir.
"""
from __future__ import annotations

import datetime as dt

import pytest

from investor.sources import prices
from investor.sources.isyatirim import IsYatirimClient, recent_quarters
from investor.sources.kap import KapClient
from investor.sources.tefas import TefasClient

pytestmark = pytest.mark.live


def _last_weekday(days_back: int = 3) -> dt.date:
    d = dt.date.today() - dt.timedelta(days=days_back)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def test_tefas_prices_live():
    day = _last_weekday()
    funds, fp = TefasClient().fetch_prices("YAT", day - dt.timedelta(days=4), day)
    assert len(funds) > 500
    assert fp["price"].notna().mean() > 0.95


def test_isyatirim_fundamentals_live():
    uni, rat = IsYatirimClient().fetch_fundamentals()
    assert len(uni) > 400
    assert uni.set_index("symbol").loc["THYAO", "market_cap_mn_try"] > 0
    assert rat["pb"].notna().mean() > 0.8


def test_isyatirim_financials_live():
    df = IsYatirimClient().fetch_financials("THYAO", recent_quarters(4)[1:3])
    assert not df.empty and df["value"].notna().all()


def test_kap_live():
    client = KapClient()
    markets = client.fetch_markets().set_index("symbol")["market"]
    assert len(markets) > 500 and markets["THYAO"] == "YILDIZ PAZAR"
    items = client.list_vbts(dt.date.today() - dt.timedelta(days=45), dt.date.today())
    assert items
    assert not client.fetch_vbts(items[0]).empty


def test_kap_disclosures_live():
    client, today = KapClient(), dt.date.today()
    df = client.fetch_disclosures(today - dt.timedelta(days=8), today)
    assert len(df) > 200 and "Özel Durum Açıklaması" in set(df["subject"])
    calendar = client.fetch_report_calendar(today, today + dt.timedelta(days=120))
    assert calendar["symbol"].nunique() > 500 and (calendar["due_date"] >= today).all()


def test_yahoo_prices_live():
    df = prices.fetch_history(["THYAO.IS", "XU100.IS"], dt.date.today() - dt.timedelta(days=20))
    assert set(df.symbol) == {"THYAO.IS", "XU100.IS"}
