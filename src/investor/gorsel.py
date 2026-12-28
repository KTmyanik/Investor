"""Arayüzün ortak görünümü: renkler, sayı biçimleri ve grafik tanımları (ECharts sözlükleri).

Buradaki işlevler Streamlit'e çizim yaptırmaz, yalnızca tanım üretir; böylece tarayıcısız denenebilir.
Tema .streamlit/config.toml içinde. Varlık sınıfı renkleri koyu zeminde renk körlüğü için denendi:
bir sınıfın rengi her sayfada aynıdır, sırası değiştirilirse yeniden denenmelidir.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from .engine.rules import ASSET_CLASSES

ASSETS = Path(__file__).parent / "assets"
ZEMIN, KART, CIZGI = "#111318", "#1a1d23", "#2b2f38"
METIN, SOLUK = "#eceef2", "#9aa1ad"
ARTI, EKSI = "#2fbf5b", "#eb6263"
MAVI, TURUNCU, YESILIMSI = "#338ced", "#e76624", "#00a888"
SINIF_RENK = {"tl_sabit": "#9887ef", "doviz": "#00a888", "altin": "#d28e05", "hisse": "#338ced", "diger": "#e24d8b"}
SINIF_AD = {"tl_sabit": "TL sabit", "doviz": "Döviz", "altin": "Altın", "hisse": "Hisse", "diger": "Diğer"}
# USD/TRY ile para piyasası aynı grafikte kullanılmaz (dördüncü renk ayırt edilemiyor)
KIYAS_RENK = {"BIST 100": TURUNCU, "USD/TRY": YESILIMSI}
PARA_PIYASASI, PASIF = "Para piyasası", "Pasif kıyas"
DONEMLER = {"1A": 30, "3A": 91, "6A": 182, "1Y": 365, "Tümü": None}


# --- Sayı biçimleri ------------------------------------------------------------------------
def yok(x: Any) -> bool:
    return x is None or bool(pd.isna(x))


def sayi(x: float | None, hane: int = 0) -> str:
    """1234.5 -> '1.234,5'"""
    return "–" if yok(x) else f"{x:,.{hane}f}".translate(str.maketrans(",.", ".,"))


def adet(x: float | None) -> str:
    """Tam sayıysa küsuratsız, değilse en çok 4 hane: 15 / 1,25"""
    return sayi(x) if yok(x) or float(x).is_integer() else sayi(x, 4).rstrip("0").rstrip(",")


def tl(x: float | None) -> str:
    return "" if yok(x) else f"{sayi(x)} TL"


def yuzde(x: float | None, hane: int = 1) -> str:
    """Yüzde puanı olarak verilen değer: 12.5 -> '%12,5'"""
    return "–" if yok(x) else ("-" if round(x, hane) < 0 else "") + f"%{sayi(abs(x), hane)}"


def degisim(x: float | None, hane: int = 1) -> str:
    """İşaretli sayı: +1,2 / -0,4 / 0,0"""
    return "–" if yok(x) else ("+" if round(x, hane) > 0 else "") + sayi(round(x, hane) + 0.0, hane)


def gun(x: Any) -> str:
    """'2026-12-27' ya da tarih -> '27.12.2026'"""
    return "" if yok(x) else pd.Timestamp(x).strftime("%d.%m.%Y")


def renk(x: Any) -> str:
    """Tablo hücresi için CSS: artı yeşil, eksi kırmızı."""
    if not isinstance(x, (int, float)) or yok(x) or round(x, 1) == 0:
        return ""
    return f"color: {ARTI if x > 0 else EKSI}"


def tablo(df: pd.DataFrame, degisimler: list[str] = (), sayilar: dict[str, int] | None = None):
    """Türkçe sayı biçimli tablo; `degisimler` sütunları işaretli ve renkli, `sayilar` hane sayısıyla (-1: gerektiği kadar)."""
    sayilar = {k: v for k, v in (sayilar or {}).items() if k in df}
    degisimler = [c for c in degisimler if c in df]
    bicim = {c: degisim for c in degisimler} | {c: (adet if h < 0 else lambda x, h=h: sayi(x, h)) for c, h in sayilar.items()}
    s = df.style.format(bicim)
    return s.map(renk, subset=degisimler) if degisimler else s


def risk_cubugu(sinif: int, en_cok: int = 7) -> str:
    """Risk sınıfını dolu/boş parçalarla gösteren HTML."""
    parca = "".join(f'<span style="flex:1;height:6px;border-radius:3px;background:{MAVI if i < sinif else CIZGI}"></span>'
                    for i in range(en_cok))
    return (f'<div role="img" aria-label="Risk sınıfı {sinif} / {en_cok}" style="display:flex;gap:4px">{parca}</div>'
            f'<div style="display:flex;justify-content:space-between;color:{SOLUK};font-size:.75rem;margin-top:4px">'
            "<span>düşük</span><span>yüksek</span></div>")


# --- Grafikler ---------------------------------------------------------------------------------
_YAZI = {"color": SOLUK, "fontSize": 12}


def halka(dagilim: dict[str, float], orta: str) -> dict[str, Any]:
    """Varlık dağılımı halkası; ortasında kısa bir başlık."""
    veri = [{"name": SINIF_AD[a], "value": round(dagilim.get(a, 0), 1), "itemStyle": {"color": SINIF_RENK[a]}}
            for a in ASSET_CLASSES if dagilim.get(a, 0) > 0]
    return {
        "title": {"text": orta, "left": "center", "top": "38%", "textStyle": {"color": METIN, "fontSize": 18}},
        "tooltip": {"trigger": "item", "formatter": "{b}: %{c}"},
        "legend": {"bottom": 0, "textStyle": _YAZI, "itemWidth": 10, "itemHeight": 10, "icon": "circle"},
        "series": [{"type": "pie", "radius": ["56%", "76%"], "center": ["50%", "43%"], "data": veri,
                    "itemStyle": {"borderColor": KART, "borderWidth": 2}, "label": {"show": False}}],
    }


def hedef_cubuklari(olcu: dict[str, float], sonuc: dict[str, float],
                    adlar: tuple[str, str] = ("Stratejik", "Önerilen")) -> dict[str, Any]:
    """Her varlık sınıfında ölçü alınan ağırlık (gri) ve gerçek ağırlık (sınıf rengi)."""
    siniflar = list(ASSET_CLASSES)[::-1]  # yatay çubukta ilk satır en altta çizilir
    etiket = {"show": True, "position": "right", "color": METIN, "fontSize": 12}
    return {
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "legend": {"bottom": 0, "textStyle": _YAZI, "itemWidth": 10, "itemHeight": 10, "data": [adlar[1], adlar[0]]},
        "grid": {"left": 4, "right": 48, "top": 4, "bottom": 36, "containLabel": True},
        "xAxis": {"type": "value", "show": False},
        "yAxis": {"type": "category", "data": [SINIF_AD[a] for a in siniflar], "axisTick": {"show": False},
                  "axisLine": {"show": False}, "axisLabel": {"color": METIN, "fontSize": 13}},
        "series": [
            {"name": adlar[0], "type": "bar", "barWidth": 6, "color": "#6b7280",
             "itemStyle": {"borderRadius": [0, 3, 3, 0]}, "data": [round(olcu.get(a, 0), 1) for a in siniflar]},
            {"name": adlar[1], "type": "bar", "barWidth": 12, "color": MAVI, "label": etiket,
             "data": [{"value": round(sonuc.get(a, 0), 1), "label": {"formatter": yuzde(sonuc.get(a, 0))},
                       "itemStyle": {"color": SINIF_RENK[a], "borderRadius": [0, 4, 4, 0]}} for a in siniflar]},
        ],
    }


def fark_cubuklari(degerler: dict[str, float], hane: int = 1) -> dict[str, Any]:
    """Sıfırın iki yanına uzanan işaretli çubuklar: artı yeşil sağda, eksi kırmızı solda."""
    adlar = list(degerler)[::-1]
    uc = max((abs(v) for v in degerler.values()), default=0) or 1
    veri = []
    for ad in adlar:
        v = degerler[ad]
        veri.append({"value": round(v, 4), "itemStyle": {"color": ARTI if v > 0 else EKSI,
                                                       "borderRadius": [0, 4, 4, 0] if v >= 0 else [4, 0, 0, 4]},
                     "label": {"formatter": degisim(v, hane), "position": "right" if v >= 0 else "left"}})
    return {
        "tooltip": {"show": False},  # değer zaten her çubuğun ucunda yazıyor
        "grid": {"left": 4, "right": 8, "top": 4, "bottom": 4, "containLabel": True},
        "xAxis": {"type": "value", "show": False, "min": -uc * 1.6, "max": uc * 1.6},
        "yAxis": {"type": "category", "data": adlar, "axisTick": {"show": False}, "axisLabel": {"color": METIN, "fontSize": 12},
                  "axisLine": {"show": False}},
        "series": [{"type": "bar", "barMaxWidth": 12, "data": veri,
                    "label": {"show": True, "color": METIN, "fontSize": 12},
                    "markLine": {"silent": True, "symbol": "none", "label": {"show": False}, "data": [{"xAxis": 0}],
                                 "lineStyle": {"color": "#6b7280", "width": 1, "type": "solid"}}}],
    }


def agirlik_cubuklari(agirliklar: dict[str, float], adlar: dict[str, str]) -> dict[str, Any]:
    """Strateji faktör ağırlıkları, tek renk."""
    sira = sorted((v, k) for k, v in agirliklar.items() if k in adlar)
    return {
        "tooltip": {"trigger": "item", "formatter": "{b}: %{c}"},
        "grid": {"left": 4, "right": 44, "top": 4, "bottom": 4, "containLabel": True},
        "xAxis": {"type": "value", "show": False},
        "yAxis": {"type": "category", "data": [adlar[k] for _, k in sira], "axisTick": {"show": False},
                  "axisLine": {"show": False}, "axisLabel": {"color": METIN, "fontSize": 13}},
        "series": [{"type": "bar", "barWidth": 12, "color": MAVI, "itemStyle": {"borderRadius": [0, 4, 4, 0]},
                    "data": [v for v, _ in sira],
                    "label": {"show": True, "position": "right", "formatter": "%{c}", "color": METIN}}],
    }


def radar(puanlar: dict[str, float], adlar: dict[str, str]) -> dict[str, Any]:
    """Hissenin faktör puanları (0-100)."""
    k = [f for f in adlar if not yok(puanlar.get(f))]
    return {
        "tooltip": {"trigger": "item"},
        "radar": {"indicator": [{"name": f"{adlar[f]}\n{puanlar[f]:.0f}", "max": 100} for f in k], "radius": "62%",
                  "axisName": {"color": METIN, "fontSize": 12}, "splitNumber": 4, "splitArea": {"show": False},
                  "splitLine": {"lineStyle": {"color": CIZGI}}, "axisLine": {"lineStyle": {"color": CIZGI}}},
        "series": [{"type": "radar", "symbolSize": 6, "lineStyle": {"width": 2, "color": MAVI},
                    "itemStyle": {"color": MAVI}, "areaStyle": {"color": MAVI, "opacity": 0.18},
                    "data": [{"name": "Puan", "value": [round(puanlar[f]) for f in k]}]}],
    }


def getiri_serileri(seriler: dict[str, pd.Series], gun: int | None) -> dict[str, pd.Series]:
    """İlk serinin döneminde, hepsi aynı günden başlayan getiriler (0.12 = %12)."""
    ana = next(iter(seriler.values())).dropna()
    if ana.empty:
        return {}
    bas = ana.index[0] if gun is None else max(ana.index[0], ana.index[-1] - pd.Timedelta(days=gun))
    out = {}
    for ad, s in seriler.items():
        s = s.dropna()
        s = s[(s.index >= bas) & (s.index <= ana.index[-1])]
        if len(s) > 1:
            out[ad] = s / s.iloc[0] - 1
    return out


def deger_grafigi(deger: pd.Series, yatirilan: pd.Series) -> dict[str, Any]:
    """Portföyün TL değeri (alan) ve net yatırılan para (gri basamak)."""
    g = getiri_grafigi({"Portföy değeri": deger, "Net yatırılan": yatirilan})
    g["tooltip"]["valueFormatter"] = "%,.0f TL"
    g["yAxis"] |= {"scale": True, "axisLabel": {**_YAZI, "formatter": "localized"}}
    g["series"][0]["areaStyle"]["origin"] = "start"
    g["series"][1] |= {"color": "#9aa1ad", "step": "end"}
    return g


def getiri_grafigi(getiriler: dict[str, pd.Series]) -> dict[str, Any]:
    """Tek eksende getiri çizgileri: ilk seri ürün, kalanlar kıyas."""
    seriler = []
    for i, (ad, s) in enumerate(getiriler.items()):
        c = YESILIMSI if ad in (PARA_PIYASASI, PASIF) else KIYAS_RENK.get(ad, MAVI)
        seriler.append({"name": ad, "type": "line", "showSymbol": False, "color": c, "z": 3 if i == 0 else 2,
                        "lineStyle": {"width": 2 if i == 0 else 1.5},
                        **({"areaStyle": {"color": c, "opacity": 0.1}} if i == 0 else {}),
                        "data": [[d.strftime("%Y-%m-%d"), round(float(v), 4)] for d, v in s.items()]})
    return {
        "tooltip": {"trigger": "axis", "valueFormatter": "percent"},
        "legend": {"show": len(seriler) > 1, "top": 0, "left": 0, "textStyle": _YAZI, "icon": "roundRect",
                   "itemHeight": 3, "itemWidth": 14},
        "grid": {"left": 4, "right": 12, "top": 32, "bottom": 4, "containLabel": True},
        "xAxis": {"type": "time", "minInterval": 86_400_000, "axisLabel": {**_YAZI, "hideOverlap": True}, "axisLine": {"lineStyle": {"color": CIZGI}},
                  "splitLine": {"show": False}},
        "yAxis": {"type": "value", "axisLabel": {**_YAZI, "formatter": "percent"},
                  "splitLine": {"lineStyle": {"color": CIZGI}}},
        "series": seriler,
    }
