"""Görünüm yardımcıları: sayı biçimleri ve grafik tanımları."""
from __future__ import annotations

import json
import tomllib

import pandas as pd
import pytest

from investor import gorsel as G
from investor.config import ROOT
from investor.engine.rules import ASSET_CLASSES


def test_turkish_number_formats():
    assert G.sayi(1234567.891, 2) == "1.234.567,89"
    assert (G.tl(1000), G.tl(None), G.sayi(float("nan"))) == ("1.000 TL", "", "–")
    assert (G.yuzde(12.34), G.yuzde(-3), G.yuzde(-0.01)) == ("%12,3", "-%3,0", "%0,0")
    assert (G.degisim(1.25), G.degisim(-0.4), G.degisim(-0.01)) == ("+1,2", "-0,4", "0,0")
    assert (G.adet(15.0), G.adet(1.25), G.adet(None)) == ("15", "1,25", "–")
    assert "%" not in G.renk(2) and G.ARTI in G.renk(2) and G.EKSI in G.renk(-2) and G.renk(0.0) == ""


def test_charts_are_json_and_use_class_colors():
    dag = {"tl_sabit": 30, "doviz": 0, "altin": 20, "hisse": 50, "diger": 0}
    ring = G.halka(dag, "x")["series"][0]["data"]
    assert [(d["name"], d["value"]) for d in ring] == [("TL sabit", 30), ("Altın", 20), ("Hisse", 50)]
    assert ring[2]["itemStyle"]["color"] == G.SINIF_RENK["hisse"]
    assert set(G.SINIF_RENK) == set(G.SINIF_AD) == set(ASSET_CLASSES)
    bars = G.hedef_cubuklari(dag, dag)
    assert bars["yAxis"]["data"][-1] == "TL sabit" and bars["series"][1]["data"][-1]["value"] == 30
    json.dumps([bars, G.radar({"a": 40.0, "b": None}, {"a": "A", "b": "B"}), G.agirlik_cubuklari({"a": 5}, {"a": "A"})])


def test_signed_bars_are_labelled():
    bar = G.fark_cubuklari({"Hisse": -5, "TL sabit": 5}, hane=0)
    data = bar["series"][0]["data"]
    assert bar["yAxis"]["data"] == ["TL sabit", "Hisse"]
    assert [d["label"] for d in data] == [{"formatter": "+5", "position": "right"}, {"formatter": "-5", "position": "left"}]
    json.dumps(G.fark_cubuklari({}))


def test_value_chart_and_named_bars():
    days = pd.date_range("2026-01-01", periods=3)
    s = pd.Series([100.0, 110.0, 105.0], index=days)
    chart = G.deger_grafigi(s, s * 0 + 100)
    assert [x["name"] for x in chart["series"]] == ["Portföy değeri", "Net yatırılan"]
    assert chart["series"][0]["data"][1] == ["2026-01-02", 110.0]
    assert G.hedef_cubuklari({}, {}, ("Hedef", "Mevcut"))["legend"]["data"] == ["Mevcut", "Hedef"]
    json.dumps(chart)


def test_returns_share_the_same_start():
    days = pd.date_range("2026-01-01", periods=100)
    item = pd.Series(range(100, 160), index=days[40:], dtype=float)  # geçmişi kısa ürün
    bench = pd.Series(range(200, 300), index=days, dtype=float)
    out = G.getiri_serileri({"X": item, "BIST 100": bench}, 365)
    assert out["X"].index[0] == out["BIST 100"].index[0] == days[40]
    assert out["X"].iloc[-1] == pytest.approx(0.59) and out["BIST 100"].iloc[-1] == pytest.approx(299 / 240 - 1)
    assert len(G.getiri_serileri({"X": item}, 30)["X"]) == 31
    chart = G.getiri_grafigi(out)
    assert [s["color"] for s in chart["series"]] == [G.MAVI, G.TURUNCU]
    assert G.getiri_serileri({"X": pd.Series(dtype=float, index=pd.DatetimeIndex([]))}, 30) == {}


def test_theme_matches_chart_surfaces():
    theme = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]
    assert (theme["base"], theme["backgroundColor"], theme["secondaryBackgroundColor"]) == ("dark", G.ZEMIN, G.KART)
    assert (theme["textColor"], theme["greenColor"], theme["redColor"]) == (G.METIN, G.ARTI, G.EKSI)
