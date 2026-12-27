"""Hisse tarama (eleme) ve faktör skorlaması.

Her alt ölçüt, elemeyi geçen hisseler arasında 0–100 yüzdelik sıraya çevrilir.
Faktör puanı alt ölçütlerin ortalamasıdır; verisi olmayan faktör nötr (50) kabul edilir
ve bu durum hisse satırında belirtilir. Toplam skor = strateji ağırlıklarıyla faktör puanlarının
ağırlıklı ortalamasıdır.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..sources.kap import MEASURE_LABELS
from .profile import Profile
from .rules import FACTORS

FACTOR_LABELS = {
    "degerleme": "Değerleme", "karlilik": "Kârlılık", "bilanco": "Bilanço", "buyume": "Büyüme",
    "momentum": "Momentum", "temettu": "Temettü", "konjonktur": "Konjonktür uyumu",
}
# faktör -> [(ölçüt, yüksek değer iyi mi)]
FACTOR_METRICS: dict[str, list[tuple[str, bool]]] = {
    "degerleme": [("pe_rel", False), ("pb_rel", False), ("ev_ebitda_rel", False), ("pb_own", False)],
    "karlilik": [("roe", True), ("ebitda_margin", True), ("margin_trend", True)],
    "bilanco": [("nd_ebitda", False), ("current_ratio", True), ("fx_pos_equity", True), ("equity_assets", True)],
    "buyume": [("rev_growth", True), ("ni_growth", True)],
    "momentum": [("ret_12_1", True), ("ret_6m", True)],
    "temettu": [("div_yield", True), ("div_continuity", True)],
    "konjonktur": [("sector_view", True)],
}
NEUTRAL = 50.0
MIN_SECTOR_SIZE = 5


def screen(df: pd.DataFrame, profile: Profile, rules: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Eleme kriterlerini uygular. Döner: (geçenler, elenenler + neden)."""
    f = rules["stock_filters"]
    reasons = pd.Series("", index=df.index, dtype=object)

    def drop(mask: pd.Series, why: str) -> None:
        hit = mask.fillna(True) & (reasons == "")
        reasons[hit] = why

    excluded_sectors = set(profile.haric_sektorler)
    members = df["katilim"] if "katilim" in df.columns else pd.Series(pd.NA, index=df.index)
    if profile.faizsiz and members.isna().all():  # üyelik listesi hiç alınmamış: yaklaşık sektör filtresi
        excluded_sectors |= set(rules.get("faizsiz_exclude_sectors", []))
    drop(df["symbol"].isin(profile.haric_hisseler), "Profilde hariç tutuldu")
    drop(df["sector"].isin(excluded_sectors), "Sektör hariç tutuldu")
    if profile.faizsiz and not members.isna().all():
        drop(~members.fillna(False).astype(bool), "BIST Katılım endeksinde değil")
    drop(df["market_cap_mn_try"] < f["min_market_cap_mn_try"], "Piyasa değeri düşük")
    drop(df["free_float_pct"] < f["min_free_float_pct"], "Halka açıklık düşük")
    drop(df["history_days"].isna() | (df["history_days"] < f["min_price_history_days"]), "Fiyat geçmişi kısa")
    drop(df["avg_turnover_3m"] < f["min_avg_turnover_try"], "İşlem hacmi düşük")
    drop(df["net_income_ttm"].isna(), "Bilanço verisi yok")
    if f.get("exclude_loss_makers"):
        drop(df["net_income_ttm"] <= 0, "Son 12 ayda zarar")
    if f.get("exclude_negative_equity"):
        drop(df["equity"] <= 0, "Özsermaye negatif")
    for m in f.get("exclude_markets", []):
        drop(df["market"] == m, f"Dışlanan pazar: {m}")
    for m in f.get("exclude_measures", []):
        drop(df["measure"] == m, f"Tedbirli: {MEASURE_LABELS[m]}")

    out = df.assign(elenme_nedeni=reasons)
    return out[out.elenme_nedeni == ""].drop(columns="elenme_nedeni"), out[out.elenme_nedeni != ""]


def _pct(s: pd.Series, higher_better: bool) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce")
    r = s.rank(pct=True, ascending=higher_better, method="average") * 100
    return r.where(s.notna())


def _sector_relative(df: pd.DataFrame, col: str) -> pd.Series:
    """Değerleme çarpanını sektör medyanına böler; sektör küçükse tüm evrenin medyanı kullanılır."""
    v = pd.to_numeric(df[col], errors="coerce").where(lambda x: x > 0)
    sizes = df.groupby("sector")[col].transform("count")
    sector_med = v.groupby(df["sector"]).transform("median")
    med = sector_med.where(sizes >= MIN_SECTOR_SIZE, v.median())
    return v / med


