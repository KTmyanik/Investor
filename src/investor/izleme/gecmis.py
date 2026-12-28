"""Portföyün zaman içindeki değeri ve getirisi, BIST 100 ve para piyasasıyla karşılaştırmalı.

Getiri zaman ağırlıklıdır: sonradan eklenen ya da çekilen para getiri sayılmaz, bu yüzden endeksle kıyaslanabilir.
Her gün önce eldeki pozisyonların kazancı önceki değere, sonra yeni alımların alış fiyatından gün sonuna kazancı
alım sonrası değere bölünür; ikisi zincirlenir.
Hisse fiyatı temettü düzeltmesizdir; temettü, işlem olarak girilmedikçe getiriye katılmaz.
"""
from __future__ import annotations

import duckdb
import pandas as pd

from . import fiyat, isabet

COLUMNS = ["deger", "yatirilan", "portfoy", "bist100", "para_piyasasi"]


def _flows(tx: pd.DataFrame) -> pd.DataFrame:
    """İşlemler, satışlar eldeki adetle sınırlanmış olarak (portfoy.holdings ile aynı kural)."""
    held: dict[tuple[str, str], float] = {}
    rows = []
    for r in tx.itertuples(index=False):
        key = (r.tur, r.kod)
        qty = r.adet if r.islem == "al" else -min(r.adet, held.get(key, 0.0))
        held[key] = held.get(key, 0.0) + qty
        if qty:
            rows.append({"tarih": pd.Timestamp(r.tarih), "tur": r.tur, "kod": r.kod, "adet": qty, "tutar": qty * r.fiyat,
                         "fiyat": r.fiyat})
    return pd.DataFrame(rows, columns=["tarih", "tur", "kod", "adet", "tutar", "fiyat"])


def history(con: duckdb.DuckDBPyConnection, tx: pd.DataFrame) -> pd.DataFrame:
    """Gün bazında: değer (TL), net yatırılan (TL) ve ilk işlemden bu yana getiriler (0.1 = %10)."""
    flows = _flows(tx)
    if flows.empty:
        return pd.DataFrame(columns=COLUMNS)
    start = flows["tarih"].min()
    series = {k: fiyat.series(con, *k) for k in dict.fromkeys(zip(flows["tur"], flows["kod"]))}
    bist = fiyat.series(con, "hisse", "XU100")
    last = [s.index[-1] for (tur, _), s in series.items() if len(s) and tur != "nakit"] + ([bist.index[-1]] if len(bist) else [])
    days = pd.date_range(start, max([flows["tarih"].max(), *last]))

    value, bought = pd.Series(0.0, index=days), pd.Series(0.0, index=days)  # bought: yeni alımların gün sonu değeri
    for (tur, kod), s in series.items():
        own = flows[(flows["tur"] == tur) & (flows["kod"] == kod)]
        first = own["tarih"].iloc[0]
        if s.empty or s.index[0] > first:  # alış gününde fiyat yoksa alış fiyatı kullanılır
            s = pd.concat([pd.Series([own["fiyat"].iloc[0]], index=[first]), s])
        price = s[~s.index.duplicated(keep="last")].sort_index()
        price = price.reindex(price.index.union(days)).ffill().reindex(days)
        qty = own.groupby("tarih")["adet"].sum().reindex(days, fill_value=0.0).cumsum()
        value += (qty * price).where(qty > 1e-9, 0.0)
        bought += own[own["adet"] > 0].groupby("tarih")["adet"].sum().reindex(days, fill_value=0.0) * price.fillna(0.0)

    buys = flows[flows["adet"] > 0].groupby("tarih")["tutar"].sum().reindex(days, fill_value=0.0)
    sells = -flows[flows["adet"] < 0].groupby("tarih")["tutar"].sum().reindex(days, fill_value=0.0)
    before = value.shift(fill_value=0.0)
    gain = value + sells - before - buys
    new = (bought - buys).where(before > 1e-9, gain)
    old = gain - new
    base = before + old + buys
    daily = (1 + old / before.where(before > 1e-9)).fillna(1.0) * (1 + new / base.where(base > 1e-9)).fillna(1.0)

    def index_return(s: pd.Series) -> pd.Series:
        s = s.reindex(s.index.union(days)).ffill().reindex(days)
        return s / s.iloc[0] - 1

    return pd.DataFrame({
        "deger": value, "yatirilan": (buys - sells).cumsum(), "portfoy": daily.cumprod() - 1,
        "bist100": index_return(bist) if len(bist) else None,
        "para_piyasasi": isabet.money_market_series(con, start.date()).reindex(days).ffill(),
    }, index=days)
