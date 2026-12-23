"""TCMB EVDS3 makro veri servisi.

Resmî kılavuz: https://evds3.tcmb.gov.tr/igmevdsms-dis/documents/showDocument?docId=16
- Taban adres: https://evds3.tcmb.gov.tr/igmevdsms-dis/
- Anahtar HTTP başlığında "key" adıyla gönderilir; yoksa 403.
- Tarih biçimi gg-aa-yyyy.

Not: Yanıt alanları (items, Tarih, seri kodunun noktaları "_" ile) kılavuz ve eski EVDS
davranışına göre yazıldı; anahtar alınınca canlı yanıtla doğrulanacak.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

import pandas as pd

from ..config import settings
from ..http import Http
from ..numbers import plain_float

log = logging.getLogger(__name__)

FREQUENCY = {"daily": 1, "business": 2, "weekly": 3, "biweekly": 4, "monthly": 5,
             "quarterly": 6, "semiannual": 7, "annual": 8}


class EvdsKeyMissing(RuntimeError):
    pass


def build_series_url(base: str, codes: list[str], start: dt.date, end: dt.date,
                     frequency: int | None = None) -> str:
    url = (f"{base}series={'-'.join(codes)}&startDate={start:%d-%m-%Y}&endDate={end:%d-%m-%Y}&type=json")
    if frequency:
        url += f"&frequency={frequency}"
    return url


def _parse_evds_date(s: str) -> dt.date | None:
    s = (s or "").strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%Y-%m", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    # Çeyreklik / dönemlik biçimler ("2026-Q3") burada desteklenmiyor
    return None


def parse_series(payload: dict[str, Any], codes: list[str]) -> pd.DataFrame:
    """{'items': [{'Tarih': '01-12-2026', 'TP_DK_USD_A_YTL': '42.1', ...}]} -> uzun DataFrame."""
    key_map = {c.replace(".", "_"): c for c in codes}
    rows = []
    for item in payload.get("items") or []:
        day = _parse_evds_date(item.get("Tarih"))
        if day is None:
            continue
        for field, code in key_map.items():
            v = plain_float(item.get(field))
            if v is not None:
                rows.append({"date": day, "series": code, "value": v})
    return pd.DataFrame(rows, columns=["date", "series", "value"])


class EvdsClient:
    def __init__(self, api_key: str, http: Http | None = None):
        if not api_key:
            raise EvdsKeyMissing("EVDS API anahtarı yok (config/secrets.yaml veya INVESTOR_EVDS_KEY)")
        self.base = settings()["evds"]["base_url"]
        self.http = http or Http(headers={"key": api_key, "Accept": "application/json"}, pause=0.5)

    def fetch(self, codes: list[str], start: dt.date, end: dt.date) -> pd.DataFrame:
        frames = []
        for code in codes:  # seri seri: hatalı bir kod diğerlerini bozmasın
            try:
                payload = self.http.get(build_series_url(self.base, [code], start, end)).json()
                frames.append(parse_series(payload, [code]))
            except Exception as e:  # noqa: BLE001 — tek seri hatası raporlanır, akış sürer
                log.warning("EVDS %s alınamadı: %s", code, e)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["date", "series", "value"])

    def series_info(self, code: str) -> Any:
        return self.http.get(f"{self.base}serieList/type=json&code={code}").json()
