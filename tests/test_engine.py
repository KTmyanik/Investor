"""Kural motoru testleri — veritabanı gerektirmez, küçük sentetik verilerle çalışır."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from investor.engine import allocation as A
from investor.engine import funds as F
from investor.engine import scoring as S
from investor.engine.portfolio import _cap, apply_amounts, build, select_stocks
from investor.engine.profile import Profile, risk_class, strategy_weights
from investor.engine.rules import ASSET_CLASSES, load_rules
from investor.engine.run import measure_warnings, measures_age_warning


@pytest.fixture(scope="module")
def rules():
    return load_rules()


def profile(**kw) -> Profile:
    base = {"cevaplar": {"vade": "y3_5", "max_kayip": "p20", "hedef": "dengeli", "likidite": "dusuk",
                         "deneyim": "orta"}}
    base.update(kw)
    return Profile(**base)


# --- Profil ----------------------------------------------------------------------
def test_risk_class_from_score(rules):
    r = risk_class(profile(), rules)
    assert r.score == 3 + 3 + 3 + 3 + 2
    assert r.risk_class == 5 and not r.caps


def test_risk_class_capped_by_short_horizon(rules):
    p = profile(cevaplar={"vade": "lt1", "max_kayip": "p30", "hedef": "buyume", "likidite": "dusuk", "deneyim": "ileri"})
    r = risk_class(p, rules)
    assert r.class_from_score > 2
    assert r.risk_class == 2
    assert any("1 yıldan kısa" in c for c in r.caps)


def test_most_restrictive_cap_wins(rules):
    p = profile(cevaplar={"vade": "y1_3", "max_kayip": "p5", "hedef": "buyume", "likidite": "dusuk", "deneyim": "ileri"})
    assert risk_class(p, rules).risk_class == 2


def test_invalid_answer_rejected(rules):
    with pytest.raises(ValueError):
        risk_class(profile(cevaplar={"vade": "yarin"}), rules)


def test_strategy_weights_normalised(rules):
    label, w = strategy_weights(profile(strateji="momentum"), rules)
    assert label == "Momentum" and sum(w.values()) == pytest.approx(1)
    _, w = strategy_weights(profile(strateji_agirliklari={"degerleme": 3, "momentum": 1}), rules)
    assert w["degerleme"] == pytest.approx(0.75) and w["karlilik"] == 0


def test_unknown_factor_rejected():
    with pytest.raises(ValueError):
        profile(strateji_agirliklari={"sans": 1})


# --- Dağılım ----------------------------------------------------------------------
def test_model_portfolios_sum_to_100(rules):
    for k in rules["model_portfolios"]:
        assert sum(A.strategic(k, rules).values()) == pytest.approx(100)


def test_usd_benchmark_moves_points(rules):
    w, notes = A.apply_profile(A.strategic(3, rules), profile(getiri_olcutu="usd"), rules)
    assert w["doviz"] == 25 and w["tl_sabit"] == 30 and notes


def test_tactical_clipped_and_balanced():
    w = {"tl_sabit": 20, "doviz": 10, "altin": 15, "hisse": 50, "diger": 5}
    new, applied, notes = A.apply_tactical(w, {"hisse": 25, "altin": -5}, band=10)
    assert applied["hisse"] == 10 and applied["tl_sabit"] == -5
    assert sum(new.values()) == pytest.approx(100)
    assert new["hisse"] == pytest.approx(60)
    assert any("kırpıldı" in n for n in notes)


def test_tactical_never_negative():
    w = {"tl_sabit": 70, "doviz": 15, "altin": 15, "hisse": 0, "diger": 0}
    new, _, _ = A.apply_tactical(w, {"hisse": -10}, band=10)
    assert all(v >= 0 for v in new.values()) and sum(new.values()) == pytest.approx(100)


def test_buffer_raises_tl_sabit():
    w = {"tl_sabit": 5, "doviz": 5, "altin": 10, "hisse": 75, "diger": 5}
    new, notes = A.ensure_buffer(w, 20)
    assert new["tl_sabit"] == 20 and new["hisse"] == 60 and sum(new.values()) == 100 and notes


# --- Hisse tarama ve skor ----------------------------------------------------------------
def stock_frame(n: int = 12) -> pd.DataFrame:
    rows = []
    for i in range(n):
        rows.append({
            "symbol": f"S{i:02d}", "name": f"Şirket {i}", "sector": "Banka" if i < 3 else f"Sektor{i % 4}",
            "market_cap_mn_try": 20000 + i, "free_float_pct": 30, "history_days": 500,
            "avg_turnover_3m": 1e8, "net_income_ttm": 1e9, "equity": 5e9, "market": "YILDIZ PAZAR", "measure": None,
            "measure_end": None, "last_price": 10 + i,
            "pe": 5 + i, "pb": 1 + i / 10, "ev_ebitda": 4 + i, "roe": 0.1 + i / 100, "ebitda_margin": 0.2,
            "nd_ebitda": 1.0, "current_ratio": 1.5, "fx_pos_equity": 0, "equity_assets": None,
            "rev_growth": 0.3, "ni_growth": 0.2, "ret_12_1": i / 10, "ret_6m": i / 20,
            "div_yield_raw": 1e8, "financial_group": "XI_29",
        })
    return pd.DataFrame(rows)


def test_screen_reasons(rules):
    df = stock_frame()
    df.loc[0, "market_cap_mn_try"] = 100
    df.loc[1, "net_income_ttm"] = -5
    df.loc[2, "free_float_pct"] = 5
    passed, rejected = S.screen(df, profile(), rules)
    assert len(passed) == 9
    assert dict(zip(rejected.symbol, rejected.elenme_nedeni)) == {
        "S00": "Piyasa değeri düşük", "S01": "Son 12 ayda zarar", "S02": "Halka açıklık düşük"}


def test_screen_negative_equity(rules):
    df = stock_frame()
    df.loc[0, "equity"] = -1e9  # kâr ediyor ama özsermayesi negatif
    df.loc[1, "equity"] = 0
    passed, rejected = S.screen(df, profile(), rules)
    assert len(passed) == 10
    assert dict(zip(rejected.symbol, rejected.elenme_nedeni)) == {
        "S00": "Özsermaye negatif", "S01": "Özsermaye negatif"}
    off = {**rules, "stock_filters": {**rules["stock_filters"], "exclude_negative_equity": False}}
    assert len(S.screen(df, profile(), off)[0]) == 12


def test_screen_market_and_measures(rules):
    df = stock_frame()
    df.loc[0, "market"] = "YAKIN İZLEME PAZARI"
    df.loc[1:4, "measure"] = ["brut_takas", "emir_paketi", "tek_fiyat", "aciga_satis_kredi"]
    df.loc[5, "market"] = None  # pazarı bilinmeyen hisse elenmez; veri yoksa rapor uyarır
    passed, rejected = S.screen(df, profile(), rules)
    assert dict(zip(rejected.symbol, rejected.elenme_nedeni)) == {
        "S00": "Dışlanan pazar: YAKIN İZLEME PAZARI", "S01": "Tedbirli: brüt takas",
        "S02": "Tedbirli: emir paketi", "S03": "Tedbirli: tek fiyat"}
    assert "S04" in set(passed.symbol)


def test_light_measure_is_reported_only_for_selected_stocks():
    df = stock_frame()
    df["measure"] = df["measure"].astype(object)
    df.loc[[4, 5], "measure"] = "aciga_satis_kredi"
    df["measure_end"] = pd.Timestamp("2027-01-15")
    w = measure_warnings([{"kod": "S04", "tur": "hisse"}, {"kod": "S06", "tur": "hisse"}], df)
    assert w == ["S04: Borsa İstanbul tedbiri var, açığa satış ve kredili işlem yasağı (son gün 15.01.2027)"]


def test_measures_age_warning(rules):
    today = dt.date(2026, 12, 23)
    assert "hiç alınmamış" in measures_age_warning(None, rules, today)
    assert measures_age_warning("2026-12-20", rules, today) is None
    assert "4 günlük" in measures_age_warning("2026-12-19", rules, today)


def test_screen_faizsiz_excludes_banks(rules):
    df = stock_frame()
    df.loc[:2, "sector"] = "Bankacılık"
    passed, _ = S.screen(df, profile(faizsiz=True), rules)
    assert "Bankacılık" not in set(passed.sector)


def test_score_orders_and_neutral_missing(rules):
    _, w = strategy_weights(profile(strateji="momentum"), rules)
    df = S.add_derived(stock_frame())
    scored = S.score(df, w)
    assert scored.symbol.iloc[0] == "S11"  # en yüksek momentum
    assert (scored["F_konjonktur"] == 50).all()
    assert (scored["eksik_faktorler"] == "").all()  # analiz yokken konjonktür eksik sayılmaz


def test_sector_view_scales(rules):
    _, w = strategy_weights(profile(), rules)
    df = S.add_derived(stock_frame(), {"Banka": 1})
    scored = S.score(df, w).set_index("symbol")
    assert scored.loc["S00", "F_konjonktur"] == 100 and scored.loc["S05", "F_konjonktur"] == 50


def test_select_stocks_respects_sector_cap(rules):
    df = stock_frame(20)
    df["sector"] = ["A"] * 15 + ["B", "C", "D", "E", "F"]
    df["skor"] = range(100, 80, -1)
    sel = select_stocks(df, 35, rules)
    per_sector = sel.groupby("sector").size()
    assert per_sector.max() <= max(1, int(len(sel) * 0.3) + 1)
    assert sel["agirlik"].sum() == pytest.approx(35)
    assert (sel["agirlik"] <= rules["portfolio_rules"]["max_single_stock"] + 1e-9).all()


def test_cap_redistributes():
    w = _cap(pd.Series([30.0, 5.0, 5.0]), 15)
    assert w.max() <= 15 + 1e-9 and w.sum() == pytest.approx(40)


# --- Fonlar ----------------------------------------------------------------------------
def fund_frame() -> pd.DataFrame:
    rows = []
    specs = [
        ("PP1", "A PORTFÖY PARA PİYASASI (TL) FONU", "para_piyasasi", 0.45, False),
        ("PP2", "B PORTFÖY PARA PİYASASI (TL) FONU", "para_piyasasi", 0.44, False),
        ("PP3", "A PORTFÖY KISA VADELİ BORÇLANMA ARAÇLARI FONU", "borclanma", 0.46, False),
        ("BR1", "C PORTFÖY BORÇLANMA ARAÇLARI FONU", "borclanma", 0.40, False),
        ("KAT", "D PORTFÖY PARA PİYASASI KATILIM FONU", "para_piyasasi", 0.42, True),
        ("SRB", "E PORTFÖY SERBEST FON", "serbest", 0.9, False),
        ("OZL", "F PORTFÖY DEĞİŞKEN ÖZEL FON", "degisken", 0.5, False),
        ("YAB", "G PORTFÖY KARMA FON", "karma", 0.5, False),
    ]
    for code, title, cat, r1, kat in specs:
        rows.append({"code": code, "title": title, "fund_type": "YAT", "category": cat, "is_katilim": kat,
                     "is_serbest": cat == "serbest", "aum": 1e9, "investors": 5000, "history_days": 400,
                     "ret_1y": r1, "ret_6m": r1 / 2, "ret_3m": r1 / 4, "vol_1y": 0.02, "max_dd_1y": -0.01,
                     "last_price": 1.0, "foreign_share": 80.0 if code == "YAB" else 0.0})
    return pd.DataFrame(rows)


def test_screen_funds(rules):
    ok, rej = F.screen_funds(fund_frame(), rules)
    reasons = dict(zip(rej.code, rej.elenme_nedeni))
    assert reasons == {"SRB": "Serbest fon", "OZL": "Genel yatırımcıya kapalı", "YAB": "Yurt dışı varlık ağırlıklı"}
    assert set(ok.code) == {"PP1", "PP2", "PP3", "BR1", "KAT"}


def test_pick_one_per_founder():
    df = fund_frame().iloc[:4].assign(skor=[90, 80, 85, 70]).sort_values("skor", ascending=False)
    picked = F.pick(df, 3)
    assert list(picked.code) == ["PP1", "PP2", "BR1"]  # PP3 aynı şirketten (A PORTFÖY)


def test_faizsiz_fund_candidates(rules):
    ok, _ = F.screen_funds(fund_frame(), rules)
    c = F.candidates(ok, "tl_sabit", profile(faizsiz=True), rules)
    assert list(c.code) == ["KAT"]


# --- Portföy ------------------------------------------------------------------------------
def test_build_and_amounts(rules):
    p = profile(tutar=1_000_000)
    _, fw = strategy_weights(p, rules)
    stocks = S.score(S.add_derived(stock_frame(12)), fw)
    ok, _ = F.screen_funds(fund_frame(), rules)
    w = {"tl_sabit": 60, "doviz": 0, "altin": 0, "hisse": 40, "diger": 0}
    b = build(w, 10, p, rules, stocks, ok, fw)
    total = sum(x["agirlik"] for x in b.positions)
    assert total == pytest.approx(100)
    liq = [x for x in b.positions if x.get("likidite_fonu")]
    assert len(liq) == 1 and liq[0]["agirlik"] >= 10
    # hisse fonu adayı yok -> hisse diliminin tamamı doğrudan hisse
    assert sum(x["agirlik"] for x in b.positions if x["tur"] == "hisse") == pytest.approx(40)
    positions, notes = apply_amounts(b.positions, 1_000_000)
    assert sum(x["tutar"] for x in positions) == pytest.approx(1_000_000, abs=1)
    assert all(x["adet"] >= 0 for x in positions if x["tur"] == "hisse")


def test_fallback_when_no_fund(rules):
    p = profile()
    _, fw = strategy_weights(p, rules)
    ok, _ = F.screen_funds(fund_frame(), rules)
    w = {"tl_sabit": 50, "doviz": 20, "altin": 0, "hisse": 0, "diger": 30}
    b = build(w, 5, p, rules, pd.DataFrame(), ok, fw)
    # döviz ve diğer için aday yok: döviz -> altın (o da yok -> TL sabit), diğer -> TL sabit
    assert b.weights["tl_sabit"] == pytest.approx(100)
    assert any("uygun fon yok" in n for n in b.notes)
    assert set(b.weights) == set(ASSET_CLASSES)
