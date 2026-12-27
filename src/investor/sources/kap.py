"""KAP: hisselerin işlem gördüğü pazar, VBTS tedbirleri, şirket bildirimleri ve bilanço takvimi.

- Pazarlar sayfası, sayfaya gömülü JSON içinde her pazarın hisse kodlarını verir.
- Endeksler sayfası aynı biçimde her endeksin hisselerini verir (BIST Katılım Tüm: XKTUM).
- Bildirim sorgusu Borsa İstanbul'un duyurularını listeler. Volatilite Bazlı Tedbir Sistemi (VBTS)
  duyurusunun metninden hisse kodları, tedbir türü, başlangıç ve bitiş tarihi okunur.
- Aynı sorgu şirketlerin özel durum açıklamalarını (ODA) ve finansal raporlarını (FR) hisse koduyla verir.
- Beklenen bildirim sorgusu, her şirketin finansal raporu için son tarihi verir.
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

# Beklenen bildirim sorgusundaki "Finansal Rapor" konuları (şirket türüne göre ayrı kimlikler).
# Süzgeç olmadan sorgu faaliyet raporlarıyla dolup kayıt sınırına takılıyor.
REPORT_SUBJECT = "Finansal Rapor"
REPORT_SUBJECT_OIDS = [
    "4028328d6233239a01629b4d2e7250ea", "4028328d527de3ba01529cd6b804035e", "4028328d6233239a01629b523f5a5157",
    "4028328d537aad0a015383c58b8b451a", "4028328d6233239a01629b505b655131", "4028328d6233239a01629b54a273518d",
    "4028328d6233239a01629b53696e5177", "8aca490d4ef34a6f014ef36c878300de", "4028328d6233239a01629b4eeac75120",
    "8aca490d4ed89f8b014ed8d3cd1c012b", "8a8ae44e49f558ec014a04f3b49d0020",
]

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


def parse_index(page: str, code: str) -> list[str]:
    """Endeksler sayfası -> endeksteki hisse kodları."""
    m = re.search(r'\{"code":"' + re.escape(code) + r'","content":\[(.*?)\]', page.replace('\\"', '"'), re.S)
    symbols = sorted({c for codes in re.findall(r'"stockCode":"([^"]*)"', m[1]) for c in _codes(codes)}) if m else []
    if not symbols:
        raise ValueError(f"KAP Endeksler sayfasında {code} endeksinin hisseleri bulunamadı")
    return symbols


def parse_titles(page: str) -> dict[str, list[str]]:
    """Pazarlar sayfası -> şirket unvanı: hisse kodları (beklenen bildirim sorgusu kod vermiyor)."""
    out: dict[str, set[str]] = {}
    for codes, title in re.findall(r'"stockCode":"([^"]*)","title":"([^"]*)"', page.replace('\\"', '"')):
        out.setdefault(title, set()).update(_codes(codes))
    return {t: sorted(c) for t, c in out.items()}


def _codes(text: str | None) -> list[str]:
    return re.findall(r"[A-Z0-9]+", text or "")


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

    def fetch_index(self, code: str) -> pd.DataFrame:
        return pd.DataFrame({"index_code": code, "symbol": parse_index(self.http.get(f"{BASE}/Endeksler").text, code)})

    def _query(self, start: dt.date, end: dt.date, members: list[str], disclosure_class: str = "") -> list[dict]:
        body = {
            "fromDate": start.isoformat(), "toDate": end.isoformat(), "memberType": "",
            "mkkMemberOidList": members, "inactiveMkkMemberOidList": [], "disclosureClass": disclosure_class,
            "subjectList": [], "isLate": "", "mainSector": "", "sector": "", "subSector": "", "marketOid": "",
            "index": "", "bdkReview": "", "bdkMemberOidList": [], "year": "", "term": "", "ruleType": "",
            "period": "", "fromSrc": False, "srcCategory": "", "disclosureIndexList": [],
        }
        items = self.http.post(f"{BASE}/api/disclosure/members/byCriteria", json=body).json()
        if not isinstance(items, list):
            raise ValueError("KAP bildirim sorgusu beklenen biçimde yanıt vermedi")
        return items

    def list_vbts(self, start: dt.date, end: dt.date) -> list[dict]:
        """Tarih aralığındaki VBTS duyuruları: disclosure_id, published_at, related (hisse kodları)."""
        items = self._query(start, end, [BIST_MEMBER_OID])
        if not items:
            raise ValueError("KAP bildirim sorgusu Borsa İstanbul duyurularını döndürmedi")
        if len(items) >= RESULT_LIMIT:
            raise ValueError(f"KAP sorgusu {RESULT_LIMIT} kayıt sınırına ulaştı; sonuç eksik olabilir")
        return [{
            "disclosure_id": int(i["disclosureIndex"]),
            "published_at": dt.datetime.strptime(i["publishDate"], "%d.%m.%Y %H:%M:%S"),
            "related": set(_codes(i.get("relatedStocks"))),
        } for i in items if VBTS_SUMMARY in (i.get("summary") or "")]

    def fetch_vbts(self, item: dict) -> pd.DataFrame:
        """Tek duyurunun tedbir satırları. Metindeki hisseler bildirimin hisse listesiyle uyuşmalı."""
        rows = parse_vbts(self.http.get(f"{BASE}/Bildirim/{item['disclosure_id']}").text)
        found = {r["symbol"] for r in rows}
        if item["related"] and found != item["related"]:
            raise ValueError(f"metindeki hisseler {sorted(found)}, bildirimdeki {sorted(item['related'])}")
        return pd.DataFrame(rows).assign(disclosure_id=item["disclosure_id"], published_at=item["published_at"])

    def _query_split(self, start: dt.date, end: dt.date, disclosure_class: str) -> list[dict]:
        """Kayıt sınırına takılan aralığı ikiye bölerek sorar."""
        items = self._query(start, end, [], disclosure_class)
        if len(items) < RESULT_LIMIT:
            return items
        if start >= end:
            raise ValueError(f"KAP sorgusu {start} günü için {RESULT_LIMIT} kayıt sınırına ulaştı")
        mid = start + (end - start) // 2
        return (self._query_split(start, mid, disclosure_class)
                + self._query_split(mid + dt.timedelta(days=1), end, disclosure_class))

    def fetch_disclosures(self, start: dt.date, end: dt.date) -> pd.DataFrame:
        """Bütün şirketlerin özel durum açıklamaları ve finansal raporları, hisse başına bir satır.

        Sonradan düzeltilen sürüm (DUZELTILEN) alınmaz; yerine geçen (DUZENLENEN) alınır.
        """
        rows = []
        for cls in ("ODA", "FR"):
            items, day = [], start
            while day <= end:  # haftalık parçalar kayıt sınırının altında kalır
                items += self._query_split(day, min(day + dt.timedelta(days=6), end), cls)
                day += dt.timedelta(days=7)
            if cls == "ODA" and not items and (end - start).days >= 7:
                raise ValueError(f"KAP {start}–{end} için hiç özel durum açıklaması döndürmedi")
            for i in items:
                if i.get("modifyStatus") == "DUZELTILEN":
                    continue
                period = f"{i['year']} {i['ruleType']}" if i.get("year") and i.get("ruleType") else None
                for symbol in _codes(i.get("stockCodes")) or _codes(i.get("relatedStocks")):
                    rows.append({
                        "disclosure_id": int(i["disclosureIndex"]), "symbol": symbol,
                        "published_at": dt.datetime.strptime(i["publishDate"], "%d.%m.%Y %H:%M:%S"),
                        "subject": i["subject"].strip(), "summary": " ".join((i.get("summary") or "").split()),
                        "period": period, "corrected": i.get("modifyStatus") == "DUZENLENEN",
                    })
        cols = ["disclosure_id", "symbol", "published_at", "subject", "summary", "period", "corrected"]
        return pd.DataFrame(rows, columns=cols).drop_duplicates(["disclosure_id", "symbol"])

    def fetch_report_calendar(self, start: dt.date, end: dt.date) -> pd.DataFrame:
        """Beklenen finansal raporlar: symbol, period, due_date (bildirim için son gün)."""
        body = {
            "startDate": start.isoformat(), "endDate": end.isoformat(), "memberTypes": ["IGS"],
            "mkkMemberOidList": [], "disclosureClass": "FR", "subjects": REPORT_SUBJECT_OIDS, "mainSector": "",
            "sector": "", "subSector": "", "market": "", "index": "", "year": "", "term": "", "ruleType": "",
        }
        items = self.http.post(f"{BASE}/api/expected-disclosure-inquiry/company", json=body).json()
        if not isinstance(items, list) or not items:
            raise ValueError("KAP beklenen bildirim sorgusu sonuç döndürmedi")
        if len(items) >= RESULT_LIMIT:
            raise ValueError(f"KAP beklenen bildirim sorgusu {RESULT_LIMIT} kayıt sınırına ulaştı")
        titles = parse_titles(self.http.get(f"{BASE}/Pazarlar").text)
        rows = [{
            "symbol": symbol, "period": f"{i['year']} {i['ruleTypeTerm']}",
            "due_date": dt.datetime.strptime(i["endDate"], "%d.%m.%Y").date(),
        } for i in items if i["subject"].strip() == REPORT_SUBJECT for symbol in titles.get(i["kapTitle"], [])]
        if not rows:
            raise ValueError("beklenen finansal raporlar hisse kodlarıyla eşleştirilemedi")
        # Konsolide ve konsolide olmayan raporun süresi farklıysa erken olan alınır
        return pd.DataFrame(rows).groupby(["symbol", "period"], as_index=False)["due_date"].min()
