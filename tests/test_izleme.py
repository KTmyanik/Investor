from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from investor import store
from investor.engine.rules import load_rules
from investor.izleme import fiyat, gecmis, isabet, karsilastir, kontrol, portfoy, uyari

D1, D2, D3 = dt.date(2026, 10, 1), dt.date(2026, 11, 2), dt.date(2026, 12, 1)


def tx(*rows):
    return portfoy.normalize(pd.DataFrame(
        [dict(zip(portfoy.COLUMNS, r + ("",) * (len(portfoy.COLUMNS) - len(r)))) for r in rows]))


@pytest.fixture
def con():
    c = store.connect(":memory:")
    c.execute("INSERT INTO funds (code, title) VALUES ('PPF', 'ÖRNEK PORTFÖY PARA PİYASASI (TL) FONU'),"
              " ('ALT', 'ÖRNEK PORTFÖY ALTIN FONU')")
    rows = []
    for d, p_ppf, p_alt in [(D1, 1.00, 10.0), (D2, 1.03, 11.0), (D3, 1.06, 12.0)]:
        rows += [{"date": d, "code": "PPF", "price": p_ppf, "shares": 1.0, "investors": 10, "aum": 2e9},
                 {"date": d, "code": "ALT", "price": p_alt, "shares": 1.0, "investors": 10, "aum": 2e9}]
    store.upsert(c, "fund_prices", pd.DataFrame(rows))
    px = []
    for d, thy, xu, usd, gold in [(D1, 100, 10000, 40.0, 3000.0), (D2, 90, 10500, 41.0, 3100.0),
                                  (D3, 75, 11000, 42.0, 3200.0)]:
        for sym, v in [("THYAO.IS", thy), ("XU100.IS", xu), ("USDTRY=X", usd), ("GC=F", gold)]:
            px.append({"date": d, "symbol": sym, "open": v, "high": v, "low": v, "close": v, "adj_close": v, "volume": 1.0})
    store.upsert(c, "prices", pd.DataFrame(px))
    c.execute("INSERT INTO stocks (symbol, name, sector) VALUES ('THYAO', 'Türk Hava Yolları', 'Havayolları ve Hizm.')")
    yield c
    c.close()


# --- İşlem kaydı ---------------------------------------------------------------------------

def test_average_cost_and_realized():
    hs, notes = portfoy.holdings(tx(
        (D1, "hisse", "thyao", "al", 10, 100), (D2, "hisse", "THYAO", "al", 10, 80),
        (D3, "hisse", "THYAO", "sat", 5, 120)))
    h = hs[0]
    assert h.kod == "THYAO" and h.adet == 15
    assert h.maliyet == pytest.approx(15 * 90)          # ortalama maliyet 90
    assert h.gerceklesen_kar == pytest.approx(5 * 30)
    assert notes == []


def test_oversell_is_capped_and_reported():
    hs, notes = portfoy.holdings(tx((D1, "fon", "PPF", "al", 10, 1), (D2, "fon", "PPF", "sat", 15, 1.1)))
    assert hs[0].adet == 0 and hs[0].maliyet == 0
    assert notes and "aşıyor" in notes[0]


@pytest.mark.parametrize("row,err", [
    ((D1, "kripto", "BTC", "al", 1, 1), "tür"),
    ((D1, "hisse", "THYAO", "kirala", 1, 1), "işlem"),
    ((D1, "hisse", "THYAO", "al", 0, 1), "pozitif"),
])
def test_normalize_rejects_bad_rows(row, err):
    with pytest.raises(ValueError, match=err):
        tx(row)


def test_normalize_drops_empty_rows():
    df = pd.DataFrame([{"tarih": D1, "tur": "nakit", "kod": "TL", "islem": "al", "adet": 5, "fiyat": 1, "not": ""},
                       {"tarih": None, "tur": None, "kod": None, "islem": None, "adet": None, "fiyat": None, "not": None}])
    assert len(portfoy.normalize(df)) == 1


def test_save_and_load_roundtrip(tmp_path):
    t = tx((D1, "hisse", "THYAO", "al", 10, 100, "ilk alış"))
    portfoy.save_transactions(t, tmp_path)
    back = portfoy.load_transactions(tmp_path)
    assert back.iloc[0]["kod"] == "THYAO" and back.iloc[0]["tarih"] == D1 and back.iloc[0]["not"] == "ilk alış"


def test_transactions_from_run():
    run = {"olusturma": "2026-12-01T10:00:00", "pozisyonlar": [
        {"tur": "hisse", "kod": "THYAO", "fiyat": 75.0, "tutar": 750.0, "adet": 10},
        {"tur": "fon", "kod": "PPF", "fiyat": 1.06, "tutar": 1060.0},
        {"tur": "fon", "kod": "BOS", "fiyat": 1.0},                    # tutarsız pozisyon atlanır
    ]}
    t = portfoy.transactions_from_run(run)
    assert list(t["kod"]) == ["THYAO", "PPF"]
    assert t.iloc[1]["adet"] == pytest.approx(1000)
    assert set(t["tarih"]) == {D3}


