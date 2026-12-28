"""Arayüz testleri: sayfalar küçük, sentetik bir veritabanıyla tarayıcısız çalıştırılır (Streamlit AppTest).

Gerçek data/ klasörüne dokunulmaz: bütün yollar geçici klasöre çevrilir.
"""
from __future__ import annotations

import datetime as dt
import inspect
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from investor import config, store
from investor.engine import run as engine_run
from investor.izleme import portfoy
from investor.konjonktur import paket

APP = Path(config.ROOT) / "src" / "investor" / "app.py"
REAL_DATA = config.ROOT / "data"
SECTORS = ["Gıda", "Çimento", "Bankacılık", "Teknoloji", "Perakende - Ticaret"]
FUNDS = {  # kod: (unvan, günlük getiri)
    "PPA": ("A PORTFÖY PARA PİYASASI (TL) FONU", 0.0014), "PPB": ("B PORTFÖY PARA PİYASASI (TL) FONU", 0.0013),
    "BRC": ("C PORTFÖY BORÇLANMA ARAÇLARI FONU", 0.0012), "EUD": ("D PORTFÖY EUROBOND BORÇLANMA ARAÇLARI FONU", 0.0008),
    "ALE": ("E PORTFÖY ALTIN FONU", 0.0015), "ALF": ("F PORTFÖY ALTIN FONU", 0.0016),
    "HSG": ("G PORTFÖY HİSSE SENEDİ (TL) FONU (HİSSE SENEDİ YOĞUN FON)", 0.0010),
    "DGH": ("H PORTFÖY BİRİNCİ DEĞİŞKEN FON", 0.0011),
}


