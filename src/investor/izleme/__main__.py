"""İzleme komut satırı.

    python -m investor.izleme durum            # portföy değeri, hedef sapması, uyarılar
    python -m investor.izleme hedef <öneri>    # hedef öneriyi seç (data/runs altındaki klasör adı)
    python -m investor.izleme aktar <öneri>    # öneriyi 'al' işlemleri olarak portföye aktar (portföy boşsa)
    python -m investor.izleme isabet          # geçmiş önerilerin bugüne kadarki getirisi
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys

import pandas as pd

from .. import store
from ..konjonktur.paket import latest_analysis
from . import isabet as I
from . import portfoy as P
from . import uyari as U


def _pct(x: float | None) -> str:
    return "–" if x is None or pd.isna(x) else f"%{x * 100:+.1f}".replace(".", ",")


def analysis_date() -> dt.date | None:
    p = latest_analysis()
    return dt.date.fromisoformat(p.parent.name) if p else None


def durum() -> int:
    con = store.connect()
    tx = P.load_transactions()
    v = P.value(con, tx)
    rid = P.load_settings().get("hedef_oneri")
    run = P.load_run(rid) if rid and rid in P.list_runs() else None
    print(f"Portföy değeri: {v.total:,.0f} TL · maliyet {v.cost:,.0f} TL · kâr/zarar {v.total - v.cost:+,.0f} TL "
          f"· gerçekleşen {v.realized:+,.0f} TL".replace(",", "."))
    print(f"Hedef öneri: {rid or 'seçilmedi'}\n")
    if run and v.total:
        t = U.plan_table(v, run)
        for r in t.itertuples():
            print(f"  {r.sinif:<38} hedef %{r.hedef:5.1f}  mevcut %{r.mevcut:5.1f}  fark {r.fark_puan:+5.1f}  "
                  f"işlem {r.islem_tl:+,.0f} TL".replace(",", "."))
        print()
    for a in U.check(con, v, run, analysis_date()):
        print(f"[{'UYARI' if a['seviye'] == 'uyari' else 'bilgi'}] {a['konu']}: {a['mesaj']}")
    return 0


def hedef(run_id: str) -> int:
    if run_id not in P.list_runs():
        print(f"Öneri bulunamadı: {run_id}")
        return 1
    s = P.load_settings()
    s["hedef_oneri"] = run_id
    P.save_settings(s)
    print(f"Hedef öneri: {run_id}")
    return 0


def aktar(run_id: str) -> int:
    if run_id not in P.list_runs():
        print(f"Öneri bulunamadı: {run_id}")
        return 1
    if len(P.load_transactions()):
        print("Portföyde zaten işlem var; aktarım yalnızca boş portföye yapılır (çift kayıt olmasın).")
        return 1
    tx = P.transactions_from_run(P.load_run(run_id))
    if tx.empty:
        print("Öneride tutar yok; aktarmak için öneriyi bir yatırım tutarıyla üret.")
        return 1
    print(f"{len(tx)} işlem yazıldı: {P.save_transactions(tx)}")
    return hedef(run_id)


def isabet() -> int:
    df = I.evaluate_all(store.connect())
    if df.empty:
        print("Kayıtlı öneri yok.")
        return 0
    for r in df.itertuples():
        if getattr(r, "hata", None) and isinstance(r.hata, str):
            print(f"{r.oneri}: okunamadı ({r.hata})")
            continue
        note = "" if r.yorumlanabilir else "  (kısa dönem, yorumlanmaz)"
        print(f"{r.oneri} · {r.tarih} · {r.gun} gün · sınıf {r.risk_sinifi} · {r.strateji}{note}\n"
              f"  portföy {_pct(r.portfoy)} | pasif kıyas {_pct(r.pasif_kiyas)} | seçim katkısı {_pct(r.secim_katkisi)}\n"
              f"  BIST 100 {_pct(r.bist100)} | para piyasası {_pct(r.para_piyasasi)} | USD/TRY {_pct(r.usdtry)} "
              f"| gram altın {_pct(r.gram_altin)} | BIST 100'ü geçen hisse {r.bist100u_gecen}/{r.hisse_sayisi}")
    return 0


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m investor.izleme", description="Portföy izleme")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("durum")
    sub.add_parser("isabet")
    for name in ("hedef", "aktar"):
        sub.add_parser(name).add_argument("oneri")
    a = ap.parse_args(argv)
    if a.cmd == "durum":
        return durum()
    if a.cmd == "isabet":
        return isabet()
    return hedef(a.oneri) if a.cmd == "hedef" else aktar(a.oneri)


if __name__ == "__main__":
    raise SystemExit(main())
