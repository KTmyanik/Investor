"""İzleme için fiyat serileri: hisse, fon, döviz, gram altın ve nakit tek arayüzde.

Varlık türleri (islemler.csv'deki `tur`):
- hisse: BIST kodu (THYAO). Yahoo kapanışı; yoksa İş Yatırım anlık kapanışı (yalnızca son fiyat).
- fon:   TEFAS kodu (HVT, ZTR). Yatırım fonları ve borsa yatırım fonları.
- doviz: USD, EUR (TL karşılığı).
- altin: GRAM (gram altın, ons × USD/TRY'den hesaplanır).
- nakit: TL (fiyat her zaman 1; mevduat faizi ayrıca işlenmez, faizi "al" işlemiyle ekle).
"""
from __future__ import annotations

import datetime as dt

import duckdb
import pandas as pd

from ..sources.prices import to_yahoo

TURLER = ("hisse", "fon", "doviz", "altin", "nakit")
TROY_OUNCE_G = 31.1035
FX = {"USD": "USDTRY=X", "EUR": "EURTRY=X"}


def _yahoo(con: duckdb.DuckDBPyConnection, symbol: str, adjusted: bool) -> pd.Series:
    col = "coalesce(adj_close, close)" if adjusted else "close"
    df = con.execute(f"SELECT date, {col} AS v FROM prices WHERE symbol = ? AND v IS NOT NULL ORDER BY date",
                     [symbol]).df()
    return pd.Series(df["v"].values, index=pd.to_datetime(df["date"]), dtype=float)


def series(con: duckdb.DuckDBPyConnection, tur: str, kod: str, adjusted: bool = False) -> pd.Series:
    """Tarih -> TL fiyat. Bulunamazsa boş seri. adjusted=True: hisselerde temettü düzeltmeli (getiri ölçümü için)."""
    kod = kod.strip().upper()
    if tur == "hisse":
        s = _yahoo(con, to_yahoo(kod), adjusted)
        if s.empty:
            row = con.execute("SELECT close FROM stocks WHERE symbol = ?", [kod]).fetchone()
            if row and row[0]:
                s = pd.Series([float(row[0])], index=[pd.Timestamp(dt.date.today())])
        return s
    if tur == "fon":
        df = con.execute("SELECT date, price FROM fund_prices WHERE code = ? AND price > 0 ORDER BY date", [kod]).df()
        return pd.Series(df["price"].values, index=pd.to_datetime(df["date"]), dtype=float)
    if tur == "doviz":
        return _yahoo(con, FX[kod], False) if kod in FX else pd.Series(dtype=float)
    if tur == "altin":
        if kod not in ("GRAM", "ALTIN"):
            return pd.Series(dtype=float)
        ons, usd = _yahoo(con, "GC=F", False), _yahoo(con, "USDTRY=X", False)
        return (ons * usd / TROY_OUNCE_G).dropna()
    if tur == "nakit":
        return pd.Series([1.0], index=[pd.Timestamp("1900-01-01")])
    return pd.Series(dtype=float)


def at(s: pd.Series, day: dt.date | pd.Timestamp | None = None) -> tuple[float | None, pd.Timestamp | None]:
    """Verilen gündeki ya da öncesindeki son fiyat (day yoksa en son fiyat)."""
    if s.empty:
        return None, None
    if day is not None:
        s = s[s.index <= pd.Timestamp(day)]
        if s.empty:
            return None, None
    return float(s.iloc[-1]), s.index[-1]
