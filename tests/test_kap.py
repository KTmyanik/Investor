"""KAP: pazar listesi, VBTS duyurusu ayrıştırma ve tedbirlerin hisse evrenine bağlanması.

Duyuru metinleri gerçek KAP bildirimlerindeki kalıplardır (Kasım–Aralık 2026).
"""
from __future__ import annotations

import datetime as dt

import httpx
import pandas as pd
import pytest

from investor import store
from investor.engine import data as D
from investor.sources import kap
from investor.update import update_kap

PRE = "<div>Sermaye Piyasası Kurulu kararı uyarınca devreye alınan Volatilite Bazlı Tedbir Sistemi (VBTS) kapsamında "
DATES = "23/11/2026 tarihli işlemlerden (seans başından) 22/12/2026 tarihli işlemlere (seans sonuna) kadar "
PRIOR = (" İlgili payda halihazırda uygulanmakta olan ve VBTS kapsamında önceki aşamalarda tanımlanan tedbirler de "
         "(açığa satış ve kredili işlem yasağı, brüt takas ve emir paketi tedbirleri) devam edecektir.</div>")


@pytest.mark.parametrize("codes,action,measure", [
    ("OZATD.E, IEYHO.E ve TEHOL.E payları ", "açığa satışa ve kredili işlemlere konu edilemeyecektir.", "aciga_satis_kredi"),
    ("MAGEN.E paylarında ", "brüt takas uygulanacaktır." + PRIOR, "brut_takas"),
    ("IDGYO.E paylarında ", "emir paketi tedbiri ile işlem görecektir." + PRIOR, "emir_paketi"),
    ("IDGYO.E payları ", "tek fiyat işlem yöntemi ile işlem görecektir." + PRIOR, "tek_fiyat"),
])
def test_parse_vbts(codes, action, measure):
    page = PRE + codes + DATES + action
    rows = kap.parse_vbts(page + "<script>" + page + "</script>")
    assert {r["measure"] for r in rows} == {measure}
    assert [r["symbol"] for r in rows] == [c.strip(" ,").removesuffix(".E") for c in codes.split() if ".E" in c]
    assert rows[0]["start_date"] == dt.date(2026, 11, 23) and rows[0]["end_date"] == dt.date(2026, 12, 22)


def test_parse_vbts_fails_loudly():
    with pytest.raises(ValueError, match="bilinmeyen tedbir"):
        kap.parse_vbts(PRE + "AAA.E payları " + DATES + "yeni bir kurala tabi olacaktır.")
    with pytest.raises(ValueError, match="okunamadı"):
        kap.parse_vbts("<div>başka bir metin</div>")


def market(name: str, *codes: str) -> str:
    items = ",".join(f'{{"stockCode":"{c}","title":"X"}}' for c in codes)
    return ('{"financialMarketName":"PAY PİYASASI","marketOid":"A1","marketNo":1,'
            f'"marketName":"{name}","marketDetailContentList":[{items}]}}').replace('"', '\\"')


def test_parse_markets():
    page = market("YILDIZ PAZAR", "THYAO", "ISATR, ISBTR") + market("YAKIN İZLEME PAZARI", "ATEKS")
    m = kap.parse_markets(page).set_index("symbol")["market"]
    assert m["ISBTR"] == "YILDIZ PAZAR" and m["ATEKS"] == "YAKIN İZLEME PAZARI" and len(m) == 4
    with pytest.raises(ValueError):
        kap.parse_markets("<html></html>")


class FakeHttp:
    def __init__(self, payload):
        self.payload = payload

    def post(self, url, **kw):
        return httpx.Response(200, json=self.payload)

    def get(self, url, **kw):
        return httpx.Response(200, text=PRE + "AAA.E payları " + DATES + "açığa satışa ve kredili işlemlere konu edilemeyecektir.")


def item(**kw):
    return {"disclosureIndex": 1, "publishDate": "20.11.2026 18:38:34", "relatedStocks": "AAA, BBB",
            "summary": "Pay Piyasasında Volatilite Bazlı Tedbir Sistemi", **kw}


