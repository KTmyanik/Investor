"""Motorun veritabanından okuduğu ham ölçütler.

Notlar:
- Türkiye'de gelir tablosu ve nakit akışı yıl başından itibaren kümülatif (YTD) raporlanır.
  Son 12 ay (TTM) = önceki yıl sonu + bu yılın YTD'si − geçen yılın aynı dönem YTD'si.
- 2023'ten beri tablolar enflasyon muhasebesine (TMS 29) göre hazırlanıyor. Farklı raporlardan
  gelen dönemleri karşılaştırınca büyüme oranları enflasyonu da içerir. Motor bu oranları yalnızca
  hisseleri birbirine göre sıralamak için kullanır; enflasyon etkisi hepsinde benzer olduğu için
  sıralama büyük ölçüde korunur, ama mutlak büyüme rakamı reel değildir.
"""
from __future__ import annotations

import datetime as dt
import math

import duckdb
import numpy as np
import pandas as pd

from ..sources.kap import MEASURE_LABELS
from ..sources.tefas import classify_fund

TRADING_DAYS = 252


# --- Hisse evreni ----------------------------------------------------------------------
def load_stocks(con: duckdb.DuckDBPyConnection, as_of: dt.date | None = None) -> pd.DataFrame:
    """Hisse evreni. measure: süren ya da ilan edilmiş en ağır VBTS tedbiri; measure_end: son günü."""
    as_of = as_of or dt.date.today()
    return con.execute("""
        WITH active AS (
            SELECT symbol, measure, max(end_date) AS end_date
            FROM stock_measures
            WHERE end_date >= $as_of AND CAST(published_at AS DATE) <= $as_of
            GROUP BY symbol, measure
        ), worst AS (
            SELECT symbol, arg_max(measure, list_position($order, measure)) AS measure,
                   arg_max(end_date, list_position($order, measure)) AS measure_end
            FROM active GROUP BY symbol
        )
        SELECT s.symbol, s.name, s.sector, s.market_cap_mn_try, s.free_float_pct,
               m.market, w.measure, w.measure_end,
               r.pe, r.pb, r.ev_ebitda, r.last_period AS ratio_period
        FROM stocks s
        LEFT JOIN stock_markets m ON m.symbol = s.symbol
        LEFT JOIN worst w ON w.symbol = s.symbol
        LEFT JOIN stock_ratios r
          ON r.symbol = s.symbol
         AND r.snapshot_date = (SELECT max(snapshot_date) FROM stock_ratios)
    """, {"as_of": as_of, "order": list(MEASURE_LABELS)}).df()


# --- Fiyat ölçütleri ---------------------------------------------------------------------
def _ret(series: pd.Series, n: int, skip: int = 0) -> float | None:
    s = series.dropna()
    if len(s) <= n:
        return None
    end = s.iloc[-1 - skip]
    start = s.iloc[-1 - n]
    return float(end / start - 1) if start > 0 else None


def _max_drawdown(series: pd.Series) -> float | None:
    s = series.dropna()
    if len(s) < 2:
        return None
    return float((s / s.cummax() - 1).min())


def price_metrics(con: duckdb.DuckDBPyConnection, symbols: list[str], as_of: dt.date | None = None) -> pd.DataFrame:
    """Yahoo sembolleri (THYAO.IS) için fiyat tabanlı ölçütler."""
    if not symbols:
        return pd.DataFrame()
    as_of = as_of or dt.date.today()
    px = con.execute(
        "SELECT date, symbol, close, adj_close, volume FROM prices WHERE symbol IN (SELECT unnest(?)) AND date <= ?",
        [symbols, as_of],
    ).df()
    rows = []
    for sym, g in px.groupby("symbol"):
        g = g.sort_values("date")
        adj = g["adj_close"].fillna(g["close"]).reset_index(drop=True)
        last_year = adj.iloc[-TRADING_DAYS:]
        with np.errstate(divide="ignore", invalid="ignore"):
            logret = np.log(last_year / last_year.shift(1)).replace([np.inf, -np.inf], np.nan).dropna()
        tail = g.iloc[-63:]
        rows.append({
            "yahoo": sym,
            "last_date": g["date"].iloc[-1],
            "last_price": float(g["close"].iloc[-1]),
            "history_days": len(g),
            "avg_turnover_3m": float((tail["close"] * tail["volume"]).mean()),
            "ret_1m": _ret(adj, 21),
            "ret_6m": _ret(adj, 126),
            "ret_12m": _ret(adj, 252),
            "ret_12_1": _ret(adj, 252, skip=21),
            "vol_1y": float(logret.std() * math.sqrt(TRADING_DAYS)) if len(logret) > 20 else None,
            "max_dd_1y": _max_drawdown(last_year),
        })
    return pd.DataFrame(rows)


