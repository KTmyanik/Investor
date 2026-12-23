"""Ayrıştırma testleri — ağ bağlantısı gerektirmez. Örnek yükler canlı yanıtların kısaltılmış halidir."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from investor.numbers import plain_float, tr_float
from investor.sources import evds, isyatirim, prices, tefas


# --- Sayılar -------------------------------------------------------------------
@pytest.mark.parametrize("raw,expected", [
    ("1.599,8", 1599.8), ("2,37", 2.37), ("-15,90", -15.9), ("460.230,0", 460230.0),
    ("4.560.000.000", 4560000000.0), ("675", 675.0), ("A/D", None), ("", None), (None, None),
    ("%28,1", 28.1), (3.5, 3.5),
])
def test_tr_float(raw, expected):
    assert tr_float(raw) == expected


def test_plain_float():
    assert plain_float("559178000000") == 559178000000.0
    assert plain_float("1.5") == 1.5
    assert plain_float(None) is None
    assert plain_float(float("nan")) is None


# --- TEFAS ---------------------------------------------------------------------
TEFAS_ROWS = [
    {"fonKodu": "AAL", "fonUnvan": "ATA PORTFÖY PARA PİYASASI (TL) FONU", "tarih": "2026-12-18",
     "fiyat": 3.864884, "tedPaySayisi": 304442569, "kisiSayisi": 3986, "portfoyBuyukluk": 1176635142.6,
     "borsaBultenFiyat": None},
    {"fonKodu": "AAL", "fonUnvan": "ATA PORTFÖY PARA PİYASASI (TL) FONU", "tarih": "2026-12-17",
     "fiyat": 3.86, "tedPaySayisi": 304000000, "kisiSayisi": 3980, "portfoyBuyukluk": 1175000000.0},
    {"fonKodu": "BOE", "fonUnvan": "AK PORTFÖY BIST 30 ENDEKSİ HİSSE SENEDİ YOĞUN BORSA YATIRIM FONU",
     "tarih": "20261218", "fiyat": 12.5, "tedPaySayisi": None, "kisiSayisi": None, "portfoyBuyukluk": 5e8},
    {"fonKodu": "", "tarih": "2026-12-18"},  # bozuk satır atlanmalı
]


def test_parse_prices():
    funds, fp = tefas.parse_prices(TEFAS_ROWS, "YAT")
    assert set(funds["code"]) == {"AAL", "BOE"}
    assert len(fp) == 3
    aal = fp[(fp.code == "AAL") & (fp.date == dt.date(2026, 12, 18))].iloc[0]
    assert aal.price == pytest.approx(3.864884)
    assert aal.investors == 3986
    boe = funds.set_index("code").loc["BOE"]
    assert boe.category == "hisse"
    assert fp[fp.code == "BOE"].iloc[0].date == dt.date(2026, 12, 18)


@pytest.mark.parametrize("title,category,katilim,serbest", [
    ("ATA PORTFÖY PARA PİYASASI (TL) FONU", "para_piyasasi", False, False),
    ("X PORTFÖY ALTIN KATILIM FONU", "altin", True, False),
    ("X PORTFÖY HİSSE SENEDİ SERBEST (TL) FON", "hisse", False, True),
    ("X PORTFÖY KISA VADELİ BORÇLANMA ARAÇLARI (TL) FONU", "borclanma", False, False),
    ("X PORTFÖY EUROBOND (USD) BORÇLANMA ARAÇLARI FONU", "eurobond", False, False),
    ("X PORTFÖY BİRİNCİ FON SEPETİ FONU", "fon_sepeti", False, False),
    ("X PORTFÖY DEĞİŞKEN FON", "degisken", False, False),
    ("X PORTFÖY SERBEST FON", "serbest", False, True),
    ("X PORTFÖY ÖZEL FON", "diger", False, False),
])
def test_classify_fund(title, category, katilim, serbest):
    assert tefas.classify_fund(title) == (category, katilim, serbest)


def test_parse_allocation():
    rows = [{"tarih": "2026-12-18", "fonKodu": "AAL", "fonUnvan": "X", "bilFiyat": 3.8,
             "bb": 0.0, "hs": 12.5, "vmtl": 60.0, "kh": None}]
    df = tefas.parse_allocation(rows)
    assert dict(zip(df.asset, df.weight)) == {"HS": 12.5, "VMTL": 60.0}


def test_date_chunks():
    chunks = tefas.date_chunks(dt.date(2026, 1, 1), dt.date(2026, 3, 1), 28)
    assert chunks[0] == (dt.date(2026, 1, 1), dt.date(2026, 1, 28))
    assert chunks[-1][1] == dt.date(2026, 3, 1)
    # Aralıklar boşluksuz ve çakışmasız
    for (_, e), (s, _) in zip(chunks, chunks[1:]):
        assert s == e + dt.timedelta(days=1)
    assert all((e - s).days < 28 for s, e in chunks)
    assert tefas.date_chunks(dt.date(2026, 2, 1), dt.date(2026, 1, 1), 28) == []


def test_request_body_dates():
    body = tefas.request_body("YAT", dt.date(2026, 12, 1), dt.date(2026, 12, 18))
    assert body["basTarih"] == "20261201" and body["bitTarih"] == "20261218"
    assert body["fonKod"] is None


# --- İş Yatırım ----------------------------------------------------------------
FUNDAMENTALS_HTML = """
<html><body>
<table><thead><tr><th>Kod</th><th>Hisse Adı</th><th>Sektör</th><th>Kapanış (TL)</th>
<th>Piyasa Değeri (mn TL)</th><th>Piyasa Değeri (mn $)</th><th>Halka Açıklık Oranı (%)</th><th>Sermaye (mn TL)</th></tr></thead>
<tbody>
<tr><td>THYAO</td><td>Türk Hava Yolları</td><td>Havayolları ve Hizm.</td><td>333,50</td><td>460.230,0</td><td>8.942,2</td><td>49,1</td><td>1.380,0</td></tr>
<tr><td>A1CAP</td><td>A1 Capital</td><td>Aracı Kurumlar</td><td>2,37</td><td>1.599,8</td><td>31,1</td><td>28,1</td><td>675,0</td></tr>
</tbody></table>
<table><thead><tr><th>Kod</th><th>Kapanış (TL)</th><th>F/K</th><th>FD/FAVÖK</th><th>FD/Satışlar</th><th>PD/DD</th><th>Son Dönem</th></tr></thead>
<tbody>
<tr><td>THYAO</td><td>333,50</td><td>3,1</td><td>6,1</td><td>0,8</td><td>0,4</td><td>9/2026</td></tr>
<tr><td>A1CAP</td><td>2,37</td><td>4,4</td><td>A/D</td><td>A/D</td><td>0,2</td><td>9/2026</td></tr>
</tbody></table>
</body></html>
"""


def test_parse_fundamentals():
    uni, rat = isyatirim.parse_fundamentals(FUNDAMENTALS_HTML, dt.date(2026, 12, 22))
    t = uni.set_index("symbol").loc["THYAO"]
    assert t.market_cap_mn_try == 460230.0
    assert t.free_float_pct == 49.1
    assert t.close == 333.5
    r = rat.set_index("symbol")
    assert r.loc["THYAO", "pe"] == 3.1
    assert r.loc["A1CAP", "ev_ebitda"] is None or pd.isna(r.loc["A1CAP", "ev_ebitda"])
    assert r.loc["A1CAP", "last_period"] == "9/2026"
    assert (rat.snapshot_date == dt.date(2026, 12, 22)).all()


@pytest.mark.parametrize("today,first", [
    (dt.date(2026, 12, 22), (2026, 9)),
    (dt.date(2027, 1, 10), (2026, 9)),    # 4. çeyrek tabloları henüz beklenmez
    (dt.date(2027, 2, 20), (2026, 12)),
    (dt.date(2026, 4, 1), (2025, 12)),
])
def test_recent_quarters(today, first):
    q = isyatirim.recent_quarters(5, today)
    assert q[0] == first
    assert len(q) == 5 and len(set(q)) == 5
    assert all(m in (3, 6, 9, 12) for _, m in q)


def test_parse_malitablo():
    payload = {"value": [
        {"itemCode": "1A", "itemDescTr": "Dönen Varlıklar", "value1": "559178000000", "value2": None},
        {"itemCode": "3C", "itemDescTr": "Satış Gelirleri", "value1": "100", "value2": "90"},
    ]}
    df = isyatirim.parse_malitablo(payload, "THYAO", [(2026, 9), (2026, 6)], "XI_29")
    assert len(df) == 3
    assert set(df.period) == {"2026/9", "2026/6"}
    assert df[(df.item_code == "1A")].value.iloc[0] == 559178000000.0


# --- Fiyatlar -------------------------------------------------------------------
def test_to_yahoo():
    assert prices.to_yahoo("THYAO") == "THYAO.IS"
    assert prices.to_yahoo("XU100.IS") == "XU100.IS"
    assert prices.to_yahoo("USDTRY=X") == "USDTRY=X"


def test_tidy_multi_symbol():
    idx = pd.to_datetime(["2026-12-21", "2026-12-22"])
    cols = pd.MultiIndex.from_product([["Adj Close", "Close", "High", "Low", "Open", "Volume"],
                                       ["GARAN.IS", "THYAO.IS"]])
    raw = pd.DataFrame(1.0, index=idx, columns=cols)
    raw[("Close", "THYAO.IS")] = [339.5, 333.5]
    raw.loc[idx[0], ("Close", "GARAN.IS")] = float("nan")  # eksik gün atlanmalı
    df = prices.tidy(raw, ["GARAN.IS", "THYAO.IS"])
    assert list(df.columns) == prices.COLUMNS
    assert len(df) == 3
    th = df[df.symbol == "THYAO.IS"].sort_values("date")
    assert th.close.tolist() == [339.5, 333.5]
    assert th.date.iloc[-1] == dt.date(2026, 12, 22)


# --- EVDS -----------------------------------------------------------------------
def test_build_series_url():
    url = evds.build_series_url("https://evds3.tcmb.gov.tr/igmevdsms-dis/", ["TP.DK.USD.A.YTL"],
                                dt.date(2026, 12, 1), dt.date(2026, 12, 20))
    assert url == ("https://evds3.tcmb.gov.tr/igmevdsms-dis/series=TP.DK.USD.A.YTL"
                   "&startDate=01-12-2026&endDate=20-12-2026&type=json")


def test_parse_series():
    payload = {"totalCount": 2, "items": [
        {"Tarih": "01-12-2026", "TP_DK_USD_A_YTL": "51.20", "UNIXTIME": {"$numberLong": "1"}},
        {"Tarih": "02-12-2026", "TP_DK_USD_A_YTL": None},
    ]}
    df = evds.parse_series(payload, ["TP.DK.USD.A.YTL"])
    assert len(df) == 1
    assert df.iloc[0].series == "TP.DK.USD.A.YTL" and df.iloc[0].value == 51.2


def test_evds_requires_key():
    with pytest.raises(evds.EvdsKeyMissing):
        evds.EvdsClient("")
