"""KAP: hisselerin işlem gördüğü pazar ve VBTS tedbirleri.

- Pazarlar sayfası, sayfaya gömülü JSON içinde her pazarın hisse kodlarını verir.
- Bildirim sorgusu Borsa İstanbul'un duyurularını listeler. Volatilite Bazlı Tedbir Sistemi (VBTS)
  duyurusunun metninden hisse kodları, tedbir türü, başlangıç ve bitiş tarihi okunur.
Resmî ama belgelenmemiş uçlardır; biçim canlı yanıtlardan doğrulandı (2026-12-23). Biçim değişirse
sessizce boş dönmek yerine hata verilir.
"""
from __future__ import annotations

import datetime as dt
import html
import re

import pandas as pd

from ..http import Http

BASE = "https://kap.org.tr/tr"
BIST_MEMBER_OID = "4028e4a14bcf2a06014be4d7e6e256b6"  # Borsa İstanbul A.Ş.
RESULT_LIMIT = 2000  # sorgu daha fazlasını haber vermeden keser
VBTS_SUMMARY = "Volatilite Bazlı Tedbir"

# Tedbir türleri, hafiften ağıra. Ağır tedbir sürerken öncekiler de devam eder.
MEASURE_LABELS = {
    "aciga_satis_kredi": "açığa satış ve kredili işlem yasağı",
    "brut_takas": "brüt takas",
    "emir_paketi": "emir paketi",
    "tek_fiyat": "tek fiyat",
}
_MEASURE_PATTERNS = {
    "aciga_satis_kredi": "açığa satışa ve kredili işlemlere konu edilemeyecek",
    "brut_takas": "brüt takas uygulanacak",
    "emir_paketi": "emir paketi tedbiri ile işlem görecek",
    "tek_fiyat": "tek fiyat işlem yöntemi ile işlem görecek",
}
_MARKET_RE = re.compile(
    r'"financialMarketName":"PAY PİYASASI","marketOid":"[^"]*","marketNo":\d+,'
    r'"marketName":"([^"]*)","marketDetailContentList":\[(.*?)\]', re.S)
# "... kapsamında AAA.E ve BBB.E payları(nda) 23/11/2026 tarihli ... 22/12/2026 tarihli ... kadar <tedbir>."
_VBTS_RE = re.compile(
    r"kapsamında\s+((?:[A-Z0-9]+\.E(?:\s*,\s*|\s+ve\s+|\s+))+)pay\w*\s+"
    r"(\d{2}/\d{2}/\d{4}) tarihli[^.]*?(\d{2}/\d{2}/\d{4}) tarihli[^.]*?kadar\s+([^.]*)\.")


def parse_markets(page: str) -> pd.DataFrame:
    """Pazarlar sayfası -> symbol, market."""
    text = page.replace('\\"', '"')
    rows = {}
    for market, body in _MARKET_RE.findall(text):
        for codes in re.findall(r'"stockCode":"([^"]*)"', body):
            for code in codes.split(","):
                if code.strip():
                    rows[code.strip()] = market
    if not {"YILDIZ PAZAR", "YAKIN İZLEME PAZARI"} <= set(rows.values()):
        raise ValueError("KAP Pazarlar sayfasında beklenen pazar listeleri bulunamadı")
    return pd.DataFrame({"symbol": list(rows), "market": list(rows.values())})


def parse_vbts(page: str) -> list[dict]:
    """VBTS duyurusu -> her hisse için bir satır: symbol, measure, start_date, end_date."""
    text = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", page, flags=re.S)
    text = re.sub(r"\s+", " ", html.unescape(text))
    rows = {}
    for codes, start, end, action in _VBTS_RE.findall(text):
        measure = next((m for m, p in _MEASURE_PATTERNS.items() if p in action), None)
        if measure is None:
            raise ValueError(f"bilinmeyen tedbir türü: {action[:120]}")
        for symbol in re.findall(r"([A-Z0-9]+)\.E", codes):
            rows[symbol, measure] = {
                "symbol": symbol, "measure": measure,
                "start_date": dt.datetime.strptime(start, "%d/%m/%Y").date(),
                "end_date": dt.datetime.strptime(end, "%d/%m/%Y").date(),
            }
    if not rows:
        raise ValueError("tedbir metni okunamadı")
    return list(rows.values())


class KapClient:
    def __init__(self, http: Http | None = None, pause: float = 0.3):
        self.http = http or Http(pause=pause)

    def fetch_markets(self) -> pd.DataFrame:
        return parse_markets(self.http.get(f"{BASE}/Pazarlar").text)

    def list_vbts(self, start: dt.date, end: dt.date) -> list[dict]:
        """Tarih aralığındaki VBTS duyuruları: disclosure_id, published_at, related (hisse kodları)."""
        body = {
            "fromDate": start.isoformat(), "toDate": end.isoformat(), "memberType": "",
            "mkkMemberOidList": [BIST_MEMBER_OID], "inactiveMkkMemberOidList": [], "disclosureClass": "",
            "subjectList": [], "isLate": "", "mainSector": "", "sector": "", "subSector": "", "marketOid": "",
            "index": "", "bdkReview": "", "bdkMemberOidList": [], "year": "", "term": "", "ruleType": "",
            "period": "", "fromSrc": False, "srcCategory": "", "disclosureIndexList": [],
        }
        items = self.http.post(f"{BASE}/api/disclosure/members/byCriteria", json=body).json()
        if not isinstance(items, list) or not items:
            raise ValueError("KAP bildirim sorgusu Borsa İstanbul duyurularını döndürmedi")
        if len(items) >= RESULT_LIMIT:
            raise ValueError(f"KAP sorgusu {RESULT_LIMIT} kayıt sınırına ulaştı; sonuç eksik olabilir")
        return [{
            "disclosure_id": int(i["disclosureIndex"]),
            "published_at": dt.datetime.strptime(i["publishDate"], "%d.%m.%Y %H:%M:%S"),
            "related": set(re.findall(r"[A-Z0-9]+", i.get("relatedStocks") or "")),
        } for i in items if VBTS_SUMMARY in (i.get("summary") or "")]

    def fetch_vbts(self, item: dict) -> pd.DataFrame:
        """Tek duyurunun tedbir satırları. Metindeki hisseler bildirimin hisse listesiyle uyuşmalı."""
        rows = parse_vbts(self.http.get(f"{BASE}/Bildirim/{item['disclosure_id']}").text)
        found = {r["symbol"] for r in rows}
        if item["related"] and found != item["related"]:
            raise ValueError(f"metindeki hisseler {sorted(found)}, bildirimdeki {sorted(item['related'])}")
        return pd.DataFrame(rows).assign(disclosure_id=item["disclosure_id"], published_at=item["published_at"])
