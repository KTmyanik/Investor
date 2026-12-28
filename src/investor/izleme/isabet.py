"""Geçmiş önerilerin isabeti: öneri günü alınıp bugüne kadar tutulsaydı ne olurdu?

Her öneri için:
- Portföy getirisi: pozisyonların öneri günündeki fiyattan bugüne getirisi, gerçekleşen ağırlıklarla.
  Hisselerde temettü düzeltmeli kapanış kullanılır.
- Pasif kıyas: aynı varlık dağılımı endekslerle kurulsaydı (TL sabit = para piyasası fonları medyanı,
  döviz = USD/TRY, altın = gram altın, hisse = BIST 100, diğer = yarı para piyasası yarı BIST 100).
  Portföy − pasif kıyas = ürün seçiminin katkısı.
- Tek tek kıyaslar: BIST 100, para piyasası, USD/TRY, gram altın.
- Hisse isabeti: seçilen hisselerden kaçı BIST 100'ü geçti.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

import duckdb
import pandas as pd

from ..engine.rules import load_rules
from ..sources.tefas import classify_fund
from . import fiyat
from .portfoy import list_runs, load_run

MMF_MIN_AUM = 1e9


def _ret(s: pd.Series, start: dt.date, end: dt.date | None = None) -> float | None:
    """Başlangıç günündeki (ya da öncesindeki son) fiyattan bitişe getiri."""
    p0, _ = fiyat.at(s, start)
    p1, _ = fiyat.at(s, end)
    if not p0 or p1 is None:
        return None
    return p1 / p0 - 1


def money_market_return(con: duckdb.DuckDBPyConnection, start: dt.date, end: dt.date | None = None) -> float | None:
    """Büyük (≥1 mlr TL), serbest olmayan para piyasası fonlarının dönem getirisi medyanı."""
    funds = con.execute("SELECT code, title FROM funds").fetchall()
    codes = [c for c, t in funds if classify_fund(t)[0] == "para_piyasasi" and not classify_fund(t)[2]]
    if not codes:
        return None
    end = end or dt.date.today()
    df = con.execute(f"""
        WITH p AS (SELECT code, date, price, aum FROM fund_prices
                   WHERE code IN ({','.join('?' * len(codes))}) AND price > 0 AND date <= ?)
        SELECT code,
               arg_max(price, date) FILTER (WHERE date <= ?) AS p0,
               arg_max(price, date) AS p1,
               arg_max(aum, date) AS aum
        FROM p GROUP BY code
    """, [*codes, end, start]).df()
    df = df[(df["aum"] >= MMF_MIN_AUM) & df["p0"].notna()]
    if df.empty:
        return None
    return float((df["p1"] / df["p0"] - 1).median())


def money_market_series(con: duckdb.DuckDBPyConnection, start: dt.date) -> pd.Series:
    """money_market_return'ün gün gün hâli: başlangıçtan bu yana getiri medyanı (aynı fonlar)."""
    funds = con.execute("SELECT code, title FROM funds").fetchall()
    codes = [c for c, t in funds if classify_fund(t)[0] == "para_piyasasi" and not classify_fund(t)[2]]
    df = con.execute("SELECT date, code, price, aum FROM fund_prices WHERE list_contains(?, code) AND price > 0 ORDER BY date",
                     [codes]).df()
    if df.empty:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    aum = df.groupby("code")["aum"].last()
    p = df[df["code"].isin(aum[aum >= MMF_MIN_AUM].index)].pivot(index="date", columns="code", values="price")
    p.index = pd.to_datetime(p.index)
    p = p.reindex(p.index.union([pd.Timestamp(start)])).ffill()
    p = p[p.index >= pd.Timestamp(start)]
    p = p.loc[:, p.iloc[0].notna()]
    return (p / p.iloc[0] - 1).median(axis=1)


def benchmarks(con: duckdb.DuckDBPyConnection, start: dt.date, end: dt.date | None = None) -> dict[str, float | None]:
    return {
        "bist100": _ret(fiyat._yahoo(con, "XU100.IS", False), start, end),
        "para_piyasasi": money_market_return(con, start, end),
        "usdtry": _ret(fiyat.series(con, "doviz", "USD"), start, end),
        "gram_altin": _ret(fiyat.series(con, "altin", "GRAM"), start, end),
    }


def passive(weights: dict[str, float], b: dict[str, float | None]) -> float | None:
    proxy = {"tl_sabit": b["para_piyasasi"], "doviz": b["usdtry"], "altin": b["gram_altin"], "hisse": b["bist100"]}
    if b["para_piyasasi"] is not None and b["bist100"] is not None:
        proxy["diger"] = (b["para_piyasasi"] + b["bist100"]) / 2
    tot = sum(w for a, w in weights.items() if proxy.get(a) is not None)
    if not tot:
        return None
    return sum(w * proxy[a] for a, w in weights.items() if proxy.get(a) is not None) / tot


