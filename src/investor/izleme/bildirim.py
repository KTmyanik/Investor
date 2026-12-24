"""KAP bildirimleri ve bilanço takvimi: izlenen hisseler için uyarılar ve liste.

Konuların önem sırası config/rules.yaml > monitoring altındadır (onemli_bildirimler, gurultu_bildirimler).
"""
from __future__ import annotations

import datetime as dt
from typing import Any

import duckdb
import pandas as pd

from ..engine.rules import load_rules

REPORT = "Finansal Rapor"
URL = "https://kap.org.tr/tr/Bildirim/"


def _alert(level: str, topic: str, msg: str) -> dict[str, str]:
    return {"seviye": level, "konu": topic, "mesaj": msg}


def recent(con: duckdb.DuckDBPyConnection, symbols: list[str], rules: dict[str, Any] | None = None,
           today: dt.date | None = None) -> pd.DataFrame:
    """Hisselerin son bildirimleri, yeniden eskiye; `onem`: rapor / onemli / diger. Gürültü konular atılır."""
    m = (rules or load_rules())["monitoring"]
    since = (today or dt.date.today()) - dt.timedelta(days=m["disclosure_days"])
    df = con.execute("""
        SELECT symbol, published_at, subject, summary, period, corrected, disclosure_id FROM stock_disclosures
        WHERE list_contains(?, symbol) AND published_at >= ? ORDER BY published_at DESC, disclosure_id DESC
    """, [list(symbols), since]).df()

    def level(subject: str) -> str:
        if subject == REPORT:
            return "rapor"
        if subject.startswith(tuple(m["onemli_bildirimler"])):
            return "onemli"
        return "gurultu" if subject.startswith(tuple(m["gurultu_bildirimler"])) else "diger"

    df["onem"] = [level(s) for s in df["subject"]]
    df["url"] = [f"{URL}{i}" for i in df["disclosure_id"]]
    return df[df["onem"] != "gurultu"].reset_index(drop=True)


def alerts(con: duckdb.DuckDBPyConnection, symbols: list[str], rules: dict[str, Any] | None = None,
           today: dt.date | None = None) -> list[dict[str, str]]:
    """Yeni finansal rapor ve önemli bildirimler, yaklaşan rapor tarihleri, veri tazeliği."""
    rules = rules or load_rules()
    m, today = rules["monitoring"], today or dt.date.today()
    if not symbols:
        return []
    updated = con.execute("SELECT max(finished_at) FROM fetch_log WHERE source = 'bildirimler' AND status = 'ok'").fetchone()[0]
    out = []
    if updated is None:
        return [_alert("bilgi", "KAP", "Şirket bildirimleri hiç alınmamış. Verileri güncelle.")]
    if (age := (today - updated.date()).days) > m["disclosures_max_age_days"]:
        out.append(_alert("bilgi", "KAP", f"Şirket bildirimleri {age} günlük; yeni bildirimler eksik olabilir. "
                                          "Verileri güncelle."))

    df = recent(con, symbols, rules, today)
    # Aynı hissenin aynı konudaki (rapor için aynı dönemdeki) bildirimleri tek uyarıda toplanır
    key = df["period"].fillna("").where(df["onem"] == "rapor", df["subject"])
    for (symbol, _), g in df[df["onem"] != "diger"].groupby(["symbol", key], sort=False):
        r = g.iloc[0]  # en yenisi
        link = f"[KAP]({r.url})"
        if r.onem == "rapor":
            what = f"{r.period or ''} finansal raporunu{' düzelterek' if r.corrected else ''}".strip()
            out.append(_alert("uyari", "Bilanço", f"{symbol} {what} {r.published_at:%d.%m.%Y} tarihinde yayımladı ({link}). "
                                                  "Hedef öneri daha eskiyse bu bilançoyu içermez."))
        else:
            more = f"; bu konuda {len(g)} bildirim var" if len(g) > 1 else ""
            text = f": {r.summary}" if r.summary and r.summary != r.subject else ""
            out.append(_alert("uyari", "KAP bildirimi", f"{symbol} · {r.published_at:%d.%m.%Y} · {r.subject}{text} ({link}{more})"))
    if n := int((df["onem"] == "diger").sum()):
        out.append(_alert("bilgi", "KAP", f"Son {m['disclosure_days']} günde {n} başka şirket bildirimi var; "
                                          "Şirket bildirimleri listesine bak."))

    due = con.execute("""
        SELECT due_date, period, string_agg(symbol, ', ' ORDER BY symbol) FROM report_calendar
        WHERE list_contains(?, symbol) AND due_date BETWEEN ? AND ? GROUP BY 1, 2 ORDER BY 1, 2
    """, [list(symbols), today, today + dt.timedelta(days=m["report_due_days"])]).fetchall()
    for day, period, names in due:
        out.append(_alert("bilgi", "Bilanço takvimi", f"{period} finansal raporu için son gün {day:%d.%m.%Y}: {names}."))
    return out
