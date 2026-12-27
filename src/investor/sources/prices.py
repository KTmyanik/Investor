"""Günlük fiyat geçmişi (Yahoo Finance, yfinance üzerinden).

BIST hisseleri ".IS" sonekiyle (THYAO.IS), endeksler XU100.IS, kurlar USDTRY=X biçimindedir.
Veriler gecikmeli ve gayriresmîdir; yalnızca günlük kapanışlar kullanılır.
"""
from __future__ import annotations

import datetime as dt
import logging

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)

FIELD_MAP = {"Open": "open", "High": "high", "Low": "low", "Close": "close",
             "Adj Close": "adj_close", "Volume": "volume"}
COLUMNS = ["date", "symbol", "open", "high", "low", "close", "adj_close", "volume"]


def to_yahoo(symbol: str) -> str:
    """'THYAO' -> 'THYAO.IS'; zaten Yahoo biçimindeyse olduğu gibi bırakır."""
    return symbol if ("." in symbol or "=" in symbol or symbol.startswith("^")) else f"{symbol}.IS"


def tidy(raw: pd.DataFrame, symbols: list[str]) -> pd.DataFrame:
    """yf.download çıktısını (geniş, çok seviyeli kolon) uzun biçime çevirir."""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=COLUMNS)
    if not isinstance(raw.columns, pd.MultiIndex):
        # Tek sembol: kolonlar düz gelir
        raw = pd.concat({symbols[0]: raw}, axis=1).swaplevel(0, 1, axis=1)
    # Kolon seviyeleri: (alan, sembol)
    long = raw.stack(level=1, future_stack=True).reset_index()
    long.columns = ["date", "symbol", *long.columns[2:]]
    long = long.rename(columns=FIELD_MAP)
    for c in COLUMNS:
        if c not in long.columns:
            long[c] = None
    long["date"] = pd.to_datetime(long["date"]).dt.date
    long = long.dropna(subset=["close"])
    return long[COLUMNS].reset_index(drop=True)


def find_jumps(px: pd.DataFrame, limit: float) -> pd.DataFrame:
    """Düzeltilmiş kapanışı bir işlem gününde `limit`ten fazla oynayan satırlar: symbol, date."""
    px = px.sort_values(["symbol", "date"])
    move = px.groupby("symbol")["adj_close"].pct_change(fill_method=None).abs()
    return px.loc[move > limit, ["symbol", "date"]].reset_index(drop=True)


def fetch_history(symbols: list[str], start: dt.date, end: dt.date | None = None) -> pd.DataFrame:
    if not symbols:
        return pd.DataFrame(columns=COLUMNS)
    end_excl = (end or dt.date.today()) + dt.timedelta(days=1)  # yfinance'te end hariçtir
    raw = yf.download(symbols, start=start.isoformat(), end=end_excl.isoformat(), auto_adjust=False,
                      progress=False, threads=True, group_by="column")
    return tidy(raw, symbols)
