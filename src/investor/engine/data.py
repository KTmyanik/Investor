"""Motorun veritabanından okuduğu ham ölçütler.

Notlar:
- Türkiye'de gelir tablosu ve nakit akışı yıl başından itibaren kümülatif (YTD) raporlanır.
  Son 12 ay (TTM) = önceki yıl sonu + bu yılın YTD'si − geçen yılın aynı dönem YTD'si.
- 2023'ten beri şirketlerin çoğu tablolarını enflasyon muhasebesine (TMS 29) göre hazırlıyor. İş Yatırım geçmiş
  dönemi yeni raporda yazdığı gibi, yani son dönemin parasıyla verir; bu şirketlerde büyüme zaten reeldir.
  Bankalar ve yabancı para esaslı şirketler (THYAO, EREGL …) TMS 29 uygulamaz, büyümeleri nominaldir ve TÜFE'yle
  reele çevrilir. İkisi veriden ayırt edilir (_inflation_adjusted; 2026-12-27'de 235 şirkette denendi).
"""
from __future__ import annotations

import datetime as dt
import math

import duckdb
import numpy as np
import pandas as pd

from ..config import settings
from ..sources.kap import MEASURE_LABELS
from ..sources.tefas import classify_fund

TRADING_DAYS = 252
CPI_SERIES = "TP.TUKFIY2025.GENEL"
DIVIDEND_YEARS = 5
MIN_DIVIDEND_YEARS = 3   # bundan az yıllık tablosu olan şirkette temettü sürekliliği ölçülmez
MIN_PB_PERIODS = 4       # kendi PD/DD geçmişi için en az ara dönem sayısı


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
               -- BIST Katılım Tüm üyeliği; liste hiç alınmadıysa NULL
               CASE WHEN EXISTS (SELECT 1 FROM stock_indices WHERE index_code = 'XKTUM')
                    THEN s.symbol IN (SELECT symbol FROM stock_indices WHERE index_code = 'XKTUM') END AS katilim,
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
    """Yahoo sembolleri (THYAO.IS) için fiyat tabanlı ölçütler.

    Son bir yılda günlük sınırı aşan, açıklanamayan sıçrama varsa (price_jump) getiri ve risk ölçütleri boş kalır.
    """
    if not symbols:
        return pd.DataFrame()
    as_of = as_of or dt.date.today()
    px = con.execute(
        "SELECT date, symbol, close, adj_close, volume FROM prices WHERE symbol IN (SELECT unnest(?)) AND date <= ?",
        [symbols, as_of],
    ).df()
    limit = settings()["prices"]["max_daily_move"]
    rows = []
    for sym, g in px.groupby("symbol"):
        g = g.sort_values("date")
        adj = g["adj_close"].fillna(g["close"]).reset_index(drop=True)
        last_year = adj.iloc[-TRADING_DAYS:]
        with np.errstate(divide="ignore", invalid="ignore"):
            logret = np.log(last_year / last_year.shift(1)).replace([np.inf, -np.inf], np.nan).dropna()
        tail = g.iloc[-63:]
        jumps = adj.pct_change(fill_method=None).iloc[-TRADING_DAYS:].abs()
        jumps = jumps[jumps > limit]
        row = {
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
            "price_jump": None,
        }
        if len(jumps):
            row.update(dict.fromkeys(["ret_1m", "ret_6m", "ret_12m", "ret_12_1", "vol_1y", "max_dd_1y"]))
            row["price_jump"] = pd.Timestamp(g["date"].iloc[jumps.index[-1]]).date()
        rows.append(row)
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


def _growth(cur: float | None, prev: float | None, deflator: float | None = 1.0) -> float | None:
    """Reel büyüme; deflator cari dönemin rakamını önceki dönemin parasına çevirir."""
    if cur is None or prev is None or prev == 0 or deflator is None:
        return None
    return (cur / deflator - prev) / abs(prev)


def load_cpi(con: duckdb.DuckDBPyConnection) -> dict[tuple[int, int], float]:
    rows = con.execute("SELECT date, value FROM macro WHERE series = ? AND value > 0", [CPI_SERIES]).fetchall()
    return {(d.year, d.month): v for d, v in rows}


def _inflation_adjusted(items: dict, p: tuple[int, int], group: str, cpi: dict) -> bool:
    """Şirket enflasyon muhasebesi uyguluyor mu?

    Geçen yılın aynı dönemindeki dönem başı nakit, bugünün parasıyla yeniden yazılmıştır. Önceki yıl sonundaki dönem
    sonu nakde oranı TMS 29 uygulayanlarda TÜFE artışına eşittir; uygulamayanlarda 1'dir ya da kur çevriminden 1'in
    altındadır. Ölçülemezse TL raporlayan şirket için zorunlu olan TMS 29 varsayılır.
    """
    if group == "UFRS":
        return False
    y, _ = p
    opening, closing = items.get("4CBK", {}).get((y - 1, p[1])), items.get("4CBL", {}).get((y - 2, 12))
    base, now = cpi.get((y - 1, 12)), cpi.get(p)
    if not opening or not closing or not base or not now:
        return True
    return opening / closing >= (1 + now / base) / 2