def _fill(con) -> None:
    today = dt.date.today()
    now = dt.datetime.now()
    days = [d.date() for d in pd.bdate_range(end=today, periods=420)]
    wave = np.sin(np.arange(len(days))) * 0.002
    quarters = [(today.year - i // 4, 12 - 3 * (i % 4)) for i in range(4, 13)]
    prices, fin, stocks, ratios = [], [], [], []
    for i in range(20):
        sym, level = f"S{i:02d}", 10 * np.cumprod(1 + 0.0004 + i * 1e-5 + wave)
        prices += [{"date": d, "symbol": f"{sym}.IS", "open": p, "high": p, "low": p, "close": p, "adj_close": p,
                    "volume": 2e7} for d, p in zip(days, level)]
        stocks.append({"symbol": sym, "name": f"Şirket {i}", "sector": SECTORS[i % 5], "close": level[-1],
                       "market_cap_mn_try": 20000 + i, "market_cap_mn_usd": 500, "free_float_pct": 40,
                       "capital_mn_try": 100, "updated_at": now})
        ratios.append({"snapshot_date": today, "symbol": sym, "pe": 5 + i, "ev_ebitda": 4 + i, "ev_sales": 1,
                       "pb": 1 + i / 10, "last_period": "9"})
        for y, m in quarters:
            for code, v in {"3Z": 1e9, "2O": 5e9 + i * 1e8, "3C": 8e9, "3DF": 1.5e9, "4B": 2e8, "2AA": 1e9, "2BA": 1e9,
                            "1AA": 5e8, "1A": 4e9, "2A": 2e9, "4BE": 0, "4CBB": -2e8 * (i % 2)}.items():
                fin.append({"symbol": sym, "period": f"{y}/{m}", "item_code": code, "item_name": code,
                            "value": v * m / 12 if code[0] in "34" else v, "financial_group": "XI_29"})
    for sym, start in (("XU100.IS", 10000), ("USDTRY=X", 40), ("EURTRY=X", 45), ("GC=F", 3000)):
        prices += [{"date": d, "symbol": sym, "open": p, "high": p, "low": p, "close": p, "adj_close": p, "volume": 1}
                   for d, p in zip(days, start * np.cumprod(1 + 0.0005 + wave))]
    store.upsert(con, "stocks", pd.DataFrame(stocks))
    store.upsert(con, "stock_ratios", pd.DataFrame(ratios))
    store.upsert(con, "prices", pd.DataFrame(prices))
    store.upsert(con, "financials", pd.DataFrame(fin))
    store.upsert(con, "stock_markets", pd.DataFrame([{"symbol": s["symbol"], "market": "YILDIZ PAZAR", "updated_at": now}
                                                     for s in stocks]))
    # Katılım endeksinde yalnızca çift numaralı hisseler
    store.upsert(con, "stock_indices", pd.DataFrame([{"index_code": "XKTUM", "symbol": f"S{i:02d}", "updated_at": now}
                                                     for i in range(0, 20, 2)]))
    store.upsert(con, "funds", pd.DataFrame([{"code": c, "title": t, "fund_type": "YAT", "category": "", "is_katilim": False,
                                              "is_serbest": False, "updated_at": now} for c, (t, _) in FUNDS.items()]))
    store.upsert(con, "fund_prices", pd.DataFrame([
        {"date": d, "code": c, "price": p, "shares": 1e6, "investors": 5000, "aum": 2e9}
        for c, (_, r) in FUNDS.items() for d, p in zip(days, np.cumprod(1 + r + wave / 10))]))
    store.upsert(con, "fund_info", pd.DataFrame([{"code": "PPA", "buy_days": 0, "sell_days": 0, "last_order_time": "13:30",
                                                  "tefas_status": "", "updated_at": now}]))
    store.log_fetch(con, "kap", now, "ok", 0, "deneme kaydı")


@pytest.fixture(scope="session")
def filled_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "investor.duckdb"
    con = store.connect(path)
    _fill(con)
    con.close()
    return path


@pytest.fixture
def root(tmp_path, monkeypatch, filled_db):
    """Uygulamanın okuduğu ve yazdığı her yolu tmp_path altına çevirir."""
    def moved(p):
        return tmp_path / "data" / p.relative_to(REAL_DATA) if isinstance(p, Path) and p.is_relative_to(REAL_DATA) else p

    for module in (engine_run, portfoy, paket):
        for name, obj in list(vars(module).items()):
            if isinstance(obj, Path):
                monkeypatch.setattr(module, name, moved(obj))
            elif inspect.isfunction(obj) and obj.__module__ == module.__name__ and obj.__defaults__:
                monkeypatch.setattr(obj, "__defaults__", tuple(moved(d) for d in obj.__defaults__))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(store, "db_path", lambda: filled_db)
    st.cache_data.clear()
    yield tmp_path
    st.cache_data.clear()


def page(name: str) -> AppTest:
    """Tek bir sayfayı çalıştırır (gezinme menüsü olmadan)."""
    source = APP.read_text(encoding="utf-8").rstrip()
    assert source.endswith("\nmain()")
    at = AppTest.from_string(source.removesuffix("main()") + f"{name}()\n", default_timeout=60).run()
    assert not at.exception, at.exception
    return at


def texts(elements) -> str:
    return "\n".join(str(e.value) for e in elements)


def recommend(at: AppTest, amount: float = 100_000) -> AppTest:
    at.radio(key="q_vade").set_value("gt5")
    at.radio(key="q_max_kayip").set_value("p30")
    at.number_input(key="f_tutar").set_value(amount)
    at.button(key="devam").click().run()
    at.button(key="devam").click().run()
    at.button(key="uret").click().run()
    assert not at.exception, at.exception
    return at


def saved_run(root: Path) -> dict:
    runs = sorted((root / "data" / "runs").glob("*/oneri.json"))
    assert len(runs) == 1
    return json.loads(runs[0].read_text(encoding="utf-8"))


def test_navigation_opens_default_page(root):
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert at.title[0].value == "Genel bakış"


@pytest.mark.parametrize("name,title", [
    ("page_genel", "Genel bakış"), ("page_oneri", "Portföy önerisi"), ("page_portfoy", "Portföy takibi"), ("page_isabet", "Önerilerin isabeti"),
    ("page_konjonktur", "Konjonktür analizi"), ("page_gecmis", "Geçmiş öneriler"), ("page_veri", "Veri durumu"),
])
def test_pages_open_without_history(root, name, title):
    at = page(name)
    assert at.title[0].value == title


def test_recommendation_flow(root):
    at = recommend(page("page_oneri"))
    assert [m.label for m in at.metric] == ["Risk sınıfı", "Tutar", "Strateji", "Uyarı"]
    assert at.metric[1].value == "100.000 TL"
    assert not at.radio  # sonuç çıkınca form kapanır
    run = saved_run(root)
    assert sum(p["agirlik"] for p in run["pozisyonlar"]) == pytest.approx(100)
    assert (root / "data" / "son_profil.yaml").exists()  # cevaplar sonraki çalışmada varsayılan gelir

    table = pd.concat(d.value for d in at.dataframe if "Valör" in d.value.columns).set_index("Kod")
    assert len(table) == len(run["pozisyonlar"])
    assert table.loc["PPA", "Valör"] == "T+0" and table.loc["ALF", "Valör"] == "–"
    assert set(table.loc[table["Tür"] == "Hisse", "Valör"]) == {"T+2"}
    reasons = texts(at.markdown)
    assert "stopaj sonrası" in reasons and "Valör: alış T+0, satış T+0 iş günü; son işlem saati 13:30" in reasons
    assert "yatırım tavsiyesi değildir" in texts(at.caption)


def test_answers_survive_step_changes(root):
    at = page("page_oneri")
    at.radio(key="q_vade").set_value("gt5")
    at.number_input(key="f_tutar").set_value(50_000)
    at.button(key="devam").click().run()
    at.segmented_control(key="f_strateji").set_value("temettu").run()
    at.button(key="devam").click().run()
    at.text_input(key="f_hisse").set_value("s01").run()
    summary = texts(at.markdown)
    assert "50.000 TL" in summary and "Strateji: **Temettü" in summary
    at.button(key="geri").click().run()
    assert at.segmented_control(key="f_strateji").value == "temettu"
    at.button(key="geri").click().run()
    assert at.radio(key="q_vade").value == "gt5" and at.number_input(key="f_tutar").value == 50_000
    at.radio(key="q_vade").set_value("lt1").run()  # aynı soruyu art arda değiştirmek
    at.radio(key="q_vade").set_value("gt5").run()
    assert at.radio(key="q_vade").value == "gt5"


def test_position_detail_panel(root):
    at = recommend(page("page_oneri"))
    stock = next(p for p in saved_run(root)["pozisyonlar"] if p["tur"] == "hisse")
    for code in (stock["kod"], "PPA"):
        at.session_state["detay"] = code
        at.run()
        assert not at.exception, at.exception
        assert "Neden seçildi" in texts(at.markdown) and "Dönem getirisi" in texts(at.markdown)
    at.run()
    assert "Neden seçildi" not in texts(at.markdown)  # kapatılınca kendiliğinden açılmaz


def test_edit_answers_returns_to_form(root):
    at = recommend(page("page_oneri"))
    at.button(key="degistir").click().run()
    assert at.radio(key="q_vade").value == "gt5"
    at.button(key="sonuca_don").click().run()
    assert at.metric and not at.radio


def test_faizsiz_uses_index_membership(root):
    at = page("page_oneri")
    at.toggle(key="f_faizsiz").set_value(True)
    recommend(at)
    run = saved_run(root)
    picked = [p["kod"] for p in run["pozisyonlar"] if p["tur"] == "hisse"]
    assert picked and all(int(k[1:]) % 2 == 0 for k in picked)
    assert run["elenme_ozeti"]["hisse"]["BIST Katılım endeksinde değil"] == 10


def test_apply_recommendation_to_portfolio(root):
    recommend(page("page_oneri"))
    at = page("page_portfoy")
    next(b for b in at.button if b.label == "Bu öneriyi portföye aktar").click().run()
    assert not at.exception, at.exception
    tx = pd.read_csv(root / "data" / "portfoy" / "islemler.csv")
    assert len(tx) == len(saved_run(root)["pozisyonlar"])
    assert at.metric[0].label == "Portföy değeri" and at.metric[0].value == "100.000 TL"
    assert [t.label for t in at.tabs][0] == "Özet" and "Kontrol listesi" in at.tabs[1].label
    assert "kuraldan" in texts(at.markdown) and "Tek hissenin portföydeki payı en çok %10" in texts(at.markdown)

    home = page("page_genel")
    values = {m.label: m.value for m in home.metric}
    assert values["Değer"] == "100.000 TL" and "BIST 100" in values
    assert "Veri tazeliği" in texts(home.subheader)

    accuracy = page("page_isabet")
    assert [m.label for m in accuracy.metric][:3] == ["Öneri", "Pasif kıyas", "Seçim katkısı"]
    history = page("page_gecmis")
    assert "# Portföy önerisi" in texts(history.markdown)


def test_compare_and_reopen_saved_runs(root):
    recommend(page("page_oneri"))
    first = saved_run(root)
    folder = next((root / "data" / "runs").iterdir())
    older = folder.with_name("20260101-100000")
    older.mkdir()
    gone = first["pozisyonlar"][-1] | {"kod": "ESKI", "ad": "Eski ürün"}
    (older / "oneri.json").write_text(json.dumps(first | {"pozisyonlar": first["pozisyonlar"][:-1] + [gone]}), encoding="utf-8")
    (older / "rapor.md").write_text("# Portföy önerisi", encoding="utf-8")
    at = page("page_gecmis")
    at.session_state["gecmis_gorunum"] = "Karşılaştır"
    at.run()
    assert not at.exception, at.exception
    assert {m.label: m.value for m in at.metric}["Giren ürün"] == "1"
    table = next(d.value for d in at.dataframe if "Durum" in d.value.columns).set_index("Kod")
    assert table.loc["ESKI", "Durum"] == "Çıktı"
    at.session_state["gecmis_gorunum"] = "Rapor"
    at.run()
    next(b for b in at.button if b.label == "Grafiklerle aç").click().run()
    assert not at.exception and at.session_state["sonuc"]["pozisyonlar"]


def test_market_analysis_page(root):
    folder = root / "data" / "analysis" / dt.date.today().isoformat()
    folder.mkdir(parents=True)
    analysis = {
        "tarih": dt.date.today().isoformat(), "paket": "paket.json", "ozet": "Deneme özeti. " * 10,
        "rejim": {"para_politikasi": "sikilasma", "enflasyon": "yatay", "kur": "stabil", "risk_istahi": "dusuk", "aciklama": "Deneme için yazılmış rejim açıklaması."},
        "varlik_gorunumu": {a: {"gorus": "notr", "gerekce": f"{a} gerekçesi, deneme metni"} for a in ("tl_sabit", "doviz", "altin", "hisse", "diger")},
        "taktik": {"tl_sabit": 5, "hisse": -5}, "sektor_gorusleri": {"Bankacılık": -0.25}, "strateji_onerisi": "kalite",
        "strateji_gerekcesi": "Deneme için yazılmış gerekçe.", "senaryolar": [{"ad": n, "olasilik": o, "aciklama": "Deneme senaryosu açıklaması.", "portfoy_etkisi": "Deneme senaryosu etkisi."}
                                                  for n, o in (("baz", 0.5), ("olumlu", 0.25), ("olumsuz", 0.25))],
        "riskler": ["Deneme riski, bir", "Deneme riski, iki", "Deneme riski, üç"],
        "kaynaklar": [{"baslik": f"Kaynak {i}", "url": f"https://example.com/{i}", "tarih": dt.date.today().isoformat()} for i in range(5)]}
    (folder / "analiz.json").write_text(json.dumps(analysis), encoding="utf-8")
    at = page("page_konjonktur")
    assert not at.warning, texts(at.warning)
    assert [m.value for m in at.metric] == ["%50", "%25", "%25"]
    assert "hisse gerekçesi" in texts(at.caption) and "Sıkılaşma" in texts(at.markdown)


def test_real_data_folder_is_not_used(root):
    for module in (engine_run, portfoy, paket):
        for obj in vars(module).values():
            values = (obj,) if isinstance(obj, Path) else (getattr(obj, "__defaults__", None) or ()) \
                if inspect.isfunction(obj) and obj.__module__ == module.__name__ else ()
            assert not any(isinstance(v, Path) and v.is_relative_to(REAL_DATA) for v in values)
