"""TEFAS fon verileri.

TEFAS Nisan 2026'da sitesini yeniledi; eski /api/DB/BindHistoryInfo kapandı.
Yeni uçlar /api/funds/ altında, JSON gövdeli POST kabul ediyor. Resmî belgesi yok,
alan adları canlı yanıtlardan doğrulandı (2026-12-22).

Kısıtlar: tek istekte en fazla 1 aylık tarih aralığı; sık istekte 429.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any, Iterable

import pandas as pd

from ..config import settings
from ..http import Http, HttpError
from ..numbers import plain_float

log = logging.getLogger(__name__)

BASE = "https://www.tefas.gov.tr/api/funds/"
PRICES_EP = "fonGnlBlgSiraliGetirDosya"
ALLOCATION_EP = "dagilimSiraliGetirDosya"
HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/json",
    "Origin": "https://www.tefas.gov.tr",
    "Referer": "https://www.tefas.gov.tr/tr/fon-verileri",
}
INFO_EP = "fonProfilBilgiGetir"
ALLOCATION_META = {"tarih", "fonkodu", "fonunvan", "bilfiyat", "rn", "fontipi", "fonturaciklama"}

# Sıra önemli: ilk eşleşen kategori kazanır.
CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("para_piyasasi", ("PARA PİYASASI",)),
    ("altin", ("ALTIN", "KIYMETLİ MADEN")),
    ("yabanci_hisse", ("YABANCI HİSSE",)),
    ("hisse", ("HİSSE SENEDİ",)),
    ("eurobond", ("EUROBOND", "DIŞ BORÇLANMA", "YABANCI BORÇLANMA", "DÖVİZ CİNSİ")),
    ("borclanma", ("BORÇLANMA ARAÇLARI", "TAHVİL", "BONO", "KİRA SERTİFİKA", "SUKUK", "TLREF")),
    ("fon_sepeti", ("FON SEPETİ",)),
    ("degisken", ("DEĞİŞKEN",)),
    ("karma", ("KARMA",)),
    ("katilim", ("KATILIM",)),
    ("serbest", ("SERBEST",)),
]


def classify_fund(title: str) -> tuple[str, bool, bool]:
    """Fon unvanından kategori, katılım ve serbest fon bilgisini çıkarır."""
    t = (title or "").upper()
    category = "diger"
    for name, keys in CATEGORY_RULES:
        if any(k in t for k in keys):
            category = name
            break
    return category, "KATILIM" in t, "SERBEST" in t


def parse_date(value: Any) -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):  # epoch ms
        return dt.datetime.fromtimestamp(value / 1000, tz=dt.timezone.utc).date()
    s = str(value).strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def date_chunks(start: dt.date, end: dt.date, days: int) -> list[tuple[dt.date, dt.date]]:
    """[start, end] aralığını en fazla `days` günlük parçalara böler (iki uç dahil)."""
    if start > end:
        return []
    out = []
    cur = start
    while cur <= end:
        stop = min(cur + dt.timedelta(days=days - 1), end)
        out.append((cur, stop))
        cur = stop + dt.timedelta(days=1)
    return out


def _has_weekday(start: dt.date, end: dt.date) -> bool:
    return any((start + dt.timedelta(days=i)).weekday() < 5 for i in range((end - start).days + 1))


def request_body(fund_type: str, start: dt.date, end: dt.date, code: str | None = None) -> dict:
    return {
        "dil": "TR",
        "fonTipi": fund_type,
        "sfonTurKod": None,
        "fonKod": code,
        "fonGrup": None,
        "basTarih": start.strftime("%Y%m%d"),
        "bitTarih": end.strftime("%Y%m%d"),
        "fonTurKod": None,
        "fonUnvanTip": None,
        "kurucuKod": None,
        "fonTurAciklama": None,
    }


def parse_prices(rows: Iterable[dict], fund_type: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """resultList -> (funds, fund_prices) DataFrame'leri."""
    now = dt.datetime.now()
    funds: dict[str, dict] = {}
    prices = []
    for r in rows:
        code = (r.get("fonKodu") or "").strip()
        day = parse_date(r.get("tarih"))
        if not code or day is None:
            continue
        title = (r.get("fonUnvan") or "").strip()
        category, katilim, serbest = classify_fund(title)
        funds[code] = {"code": code, "title": title, "fund_type": fund_type, "category": category,
                       "is_katilim": katilim, "is_serbest": serbest, "updated_at": now}
        investors = plain_float(r.get("kisiSayisi"))
        prices.append({
            "date": day,
            "code": code,
            "price": plain_float(r.get("fiyat")),
            "shares": plain_float(r.get("tedPaySayisi")),
            "investors": int(investors) if investors is not None else None,
            "aum": plain_float(r.get("portfoyBuyukluk")),
        })
    return pd.DataFrame(list(funds.values())), pd.DataFrame(prices)


