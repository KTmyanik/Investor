from __future__ import annotations

import copy
import datetime as dt
import json

import pandas as pd
import pytest

from investor.engine.run import load_analysis
from investor.konjonktur.paket import _series_stats
from investor.konjonktur.schema import validate

GEREKCE = "Reel faiz yüksek ve dezenflasyon sürüyor; bu ortam bu varlık sınıfı için belirleyici."


def sample() -> dict:
    return {
        "tarih": dt.date.today().isoformat(),
        "paket": "data/analysis/x/paket.json",
        "ozet": "Örnek özet. " * 15,
        "rejim": {"para_politikasi": "gevseme", "enflasyon": "dusus", "kur": "kontrollu_deger_kaybi",
                  "risk_istahi": "notr", "aciklama": "Kısa açıklama."},
        "varlik_gorunumu": {a: {"gorus": "notr", "gerekce": GEREKCE}
                            for a in ["tl_sabit", "doviz", "altin", "hisse", "diger"]},
        "taktik": {"hisse": 5, "tl_sabit": -5},
        "sektor_gorusleri": {"Bankacılık": 0.5},
        "strateji_onerisi": "deger",
        "strateji_gerekcesi": "Değerlemeler tarihsel ortalamanın altında.",
        "senaryolar": [
            {"ad": "baz", "olasilik": 0.6, "aciklama": "a", "portfoy_etkisi": "b"},
            {"ad": "olumlu", "olasilik": 0.2, "aciklama": "a", "portfoy_etkisi": "b"},
            {"ad": "olumsuz", "olasilik": 0.2, "aciklama": "a", "portfoy_etkisi": "b"},
        ],
        "riskler": ["Kur şoku"],
        "izlenecekler": [{"olay": "PPK", "tarih": "2027-01-22"}],
        "kaynaklar": [{"baslik": f"K{i}", "url": f"https://ornek.gov.tr/{i}", "tarih": None} for i in range(3)],
    }


def test_valid_sample():
    a, warnings = validate(sample(), band=10, sectors={"Bankacılık", "GYO"})
    assert a.strateji_onerisi == "deger" and warnings == []


@pytest.mark.parametrize("mutate,msg", [
    (lambda d: d["taktik"].update(hisse=15), "aşamaz"),
    (lambda d: d["sektor_gorusleri"].update(Uzay=1), "sektör"),
    (lambda d: d["varlik_gorunumu"].pop("altin"), "varlik_gorunumu"),
    (lambda d: d["senaryolar"][0].update(olasilik=0.9), "olasılık"),
    (lambda d: d.update(fazla="x"), "Extra"),
    (lambda d: d["kaynaklar"].pop(), "kaynaklar"),
    (lambda d: d["sektor_gorusleri"].update(Bankacılık=2), "-1..+1"),
    (lambda d: d["taktik"].update(kripto=1), "Bilinmeyen"),
])
def test_invalid(mutate, msg):
    d = copy.deepcopy(sample())
    mutate(d)
    with pytest.raises(ValueError, match=msg):
        validate(d, band=10, sectors={"Bankacılık", "GYO"})


def test_contradiction_warning():
    d = sample()
    d["varlik_gorunumu"]["hisse"]["gorus"] = "olumsuz"
    _, warnings = validate(d, band=10)
    assert any("hisse" in w for w in warnings)


def test_load_analysis_with_package(tmp_path):
    folder = tmp_path / "2026-12-22"
    folder.mkdir()
    (folder / "paket.json").write_text(json.dumps({"talimat": {"sektorler": ["Bankacılık"]}}), encoding="utf-8")
    d = sample()
    d["tarih"] = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    (folder / "analiz.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    out = load_analysis(folder / "analiz.json")
    assert out["taktik"] == {"hisse": 5, "tl_sabit": -5}
    assert out["yas_gun"] == 10 and any("günlük" in w for w in out["uyarilar"])


def test_load_analysis_rejects_unknown_sector(tmp_path):
    (tmp_path / "paket.json").write_text(json.dumps({"talimat": {"sektorler": ["GYO"]}}), encoding="utf-8")
    (tmp_path / "analiz.json").write_text(json.dumps(sample(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        load_analysis(tmp_path / "analiz.json")


def test_series_stats():
    s = pd.Series([100.0] * 200 + [110.0] * 60, index=pd.date_range("2026-01-01", periods=260))
    st = _series_stats(s)
    assert st["getiri_1a"] == 0 and st["getiri_12a"] == pytest.approx(0.1)
    assert st["zirveden_uzaklik"] == 0


def test_macro_yearly_change(monkeypatch):
    import datetime as dt
    import pandas as pd
    from investor import store
    from investor.konjonktur import paket
    monkeypatch.setattr(paket, "settings", lambda: {"evds": {"series": {
        "TP.CPI": {"ad": "TÜFE", "yillik": True}, "TP.RATE": "Faiz"}}})
    con = store.connect(":memory:")
    rows = [{"date": dt.date(2025, m, 1), "series": "TP.CPI", "value": 100.0 + m} for m in range(1, 13)]
    rows += [{"date": dt.date(2026, 11, 1), "series": "TP.CPI", "value": 130.0},
             {"date": dt.date(2026, 12, 1), "series": "TP.CPI", "value": 131.3},
             {"date": dt.date(2026, 12, 22), "series": "TP.RATE", "value": 39.0},
             {"date": dt.date(2026, 12, 22), "series": "TP.UNKNOWN", "value": 1.0}]
    store.upsert(con, "macro", pd.DataFrame(rows))
    out = paket.macro(con)
    assert set(out) == {"TÜFE", "Faiz"}  # ayarda olmayan seri pakete girmez
    assert out["TÜFE"]["tarih"] == "2026-12-01"
    assert out["TÜFE"]["yillik_degisim_yuzde"] == pytest.approx((131.3 / 112 - 1) * 100, abs=0.01)
    assert out["TÜFE"]["aylik_degisim_yuzde"] == pytest.approx(1.0, abs=0.01)
    assert "yillik_degisim_yuzde" not in out["Faiz"]
