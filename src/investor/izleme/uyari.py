"""Yeniden dengeleme ve gözden geçirme uyarıları.

Kurallar config/rules.yaml > monitoring ve portfolio_rules altındadır. Uyarılar karar vermez;
neyin hedeften saptığını ve neden gözden geçirilmesi gerektiğini söyler.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

import duckdb
import pandas as pd

from ..engine import data as D
from ..engine import scoring as S
from ..engine.profile import Profile
from ..engine.rules import ASSET_LABELS, load_rules
from ..sources.prices import to_yahoo
from . import bildirim
from .portfoy import Valuation, rebalance_plan


def _tl(x: float) -> str:
    return f"{x:,.0f} TL".replace(",", ".")


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def _alert(level: str, topic: str, msg: str, rule: str = "") -> dict[str, str]:
    """`rule`: kontrol listesindeki kuralın kimliği (izleme/kontrol.py)."""
    return {"seviye": level, "konu": topic, "mesaj": msg, "kural": rule}


def screen_holdings(con: duckdb.DuckDBPyConnection, symbols: list[str], profile: Profile,
                    rules: dict[str, Any]) -> dict[str, str]:
    """Eldeki hisselerden motorun elemesini artık geçemeyenler: sembol -> neden."""
    if not symbols:
        return {}
    stocks = D.load_stocks(con)
    stocks = stocks[stocks["symbol"].isin(symbols)]
    if stocks.empty:
        return {}
    pm = D.price_metrics(con, [to_yahoo(s) for s in stocks["symbol"]])
    pm["symbol"] = pm["yahoo"].str.removesuffix(".IS")
    fm = D.financial_metrics(con, stocks["symbol"].tolist())
    uni = stocks.merge(pm, on="symbol", how="left").merge(fm, on="symbol", how="left")
    _, rejected = S.screen(uni, profile, rules)
    return dict(zip(rejected["symbol"], rejected["elenme_nedeni"]))


def check(con: duckdb.DuckDBPyConnection, v: Valuation, run: dict[str, Any] | None,
          analysis_date: dt.date | None = None, rules: dict[str, Any] | None = None,
          today: dt.date | None = None) -> list[dict[str, str]]:
    rules = rules or load_rules()
    m, pr = rules["monitoring"], rules["portfolio_rules"]
    today = today or dt.date.today()
    out: list[dict[str, str]] = []
    if v.total <= 0:
        return [_alert("bilgi", "Portföy", "Portföyde pozisyon yok. İşlem ekle ya da bir öneriyi portföye aktar.")]

    # 1) Varlık sınıfı sapması
    if run:
        plan = rebalance_plan(v, run["dagilim"]["gerceklesen"])
        for r in plan.itertuples():
            if abs(r.fark_puan) >= m["class_drift_points"]:
                yon = "fazla" if r.fark_puan > 0 else "eksik"
                eylem = f"{_tl(abs(r.islem_tl))} {'azalt' if r.islem_tl < 0 else 'ekle'}"
                out.append(_alert("uyari", "Yeniden dengeleme",
                    f"{ASSET_LABELS[r.sinif]}: hedef %{_n(r.hedef)}, şu an %{_n(r.mevcut)} "
                    f"({_n(abs(r.fark_puan))} puan {yon}). Hedefe dönmek için yaklaşık {eylem}.", "sapma"))
        made = dt.date.fromisoformat(run["olusturma"][:10])
        age = (today - made).days
        if age >= m["review_days"]:
            out.append(_alert("uyari", "Gözden geçirme",
                f"Hedef öneri {age} gün önce üretildi (eşik {m['review_days']} gün). Profil sorularını yeniden "
                "cevaplayıp yeni öneri üret.", "oneri_yasi"))
        if analysis_date and analysis_date > made:
            out.append(_alert("bilgi", "Konjonktür",
                f"Hedef öneriden sonra yeni konjonktür analizi var ({analysis_date}). Yeni öneri farklı bir dağılım "
                "verebilir.", "konjonktur"))
    else:
        out.append(_alert("bilgi", "Hedef", "Hedef öneri seçilmedi; sapma uyarıları için bir öneri seç."))

    # 2) Yoğunlaşma
    pos = v.positions
    for r in pos.itertuples():
        if r.tur == "hisse" and r.agirlik > pr["max_single_stock"]:
            out.append(_alert("uyari", "Yoğunlaşma",
                f"{r.kod} portföyün %{_n(r.agirlik)}'i (tek hisse sınırı %{pr['max_single_stock']}).", "tek_hisse"))
        if r.tur == "fon" and r.agirlik > pr["max_single_fund"]:
            out.append(_alert("uyari", "Yoğunlaşma",
                f"{r.kod} portföyün %{_n(r.agirlik)}'i (tek fon sınırı %{pr['max_single_fund']}).", "tek_fon"))
    eq = pos[pos["tur"] == "hisse"]
    if len(eq) and eq["deger"].sum() > 0:
        share = eq.groupby("sektor")["deger"].sum() / eq["deger"].sum() * 100
        for sector, s in share.items():
            if s > pr["max_sector_share_of_equity"] and len(eq) > 1:
                out.append(_alert("uyari", "Yoğunlaşma",
                    f"{sector} sektörü doğrudan hisselerin %{_n(s)}'i (sınır %{pr['max_sector_share_of_equity']}).", "sektor"))

    # 3) Hisse bazında gözden geçirme
    for r in eq.itertuples():
        if r.kar_yuzde is not None and r.kar_yuzde <= -m["stock_drop_from_cost"]:
            out.append(_alert("uyari", "Gözden geçirme",
                f"{r.kod} alış maliyetinin %{_n(-r.kar_yuzde)} altında (eşik %{m['stock_drop_from_cost']}). "
                "Şirketin son bilançosuna ve KAP bildirimlerine bak.", "maliyet"))
    if run and len(eq):
        try:
            failed = screen_holdings(con, eq["kod"].tolist(), Profile(**run["profil"]), rules)
        except Exception as e:  # noqa: BLE001 — eksik veri diğer uyarıları engellemesin
            failed = {}
            out.append(_alert("bilgi", "Eleme", f"Eldeki hisseler için eleme kontrolü yapılamadı: {e}", "eleme"))
        for sym, why in failed.items():
            out.append(_alert("uyari", "Eleme",
                f"{sym} motorun elemesini artık geçmiyor: {why}. Yeni öneride yer almaz.", "eleme"))

    # 4) KAP bildirimleri ve bilanço takvimi
    out += [{**a, "kural": "kap"} for a in bildirim.alerts(con, eq["kod"].tolist(), rules, today)]

    # 5) Veri tazeliği
    stale = [r for r in pos.itertuples() if r.fiyat_tarihi is not None and (today - r.fiyat_tarihi).days > m["data_max_age_days"]]
    if stale:
        out.append(_alert("bilgi", "Veri",
            f"Fiyatı {m['data_max_age_days']} günden eski: {', '.join(r.kod for r in stale)}. Verileri güncelle.", "fiyat"))
    if analysis_date is None or (today - analysis_date).days > m["analysis_max_age_days"]:
        out.append(_alert("bilgi", "Konjonktür",
            "Konjonktür analizi yok ya da eski; Claude Code'da /konjonktur ile yenile.", "konjonktur"))
    for n in v.notes:
        out.append(_alert("bilgi", "Veri", n, "fiyat"))

    order = {"uyari": 0, "bilgi": 1}
    return sorted(out, key=lambda a: order[a["seviye"]])


def plan_table(v: Valuation, run: dict[str, Any]) -> pd.DataFrame:
    df = rebalance_plan(v, run["dagilim"]["gerceklesen"])
    df["sinif"] = df["sinif"].map(ASSET_LABELS)
    return df
