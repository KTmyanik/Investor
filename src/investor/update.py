"""Veri güncelleme komutu.

    python -m investor.update                 # hepsi
    python -m investor.update --only funds    # yalnızca fonlar
    python -m investor.update --only stocks,prices

Adımlar: stocks (hisse evreni ve oranlar) -> kap (pazar ve tedbirler) -> bildirimler (şirket bildirimleri
ve bilanço takvimi) -> prices -> financials -> funds -> macro.
Her adım bağımsızdır: biri hata verirse diğerleri yine çalışır; sonuçlar fetch_log tablosuna yazılır.
İlk çalıştırma geçmiş veriyi çektiği için uzun sürer; sonrakiler yalnızca eksik günleri çeker.
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from typing import Callable

import duckdb
import pandas as pd

from . import store
from .config import evds_api_key, settings
from .sources import prices as prices_src
from .sources.evds import EvdsClient
from .sources.isyatirim import IsYatirimClient, recent_quarters
from .sources.kap import KapClient
from .sources.tefas import TefasClient

log = logging.getLogger("investor.update")
OVERLAP_DAYS = 5  # son günlerdeki düzeltmeleri yakalamak için geriye taşma


def _universe(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    threshold = settings()["stocks"]["min_market_cap_mn_try"]
    return con.execute(
        "SELECT symbol, sector FROM stocks WHERE market_cap_mn_try >= ? ORDER BY market_cap_mn_try DESC",
        [threshold],
    ).df()


def update_stocks(con: duckdb.DuckDBPyConnection) -> str:
    uni, ratios = IsYatirimClient().fetch_fundamentals()
    n1 = store.upsert(con, "stocks", uni)
    n2 = store.upsert(con, "stock_ratios", ratios)
    return f"{n1} hisse, {n2} oran satırı"


def update_kap(con: duckdb.DuckDBPyConnection, client: KapClient | None = None) -> str:
    """Hisselerin pazarı ve VBTS tedbirleri. Daha önce okunan duyurular yeniden çekilmez."""
    client = client or KapClient()
    today = dt.date.today()
    markets = client.fetch_markets().assign(updated_at=dt.datetime.now())
    n = _replace(con, "stock_markets", markets)  # pazarı değişen ya da kottan çıkan hissenin eski kaydı kalmasın

    known = {r[0] for r in con.execute("SELECT DISTINCT disclosure_id FROM stock_measures").fetchall()}
    items = client.list_vbts(today - dt.timedelta(days=settings()["kap"]["lookback_days"]), today)
    new = [i for i in items if i["disclosure_id"] not in known]
    failed = []
    for item in new:
        try:
            store.upsert(con, "stock_measures", client.fetch_vbts(item))
        except Exception as e:  # noqa: BLE001 — kalan duyurular yine kaydedilsin
            failed.append(f"{item['disclosure_id']} ({', '.join(sorted(item['related']))}): {e}")
    if failed:  # okunamayan duyuru kaydedilmez, sonraki güncellemede yeniden denenir
        raise ValueError(f"{len(failed)} tedbir duyurusu okunamadı: " + "; ".join(failed))
    return f"{n} hissenin pazarı, {len(items)} tedbir duyurusu ({len(new)} yeni)"


def _replace(con: duckdb.DuckDBPyConnection, table: str, df: pd.DataFrame) -> int:
    """Tablonun tamamını yeniler; yazma başarısız olursa eski içerik kalır."""
    con.execute("BEGIN")
    try:
        con.execute(f"DELETE FROM {table}")
        n = store.upsert(con, table, df)
        con.execute("COMMIT")
        return n
    except Exception:
        con.execute("ROLLBACK")
        raise


def update_disclosures(con: duckdb.DuckDBPyConnection, client: KapClient | None = None) -> str:
    """Şirket bildirimleri ve finansal rapor takvimi (izleme uyarıları için)."""
    client, cfg = client or KapClient(), settings()["kap"]
    today = dt.date.today()
    start = today - dt.timedelta(days=cfg["disclosure_history_days"])
    last = con.execute("SELECT max(published_at) FROM stock_disclosures").fetchone()[0]
    if last:  # yakın geçmiş yeniden okunur: sonradan düzeltilen bildirimler yakalansın
        start = max(start, last.date() - dt.timedelta(days=cfg["disclosure_overlap_days"]))
    df = client.fetch_disclosures(start, today)
    con.execute("DELETE FROM stock_disclosures WHERE published_at >= ?", [start])
    n = store.upsert(con, "stock_disclosures", df)
    calendar = client.fetch_report_calendar(today, today + dt.timedelta(days=cfg["calendar_days"]))
    m = _replace(con, "report_calendar", calendar)
    return f"{start} sonrası {n} bildirim satırı, {m} beklenen finansal rapor"


def update_prices(con: duckdb.DuckDBPyConnection) -> str:
    cfg = settings()["prices"]
    today = dt.date.today()
    symbols = [prices_src.to_yahoo(s) for s in _universe(con)["symbol"]] + list(cfg["benchmarks"])
    if len(symbols) == len(cfg["benchmarks"]):
        log.warning("Hisse evreni boş; önce 'stocks' adımını çalıştırın. Yalnızca kıyas serileri çekiliyor.")
    last = dict(con.execute("SELECT symbol, max(date) FROM prices GROUP BY symbol").fetchall())

    new = [s for s in symbols if s not in last]
    old = [s for s in symbols if s in last]
    groups: list[tuple[list[str], dt.date]] = []
    if new:
        groups.append((new, today - dt.timedelta(days=cfg["history_days"])))
    if old:
        groups.append((old, min(last[s] for s in old) - dt.timedelta(days=OVERLAP_DAYS)))

    total, batch = 0, cfg["batch_size"]
    for syms, start in groups:
        for i in range(0, len(syms), batch):
            part = syms[i:i + batch]
            df = prices_src.fetch_history(part, start, today)
            total += store.upsert(con, "prices", df)
            log.info("Fiyat: %d/%d sembol, %d satır", min(i + batch, len(syms)), len(syms), len(df))
    return f"{len(symbols)} sembol, {total} satır"


def update_financials(con: duckdb.DuckDBPyConnection) -> str:
    cfg = settings()["financials"]
    periods = recent_quarters(cfg["quarters"])
    wanted = {f"{y}/{m}" for y, m in periods}
    client = IsYatirimClient(pause=cfg["request_pause"])
    have = con.execute("SELECT symbol, list(DISTINCT period) FROM financials GROUP BY symbol").fetchall()
    have_map = {s: set(p) for s, p in have}

    uni = _universe(con)
    total, failed = 0, []
    for k, (symbol, sector) in enumerate(uni.itertuples(index=False), start=1):
        missing = [(y, m) for y, m in periods if f"{y}/{m}" not in have_map.get(symbol, set())]
        if not missing:
            continue
        group = "UFRS" if sector in cfg["bank_sectors"] else "XI_29"
        try:
            try:
                df = client.fetch_financials(symbol, missing, group)
            except ValueError:
                if group != "XI_29":
                    raise
                df = pd.DataFrame()
            if df.empty and group == "XI_29":
                # Bankalar, sigorta vb. farklı formatla raporluyor olabilir
                df = client.fetch_financials(symbol, missing, "UFRS")
            total += store.upsert(con, "financials", df)
        except Exception as e:  # noqa: BLE001
            failed.append(symbol)
            log.warning("Finansal tablo alınamadı %s: %s", symbol, e)
        if k % 25 == 0:
            log.info("Finansal tablolar: %d/%d hisse", k, len(uni))
    msg = f"{len(uni)} hisse, {total} satır, dönemler {min(wanted)}..{max(wanted)}"
    if failed:
        msg += f"; alınamayan: {', '.join(failed[:20])}"
    return msg


def update_funds(con: duckdb.DuckDBPyConnection) -> str:
    cfg = settings()["tefas"]
    today = dt.date.today()
    client = TefasClient()
    parts = []
    for fund_type in cfg["fund_types"]:
        last = store.max_date(
            con, "fund_prices",
            "code IN (SELECT code FROM funds WHERE fund_type = ?)", [fund_type],
        )
        start = (last - dt.timedelta(days=OVERLAP_DAYS)) if last else today - dt.timedelta(days=cfg["history_days"])
        funds, fund_prices = client.fetch_prices(fund_type, start, today)
        store.upsert(con, "funds", funds)
        n = store.upsert(con, "fund_prices", fund_prices)
        msg = f"{fund_type}: {len(funds)} fon, {n} fiyat"
        if cfg.get("allocation"):
            alloc = client.fetch_allocation(fund_type, today - dt.timedelta(days=7), today)
            msg += f", {store.upsert(con, 'fund_allocation', alloc)} dağılım"
        parts.append(msg)
    return "; ".join(parts)


def update_macro(con: duckdb.DuckDBPyConnection) -> str:
    key = evds_api_key()
    if not key:
        raise _Skip("EVDS anahtarı yok; config/secrets.yaml dosyasına evds_api_key ekleyin")
    cfg = settings()["evds"]
    today = dt.date.today()
    last = dict(con.execute("SELECT series, max(date) FROM macro GROUP BY series").fetchall())
    client = EvdsClient(key)
    frames, empty = [], []
    for code in cfg["series"]:
        # Seri bazında başlangıç: yeni eklenen seri tüm geçmişi çeker. Aylık seriler geç
        # yayımlandığı ve düzeltildiği için geriye 60 gün taşma.
        start = (last[code] - dt.timedelta(days=60)) if code in last else today - dt.timedelta(days=cfg["history_days"])
        df = client.fetch([code], start, today)
        (frames.append(df) if len(df) else empty.append(code))
    n = store.upsert(con, "macro", pd.concat(frames, ignore_index=True)) if frames else 0
    return f"{n} satır" + (f"; veri gelmeyen seriler: {', '.join(empty)}" if empty else "")


class _Skip(Exception):
    pass


STEPS: dict[str, Callable[[duckdb.DuckDBPyConnection], str]] = {
    "stocks": update_stocks,
    "kap": update_kap,
    "bildirimler": update_disclosures,
    "prices": update_prices,
    "financials": update_financials,
    "funds": update_funds,
    "macro": update_macro,
}


def run(only: list[str] | None = None, con: duckdb.DuckDBPyConnection | None = None) -> list[tuple[str, str, str]]:
    con = con or store.connect()
    results = []
    for name, step in STEPS.items():
        if only and name not in only:
            continue
        started = dt.datetime.now()
        log.info("== %s başlıyor", name)
        try:
            msg = step(con)
            status, rows = "ok", 0
        except _Skip as e:
            msg, status, rows = str(e), "skipped", 0
        except Exception as e:  # noqa: BLE001
            log.exception("%s başarısız", name)
            msg, status, rows = f"{type(e).__name__}: {e}", "error", 0
        store.log_fetch(con, name, started, status, rows, msg)
        results.append((name, status, msg))
        log.info("== %s: %s — %s (%.0f sn)", name, status, msg, (dt.datetime.now() - started).total_seconds())
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Investor veri güncelleme")
    parser.add_argument("--only", help=f"virgülle ayrılmış adımlar: {','.join(STEPS)}")
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)
    only = [s.strip() for s in args.only.split(",")] if args.only else None
    if only and (bad := set(only) - set(STEPS)):
        parser.error(f"bilinmeyen adım: {', '.join(sorted(bad))}")

    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("yfinance").setLevel(logging.ERROR)

    results = run(only)
    print("\nÖzet:")
    for name, status, msg in results:
        print(f"  {name:<11} {status:<8} {msg}")
    return 1 if any(s == "error" for _, s, _ in results) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