# --- Değerleme ve uyarılar ------------------------------------------------------------------

def test_value_prices_every_asset_type(con):
    t = tx((D1, "hisse", "THYAO", "al", 10, 100), (D1, "fon", "PPF", "al", 1000, 1.0),
           (D1, "fon", "ALT", "al", 10, 10), (D1, "doviz", "USD", "al", 10, 40),
           (D1, "altin", "GRAM", "al", 1, 3000 * 40 / fiyat.TROY_OUNCE_G), (D1, "nakit", "TL", "al", 100, 1))
    v = portfoy.value(con, t)
    by = dict(zip(v.positions["kod"], v.positions["deger"]))
    assert by["THYAO"] == pytest.approx(750)
    assert by["PPF"] == pytest.approx(1060)
    assert by["USD"] == pytest.approx(420)
    assert by["GRAM"] == pytest.approx(3200 * 42 / fiyat.TROY_OUNCE_G)
    assert by["TL"] == 100
    cls = dict(zip(v.positions["kod"], v.positions["sinif"]))
    assert cls == {"THYAO": "hisse", "PPF": "tl_sabit", "ALT": "altin", "USD": "doviz", "GRAM": "altin", "TL": "tl_sabit"}
    assert v.total == pytest.approx(sum(by.values()))
    assert v.positions["agirlik"].sum() == pytest.approx(100)


def test_value_falls_back_to_cost_without_price(con):
    v = portfoy.value(con, tx((D1, "fon", "YOK", "al", 10, 2.0)))
    assert v.total == pytest.approx(20) and v.notes


def _run(target, profil=None, made="2026-12-01"):
    return {"olusturma": f"{made}T10:00:00", "dagilim": {"gerceklesen": target},
            "profil": profil or {"cevaplar": {}}, "risk": {"risk_class": 4}, "strateji": {"etiket": "Kalite"},
            "pozisyonlar": []}


def test_rebalance_plan_sums_to_zero(con):
    v = portfoy.value(con, tx((D1, "hisse", "THYAO", "al", 10, 100), (D1, "nakit", "TL", "al", 250, 1)))
    plan = portfoy.rebalance_plan(v, {"tl_sabit": 50, "doviz": 0, "altin": 0, "hisse": 50, "diger": 0})
    row = plan.set_index("sinif")
    assert row.loc["hisse", "mevcut"] == pytest.approx(75)
    assert row.loc["hisse", "islem_tl"] == pytest.approx(-250)
    assert plan["islem_tl"].sum() == pytest.approx(0)


def test_alerts_drift_concentration_and_drop(con):
    v = portfoy.value(con, tx((D1, "hisse", "THYAO", "al", 10, 100), (D1, "nakit", "TL", "al", 250, 1)))
    run = _run({"tl_sabit": 50, "doviz": 0, "altin": 0, "hisse": 50, "diger": 0})
    alerts = uyari.check(con, v, run, analysis_date=D3, today=D3)
    text = " | ".join(a["mesaj"] for a in alerts)
    assert "Hisse: hedef %50,0, şu an %75,0" in text
    assert "THYAO portföyün %75,0'i" in text                 # tek hisse sınırı %10
    assert "THYAO alış maliyetinin %25,0 altında" in text      # eşik %20
    assert alerts[0]["seviye"] == "uyari"


def test_alerts_review_age_and_new_analysis(con):
    v = portfoy.value(con, tx((D1, "nakit", "TL", "al", 100, 1)))
    run = _run({"tl_sabit": 100, "doviz": 0, "altin": 0, "hisse": 0, "diger": 0}, made="2026-08-01")
    alerts = uyari.check(con, v, run, analysis_date=D3, today=D3)
    konular = [a["konu"] for a in alerts]
    assert "Gözden geçirme" in konular and "Konjonktür" in konular
    assert not any(a["konu"] == "Yeniden dengeleme" for a in alerts)


def test_alerts_empty_portfolio(con):
    v = portfoy.value(con, portfoy.normalize(pd.DataFrame(columns=portfoy.COLUMNS)))
    assert uyari.check(con, v, None)[0]["konu"] == "Portföy"


# --- İsabet ------------------------------------------------------------------------------------

def test_passive_benchmark_weights():
    b = {"bist100": 0.10, "para_piyasasi": 0.04, "usdtry": 0.02, "gram_altin": -0.05}
    w = {"tl_sabit": 50, "doviz": 0, "altin": 0, "hisse": 40, "diger": 10}
    assert isabet.passive(w, b) == pytest.approx((50 * 0.04 + 40 * 0.10 + 10 * 0.07) / 100)


