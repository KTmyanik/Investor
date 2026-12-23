"""EVDS seri kodunu doğrula: python -m investor.evds_info TP.DK.USD.A.YTL"""
from __future__ import annotations

import json
import sys

from .config import evds_api_key
from .sources.evds import EvdsClient


def main(argv: list[str]) -> int:
    if not argv:
        print("Kullanım: python -m investor.evds_info <SERİ_KODU> [...]")
        return 2
    client = EvdsClient(evds_api_key() or "")
    for code in argv:
        print(json.dumps(client.series_info(code), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
