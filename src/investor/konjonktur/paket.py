"""Konjonktür analizi için piyasa veri paketi.

Paket, analizi yapacak modele yerel veritabanındaki sayısal tabloyu verir; model bunu web
araştırmasıyla birleştirir. Paket profile bağlı değildir.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from ..config import ROOT, settings
from ..engine import data as D
from ..engine.rules import ASSET_CLASSES, ASSET_LABELS, load_rules
from ..sources.prices import to_yahoo
from ..sources.tefas import classify_fund
from .schema import Analiz

ANALYSIS_DIR = ROOT / "data" / "analysis"
TROY_OUNCE_G = 31.1035


def _r(x: Any, n: int = 4) -> Any:
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), n) if isinstance(x, (float, np.floating, int, np.integer)) else x


def _series_stats(s: pd.Series) -> dict[str, Any]:
    s = s.dropna()
    if s.empty:
        return {}

    def ret(n: int) -> float | None:
        return float(s.iloc[-1] / s.iloc[-1 - n] - 1) if len(s) > n and s.iloc[-1 - n] > 0 else None
    logret = np.log(s / s.shift(1)).dropna().iloc[-252:]
    last_year = s.iloc[-252:]
    return {
        "son": _r(s.iloc[-1]), "tarih": str(s.index[-1]),
        "getiri_1a": _r(ret(21)), "getiri_3a": _r(ret(63)), "getiri_6a": _r(ret(126)), "getiri_12a": _r(ret(252)),
        "oynaklik_1y": _r(logret.std() * math.sqrt(252)) if len(logret) > 20 else None,
        "en_buyuk_dusus_1y": _r((last_year / last_year.cummax() - 1).min()),
        "zirveden_uzaklik": _r(s.iloc[-1] / last_year.max() - 1),
    }


def market(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    labels = settings()["prices"]["benchmarks"]
    px = con.execute("SELECT date, symbol, coalesce(adj_close, close) AS p FROM prices WHERE symbol IN (SELECT unnest(?))",
                     [list(labels)]).df()
    wide = px.pivot(index="date", columns="symbol", values="p").sort_index()
    out = {labels[s]: _series_stats(wide[s]) for s in labels if s in wide}
    if {"GC=F", "USDTRY=X"} <= set(wide.columns):
        gram = (wide["GC=F"] * wide["USDTRY=X"] / TROY_OUNCE_G).dropna()
        out["Gram altın (TL, hesaplanan)"] = _series_stats(gram)
    if {"XU100.IS", "USDTRY=X"} <= set(wide.columns):
        out["BIST 100 (USD)"] = _series_stats((wide["XU100.IS"] / wide["USDTRY=X"]).dropna())
    return out


def rates(funds: pd.DataFrame, con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Para piyasası fonlarının getirisinden yıllıklandırılmış kısa vadeli TL faiz yaklaşığı."""
    pp = funds[(funds["category"] == "para_piyasasi") & ~funds["is_serbest"] & ~funds["is_katilim"]
               & (funds["aum"] > 1e9)]
    if pp.empty:
        return {}
    codes = pp["code"].tolist()
    px = con.execute("SELECT date, code, price FROM fund_prices WHERE code IN (SELECT unnest(?))", [codes]).df()
    wide = px.pivot(index="date", columns="code", values="price").sort_index()

    def annualised(days: int) -> float | None:
        if len(wide) <= days:
            return None
        r = (wide.iloc[-1] / wide.iloc[-1 - days] - 1).dropna()
        cal_days = (wide.index[-1] - wide.index[-1 - days]).days
        return float(np.median((1 + r) ** (365 / cal_days) - 1)) if cal_days > 0 and not r.empty else None
    return {
        "aciklama": "Büyüklüğü 1 milyar TL üzeri, serbest ve katılım olmayan para piyasası fonlarının medyan "
                    "getirisinin yıllıklandırılmış hali; brüt politika faizinin bir miktar altında seyreder "
                    "(fon ücreti ve stopaj sonrası değil, fon fiyatından).",
        "fon_sayisi": len(codes),
        "yillik_1a": _r(annualised(21)), "yillik_3a": _r(annualised(63)), "yillik_12a": _r(annualised(250)),
    }


