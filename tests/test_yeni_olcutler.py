"""Fiyat sıçraması düzeltme, fon vergisi ve valörü, katılım üyeliği, reel büyüme ve diğer ek hisse ölçütleri."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from investor import store, update
from investor.engine import data as D
from investor.engine import funds as F
from investor.engine import scoring as S
from investor.engine.portfolio import build
from investor.engine.rules import load_rules
from investor.engine.run import jump_warnings
from investor.sources import isyatirim, kap, tefas

from test_engine import fund_frame, profile, stock_frame

TODAY = dt.date(2026, 12, 25)
DAYS = [d.date() for d in pd.bdate_range(end=TODAY, periods=300)]


@pytest.fixture
def con():
    c = store.connect(":memory:")
    yield c
    c.close()


@pytest.fixture(scope="module")
def rules():
    return load_rules()


def px(symbol, values, days=DAYS):
    return pd.DataFrame([{"date": d, "symbol": symbol, "open": v, "high": v, "low": v, "close": v, "adj_close": v,
                          "volume": 1e6} for d, v in zip(days, values)])


# --- Fiyat sıçramaları ---------------------------------------------------------------------
class FakePrices:
    def __init__(self, values, days=DAYS):
        self.df, self.calls = pd.DataFrame({"date": days, "adj_close": values}), 0

    def fetch_adjusted_prices(self, symbol, start, end):
        self.calls += 1
        return self.df


def test_split_jump_is_repaired_from_second_source(con):
    store.upsert(con, "prices", px("AAA.IS", [30.0] * 200 + [10.0] * 100))
    src = FakePrices([10.0] * 300)
    assert "düzeltilen: AAA" in update._repair_jumps(con, ["AAA.IS"], 0.11, src)
    m = D.price_metrics(con, ["AAA.IS"], TODAY).iloc[0]
    assert m["ret_12_1"] == pytest.approx(0) and m["price_jump"] is None
    assert con.execute("SELECT count(*), max(close) FROM prices").fetchone() == (300, 30)  # yalnızca düzeltilmiş kapanış değişir
    update._repair_jumps(con, ["AAA.IS"], 0.11, src)
    assert src.calls == 1


def test_unexplained_jump_makes_momentum_neutral_and_is_not_refetched(con, rules):
    values = [10.0] * 200 + [30.0] * 100
    store.upsert(con, "prices", px("AAA.IS", values))
    src = FakePrices(values)
    for _ in range(2):
        update._repair_jumps(con, ["AAA.IS"], 0.11, src)
    assert src.calls == 1
    m = D.price_metrics(con, ["AAA.IS"], TODAY).iloc[0]
    assert m["price_jump"] == DAYS[200] and pd.isna(m["ret_12_1"]) and pd.isna(m["ret_6m"])

    df = stock_frame().assign(price_jump=None)
    df["price_jump"] = df["price_jump"].astype(object)
    df.loc[11, ["ret_12_1", "ret_6m", "price_jump"]] = [None, None, DAYS[200]]
    scored = S.score(S.add_derived(df), {"momentum": 1.0}).set_index("symbol")
    assert scored.loc["S11", "F_momentum"] == 50 and scored.loc["S11", "eksik_faktorler"] == "Momentum"
    warn = jump_warnings([{"kod": "S11", "tur": "hisse"}, {"kod": "S01", "tur": "hisse"}], scored.reset_index())
    assert len(warn) == 1 and warn[0].startswith("S11")


def test_short_second_source_does_not_overwrite(con):
    store.upsert(con, "prices", px("AAA.IS", [30.0] * 200 + [10.0] * 100))
    assert "düzeltilemeyen: AAA" in update._repair_jumps(con, ["AAA.IS"], 0.11, FakePrices([10.0] * 50, DAYS[-50:]))
    assert con.execute("SELECT max(adj_close) FROM prices").fetchone()[0] == 30


def test_restated_history_is_detected(con):
    store.upsert(con, "prices", pd.concat([px("AAA.IS", [20.0] * 300), px("BBB.IS", [20.0] * 300)]))
    fresh = pd.concat([px("AAA.IS", [10.0] * 5, DAYS[-5:]),                    # bölünme: geçmiş yeni ölçekte
                       px("BBB.IS", [20.0] * 4 + [21.0], DAYS[-5:])])          # yalnızca gün içi kayıt değişti
    assert update._restated(con, fresh) == ["AAA.IS"]


def test_parse_adjusted():
    df = isyatirim.parse_adjusted({"value": [{"HGDG_TARIH": "04-08-2026", "HGDG_KAPANIS": 14.8889},
                                             {"HGDG_TARIH": "03-08-2026", "HGDG_KAPANIS": 14.4171}]})
    assert df["date"].tolist() == [dt.date(2026, 8, 3), dt.date(2026, 8, 4)] and df["adj_close"].iloc[0] == 14.4171


# --- Fonlar: stopaj ve valör ------------------------------------------------------------------
def test_net_return_after_withholding(rules):
    df = fund_frame().iloc[:3].copy()
    df.loc[1, "title"] = "G PORTFÖY HİSSE SENEDİ FONU (HİSSE SENEDİ YOĞUN FON)"
    df.loc[2, "ret_1y"] = -0.10
    net = F.add_net(df, rules)["net_1y"]
    assert net[0] == pytest.approx(0.45 * (1 - 0.175))
    assert net[1] == pytest.approx(0.44)      # hisse senedi yoğun fon: stopaj yok
    assert net[2] == pytest.approx(-0.10)     # zararda stopaj yok


def test_scoring_ranks_by_net_return(rules):
    df = fund_frame().iloc[:2].copy()
    df["title"] = ["A PORTFÖY FONU", "B PORTFÖY HİSSE SENEDİ YOĞUN FON"]
    scored = F.score_funds(df, 0.1, rules)
    assert list(scored["code"]) == ["PP2", "PP1"]  # brütü düşük (%44 / %45), neti yüksek


def test_fund_info_and_valor_text():
    info = tefas.parse_info([{"fonKodu": "AAV", "fonGeriAlisValor": 1, "fonSatisValor": 2, "sonIsSaat": "17:30",
                              "tefasDurum": "TEFAS'ta işlem görüyor"}])
    assert (info["buy_days"], info["sell_days"]) == (1, 2)
    assert F.valor_text(pd.Series({**info, "fund_type": "YAT"})) == "Valör: alış T+1, satış T+2 iş günü; son işlem saati 17:30"
    assert "bilgisi yok" in F.valor_text(pd.Series({"fund_type": "YAT"}))
    assert "T+2" in F.valor_text(pd.Series({"fund_type": "BYF"}))
    assert tefas.parse_info([]) is None
    assert F.closed_status(pd.Series(info)) is None and F.closed_status(pd.Series({"tefas_status": None})) is None
    assert F.closed_status(pd.Series({"tefas_status": "TEFAS'ta İşlem Görmüyor"})) == "TEFAS'ta İşlem Görmüyor"


def test_closed_funds_are_screened_out(rules):
    df = fund_frame().iloc[:4].assign(tefas_status=[
        "TEFAS'ta işlem görüyor", "TEFAS'ta İşlem Görmüyor", "Fon Alımına Kapalı, Fon Bozumuna Açık", None])
    ok, rejected = F.screen_funds(df, rules)
    assert list(ok.code) == ["PP1", "BR1"]  # durumu bilinmeyen fon elenmez
    assert set(rejected.elenme_nedeni) == {"TEFAS'ta alıma kapalı"}


def test_closed_funds_are_still_refreshed(con, monkeypatch):
    df = fund_frame().iloc[:1].assign(tefas_status="TEFAS'ta İşlem Görmüyor")
    monkeypatch.setattr(update, "load_funds", lambda *a, **k: df)

    class Client:
        def fetch_info(self, code):
            return {"code": code, "buy_days": 0, "sell_days": 0, "last_order_time": None, "tefas_status": F.TEFAS_OPEN}

    update.update_fund_info(con, Client())
    assert con.execute("SELECT code, tefas_status FROM fund_info").fetchall() == [("PP1", F.TEFAS_OPEN)]


def test_closed_fund_is_reported_when_picked(rules):  # exclude_closed kapatılırsa
    ok, _ = F.screen_funds(fund_frame(), rules)
    ok = ok.assign(tefas_status=["Fon Alımına Kapalı, Fon Bozumuna Açık"] + ["TEFAS'ta işlem görüyor"] * (len(ok) - 1))
    w = {"tl_sabit": 100, "doviz": 0, "altin": 0, "hisse": 0, "diger": 0}
    b = build(w, 5, profile(), rules, pd.DataFrame(), ok, {})
    assert [x[:3] for x in b.warnings if "Alımına Kapalı" in x] == ["PP1"]


# --- BIST Katılım üyeliği -----------------------------------------------------------------------
def test_parse_index():
    page = ('{"code":"XU100","content":[{"stockCode":"GARAN","title":"X"}],"name":"BIST 100"},'
            '{"code":"XKTUM","content":[{"stockCode":"BIMAS","title":"X"},{"stockCode":"ALBRK, ALBR2","title":"Y"}],'
            '"name":"BIST KATILIM TUM"}').replace('"', '\\"')
    assert kap.parse_index(page, "XKTUM") == ["ALBR2", "ALBRK", "BIMAS"]
    with pytest.raises(ValueError):
        kap.parse_index(page, "XYOK")


def test_faizsiz_uses_membership_and_falls_back_to_sectors(rules, con):
    df = stock_frame()
    df["sector"] = "Bankacılık"
    member = df.assign(katilim=[True, True] + [False] * 10)
    passed, rejected = S.screen(member, profile(faizsiz=True), rules)
    assert set(passed.symbol) == {"S00", "S01"}  # katılım bankası sektörüyle değil üyeliğiyle değerlendirilir
    assert set(rejected.elenme_nedeni) == {"BIST Katılım endeksinde değil"}
    assert len(S.screen(member, profile(), rules)[0]) == 12
    assert S.screen(df.assign(katilim=None), profile(faizsiz=True), rules)[0].empty  # liste yok: sektör yedeği

    con.execute("INSERT INTO stocks (symbol) VALUES ('AAA'), ('BBB')")
    assert D.load_stocks(con)["katilim"].isna().all()
    con.execute("INSERT INTO stock_indices VALUES ('XKTUM', 'AAA', now())")
    assert D.load_stocks(con).set_index("symbol")["katilim"].to_dict() == {"AAA": True, "BBB": False}


# --- Ek hisse ölçütleri ----------------------------------------------------------------------------
def fin(symbol, items, group="XI_29"):
    return pd.DataFrame([{"symbol": symbol, "period": p, "item_code": c, "item_name": c, "value": v, "financial_group": group}
                         for c, by in items.items() for p, v in by.items()])


BASE = {"3Z": {"2025/9": 100, "2025/12": 150, "2026/9": 130}, "3C": {"2025/9": 1000, "2025/12": 1400, "2026/9": 1300},
        "3DF": {"2025/9": 100, "2026/9": 260}, "4B": {"2025/9": -50, "2026/9": -65}, "2O": {"2026/9": 1000}}


@pytest.fixture
def cpi(con):
    store.upsert(con, "macro", pd.DataFrame([{"date": dt.date(y, m, 1), "series": D.CPI_SERIES, "value": v}
                                             for y, m, v in [(2025, 9, 100.0), (2025, 12, 104.0), (2026, 9, 130.0)]]))


def test_growth_is_real_for_both_reporting_types(con, cpi):
    # TMS 29: dönem başı nakit TÜFE oranında (130/104) büyütülmüş; yabancı para esaslı: kur çevriminden küçülmüş
    tms = {**BASE, "4CBL": {"2024/12": 100}, "4CBK": {"2025/9": 125}}
    fx = {**BASE, "4CBL": {"2024/12": 100}, "4CBK": {"2025/9": 80}}
    store.upsert(con, "financials", pd.concat([fin("TMS", tms), fin("KUR", fx), fin("BNK", {
        **BASE, "3CE": BASE["3C"]}, "UFRS")]))
    m = D.financial_metrics(con, ["TMS", "KUR", "BNK"]).set_index("symbol")
    assert m.loc["TMS", "rev_growth"] == pytest.approx(0.30)
    assert m.loc["KUR", "rev_growth"] == pytest.approx(0)    # %30 nominal büyüme = enflasyon kadar
    assert m.loc["BNK", "rev_growth"] == pytest.approx(0)


def test_growth_unknown_without_cpi_only_for_nominal_reporters(con):
    store.upsert(con, "financials", pd.concat([fin("TMS", BASE), fin("BNK", {**BASE, "3CE": BASE["3C"]}, "UFRS")]))
    m = D.financial_metrics(con, ["TMS", "BNK"]).set_index("symbol")
    assert m.loc["TMS", "rev_growth"] == pytest.approx(0.30) and pd.isna(m.loc["BNK", "rev_growth"])


def test_margin_trend_and_dividend_continuity(con):
    div = {"4CBB": {f"{y}/12": v for y, v in zip(range(2021, 2026), (0, -5, -5, 0, -5))}}
    store.upsert(con, "financials", pd.concat([
        fin("AAA", {**BASE, **div}), fin("YENI", {**BASE, "4CBB": {"2024/12": -5, "2025/12": -5}})]))
    m = D.financial_metrics(con, ["AAA", "YENI"]).set_index("symbol")
    assert m.loc["AAA", "margin_trend"] == pytest.approx(0.25 - 0.15)
    assert m.loc["AAA", "div_paid_years"] == 3 and m.loc["AAA", "div_continuity"] == pytest.approx(0.6)
    assert pd.isna(m.loc["YENI", "div_continuity"])  # 3 yıldan az veri: süreklilik ölçülmez


def test_pb_against_own_history(con):
    periods = ["2025/3", "2025/6", "2025/9", "2025/12", "2026/3", "2026/6", "2026/9"]
    days = [d.date() for d in pd.bdate_range(end=TODAY, periods=520)]
    eq = {"2O": {p: 1e9 for p in periods} | {"2025/12": 9e9}}  # yıl sonu başka paranın değeri; kullanılmamalı
    store.upsert(con, "financials", pd.concat([fin("AAA", eq), fin("SIC", eq)]))
    store.upsert(con, "prices", pd.concat([px("AAA.IS", [10.0] * 519 + [5.0], days),
                                           px("SIC.IS", [10.0] * 400 + [30.0] * 120, days)]))
    uni = pd.DataFrame({"symbol": ["AAA", "SIC"], "market_cap_mn_try": [5000.0, 5000.0]})
    got = D.pb_history(con, uni, TODAY - dt.timedelta(days=1)).set_index("symbol")["pb_own"]
    assert got.to_dict() == {"AAA": pytest.approx(1.0)}  # SIC'de açıklanamayan sıçrama var
