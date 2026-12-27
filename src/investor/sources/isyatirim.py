"""İş Yatırım: BIST hisse evreni, değerleme oranları ve finansal tablolar.

- Temel Değerler sayfası tek istekte tüm hisseler için sektör, piyasa değeri, halka açıklık
  ve F/K, FD/FAVÖK, FD/Satışlar, PD/DD verir (HTML tabloları, Türkçe sayı biçimi).
- MaliTablo ucu tek istekte bir hissenin 4 dönemlik bilanço ve gelir tablosunu verir.
- HisseTekil ucu bölünme, sermaye artırımı ve temettüye göre düzeltilmiş günlük kapanışı verir. Yavaştır
  (hisse başına 4-12 sn); yalnızca Yahoo geçmişi bozuk olan hisseler için kullanılır.
Resmî bir API değildir; alan adları canlı yanıtlardan doğrulandı (2026-12-22).
"""
from __future__ import annotations

import datetime as dt
import io
import logging

import pandas as pd

from ..http import Http
from ..numbers import plain_float, tr_float

log = logging.getLogger(__name__)

FUNDAMENTALS_URL = "https://www.isyatirim.com.tr/tr-tr/analiz/hisse/Sayfalar/Temel-Degerler-Ve-Oranlar.aspx"
MALITABLO_URL = "https://www.isyatirim.com.tr/_layouts/15/IsYatirim.Website/Common/Data.aspx/MaliTablo"

HISSETEKIL_URL = "https://www.isyatirim.com.tr/_layouts/15/Isyatirim.Website/Common/Data.aspx/HisseTekil"

UNIVERSE_COLS = {
    "Kod": "symbol",
    "Hisse Adı": "name",
    "Sektör": "sector",
    "Kapanış (TL)": "close",
    "Piyasa Değeri (mn TL)": "market_cap_mn_try",
    "Piyasa Değeri (mn $)": "market_cap_mn_usd",
    "Halka Açıklık Oranı (%)": "free_float_pct",
    "Sermaye (mn TL)": "capital_mn_try",
}
RATIO_COLS = {
    "Kod": "symbol",
    "F/K": "pe",
    "FD/FAVÖK": "ev_ebitda",
    "FD/Satışlar": "ev_sales",
    "PD/DD": "pb",
    "Son Dönem": "last_period",
}
NUMERIC_UNIVERSE = ["close", "market_cap_mn_try", "market_cap_mn_usd", "free_float_pct", "capital_mn_try"]
NUMERIC_RATIOS = ["pe", "ev_ebitda", "ev_sales", "pb"]


def _find_table(tables: list[pd.DataFrame], required: set[str]) -> pd.DataFrame:
    for t in tables:
        if isinstance(t.columns, pd.MultiIndex):
            continue
        if required <= {str(c) for c in t.columns}:
            return t
    raise ValueError(f"İş Yatırım sayfasında beklenen tablo bulunamadı: {sorted(required)}")


