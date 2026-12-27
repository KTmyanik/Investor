"""DuckDB saklama katmanı.

Tüm tablolar birincil anahtarlıdır; yazma işlemleri INSERT OR REPLACE ile yapılır,
yani aynı veriyi tekrar çekmek kopya oluşturmaz (idempotent).
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import duckdb
import pandas as pd

from .config import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS fetch_log (
    source      VARCHAR,
    started_at  TIMESTAMP,
    finished_at TIMESTAMP,
    status      VARCHAR,       -- ok / error / skipped
    rows        BIGINT,
    message     VARCHAR
);

CREATE TABLE IF NOT EXISTS funds (
    code        VARCHAR PRIMARY KEY,
    title       VARCHAR,
    fund_type   VARCHAR,       -- YAT / BYF
    category    VARCHAR,       -- para_piyasasi, hisse, borclanma, altin, ...
    is_katilim  BOOLEAN,
    is_serbest  BOOLEAN,       -- nitelikli yatırımcıya yönelik serbest fon
    updated_at  TIMESTAMP
);

CREATE TABLE IF NOT EXISTS fund_prices (
    date        DATE,
    code        VARCHAR,
    price       DOUBLE,
    shares      DOUBLE,        -- tedavüldeki pay sayısı
    investors   BIGINT,        -- yatırımcı sayısı
    aum         DOUBLE,        -- portföy büyüklüğü (TL)
    PRIMARY KEY (date, code)
);

CREATE TABLE IF NOT EXISTS fund_allocation (
    date        DATE,
    code        VARCHAR,
    asset       VARCHAR,       -- TEFAS varlık kodu (HS, DT, VMTL, ...)
    weight      DOUBLE,        -- yüzde
    PRIMARY KEY (date, code, asset)
);

CREATE TABLE IF NOT EXISTS fund_info (
    code            VARCHAR PRIMARY KEY,
    buy_days        DOUBLE,    -- alış valörü (iş günü)
    sell_days       DOUBLE,    -- satış valörü: paranın hesaba geçmesi (iş günü)
    last_order_time VARCHAR,
    tefas_status    VARCHAR,
    updated_at      TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stock_indices (
    index_code VARCHAR,        -- XKTUM: BIST Katılım Tüm
    symbol     VARCHAR,
    updated_at TIMESTAMP,
    PRIMARY KEY (index_code, symbol)
);

CREATE TABLE IF NOT EXISTS price_repairs (
    symbol    VARCHAR PRIMARY KEY,   -- Yahoo sembolü
    jump_date DATE,                  -- düzeltmeden sonra kalan son sıçrama; NULL: hepsi düzeldi
    tried_at  TIMESTAMP
);

CREATE TABLE IF NOT EXISTS financial_misses (
    symbol   VARCHAR,
    period   VARCHAR,
    tried_at TIMESTAMP,        -- kaynakta bulunmayan eski yıllık tablo; her güncellemede yeniden istenmesin
    PRIMARY KEY (symbol, period)
);

CREATE TABLE IF NOT EXISTS stocks (
    symbol            VARCHAR PRIMARY KEY,
    name              VARCHAR,
    sector            VARCHAR,
    close             DOUBLE,
    market_cap_mn_try DOUBLE,
    market_cap_mn_usd DOUBLE,
    free_float_pct    DOUBLE,
    capital_mn_try    DOUBLE,
    updated_at        TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stock_markets (
    symbol     VARCHAR PRIMARY KEY,
    market     VARCHAR,        -- KAP'taki pazar adı: YILDIZ PAZAR, YAKIN İZLEME PAZARI, ...
    updated_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stock_measures (
    symbol        VARCHAR,
    measure       VARCHAR,     -- aciga_satis_kredi / brut_takas / emir_paketi / tek_fiyat
    start_date    DATE,
    end_date      DATE,        -- son gün dahil
    disclosure_id BIGINT,      -- KAP bildirim numarası
    published_at  TIMESTAMP,
    PRIMARY KEY (disclosure_id, symbol, measure)
);

CREATE TABLE IF NOT EXISTS stock_disclosures (
    disclosure_id BIGINT,      -- KAP bildirim numarası: kap.org.tr/tr/Bildirim/<no>
    symbol        VARCHAR,
    published_at  TIMESTAMP,
    subject       VARCHAR,     -- KAP konusu: Finansal Rapor, Özel Durum Açıklaması, ...
    summary       VARCHAR,
    period        VARCHAR,     -- yalnızca raporlarda: 2026 9 Aylık
    corrected     BOOLEAN,     -- önceki bir bildirimin düzeltilmiş hâli
    PRIMARY KEY (disclosure_id, symbol)
);

CREATE TABLE IF NOT EXISTS report_calendar (
    symbol   VARCHAR,
    period   VARCHAR,          -- 2026 Yıllık
    due_date DATE,             -- KAP'a göre finansal rapor için son gün
    PRIMARY KEY (symbol, period)
);

CREATE TABLE IF NOT EXISTS stock_ratios (
    snapshot_date DATE,
    symbol        VARCHAR,
    pe            DOUBLE,      -- F/K
    ev_ebitda     DOUBLE,      -- FD/FAVÖK
    ev_sales      DOUBLE,      -- FD/Satışlar
    pb            DOUBLE,      -- PD/DD
    last_period   VARCHAR,     -- oranların dayandığı son bilanço dönemi, ör. 9/2026
    PRIMARY KEY (snapshot_date, symbol)
);

CREATE TABLE IF NOT EXISTS prices (
    date      DATE,
    symbol    VARCHAR,         -- Yahoo sembolü: THYAO.IS, XU100.IS, USDTRY=X
    open      DOUBLE,
    high      DOUBLE,
    low       DOUBLE,
    close     DOUBLE,
    adj_close DOUBLE,
    volume    DOUBLE,
    PRIMARY KEY (date, symbol)
);

CREATE TABLE IF NOT EXISTS financials (
    symbol          VARCHAR,
    period          VARCHAR,   -- 2026/9 (yıl/çeyrek sonu ayı)
    item_code       VARCHAR,
    item_name       VARCHAR,
    value           DOUBLE,
    financial_group VARCHAR,   -- XI_29 / UFRS
    PRIMARY KEY (symbol, period, item_code)
);

CREATE TABLE IF NOT EXISTS macro (
    date   DATE,
    series VARCHAR,
    value  DOUBLE,
    PRIMARY KEY (date, series)
);
"""