def test_evaluate_run(con, tmp_path):
    run = {"olusturma": "2026-10-01T10:00:00", "veri_tarihleri": {"fiyatlar": "2026-10-01", "fonlar": "2026-10-01"},
           "risk": {"risk_class": 4}, "strateji": {"etiket": "Kalite"}, "konjonktur": None,
           "dagilim": {"gerceklesen": {"tl_sabit": 50, "doviz": 0, "altin": 0, "hisse": 50, "diger": 0}},
           "pozisyonlar": [{"dilim": "tl_sabit", "tur": "fon", "kod": "PPF", "gercek_agirlik": 50},
                           {"dilim": "hisse", "tur": "hisse", "kod": "THYAO", "gercek_agirlik": 50}]}
    e = isabet.evaluate(con, "deneme", run=run)
    assert e["gun"] == (D3 - D1).days
    assert e["portfoy"] == pytest.approx((0.06 - 0.25) / 2)
    assert e["bist100"] == pytest.approx(0.10)
    assert e["para_piyasasi"] == pytest.approx(0.06)
    assert e["pasif_kiyas"] == pytest.approx((0.06 + 0.10) / 2)
    assert e["secim_katkisi"] == pytest.approx(e["portfoy"] - e["pasif_kiyas"])
    assert e["bist100u_gecen"] == 0 and e["hisse_sayisi"] == 1
    assert e["kapsam_yuzde"] == 100

    d = isabet.daily(con, run)
    assert d.index[0].date() == D1 and list(d.iloc[0]) == [0, 0, 0]
    assert d["portfoy"].iloc[-1] == pytest.approx(e["portfoy"])
    assert d["pasif"].iloc[-1] == pytest.approx(e["pasif_kiyas"]) and d["bist100"].iloc[-1] == pytest.approx(0.10)


def test_compare_runs():
    def run(**w):
        return {"pozisyonlar": [{"kod": k, "ad": k, "dilim": "hisse", "agirlik": v} for k, v in w.items()]}
    df = karsilastir.compare(run(A=50, B=30, C=20), run(A=50.2, B=20, D=29.8)).set_index("kod")
    assert df["durum"].to_dict() == {"D": "girdi", "C": "çıktı", "B": "değişti", "A": "aynı"}
    assert list(df.index) == ["D", "C", "B", "A"] and df.loc["B", "fark"] == pytest.approx(-10)
    assert karsilastir.weights(run(A=60, B=40)) == {"tl_sabit": 0, "doviz": 0, "altin": 0, "hisse": 100, "diger": 0}


def test_monitoring_rules_present():
    m = load_rules()["monitoring"]
    assert {"class_drift_points", "review_days", "stock_drop_from_cost", "min_days_for_accuracy"} <= set(m)


# --- Portföy geçmişi ve kontrol listesi --------------------------------------------------------

def test_history_matches_valuation_and_ignores_cash_flows(con):
    t = tx((D1, "fon", "PPF", "al", 1000, 1.00), (D2, "fon", "PPF", "al", 5000, 1.03), (D3, "fon", "PPF", "sat", 2000, 1.06))
    h = gecmis.history(con, t)
    assert h.index[0].date() == D1 and h.index[-1].date() == D3
    assert h["deger"].iloc[-1] == pytest.approx(portfoy.value(con, t).total) == pytest.approx(4000 * 1.06)
    assert h["yatirilan"].iloc[-1] == pytest.approx(1000 + 5150 - 2120)
    assert h["portfoy"].iloc[-1] == pytest.approx(0.06)  # para eklemek ve çekmek getiriyi değiştirmez
    assert h["bist100"].iloc[-1] == pytest.approx(0.10)
    assert h["para_piyasasi"].iloc[-1] == pytest.approx(isabet.money_market_return(con, D1, D3)) == pytest.approx(0.06)


def test_history_survives_full_exit_and_missing_price(con):
    t = tx((D1, "hisse", "THYAO", "al", 10, 100), (D2, "hisse", "THYAO", "sat", 15, 110),
           (D3, "hisse", "YOKTUR", "al", 1, 50))
    h = gecmis.history(con, t)
    assert h.loc[pd.Timestamp(D2), "deger"] == 0 and h["deger"].iloc[-1] == 50
    assert h["portfoy"].iloc[-1] == pytest.approx(0.10)  # 100'den alındı, 110'dan satıldı (kapanış 90 olsa da)
    assert gecmis.history(con, tx()).empty


def test_checklist_follows_alerts(con):
    rules = load_rules()
    v = portfoy.value(con, tx((D1, "hisse", "THYAO", "al", 10, 100), (D1, "fon", "PPF", "al", 100, 1.00)))
    alerts = uyari.check(con, v, None, rules=rules, today=D3)
    items = {i["kural"]: i for i in kontrol.checklist(alerts, v, None, rules)}
    state = {k.split(" en ")[0]: i["durum"] for k, i in items.items()}
    assert state["Tek hissenin portföydeki payı"] == "uyari" and state["Tek fonun portföydeki payı"] == "gecti"
    assert state["Hedef öneri 90 günden yeni"] == "atlandi"
    assert next(i for k, i in items.items() if k.startswith("Maliyetine"))["durum"] == "uyari"  # 100 -> 75
    known = {"sapma", "oneri_yasi", "tek_hisse", "tek_fon", "sektor", "maliyet", "eleme", "kap", "fiyat", "konjonktur", ""}
    assert {a["kural"] for a in alerts} <= known
    shown = [m for i in items.values() for m in i["mesajlar"]]
    assert all(a["mesaj"] in shown for a in alerts if a["seviye"] == "uyari")