def parse_fundamentals(html: str, snapshot: dt.date | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Temel Değerler sayfası -> (stocks, stock_ratios)."""
    # pandas'ın sayı tahmini Türkçe biçimde güvenilmez ("1.380" -> 1.38 olur). Binlik ayıracını kapatıp
    # ondalık ayıracını hiç geçmeyen bir karaktere ayarlıyoruz; böylece hücreler metin kalır ve
    # sayıları tr_float ile kendimiz ayrıştırırız.
    tables = pd.read_html(io.StringIO(html), thousands=None, decimal="|")
    uni = _find_table(tables, set(UNIVERSE_COLS))[list(UNIVERSE_COLS)].rename(columns=UNIVERSE_COLS)
    rat = _find_table(tables, set(RATIO_COLS))[list(RATIO_COLS)].rename(columns=RATIO_COLS)

    for c in NUMERIC_UNIVERSE:
        uni[c] = uni[c].map(tr_float)
    uni["symbol"] = uni["symbol"].str.strip()
    uni = uni[uni["symbol"].str.fullmatch(r"[A-Z0-9]{3,6}", na=False)].drop_duplicates("symbol")
    uni["updated_at"] = dt.datetime.now()

    for c in NUMERIC_RATIOS:
        rat[c] = rat[c].map(tr_float)
    rat["symbol"] = rat["symbol"].str.strip()
    rat = rat[rat["symbol"].isin(uni["symbol"])].drop_duplicates("symbol")
    rat["snapshot_date"] = snapshot or dt.date.today()
    return uni.reset_index(drop=True), rat.reset_index(drop=True)


def recent_quarters(n: int, today: dt.date | None = None, lag_days: int = 45) -> list[tuple[int, int]]:
    """Yayımlanmış olması beklenen son n çeyrek (yıl, ay) — en yeniden eskiye.

    Çeyrek sonundan `lag_days` gün geçmeden o çeyreğin tablosu beklenmez.
    """
    today = today or dt.date.today()
    year, month = today.year, ((today.month - 1) // 3) * 3  # içinde bulunulan çeyrekten önceki çeyrek sonu
    if month == 0:
        year, month = year - 1, 12
    # Gecikme kontrolü: çeyrek sonu + lag_days bugünden sonraysa bir çeyrek geri git
    q_end = dt.date(year, month, 28) + dt.timedelta(days=lag_days)
    if q_end > today:
        month -= 3
        if month <= 0:
            year, month = year - 1, month + 12
    out = []
    for _ in range(n):
        out.append((year, month))
        month -= 3
        if month <= 0:
            year, month = year - 1, month + 12
    return out


def parse_malitablo(payload: dict, symbol: str, periods: list[tuple[int, int]], group: str) -> pd.DataFrame:
    rows = []
    for item in payload.get("value") or []:
        code = item.get("itemCode")
        if not code:
            continue
        name = (item.get("itemDescTr") or "").strip()
        for i, (y, m) in enumerate(periods, start=1):
            v = plain_float(item.get(f"value{i}"))
            if v is None:
                continue
            rows.append({"symbol": symbol, "period": f"{y}/{m}", "item_code": code, "item_name": name,
                         "value": v, "financial_group": group})
    return pd.DataFrame(rows, columns=["symbol", "period", "item_code", "item_name", "value", "financial_group"])


def parse_adjusted(payload: dict) -> pd.DataFrame:
    """HisseTekil yanıtı -> date, adj_close."""
    rows = [{"date": dt.datetime.strptime(v["HGDG_TARIH"], "%d-%m-%Y").date(), "adj_close": plain_float(v["HGDG_KAPANIS"])}
            for v in payload.get("value") or []]
    df = pd.DataFrame(rows, columns=["date", "adj_close"])
    return df[df["adj_close"] > 0].drop_duplicates("date").sort_values("date").reset_index(drop=True)


class IsYatirimClient:
    def __init__(self, http: Http | None = None, pause: float = 0.5):
        self.http = http or Http(headers={"X-Requested-With": "XMLHttpRequest"}, pause=pause)

    def fetch_fundamentals(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        return parse_fundamentals(self.http.get(FUNDAMENTALS_URL).text)

    def fetch_adjusted_prices(self, symbol: str, start: dt.date, end: dt.date) -> pd.DataFrame:
        params = {"hisse": symbol, "startdate": f"{start:%d-%m-%Y}", "enddate": f"{end:%d-%m-%Y}"}
        return parse_adjusted(self.http.get(HISSETEKIL_URL, params=params).json())

    def fetch_financials(self, symbol: str, periods: list[tuple[int, int]], group: str = "XI_29") -> pd.DataFrame:
        """En fazla 4 dönemi tek istekte çeker; daha fazlası için 4'erli gruplar halinde çağırır."""
        frames = []
        for i in range(0, len(periods), 4):
            batch = periods[i:i + 4]
            params = {"companyCode": symbol, "exchange": "TRY", "financialGroup": group}
            # Uç her zaman 4 dönem ister; eksik kalan yuvalar son dönemle doldurulur, ayrıştırmada yok sayılır.
            padded = batch + [batch[-1]] * (4 - len(batch))
            for j, (y, m) in enumerate(padded, start=1):
                params[f"year{j}"] = y
                params[f"period{j}"] = m
            payload = self.http.get(MALITABLO_URL, params=params).json()
            if payload.get("ok") is False:
                raise ValueError(f"İş Yatırım MaliTablo hata ({symbol}): {payload.get('errorDescription', '')[:200]}")
            frames.append(parse_malitablo(payload, symbol, batch, group))
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