def fund_flows(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """Kategori bazında net para girişi yaklaşığı: AUM değişiminden fiyat etkisi çıkarılır."""
    px = con.execute("SELECT date, code, price, aum FROM fund_prices").df()
    titles = dict(con.execute("SELECT code, title FROM funds").fetchall())
    dates = sorted(px["date"].unique())
    if len(dates) < 70:
        return []
    t0 = dates[-1]

    def nearest(days: int):
        target = pd.Timestamp(t0) - pd.Timedelta(days=days)
        return max(d for d in dates if pd.Timestamp(d) <= target)

    snap = px[px["date"].isin([t0, nearest(30), nearest(91)])]
    wide_p = snap.pivot(index="code", columns="date", values="price")
    wide_a = snap.pivot(index="code", columns="date", values="aum")
    cats = pd.Series({c: classify_fund(titles.get(c, ""))[0] for c in wide_a.index})
    rows = []
    for label, d in (("1a", nearest(30)), ("3a", nearest(91))):
        ok = wide_a[t0].notna() & wide_a[d].notna() & wide_p[t0].notna() & wide_p[d].notna() & (wide_p[d] > 0)
        flow = (wide_a[t0] - wide_a[d] * wide_p[t0] / wide_p[d])[ok]
        start = wide_a[d][ok]
        g = pd.DataFrame({"flow": flow, "start": start, "cat": cats[ok.index[ok]]}).groupby("cat").sum()
        for cat, r in g.iterrows():
            rows.append({"kategori": cat, "donem": label, "net_giris_mlr_tl": _r(r["flow"] / 1e9, 2),
                         "baslangic_buyukluk_orani": _r(r["flow"] / r["start"] if r["start"] else None)})
    return rows


def equities(con: duckdb.DuckDBPyConnection) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    threshold = settings()["stocks"]["min_market_cap_mn_try"]
    st = D.load_stocks(con)
    st = st[st["market_cap_mn_try"] >= threshold]
    pm = D.price_metrics(con, [to_yahoo(s) for s in st["symbol"]])
    pm["symbol"] = pm["yahoo"].str.removesuffix(".IS")
    df = st.merge(pm, on="symbol", how="left")
    pos_pe = df["pe"].where(df["pe"] > 0)
    summary = {
        "hisse_sayisi": len(df),
        "kapsam": f"Piyasa değeri {threshold:,} mn TL üzeri hisseler".replace(",", "."),
        "medyan_fk": _r(pos_pe.median(), 2), "medyan_pddd": _r(df["pb"].median(), 2),
        "medyan_getiri_6a": _r(df["ret_6m"].median()),
        "medyan_getiri_12a": _r(df["ret_12m"].median()),
        "zararda_olan_orani": _r(pos_pe.isna().mean()),
    }
    sectors = []
    for sec, g in df.groupby("sector"):
        mc = g["market_cap_mn_try"].sum()
        sectors.append({
            "sektor": sec, "hisse_sayisi": len(g), "piyasa_degeri_mlr_tl": _r(mc / 1000, 1),
            "medyan_fk": _r(g["pe"].where(g["pe"] > 0).median(), 2), "medyan_pddd": _r(g["pb"].median(), 2),
            "medyan_getiri_1a": _r(g["ret_1m"].median()), "medyan_getiri_6a": _r(g["ret_6m"].median()),
            "medyan_getiri_12a": _r(g["ret_12m"].median()),
        })
    sectors.sort(key=lambda x: -(x["piyasa_degeri_mlr_tl"] or 0))
    return summary, sectors


def series_names() -> dict[str, dict[str, Any]]:
    """settings.evds.series: kod -> {ad, yillik}. Eski biçim (kod: ad) de kabul edilir."""
    out = {}
    for code, v in settings()["evds"]["series"].items():
        out[code] = {"ad": v, "yillik": False} if isinstance(v, str) else {"ad": v.get("ad", code), "yillik": bool(v.get("yillik"))}
    return out


def macro(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Her seri için son değer, bir önceki gözlem ve (endekslerde) yıllık % değişim."""
    meta = series_names()
    df = con.execute("SELECT series, date, value FROM macro ORDER BY series, date").df()
    if df.empty:
        return {"durum": "EVDS verisi yok (anahtar tanımlı değil). Makro verileri web araştırmasıyla doldur."}
    out: dict[str, Any] = {}
    for code, g in df.groupby("series", sort=False):
        if code not in meta:
            continue
        g = g.dropna(subset=["value"])
        if g.empty:
            continue
        last, d = float(g["value"].iloc[-1]), g["date"].iloc[-1]
        row: dict[str, Any] = {"kod": code, "son": _r(last), "tarih": str(pd.Timestamp(d).date())}
        if len(g) > 1:
            row["onceki"] = _r(float(g["value"].iloc[-2]))
            row["onceki_tarih"] = str(pd.Timestamp(g["date"].iloc[-2]).date())
        if meta[code]["yillik"]:
            ref = g[g["date"] <= pd.Timestamp(d) - pd.DateOffset(years=1) + pd.Timedelta(days=3)]
            if len(ref):
                row["yillik_degisim_yuzde"] = _r((last / float(ref["value"].iloc[-1]) - 1) * 100)
            if len(g) > 1:
                row["aylik_degisim_yuzde"] = _r((last / float(g["value"].iloc[-2]) - 1) * 100)
        out[meta[code]["ad"]] = row
    return out


def build(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    rules = load_rules()
    funds = D.load_funds(con)
    summary, sectors = equities(con)
    return {
        "olusturma": dt.datetime.now().isoformat(timespec="seconds"),
        "veri_tarihleri": D.data_as_of(con),
        "talimat": {
            "cikti_dosyasi": "Bu paketin bulunduğu klasöre analiz.json ve analiz.md",
            "taktik_band": rules["tactical_band"],
            "varlik_siniflari": {a: ASSET_LABELS[a] for a in ASSET_CLASSES},
            "stratejiler": {k: v.get("etiket", k) for k, v in rules["strategies"].items()},
            "sektorler": [s["sektor"] for s in sectors],
            "model_portfoyler": rules["model_portfolios"],
            "sema": Analiz.model_json_schema(),
        },
        "piyasa": market(con),
        "kisa_vade_tl_faiz": rates(funds, con),
        "makro_evds": macro(con),
        "bist_ozet": summary,
        "sektorler": sectors,
        "fon_akimlari": fund_flows(con),
    }


def write(pkg: dict[str, Any], base: Path = ANALYSIS_DIR) -> Path:
    d = base / dt.date.today().isoformat()
    d.mkdir(parents=True, exist_ok=True)
    p = d / "paket.json"
    with open(p, "w", encoding="utf-8") as f:
        json.dump(pkg, f, ensure_ascii=False, indent=2, default=str)
    return p


def latest_analysis(base: Path = ANALYSIS_DIR) -> Path | None:
    found = sorted(base.glob("*/analiz.json"))
    return found[-1] if found else None