def test_list_vbts_filters_and_rejects_truncated_result():
    c = kap.KapClient(FakeHttp([item(), item(disclosureIndex=2, summary="Devre kesici")]))
    got = c.list_vbts(dt.date(2026, 11, 1), dt.date(2026, 12, 1))
    assert [g["disclosure_id"] for g in got] == [1] and got[0]["related"] == {"AAA", "BBB"}
    for bad in ([], [item()] * kap.RESULT_LIMIT):
        with pytest.raises(ValueError):
            kap.KapClient(FakeHttp(bad)).list_vbts(dt.date(2026, 11, 1), dt.date(2026, 12, 1))


def test_fetch_vbts_checks_symbols_against_disclosure():
    c = kap.KapClient(FakeHttp([item()]))
    got = c.list_vbts(dt.date(2026, 11, 1), dt.date(2026, 12, 1))[0]
    with pytest.raises(ValueError, match="bildirimdeki"):  # metinde yalnızca AAA var
        c.fetch_vbts(got)


@pytest.fixture
def con():
    c = store.connect(":memory:")
    c.execute("INSERT INTO stocks (symbol) VALUES ('AAA'), ('BBB'), ('CCC')")
    yield c
    c.close()


def measure_row(symbol, measure, end, disclosure_id, published):
    return {"symbol": symbol, "measure": measure, "start_date": published + dt.timedelta(days=1), "end_date": end,
            "disclosure_id": disclosure_id, "published_at": dt.datetime.combine(published, dt.time(18))}


def test_load_stocks_picks_heaviest_active_measure(con):
    day = dt.date
    store.upsert(con, "stock_measures", pd.DataFrame([
        measure_row("AAA", "aciga_satis_kredi", day(2027, 1, 8), 1, day(2026, 12, 1)),
        measure_row("AAA", "brut_takas", day(2026, 12, 31), 2, day(2026, 12, 10)),
        measure_row("BBB", "tek_fiyat", day(2026, 12, 22), 3, day(2026, 11, 20)),
        measure_row("CCC", "brut_takas", day(2027, 1, 20), 4, day(2026, 12, 23)),  # yarın başlayacak
    ]))

    def measures(as_of):
        df = D.load_stocks(con, as_of).set_index("symbol")
        assert len(df) == 3
        return df["measure"].dropna().to_dict()

    assert measures(day(2026, 12, 23)) == {"AAA": "brut_takas", "CCC": "brut_takas"}
    assert measures(day(2026, 12, 22)) == {"AAA": "brut_takas", "BBB": "tek_fiyat"}
    assert measures(day(2027, 1, 5))["AAA"] == "aciga_satis_kredi"  # ağır tedbir bitti, hafifi sürüyor


class FakeKap:
    """1 numaralı duyuru okunur, 2 numaralı okunamaz."""

    def __init__(self):
        self.read, self.markets = [], {"AAA": "YILDIZ PAZAR", "BBB": "ANA PAZAR"}

    def fetch_markets(self):
        return pd.DataFrame({"symbol": list(self.markets), "market": list(self.markets.values())})

    def fetch_index(self, code):
        return pd.DataFrame({"index_code": code, "symbol": ["AAA"]})

    def list_vbts(self, start, end):
        return [{"disclosure_id": i, "related": {"AAA"}} for i in (1, 2)]

    def fetch_vbts(self, it):
        self.read.append(it["disclosure_id"])
        if it["disclosure_id"] == 2:
            raise ValueError("bozuk")
        return pd.DataFrame([measure_row("AAA", "brut_takas", dt.date(2027, 1, 8), 1, dt.date(2026, 12, 1))])


def test_update_kap_keeps_good_rows_and_retries_failed(con):
    fake = FakeKap()
    with pytest.raises(ValueError, match="2 .AAA.: bozuk"):
        update_kap(con, fake)
    assert con.execute("SELECT count(*) FROM stock_measures").fetchone()[0] == 1
    fake.markets = {"AAA": "YAKIN İZLEME PAZARI"}
    with pytest.raises(ValueError):
        update_kap(con, fake)
    assert fake.read == [1, 2, 2]  # okunan duyuru yeniden çekilmez, okunamayan çekilir
    assert con.execute("SELECT symbol, market FROM stock_markets").fetchall() == [("AAA", "YAKIN İZLEME PAZARI")]
