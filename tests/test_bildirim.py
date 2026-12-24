"""KAP şirket bildirimleri, bilanço takvimi ve izleme uyarıları."""
from __future__ import annotations

import datetime as dt
import json

import httpx
import pandas as pd
import pytest

from investor import store
from investor.engine.rules import load_rules
from investor.izleme import bildirim
from investor.sources import kap
from investor.update import update_disclosures

TODAY = dt.date(2026, 12, 23)


def item(i, day="22.12.2026", cls="ODA", **kw):
    return {"disclosureIndex": i, "publishDate": f"{day} 18:00:00", "stockCodes": "AAA", "relatedStocks": None,
            "subject": "Özel Durum Açıklaması", "summary": "x", "modifyStatus": None, "year": None,
            "ruleType": "-", "cls": cls, **kw}


class FakeHttp:
    """Tarih aralığına ve sınıfa göre süzen, gerçek KAP gibi sınırda sessizce kesen sorgu."""

    def __init__(self, items=(), expected=(), page=""):
        self.items, self.expected, self.page, self.calls = list(items), list(expected), page, []

    def post(self, url, json):
        if "expected" in url:
            return httpx.Response(200, json=self.expected)
        a, b = dt.date.fromisoformat(json["fromDate"]), dt.date.fromisoformat(json["toDate"])
        self.calls.append((a, b, json["disclosureClass"]))
        hit = [i for i in self.items if i["cls"] == json["disclosureClass"]
               and a <= dt.datetime.strptime(i["publishDate"][:10], "%d.%m.%Y").date() <= b]
        return httpx.Response(200, json=hit[:kap.RESULT_LIMIT])

    def get(self, url):
        return httpx.Response(200, text=self.page)


def test_fetch_disclosures_rows():
    http = FakeHttp([
        item(1, stockCodes="ISATR, ISBTR", summary=" iki \n satır "),
        item(2, modifyStatus="DUZELTILEN"), item(3, modifyStatus="DUZENLENEN"),
        item(4, stockCodes=None, relatedStocks="BBB"), item(5, stockCodes=None),
        item(6, cls="FR", subject="Finansal Rapor", summary=None, year=2026, ruleType="9 Aylık"),
    ])
    df = kap.KapClient(http).fetch_disclosures(TODAY - dt.timedelta(days=9), TODAY)
    assert list(zip(df["disclosure_id"], df["symbol"])) == [(1, "ISATR"), (1, "ISBTR"), (3, "AAA"), (4, "BBB"), (6, "AAA")]
    assert df["summary"][0] == "iki satır" and df["corrected"].tolist() == [False, False, True, False, False]
    assert df["period"].dropna().tolist() == ["2026 9 Aylık"]
    days = {a + dt.timedelta(days=k) for a, b, c in http.calls if c == "ODA" for k in range((b - a).days + 1)}
    assert days == {TODAY - dt.timedelta(days=k) for k in range(10)}  # parçalar arasında boşluk yok


def test_fetch_disclosures_splits_at_limit(monkeypatch):
    monkeypatch.setattr(kap, "RESULT_LIMIT", 4)
    items = [item(d * 10 + k, day=f"{d}.12.2026") for d in range(17, 24) for k in range(3)]
    df = kap.KapClient(FakeHttp(items)).fetch_disclosures(dt.date(2026, 12, 17), TODAY)
    assert len(df) == 21
    with pytest.raises(ValueError, match="sınırına"):
        kap.KapClient(FakeHttp([item(k) for k in range(4)])).fetch_disclosures(TODAY - dt.timedelta(days=2), TODAY)


def test_fetch_disclosures_rejects_empty_week():
    with pytest.raises(ValueError, match="hiç"):
        kap.KapClient(FakeHttp()).fetch_disclosures(TODAY - dt.timedelta(days=14), TODAY)


def expected(title, due, subject="Finansal Rapor"):
    return {"kapTitle": title, "endDate": due, "subject": subject, "year": 2026, "ruleTypeTerm": "Yıllık"}


def test_report_calendar_matches_titles_and_takes_earliest():
    page = json.dumps('{"stockCode":"ISATR, ISBTR","title":"İŞ A.Ş."},{"stockCode":"AAA","title":"A A.Ş."}', ensure_ascii=False)
    http = FakeHttp(expected=[expected("İŞ A.Ş.", "01.03.2027"), expected("A A.Ş.", "11.03.2027"),
                              expected("A A.Ş.", "01.03.2027"), expected("YOK A.Ş.", "01.03.2027"),
                              expected("A A.Ş.", "01.01.2027", "Faaliyet Raporu")], page=page)
    df = kap.KapClient(http).fetch_report_calendar(TODAY, TODAY)
    assert df["symbol"].tolist() == ["AAA", "ISATR", "ISBTR"]
    assert set(df["due_date"]) == {dt.date(2027, 3, 1)} and set(df["period"]) == {"2026 Yıllık"}
    http.expected = [expected("YOK A.Ş.", "01.03.2027")]
    with pytest.raises(ValueError, match="eşleştirilemedi"):
        kap.KapClient(http).fetch_report_calendar(TODAY, TODAY)