def add_derived(df: pd.DataFrame, sector_views: dict[str, float] | None = None) -> pd.DataFrame:
    df = df.copy()
    for col in ("pe", "pb", "ev_ebitda"):
        df[f"{col}_rel"] = _sector_relative(df, col)
    cap = df["market_cap_mn_try"] * 1e6
    df["div_yield"] = (df["div_yield_raw"] / cap).where(df["div_yield_raw"].notna())
    views = sector_views or {}
    df["sector_view"] = df["sector"].map(lambda s: views.get(s)).astype(float)
    return df


def score(df: pd.DataFrame, weights: dict[str, float]) -> pd.DataFrame:
    """Faktör puanlarını ve toplam skoru ekler, skora göre azalan sıralar."""
    df = df.copy()
    missing: list[list[str]] = [[] for _ in range(len(df))]
    # Konjonktür analizi hiç verilmediyse eksikliği her hissede tekrar yazma (raporda genel not var)
    no_analysis = "sector_view" not in df.columns or df["sector_view"].isna().all()
    for factor, metrics in FACTOR_METRICS.items():
        parts = [_pct(df[m], hb) for m, hb in metrics if m in df.columns]
        f = pd.concat(parts, axis=1).mean(axis=1, skipna=True) if parts else pd.Series(np.nan, index=df.index)
        if factor == "konjonktur":
            # Sektör görüşü sıralanmaz, doğrudan ölçeklenir: -1 → 0, 0 → 50, +1 → 100
            f = (50 + 50 * df["sector_view"].clip(-1, 1)).where(df["sector_view"].notna())
        for i, is_na in enumerate(f.isna()):
            if is_na and weights.get(factor, 0) > 0 and not (factor == "konjonktur" and no_analysis):
                missing[i].append(FACTOR_LABELS[factor])
        df[f"F_{factor}"] = f.fillna(NEUTRAL)
    df["skor"] = sum(df[f"F_{f}"] * weights.get(f, 0) for f in FACTORS)
    df["eksik_faktorler"] = [", ".join(m) for m in missing]
    return df.sort_values("skor", ascending=False).reset_index(drop=True)


def _has(x: Any) -> bool:
    return x is not None and not pd.isna(x)


def _fmt(x: float | None, pct: bool = False) -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "–"
    return f"%{x * 100:.0f}".replace(".", ",") if pct else f"{x:.1f}".replace(".", ",")


def reasons(row: pd.Series, weights: dict[str, float], top: int = 3) -> list[str]:
    """Skora en çok katkı veren faktörleri okunur gerekçeye çevirir."""
    contrib = sorted(((weights.get(f, 0) * (row[f"F_{f}"] - NEUTRAL), f) for f in FACTORS), reverse=True)
    out = []
    for c, f in contrib[:top]:
        if c <= 0:
            break
        detail = {
            "degerleme": f"F/K {_fmt(row.get('pe'))}, PD/DD {_fmt(row.get('pb'))}, FD/FAVÖK {_fmt(row.get('ev_ebitda'))}"
                          + (f", PD/DD kendi son 2 yıl medyanının {row['pb_own']:.2f} katı".replace(".", ",")
                             if _has(row.get("pb_own")) else ""),
            "karlilik": (f"özsermaye kârlılığı {_fmt(row.get('roe'), True)}"
                         + (f", FAVÖK marjı {_fmt(row.get('ebitda_margin'), True)}" if row.get("financial_group") != "UFRS" else "")
                         + (f", marj geçen yıla göre {row['margin_trend'] * 100:+.1f} puan".replace(".", ",")
                            if _has(row.get("margin_trend")) else "")),
            "bilanco": (f"özkaynak/aktif {_fmt(row.get('equity_assets'), True)} (finansal şirketler arasında)"
                        if row.get("financial_group") == "UFRS" else
                        f"net borç/FAVÖK {_fmt(row.get('nd_ebitda'))}, cari oran {_fmt(row.get('current_ratio'))}"),
            "buyume": f"satış büyümesi {_fmt(row.get('rev_growth'), True)}, kâr büyümesi {_fmt(row.get('ni_growth'), True)} (reel)",
            "momentum": f"12-1 ay getiri {_fmt(row.get('ret_12_1'), True)}, 6 ay {_fmt(row.get('ret_6m'), True)}",
            "temettu": f"temettü verimi {_fmt(row.get('div_yield'), True)}"
                       + (" — olağan dışı yüksek, tek seferlik olabilir" if (row.get("div_yield") or 0) > 0.15 else "")
                       + (f", son {row['div_known_years']:.0f} yılın {row['div_paid_years']:.0f} tanesinde ödeme"
                          if _has(row.get("div_paid_years")) else ""),
            "konjonktur": "sektör görünümü olumlu",
        }[f]
        out.append(f"{FACTOR_LABELS[f]} güçlü ({row[f'F_{f}']:.0f}/100): {detail}")
    return out