def evaluate(con: duckdb.DuckDBPyConnection, run_id: str, run: dict[str, Any] | None = None,
             end: dt.date | None = None) -> dict[str, Any]:
    run = run or load_run(run_id)
    # Öneri, veri tarihindeki fiyatlarla üretildi; getiriler o günden ölçülür
    vt = run.get("veri_tarihleri") or {}
    start = dt.date.fromisoformat((vt.get("fiyatlar") or run["olusturma"])[:10])
    fund_start = dt.date.fromisoformat((vt.get("fonlar") or run["olusturma"])[:10])
    rows = []
    for p in run["pozisyonlar"]:
        tur = "hisse" if p["tur"] == "hisse" else "fon"
        s = fiyat.series(con, tur, p["kod"], adjusted=True)
        r = _ret(s, start if tur == "hisse" else fund_start, end)
        rows.append({"dilim": p["dilim"], "tur": tur, "kod": p["kod"], "ad": p.get("ad"),
                     "agirlik": p.get("gercek_agirlik") or p.get("agirlik") or 0.0, "getiri": r})
    pos = pd.DataFrame(rows)
    ok = pos[pos["getiri"].notna()]
    covered = float(ok["agirlik"].sum() / pos["agirlik"].sum() * 100) if pos["agirlik"].sum() else 0.0
    port = float((ok["agirlik"] * ok["getiri"]).sum() / ok["agirlik"].sum()) if len(ok) and ok["agirlik"].sum() else None
    b = benchmarks(con, start, end)
    pas = passive(run["dagilim"]["gerceklesen"], b)
    eq = ok[ok["tur"] == "hisse"]
    beat = int((eq["getiri"] > b["bist100"]).sum()) if b["bist100"] is not None and len(eq) else None
    last_day = fiyat.at(fiyat._yahoo(con, "XU100.IS", False), end)[1]
    days = max((last_day.date() - start).days, 0) if last_day is not None else 0
    return {
        "oneri": run_id, "tarih": start, "gun": days,
        "risk_sinifi": run["risk"]["risk_class"], "strateji": run["strateji"]["etiket"],
        "konjonktur": bool(run.get("konjonktur")),
        "portfoy": port, "pasif_kiyas": pas,
        "secim_katkisi": (port - pas) if port is not None and pas is not None else None,
        **b,
        "hisse_sayisi": int(len(eq)), "bist100u_gecen": beat,
        "kapsam_yuzde": covered,
        "pozisyonlar": pos,
    }


def daily(con: duckdb.DuckDBPyConnection, run: dict[str, Any]) -> pd.DataFrame:
    """Önerinin, pasif kıyasın ve BIST 100'ün gün gün getirisi; son gün evaluate ile aynıdır."""
    vt = run.get("veri_tarihleri") or {}
    start = dt.date.fromisoformat((vt.get("fiyatlar") or run["olusturma"])[:10])
    fund_start = dt.date.fromisoformat((vt.get("fonlar") or run["olusturma"])[:10])
    bist = fiyat._yahoo(con, "XU100.IS", False)
    columns = ["portfoy", "pasif", "bist100"]
    if bist.empty or bist.index[-1].date() <= start:
        return pd.DataFrame(columns=columns, dtype=float)
    held = []
    for p in run["pozisyonlar"]:
        tur = "hisse" if p["tur"] == "hisse" else "fon"
        s = fiyat.series(con, tur, p["kod"], adjusted=True)
        base = fiyat.at(s, start if tur == "hisse" else fund_start)[0]
        if base:
            held.append((p.get("gercek_agirlik") or p.get("agirlik") or 0.0, s / base - 1))
    # evaluate'te uç gün verilmez: her seri kendi son fiyatına kadar gider
    end = max([bist.index[-1], *(s.index[-1] for _, s in held)])
    days = pd.date_range(start, end)

    def on_days(s: pd.Series) -> pd.Series:
        return s.reindex(s.index.union(days)).ffill().reindex(days)

    def since_start(s: pd.Series) -> pd.Series | None:
        base = fiyat.at(s, start)[0]
        return on_days(s / base - 1) if base else None

    total = sum(w for w, _ in held)
    marks = {"bist100": since_start(bist), "para_piyasasi": on_days(money_market_series(con, start)),
             "usdtry": since_start(fiyat.series(con, "doviz", "USD")),
             "gram_altin": since_start(fiyat.series(con, "altin", "GRAM"))}
    marks = {k: None if s is None or s.isna().all() else s for k, s in marks.items()}
    return pd.DataFrame({
        "portfoy": sum(w * on_days(s) for w, s in held) / total if total else None,
        "pasif": passive(run["dagilim"]["gerceklesen"], marks),
        "bist100": marks["bist100"],
    }, index=days, columns=columns)


def evaluate_all(con: duckdb.DuckDBPyConnection, end: dt.date | None = None) -> pd.DataFrame:
    rows = []
    for rid in list_runs():
        try:
            e = evaluate(con, rid, end=end)
        except Exception as ex:  # noqa: BLE001 — bozuk ya da eski biçimli kayıt tabloyu durdurmasın
            rows.append({"oneri": rid, "hata": str(ex)})
            continue
        e.pop("pozisyonlar")
        rows.append(e)
    df = pd.DataFrame(rows)
    if len(df) and "gun" in df:
        df["yorumlanabilir"] = df["gun"] >= load_rules()["monitoring"]["min_days_for_accuracy"]
    return df