@pytest.fixture
def con():
    c = store.connect(":memory:")
    yield c
    c.close()


def row(i, symbol="AAA", days_ago=1, subject="Özel Durum Açıklaması", summary="s", period=None, corrected=False):
    at = dt.datetime.combine(TODAY - dt.timedelta(days=days_ago), dt.time(18))
    return {"disclosure_id": i, "symbol": symbol, "published_at": at, "subject": subject, "summary": summary,
            "period": period, "corrected": corrected}


def ok_log(con, day=TODAY):
    con.execute("INSERT INTO fetch_log VALUES ('bildirimler', ?, ?, 'ok', 0, '')", [day, day])


def test_alerts(con):
    ok_log(con)
    store.upsert(con, "stock_disclosures", pd.DataFrame([
        row(1, subject="Finansal Rapor", summary="", period="2026 9 Aylık"),
        row(2, subject="Finansal Rapor", summary="", period="2026 9 Aylık"),
        row(3, subject="Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim", summary="eski", days_ago=5),
        row(4, subject="Sermaye Artırımı - Azaltımı İşlemlerine İlişkin Bildirim", summary="yeni"),
        row(5), row(6, subject="Payların Geri Alınmasına İlişkin Bildirim"),
        row(7, symbol="ZZZ"), row(8, days_ago=40),
    ]))
    store.upsert(con, "report_calendar", pd.DataFrame([
        {"symbol": s, "period": "2026 Yıllık", "due_date": d}
        for s, d in [("AAA", dt.date(2027, 1, 10)), ("BBB", dt.date(2027, 1, 10)), ("CCC", dt.date(2027, 3, 1))]]))
    got = bildirim.alerts(con, ["AAA", "BBB", "CCC"], today=TODAY)
    assert [(a["seviye"], a["konu"]) for a in got] == [
        ("uyari", "KAP bildirimi"), ("uyari", "Bilanço"), ("bilgi", "KAP"), ("bilgi", "Bilanço takvimi")]
    assert "yeni" in got[0]["mesaj"] and "2 bildirim" in got[0]["mesaj"] and "Bildirim/4" in got[0]["mesaj"]
    assert "AAA 2026 9 Aylık finansal raporunu 22.12.2026" in got[1]["mesaj"]
    assert "1 başka" in got[2]["mesaj"]
    assert got[3]["mesaj"].endswith("10.01.2027: AAA, BBB.")
    assert bildirim.recent(con, ["AAA"], today=TODAY)["disclosure_id"].tolist() == [5, 4, 2, 1, 3]


def test_alerts_without_or_with_old_data(con):
    assert "hiç alınmamış" in bildirim.alerts(con, ["AAA"], today=TODAY)[0]["mesaj"]
    ok_log(con, TODAY - dt.timedelta(days=4))
    assert "4 günlük" in bildirim.alerts(con, ["AAA"], today=TODAY)[0]["mesaj"]
    assert bildirim.alerts(con, [], today=TODAY) == []
    assert bildirim.recent(con, ["AAA"], today=TODAY).empty


def test_rule_subjects_do_not_overlap():
    m = load_rules()["monitoring"]
    assert not [(a, b) for a in m["onemli_bildirimler"] for b in m["gurultu_bildirimler"]
                if a.startswith(b) or b.startswith(a)]


class FakeKap:
    def __init__(self):
        self.starts, self.ids = [], [1, 2]

    def fetch_disclosures(self, start, end):
        self.starts.append(start)
        at = dt.datetime.combine(end, dt.time(9))
        return pd.DataFrame([{**row(i), "published_at": at} for i in self.ids])

    def fetch_report_calendar(self, start, end):
        return pd.DataFrame([{"symbol": "AAA", "period": f"{len(self.starts)}", "due_date": end}])


def test_update_disclosures_overlaps_and_replaces(con):
    fake, today = FakeKap(), dt.date.today()
    update_disclosures(con, fake)
    fake.ids = [2, 3]  # 1 numara düzeltildi, KAP artık vermiyor
    update_disclosures(con, fake)
    assert fake.starts == [today - dt.timedelta(days=30), today - dt.timedelta(days=14)]
    assert con.execute("SELECT list(disclosure_id ORDER BY disclosure_id) FROM stock_disclosures").fetchone()[0] == [2, 3]
    assert con.execute("SELECT period FROM report_calendar").fetchall() == [("2",)]
