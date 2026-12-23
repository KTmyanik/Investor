"""python -m investor.konjonktur paket | dogrula [analiz.json] | son"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from .. import store
from ..engine.rules import load_rules
from . import paket as P
from .schema import validate

MAX_AGE_DAYS = 7


def check(path: Path) -> int:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    pkg_path = path.parent / "paket.json"
    sectors = None
    if pkg_path.exists():
        with open(pkg_path, encoding="utf-8") as f:
            sectors = set(json.load(f)["talimat"]["sektorler"])
    try:
        a, warnings = validate(data, load_rules()["tactical_band"], sectors)
    except Exception as e:  # noqa: BLE001 — doğrulama hatasını okunur biçimde göster
        print(f"GEÇERSİZ: {path}\n{e}")
        return 1
    age = (dt.date.today() - a.tarih).days
    print(f"GEÇERLİ: {path} (tarih {a.tarih}, {age} gün önce)")
    print(f"  Rejim: para politikası {a.rejim.para_politikasi}, enflasyon {a.rejim.enflasyon}, "
          f"kur {a.rejim.kur}, risk iştahı {a.rejim.risk_istahi}")
    print(f"  Taktik: {a.taktik or 'yok'}")
    print(f"  Sektör görüşleri: {a.sektor_gorusleri or 'yok'}")
    print(f"  Strateji önerisi: {a.strateji_onerisi}; kaynak sayısı {len(a.kaynaklar)}")
    for w in warnings:
        print(f"  UYARI: {w}")
    if age > MAX_AGE_DAYS:
        print(f"  UYARI: analiz {age} günlük; {MAX_AGE_DAYS} günden eski analizleri yenilemen önerilir")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Konjonktür analizi araçları")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("paket", help="piyasa veri paketini oluştur")
    v = sub.add_parser("dogrula", help="analiz.json dosyasını doğrula")
    v.add_argument("yol", nargs="?", type=Path)
    sub.add_parser("son", help="en son analiz dosyasının yolunu yaz")
    args = ap.parse_args(argv)

    if args.cmd == "paket":
        path = P.write(P.build(store.connect()))
        print(path)
        return 0
    if args.cmd == "son":
        p = P.latest_analysis()
        print(p or "Analiz yok")
        return 0 if p else 1
    path = args.yol or P.latest_analysis()
    if not path:
        print("Doğrulanacak analiz bulunamadı")
        return 1
    return check(path)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