# --- Finansal tablo ölçütleri -----------------------------------------------------------------
def _period_key(p: str) -> tuple[int, int]:
    y, m = p.split("/")
    return int(y), int(m)


def ttm(values: dict[tuple[int, int], float], period: tuple[int, int]) -> float | None:
    """Kümülatif (YTD) raporlanan bir kalemin son 12 aylık toplamı."""
    y, m = period
    if m == 12:
        return values.get((y, 12))
    cur, fy, prev = values.get((y, m)), values.get((y - 1, 12)), values.get((y - 1, m))
    if cur is None or fy is None or prev is None:
        return None
    return fy + cur - prev


def _growth(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None or prev == 0:
        return None
    return (cur - prev) / abs(prev)


def _div(a: float | None, b: float | None, positive_b: bool = True) -> float | None:
    if a is None or b is None or b == 0 or (positive_b and b < 0):
        return None
    return a / b


def financial_metrics(con: duckdb.DuckDBPyConnection, symbols: list[str]) -> pd.DataFrame:
    if not symbols:
        return pd.DataFrame()
    fin = con.execute(
        "SELECT symbol, period, item_code, value, financial_group FROM financials WHERE symbol IN (SELECT unnest(?))",
        [symbols],
    ).df()
    rows = []
    for sym, g in fin.groupby("symbol"):
        group = g["financial_group"].iloc[0]
        items: dict[str, dict[tuple[int, int], float]] = {}
        for code, period, value in zip(g["item_code"], g["period"], g["value"]):
            items.setdefault(code, {})[_period_key(period)] = value

        def latest(code: str, period: tuple[int, int]) -> float | None:
            return items.get(code, {}).get(period)

        # En son dönem: net kârın raporlandığı son dönem
        ni_periods = sorted(items.get("3Z", {}))
        if not ni_periods:
            continue
        p = ni_periods[-1]
        prev_p = (p[0] - 1, p[1])
        ni_ttm = ttm(items.get("3Z", {}), p)

        if group == "UFRS":  # bankalar ve sigorta
            equity, assets = latest("2O", p), latest("1Z", p)
            rev_code = "3CE"
            row = {
                "roe": _div(ni_ttm, equity),
                "ebitda_margin": None,
                "nd_ebitda": None,
                "current_ratio": None,
                "fx_pos_equity": None,
                "equity_assets": _div(equity, assets),
                "div_yield_raw": None,
            }
        else:
            equity = latest("2O", p)
            rev_ttm = ttm(items.get("3C", {}), p)
            op_ttm = ttm(items.get("3DF", {}), p)
            dep_ttm = ttm(items.get("4B", {}), p)
            ebitda = (op_ttm + abs(dep_ttm)) if op_ttm is not None and dep_ttm is not None else op_ttm
            debt = sum(latest(c, p) or 0 for c in ("2AA", "2BA"))
            cash = sum(latest(c, p) or 0 for c in ("1AA", "1AB"))
            net_debt = debt - cash
            if ebitda is not None and ebitda > 0:
                nd_ebitda = net_debt / ebitda
            elif ebitda is not None:
                nd_ebitda = -1.0 if net_debt <= 0 else 99.0  # FAVÖK negatif: net nakitse nötr, borçluysa en kötü
            else:
                nd_ebitda = None
            div_ttm = ttm(items.get("4CBB", {}), p)
            rev_code = "3C"
            row = {
                "roe": _div(ni_ttm, equity),
                "ebitda_margin": _div(ebitda, rev_ttm),
                "nd_ebitda": nd_ebitda,
                "current_ratio": _div(latest("1A", p), latest("2A", p)),
                "fx_pos_equity": _div(latest("4BE", p), equity),
                "equity_assets": None,
                "div_yield_raw": abs(div_ttm) if div_ttm is not None else None,
            }
        row.update({
            "symbol": sym,
            "fin_period": f"{p[0]}/{p[1]}",
            "financial_group": group,
            "net_income_ttm": ni_ttm,
            "equity": equity,
            "rev_growth": _growth(latest(rev_code, p), latest(rev_code, prev_p)),
            "ni_growth": _growth(latest("3Z", p), latest("3Z", prev_p)),
        })
        rows.append(row)
    return pd.DataFrame(rows)


# --- Fon ölçütleri --------------------------------------------------------------------------
def load_funds(con: duckdb.DuckDBPyConnection, as_of: dt.date | None = None,
               foreign_codes: list[str] | None = None) -> pd.DataFrame:
    """Her fon için son gün bilgileri ve getiri/risk ölçütleri."""
    as_of = as_of or dt.date.today()
    funds = con.execute("SELECT * FROM funds").df()
    # Kategori kuralları değişebilir; saklanan değer yerine unvandan yeniden hesapla
    cls = funds["title"].map(classify_fund)
    funds["category"] = [c[0] for c in cls]
    funds["is_katilim"] = [c[1] for c in cls]
    funds["is_serbest"] = [c[2] for c in cls]
    px = con.execute("SELECT date, code, price, investors, aum FROM fund_prices WHERE date <= ? ORDER BY date",
                     [as_of]).df()
    rows = []
    for code, g in px.groupby("code"):
        price = g["price"].reset_index(drop=True)
        if price.dropna().empty:
            continue
        last_year = price.iloc[-TRADING_DAYS:]
        with np.errstate(divide="ignore", invalid="ignore"):
            logret = np.log(last_year / last_year.shift(1)).replace([np.inf, -np.inf], np.nan).dropna()
        last = g.iloc[-1]
        rows.append({
            "code": code,
            "last_date": last["date"],
            "last_price": float(last["price"]),
            "investors": last["investors"],
            "aum": last["aum"],
            "history_days": (g["date"].iloc[-1] - g["date"].iloc[0]).days,
            "ret_3m": _ret(price, 63),
            "ret_6m": _ret(price, 126),
            "ret_1y": _ret(price, 251),
            "vol_1y": float(logret.std() * math.sqrt(TRADING_DAYS)) if len(logret) > 20 else None,
            "max_dd_1y": _max_drawdown(last_year),
        })
    metrics = pd.DataFrame(rows)
    out = funds.merge(metrics, on="code", how="inner")
    return out.merge(foreign_share(con, foreign_codes or []), on="code", how="left")


def foreign_share(con: duckdb.DuckDBPyConnection, codes: list[str]) -> pd.DataFrame:
    """Her fonun en son portföy dağılımında yurt dışı varlıkların toplam yüzdesi."""
    return con.execute("""
        WITH last AS (SELECT code, max(date) AS d FROM fund_allocation GROUP BY code)
        SELECT a.code, sum(CASE WHEN a.asset IN (SELECT unnest(?)) THEN a.weight ELSE 0 END) AS foreign_share
        FROM fund_allocation a JOIN last ON a.code = last.code AND a.date = last.d
        GROUP BY a.code
    """, [codes]).df()


def data_as_of(con: duckdb.DuckDBPyConnection) -> dict[str, str | None]:
    def one(sql: str) -> str | None:
        rows = con.execute(sql).fetchall()
        return str(rows[0][0]) if rows and rows[0][0] is not None else None
    return {
        "fiyatlar": one("SELECT max(date) FROM prices"),
        "fonlar": one("SELECT max(date) FROM fund_prices"),
        "oranlar": one("SELECT max(snapshot_date) FROM stock_ratios"),
        "bilancolar": max((r[0] for r in con.execute("SELECT DISTINCT period FROM financials").fetchall()),
                          key=_period_key, default=None),
        # Son eksiksiz KAP güncellemesi (yarım kalan güncelleme sayılmaz)
        "pazar_tedbir": one("SELECT CAST(max(finished_at) AS DATE) FROM fetch_log WHERE source = 'kap' AND status = 'ok'"),
        "makro": one("SELECT max(date) FROM macro"),
    }
