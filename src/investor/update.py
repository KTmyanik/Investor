"""Veri güncelleme komutu.

    python -m investor.update                 # hepsi
    python -m investor.update --only funds    # yalnızca fonlar
    python -m investor.update --only stocks,prices

Adımlar: stocks (hisse evreni ve oranlar) -> kap (pazar, tedbirler ve BIST Katılım üyeliği) -> bildirimler
(şirket bildirimleri ve bilanço takvimi) -> prices -> financials -> funds -> fon_bilgi (valör) -> macro.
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
from .engine.data import load_funds
from .engine.funds import screen_funds
from .engine.rules import load_rules
from .sources import prices as prices_src
from .sources.evds import EvdsClient
from .sources.isyatirim import IsYatirimClient, recent_quarters
from .sources.kap import KapClient
from .sources.tefas import TefasClient

log = logging.getLogger("investor.update")
KATILIM_INDEX = "XKTUM"  # BIST Katılım Tüm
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
    # Tedbirlerden sonra: endeks sayfası bozulursa tedbir verisi yine güncel kalsın, eski üyelik listesi korunsun
    katilim = client.fetch_index(KATILIM_INDEX).assign(updated_at=dt.datetime.now())
    k = _replace(con, "stock_indices", katilim)
    if failed:  # okunamayan duyuru kaydedilmez, sonraki güncellemede yeniden denenir
        raise ValueError(f"{len(failed)} tedbir duyurusu okunamadı: " + "; ".join(failed))
    return f"{n} hissenin pazarı, {k} katılım hissesi, {len(items)} tedbir duyurusu ({len(new)} yeni)"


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

    total, batch, restated = 0, cfg["batch_size"], []
    for syms, start in groups:
        for i in range(0, len(syms), batch):
            part = syms[i:i + batch]
            df = prices_src.fetch_history(part, start, today)
            restated += _restated(con, df)
            total += store.upsert(con, "prices", df)
            log.info("Fiyat: %d/%d sembol, %d satır", min(i + batch, len(syms)), len(syms), len(df))
    if restated:  # bölünme ya da temettü: geçmişin tamamı yeni ölçekle yeniden alınır
        full_start = today - dt.timedelta(days=cfg["history_days"])
        for i in range(0, len(restated), batch):
            total += store.upsert(con, "prices", prices_src.fetch_history(restated[i:i + batch], full_start, today))
    msg = f"{len(symbols)} sembol, {total} satır"
    if restated:
        msg += f"; geçmişi yenilenen: {len(restated)}"
    return msg + _repair_jumps(con, [s for s in symbols if s not in cfg["benchmarks"]], cfg["max_daily_move"])


def _restated(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> list[str]:
    """Kayıtlı günlerin düzeltilmiş fiyatı değişen semboller.

    Bölünme ve temettüden sonra kaynak bütün geçmişi yeni ölçeğe çevirir. Yalnızca son günler yazılırsa eski
    satırlar eski ölçekte kalır ve araya yapay bir sıçrama girer. Son kayıtlı gün, gün içi fiyatla yazılmış
    olabileceği için karşılaştırmaya girmez.
    """
    if df.empty:
        return []
    old = con.execute("""SELECT symbol, date, adj_close AS old FROM prices WHERE symbol IN (SELECT unnest(?))
                         QUALIFY date < max(date) OVER (PARTITION BY symbol)""", [df["symbol"].unique().tolist()]).df()
    m = df.assign(date=pd.to_datetime(df["date"])).merge(old.assign(date=pd.to_datetime(old["date"])), on=["symbol", "date"])
    first = m.sort_values("date").groupby("symbol").first()
    return first.index[(first["adj_close"] / first["old"] - 1).abs() > 0.002].tolist()


def _repair_jumps(con: duckdb.DuckDBPyConnection, symbols: list[str], limit: float,
                  client: IsYatirimClient | None = None) -> str:
    """Günlük sınırı aşan hareketi olan hisselerin düzeltilmiş kapanışını İş Yatırım serisiyle değiştirir."""
    def jumps(syms: list[str]) -> dict[str, dt.date]:
        px = con.execute("SELECT symbol, date, adj_close FROM prices WHERE symbol IN (SELECT unnest(?))", [syms]).df()
        return {s: d.date() for s, d in prices_src.find_jumps(px, limit).groupby("symbol")["date"].max().items()}

    known = {s: (j, t) for s, j, t in con.execute("SELECT symbol, jump_date, tried_at FROM price_repairs").fetchall()}
    # Kaynakta da açıklanamayan sıçrama yeniden denenmez; yalnızca taze olay (kaynak gecikebilir) 7 gün denenir
    todo = {s: d for s, d in jumps(symbols).items()
            if not (s in known and known[s][0] == d and (known[s][1].date() - d).days > 7)}
    client = client or IsYatirimClient()
    fixed, left, failed = [], [], []
    for sym in todo:
        code = sym.removesuffix(".IS")
        own = con.execute("SELECT * FROM prices WHERE symbol = ? ORDER BY date", [sym]).df()
        try:
            src = client.fetch_adjusted_prices(code, own["date"].iloc[0].date(), own["date"].iloc[-1].date())
        except Exception as e:  # noqa: BLE001 — sonraki güncellemede yeniden denenir
            failed.append(code)
            log.warning("Düzeltilmiş fiyat alınamadı %s: %s", code, e)
            continue
        src["date"] = pd.to_datetime(src["date"]).astype(own["date"].dtype)
        merged = pd.merge_asof(own.drop(columns="adj_close"), src, on="date")
        if len(src) < 0.8 * len(own) or merged["adj_close"].isna().mean() > 0.05:
            failed.append(code)  # eksik seriyle iyi veriyi bozma
            continue
        merged = merged.dropna(subset=["adj_close"])
        store.upsert(con, "prices", merged)
        rest = jumps([sym]).get(sym)
        store.upsert(con, "price_repairs", pd.DataFrame(
            [{"symbol": sym, "jump_date": rest, "tried_at": dt.datetime.now()}]).astype({"jump_date": "datetime64[us]"}))
        (left if rest else fixed).append(code)
    return ((f"; geçmişi İş Yatırım'la düzeltilen: {', '.join(fixed)}" if fixed else "")
            + (f"; sıçraması açıklanamayan: {', '.join(left)}" if left else "")
            + (f"; düzeltilemeyen: {', '.join(failed)}" if failed else ""))


def update_financials(con: duckdb.DuckDBPyConnection) -> str:
    cfg = settings()["financials"]
    periods = recent_quarters(cfg["quarters"])
    wanted = {f"{y}/{m}" for y, m in periods}
    client = IsYatirimClient(pause=cfg["request_pause"])
    have = con.execute("SELECT symbol, list(DISTINCT period) FROM financials GROUP BY symbol").fetchall()
    have_map = {s: set(p) for s, p in have}
    # Temettü sürekliliği için daha eski yıl sonları. Kaynakta olmayanlar 90 gün yeniden istenmez.
    last_annual = max(y for y, m in periods if m == 12)
    annual = [(last_annual - i, 12) for i in range(cfg["annual_years"]) if (last_annual - i, 12) not in periods]
    missed = {(s, p) for s, p in con.execute("SELECT symbol, period FROM financial_misses WHERE tried_at > ?",
                                             [dt.datetime.now() - dt.timedelta(days=90)]).fetchall()}

    uni = _universe(con)
    total, failed = 0, []
    for k, (symbol, sector) in enumerate(uni.itertuples(index=False), start=1):
        old = have_map.get(symbol, set())
        missing = [(y, m) for y, m in periods if f"{y}/{m}" not in old]
        extra = [(y, m) for y, m in annual if f"{y}/{m}" not in old and (symbol, f"{y}/{m}") not in missed]
        if not missing and not extra:
            continue
        group = "UFRS" if sector in cfg["bank_sectors"] else "XI_29"
        try:
            df = _fetch_financials(client, symbol, missing + extra, group)
            got = set(df["period"]) if len(df) else set()
            newest = f"{periods[0][0]}/{periods[0][1]}"
            if newest in got and old:
                # Yeni rapor gelince kaynak eski dönemleri yeni raporun parasıyla günceller (TMS 29)
                again = _fetch_financials(client, symbol, [p for p in periods if f"{p[0]}/{p[1]}" not in got], group)
                df = pd.concat([df, again], ignore_index=True)
            if misses := [f"{y}/{m}" for y, m in extra if f"{y}/{m}" not in got]:
                store.upsert(con, "financial_misses", pd.DataFrame(
                    {"symbol": symbol, "period": misses, "tried_at": dt.datetime.now()}))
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


def _fetch_financials(client: IsYatirimClient, symbol: str, periods: list[tuple[int, int]], group: str) -> pd.DataFrame:
    if not periods:
        return pd.DataFrame()
    try:
        df = client.fetch_financials(symbol, periods, group)
    except ValueError:
        if group != "XI_29":
            raise
        df = pd.DataFrame()
    if df.empty and group == "XI_29":
        # Bankalar, sigorta vb. farklı formatla raporluyor olabilir
        df = client.fetch_financials(symbol, periods, "UFRS")
    return df


def update_fund_info(con: duckdb.DuckDBPyConnection, client: TefasClient | None = None) -> str:
    """Elemeyi geçen yatırım fonlarının valörü. BYF'ler borsada hisse gibi takas edilir, sorulmaz."""
    cfg, rules = settings()["tefas"], load_rules()
    client = client or TefasClient(pause=cfg["info_pause"])
    # Kapalı fonlar da sorulur; yoksa yeniden alıma açılan fon fark edilmez
    every = {**rules, "fund_filters": {**rules["fund_filters"], "exclude_closed": False}}
    ok, _ = screen_funds(load_funds(con, foreign_codes=rules["fund_filters"].get("foreign_asset_codes")), every)
    used = {c for s in rules["sleeves"].values() for c in s["categories"]}
    codes = ok.loc[(ok["fund_type"] == "YAT") & ok["category"].isin(used), "code"].tolist()
    fresh = {r[0] for r in con.execute("SELECT code FROM fund_info WHERE updated_at > ?", [
        dt.datetime.now() - dt.timedelta(days=cfg["info_max_age_days"])]).fetchall()}
    rows, failed = [], []
    for code in [c for c in codes if c not in fresh]:
        try:
            info = client.fetch_info(code)
        except Exception as e:  # noqa: BLE001 — kalanlar yine kaydedilsin
            info = None
            log.warning("Fon bilgisi alınamadı %s: %s", code, e)
        (rows.append(info) if info else failed.append(code))
        if len(failed) >= 5 and not rows:
            break  # uç kapanmış ya da engellenmiş; yüzlerce fonu tek tek deneme
    n = store.upsert(con, "fund_info", pd.DataFrame(rows).assign(updated_at=dt.datetime.now())) if rows else 0
    if failed and not rows:
        raise ValueError(f"TEFAS fon bilgisi vermedi (ör. {failed[0]})")
    return f"{len(codes)} fondan {n} valör yenilendi" + (f"; alınamayan: {', '.join(failed[:20])}" if failed else "")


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
    "fon_bilgi": update_fund_info,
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
