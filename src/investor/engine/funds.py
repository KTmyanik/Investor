"""Fon eleme, skorlama ve dilim başına seçim."""
from __future__ import annotations

import math
import re
from typing import Any

import pandas as pd

from .profile import Profile

TEFAS_OPEN = "TEFAS'ta işlem görüyor"


def founder(title: str) -> str:
    """'AK PORTFÖY BIST 30 ...' -> 'AK PORTFÖY'. Aynı şirketin iki fonunu aynı dilime koymamak için."""
    m = re.match(r"^(.*?PORTFÖY)", title or "")
    return m.group(1).strip() if m else (title or "").split(" ")[0]


def screen_funds(funds: pd.DataFrame, rules: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    f = rules["fund_filters"]
    why = pd.Series("", index=funds.index, dtype=object)

    def drop(mask: pd.Series, reason: str) -> None:
        hit = mask.fillna(False) & (why == "")
        why[hit] = reason

    for kw in f.get("exclude_title_keywords", []):
        drop(funds["title"].str.contains(kw, regex=False, na=False), "Genel yatırımcıya kapalı")
    if f.get("exclude_serbest"):
        drop(funds["is_serbest"], "Serbest fon")
    drop(funds["aum"].isna() | (funds["aum"] < f["min_aum_try"]), "Fon büyüklüğü düşük")
    drop((funds["fund_type"] == "YAT") & (funds["investors"].fillna(0) < f["min_investors"]), "Yatırımcı sayısı düşük")
    if "foreign_share" in funds.columns and f.get("max_foreign_share") is not None:
        drop(funds["foreign_share"] > f["max_foreign_share"], "Yurt dışı varlık ağırlıklı")
    drop(funds["history_days"] < f["min_history_days"], "Geçmiş 1 yıldan kısa")
    drop(funds["ret_1y"].isna(), "1 yıllık getiri yok")
    if f.get("exclude_closed") and "tefas_status" in funds.columns:
        drop(funds.apply(closed_status, axis=1).notna(), "TEFAS'ta alıma kapalı")
    out = funds.assign(elenme_nedeni=why)
    return out[out.elenme_nedeni == ""].drop(columns="elenme_nedeni"), out[out.elenme_nedeni != ""]


def add_net(funds: pd.DataFrame, rules: dict[str, Any]) -> pd.DataFrame:
    """Stopaj oranını (stopaj, 0–1) ve stopaj sonrası getirileri (net_1y, net_6m, net_3m) ekler.

    Stopaj satışta, yalnızca kazançtan kesilir; zararda kesinti yoktur.
    """
    t = rules["fund_tax"]
    df = funds.copy()
    exempt = df["title"].str.contains(t["muaf_unvan"], regex=False, na=False)
    df["stopaj"] = exempt.map({True: t["muaf_oran"], False: t["oran"]}).astype(float) / 100
    for col in ("1y", "6m", "3m"):
        r = pd.to_numeric(df[f"ret_{col}"], errors="coerce")
        df[f"net_{col}"] = r - r.clip(lower=0) * df["stopaj"]
    return df


def risk_free_rate(eligible: pd.DataFrame, rules: dict[str, Any]) -> float:
    """Risksiz getiri yaklaşığı: elemeyi geçen para piyasası fonlarının stopaj sonrası 1 yıllık getiri medyanı."""
    if eligible.empty:
        return 0.0
    df = add_net(eligible, rules)
    pp = df.loc[df["category"] == "para_piyasasi", "net_1y"].dropna()
    return float(pp.median()) if not pp.empty else 0.0


def score_funds(cands: pd.DataFrame, rf: float, rules: dict[str, Any]) -> pd.DataFrame:
    """Aday fonları stopaj sonrası getiriyle kendi aralarında sıralar (her dilim ayrı çağrılır)."""
    w = rules["fund_scoring"]
    df = add_net(cands, rules)
    net_vol = df["vol_1y"] * (1 - df["stopaj"])  # stopaj kazancı küçülttüğü oranda oynaklığı da küçültür
    df["sharpe_1y"] = (df["net_1y"] - rf) / net_vol.where(net_vol > 0)

    def pct(s: pd.Series, higher_better: bool = True) -> pd.Series:
        return (s.rank(pct=True, ascending=higher_better) * 100).fillna(50)

    df["P_getiri"] = pct(df["net_1y"])
    df["P_sharpe"] = pct(df["sharpe_1y"])
    df["P_dusus"] = pct(df["max_dd_1y"])  # max_dd negatif: büyük (sıfıra yakın) değer iyi
    df["P_tutarlilik"] = (pct(df["net_3m"]) + pct(df["net_6m"])) / 2
    total = sum(w.values())
    df["skor"] = (w["getiri_1y"] * df["P_getiri"] + w["sharpe_1y"] * df["P_sharpe"]
                  + w["max_dusus_1y"] * df["P_dusus"] + w["tutarlilik"] * df["P_tutarlilik"]) / total
    return df.sort_values("skor", ascending=False).reset_index(drop=True)


def candidates(eligible: pd.DataFrame, sleeve: str, profile: Profile, rules: dict[str, Any]) -> pd.DataFrame:
    cfg = rules["sleeves"][sleeve]
    c = eligible[eligible["category"].isin(cfg["categories"])]
    if profile.faizsiz and cfg.get("faizsiz_katilim"):
        c = c[c["is_katilim"]]
    return c


def pick(scored: pd.DataFrame, n: int, exclude_founders: set[str] | None = None) -> pd.DataFrame:
    """Skor sırasıyla, her portföy şirketinden en fazla bir fon olacak şekilde n fon seçer."""
    seen = set(exclude_founders or ())
    chosen = []
    for _, row in scored.iterrows():
        fd = founder(row["title"])
        if fd in seen:
            continue
        seen.add(fd)
        chosen.append(row)
        if len(chosen) >= n:
            break
    return pd.DataFrame(chosen).reset_index(drop=True)


def fund_count(sleeve_weight: float, max_single: float, max_funds: int, available: int) -> int:
    """Dilimdeki fon sayısı: tercihen max_funds; tek fon sınırı gerektiriyorsa daha fazla; adaylarla sınırlı."""
    return min(available, max(max_funds, math.ceil(sleeve_weight / max_single)))


def closed_status(row: pd.Series) -> str | None:
    """Fon TEFAS üzerinden alınamıyorsa sitedeki durumu ("Fon Alımına Kapalı …"), yoksa None."""
    s = row.get("tefas_status")
    if not isinstance(s, str) or not s or s.casefold() == TEFAS_OPEN.casefold():
        return None
    return s


def valor_text(row: pd.Series) -> str:
    if row["fund_type"] == "BYF":
        return "Borsada hisse gibi alınıp satılır; satış bedeli T+2'de geçer"
    buy, sell = row.get("buy_days"), row.get("sell_days")
    if buy is None or sell is None or pd.isna(buy) or pd.isna(sell):
        return "Valör bilgisi yok; işlemden önce TEFAS'tan kontrol et"
    last = row.get("last_order_time")
    return (f"Valör: alış T+{buy:.0f}, satış T+{sell:.0f} iş günü"
            + (f"; son işlem saati {last}" if isinstance(last, str) and last else ""))


def fund_reason(row: pd.Series) -> str:
    def p(x: float | None) -> str:
        return "–" if x is None or pd.isna(x) else f"%{x * 100:.1f}".replace(".", ",")
    aum = f"{row['aum'] / 1e9:.1f}".replace(".", ",")
    net = f" (%{row['stopaj'] * 100:g} stopaj sonrası {p(row['net_1y'])})".replace(".", ",") if row["stopaj"] else " (stopajsız)"
    return (f"1 yıl {p(row['ret_1y'])}{net}, 6 ay {p(row['ret_6m'])}, oynaklık {p(row['vol_1y'])}, "
            f"en büyük düşüş {p(row['max_dd_1y'])}; büyüklük {aum} mlr TL")