def _ytd_margin(items: dict, period: tuple[int, int]) -> float | None:
    rev, op, dep = (items.get(c, {}).get(period) for c in ("3C", "3DF", "4B"))
    return _div(op + abs(dep or 0), rev) if op is not None else None


def _dividend_continuity(items: dict, p: tuple[int, int]) -> tuple[int, int] | None:
    """(temettü ödenen yıl, verisi olan yıl) — son 5 tamamlanmış yıl."""
    last = p[0] if p[1] == 12 else p[0] - 1
    paid = [items["4CBB"][(y, 12)] for y in range(last - DIVIDEND_YEARS + 1, last + 1) if (y, 12) in items.get("4CBB", {})]
    return (sum(v != 0 for v in paid), len(paid)) if len(paid) >= MIN_DIVIDEND_YEARS else None


def _div(a: float | None, b: float | None, positive_b: bool = True) -> float | None:
    if a is None or b is None or b == 0 or (positive_b and b < 0):
        return None
    return a / b


def financial_metrics(con: duckdb.DuckDBPyConnection, symbols: list[str]) -> pd.DataFrame:
    if not symbols:
        return pd.DataFrame()
    cpi = load_cpi(con)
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
                "margin_trend": None,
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
                # Yılbaşından bugüne marj, geçen yılın aynı dönemiyle: mevsimsellikten ve enflasyondan etkilenmez
                "margin_trend": (a - b if (a := _ytd_margin(items, p)) is not None
                                 and (b := _ytd_margin(items, prev_p)) is not None else None),
            }
        real = _inflation_adjusted(items, p, group, cpi)
        deflator = 1.0 if real else (cpi[p] / cpi[prev_p] if p in cpi and prev_p in cpi else None)
        dividends = _dividend_continuity(items, p)
        row.update({
            "div_paid_years": dividends[0] if dividends else None,
            "div_known_years": dividends[1] if dividends else None,
            "div_continuity": dividends[0] / dividends[1] if dividends else None,
            "symbol": sym,
            "fin_period": f"{p[0]}/{p[1]}",
            "financial_group": group,
            "net_income_ttm": ni_ttm,
            "equity": equity,
            "rev_growth": _growth(latest(rev_code, p), latest(rev_code, prev_p), deflator),
            "ni_growth": _growth(latest("3Z", p), latest("3Z", prev_p), deflator),
        })
        rows.append(row)
    return pd.DataFrame(rows)


def pb_history(con: duckdb.DuckDBPyConnection, universe: pd.DataFrame, as_of: dt.date | None = None) -> pd.DataFrame:
    """pb_own: bugünkü PD/DD / hissenin kendi geçmiş ara dönemlerindeki PD/DD medyanı.

    Geçmiş piyasa değeri, bugünkü değerin düzeltilmiş fiyatla geriye taşınmasıdır. Yıl sonu bilançoları kaynakta
    sonraki yılın parasıyla güncellendiği için kullanılmaz; ara dönemler kendi döneminin parasıyladır.
    """
    out = pd.DataFrame({"symbol": pd.Series(dtype=object), "pb_own": pd.Series(dtype=float)})
    if universe.empty:
        return out
    as_of = as_of or dt.date.today()
    eq = con.execute("SELECT symbol, period, value FROM financials WHERE item_code = '2O'").df()
    px = con.execute("""SELECT date, replace(symbol, '.IS', '') AS symbol, coalesce(adj_close, close) AS p
                        FROM prices WHERE symbol LIKE '%.IS' AND date <= ? ORDER BY date""", [as_of]).df()
    limit = settings()["prices"]["max_daily_move"]
    prices = {s: pd.Series(g["p"].values, index=pd.to_datetime(g["date"])).dropna() for s, g in px.groupby("symbol")}
    equity = {s: {_period_key(p): v for p, v in zip(g["period"], g["value"])} for s, g in eq.groupby("symbol")}
    rows = []
    for sym, cap in zip(universe["symbol"], universe["market_cap_mn_try"]):
        s, e = prices.get(sym), equity.get(sym)
        if s is None or s.empty or not e or not cap > 0:
            continue
        latest = max(e)
        ratios, start = [], None
        for (y, m), v in sorted(e.items()):
            end = pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0)
            near = s[(s.index <= end) & (s.index > end - pd.Timedelta(days=15))]
            if (y, m) == latest or m == 12 or v <= 0 or near.empty:
                continue
            start = start or near.index[-1]
            ratios.append(cap * 1e6 * near.iloc[-1] / s.iloc[-1] / v)
        if len(ratios) < MIN_PB_PERIODS or e[latest] <= 0:
            continue
        if (s[s.index >= start].pct_change(fill_method=None).abs() > limit).any():
            continue  # açıklanamayan sıçrama: geçmiş fiyat bugünküyle karşılaştırılamaz
        rows.append({"symbol": sym, "pb_own": cap * 1e6 / e[latest] / float(np.median(ratios))})
    return pd.DataFrame(rows) if rows else out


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
    info = con.execute("SELECT code, buy_days, sell_days, last_order_time, tefas_status FROM fund_info").df()
    out = out.merge(info, on="code", how="left")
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