def parse_allocation(rows: Iterable[dict]) -> pd.DataFrame:
    """Geniş biçimli dağılım satırlarını (her varlık kodu ayrı alan) uzun biçime çevirir."""
    out = []
    for r in rows:
        code = (r.get("fonKodu") or "").strip()
        day = parse_date(r.get("tarih"))
        if not code or day is None:
            continue
        for key, value in r.items():
            if key.lower() in ALLOCATION_META:
                continue
            w = plain_float(value)
            if w is None or w == 0:
                continue
            out.append({"date": day, "code": code, "asset": key.upper(), "weight": w})
    return pd.DataFrame(out, columns=["date", "code", "asset", "weight"])


def parse_info(rows: list[dict]) -> dict | None:
    """Fon profili. Alan adları fon tarafına göredir: fonSatisValor sitede "Fon Satış Valörü" (yatırımcının
    satışı), fonGeriAlisValor "Fon Alış Valörü" olarak görünür (AAV sayfasıyla doğrulandı, 2026-12-27)."""
    if not rows:
        return None
    r = rows[0]
    return {"code": r["fonKodu"], "buy_days": plain_float(r["fonGeriAlisValor"]), "sell_days": plain_float(r["fonSatisValor"]),
            "last_order_time": r.get("sonIsSaat"), "tefas_status": r.get("tefasDurum")}


class TefasClient:
    def __init__(self, http: Http | None = None, pause: float | None = None):
        cfg = settings()["tefas"]
        self.retry_pause: float = cfg["retry_pause"]
        self.http = http or Http(headers=HEADERS, pause=cfg["request_pause"] if pause is None else pause,
                                 retry_pause=self.retry_pause)
        self.chunk_days: int = cfg["chunk_days"]

    def _post(self, endpoint: str, body: dict) -> list[dict]:
        data = self.http.post(BASE + endpoint, json=body).json()
        if not isinstance(data, dict):
            raise HttpError(f"TEFAS beklenmeyen yanıt: {str(data)[:200]}")
        if data.get("errorMessage"):
            raise HttpError(f"TEFAS hata: {data['errorMessage']}")
        return data.get("resultList") or []

    def _fetch_range(self, endpoint: str, fund_type: str, start: dt.date, end: dt.date,
                     code: str | None = None) -> list[dict]:
        rows: list[dict] = []
        for s, e in date_chunks(start, end, self.chunk_days):
            body = request_body(fund_type, s, e, code)
            chunk = self._post(endpoint, body)
            if not chunk and _has_weekday(s, e):
                # Boş yanıt kısıtlama (throttling) olabilir; bir kez daha dene.
                log.info("TEFAS %s %s %s-%s boş döndü, tekrar deneniyor", endpoint, fund_type, s, e)
                time.sleep(self.retry_pause)
                chunk = self._post(endpoint, body)
            log.info("TEFAS %s %s %s..%s: %d satır", endpoint, fund_type, s, e, len(chunk))
            rows.extend(chunk)
        return rows

    def fetch_info(self, code: str) -> dict | None:
        """Tek fonun valörü, son işlem saati ve TEFAS durumu."""
        return parse_info(self._post(INFO_EP, {"dil": "TR", "fonKodu": code}))

    def fetch_prices(self, fund_type: str, start: dt.date, end: dt.date,
                     code: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
        return parse_prices(self._fetch_range(PRICES_EP, fund_type, start, end, code), fund_type)

    def fetch_allocation(self, fund_type: str, start: dt.date, end: dt.date,
                         code: str | None = None) -> pd.DataFrame:
        return parse_allocation(self._fetch_range(ALLOCATION_EP, fund_type, start, end, code))