TABLE_COLUMNS = {
    "funds": ["code", "title", "fund_type", "category", "is_katilim", "is_serbest", "updated_at"],
    "fund_prices": ["date", "code", "price", "shares", "investors", "aum"],
    "fund_allocation": ["date", "code", "asset", "weight"],
    "fund_info": ["code", "buy_days", "sell_days", "last_order_time", "tefas_status", "updated_at"],
    "stock_indices": ["index_code", "symbol", "updated_at"],
    "price_repairs": ["symbol", "jump_date", "tried_at"],
    "financial_misses": ["symbol", "period", "tried_at"],
    "stocks": ["symbol", "name", "sector", "close", "market_cap_mn_try", "market_cap_mn_usd",
               "free_float_pct", "capital_mn_try", "updated_at"],
    "stock_markets": ["symbol", "market", "updated_at"],
    "stock_measures": ["symbol", "measure", "start_date", "end_date", "disclosure_id", "published_at"],
    "stock_disclosures": ["disclosure_id", "symbol", "published_at", "subject", "summary", "period", "corrected"],
    "report_calendar": ["symbol", "period", "due_date"],
    "stock_ratios": ["snapshot_date", "symbol", "pe", "ev_ebitda", "ev_sales", "pb", "last_period"],
    "prices": ["date", "symbol", "open", "high", "low", "close", "adj_close", "volume"],
    "financials": ["symbol", "period", "item_code", "item_name", "value", "financial_group"],
    "macro": ["date", "series", "value"],
}


def connect(path: Path | str | None = None) -> duckdb.DuckDBPyConnection:
    p = Path(path) if path else db_path()
    if str(p) != ":memory:":
        p.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(p))
    con.execute(SCHEMA)
    return con


def upsert(con: duckdb.DuckDBPyConnection, table: str, df: pd.DataFrame) -> int:
    """DataFrame'i tabloya yazar; aynı birincil anahtarlı satırlar güncellenir."""
    if df is None or df.empty:
        return 0
    cols = TABLE_COLUMNS[table]
    missing = set(cols) - set(df.columns)
    if missing:
        raise ValueError(f"{table}: eksik kolonlar {sorted(missing)}")
    frame = df[cols]
    con.register("_incoming", frame)
    try:
        con.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) SELECT {', '.join(cols)} FROM _incoming")
    finally:
        con.unregister("_incoming")
    return len(frame)


def max_date(con: duckdb.DuckDBPyConnection, table: str, where: str = "", params: list | None = None,
             column: str = "date") -> dt.date | None:
    sql = f"SELECT max({column}) FROM {table}" + (f" WHERE {where}" if where else "")
    rows = con.execute(sql, params or []).fetchall()
    row = rows[0] if rows else None
    return row[0] if row and row[0] else None


def log_fetch(con: duckdb.DuckDBPyConnection, source: str, started: dt.datetime, status: str,
              rows: int, message: str = "") -> None:
    con.execute(
        "INSERT INTO fetch_log VALUES (?, ?, ?, ?, ?, ?)",
        [source, started, dt.datetime.now(), status, rows, message[:1000]],
    )
