"""Konjonktür analizi dosyasının (analiz.json) şeması.

Bu şema, dil modelinin ürettiği analiz ile deterministik motor arasındaki sözleşmedir.
Motor şemaya uymayan analizi kullanmaz. Sayısal alanlar sınırlıdır; sınır dışı değerler
reddedilir (sessizce kırpılmaz), böylece hatalı bir analiz fark edilir.
"""
from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..engine.rules import ASSET_CLASSES

Gorus = Literal["olumlu", "notr", "olumsuz"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rejim(_Strict):
    para_politikasi: Literal["sikilasma", "sikilasma_sonu", "gevseme_baslangici", "gevseme", "notr"]
    enflasyon: Literal["dusus", "yatay", "yukselis"]
    kur: Literal["stabil", "kontrollu_deger_kaybi", "baski_altinda"]
    risk_istahi: Literal["yuksek", "notr", "dusuk"]
    aciklama: str = Field(max_length=1200)


class VarlikGorusu(_Strict):
    gorus: Gorus
    gerekce: str = Field(min_length=20, max_length=800)


class Senaryo(_Strict):
    ad: Literal["baz", "olumlu", "olumsuz"]
    olasilik: float = Field(ge=0, le=1)
    aciklama: str = Field(max_length=800)
    portfoy_etkisi: str = Field(max_length=500)


class Izlenecek(_Strict):
    olay: str = Field(max_length=200)
    tarih: dt.date | None = None


class Kaynak(_Strict):
    baslik: str = Field(max_length=300)
    url: str = Field(pattern=r"^https?://")
    tarih: dt.date | None = None


class Analiz(_Strict):
    tarih: dt.date
    paket: str = Field(description="Analizin dayandığı paket.json yolu")
    ozet: str = Field(min_length=100, max_length=2500)
    rejim: Rejim
    varlik_gorunumu: dict[str, VarlikGorusu]
    taktik: dict[str, float] = Field(
        description="Varlık sınıfı başına puan kaydırma; motor ±tactical_band dışını reddeder")
    sektor_gorusleri: dict[str, float] = Field(
        default_factory=dict, description="Sektör adı -> -1 (olumsuz) .. +1 (olumlu)")
    strateji_onerisi: Literal["deger", "kalite", "momentum", "temettu", "dengeli"]
    strateji_gerekcesi: str = Field(min_length=20, max_length=800)
    senaryolar: list[Senaryo] = Field(min_length=3, max_length=3)
    riskler: list[str] = Field(min_length=1, max_length=10)
    izlenecekler: list[Izlenecek] = Field(default_factory=list, max_length=15)
    kaynaklar: list[Kaynak] = Field(min_length=3)

    @field_validator("varlik_gorunumu")
    @classmethod
    def _all_assets(cls, v: dict[str, VarlikGorusu]) -> dict[str, VarlikGorusu]:
        if set(v) != set(ASSET_CLASSES):
            raise ValueError(f"varlik_gorunumu tam olarak şu sınıfları içermeli: {ASSET_CLASSES}")
        return v

    @field_validator("taktik")
    @classmethod
    def _known_assets(cls, v: dict[str, float]) -> dict[str, float]:
        bad = set(v) - set(ASSET_CLASSES)
        if bad:
            raise ValueError(f"Bilinmeyen varlık sınıfı: {sorted(bad)}")
        return v

    @field_validator("sektor_gorusleri")
    @classmethod
    def _range(cls, v: dict[str, float]) -> dict[str, float]:
        bad = {k: x for k, x in v.items() if not -1 <= x <= 1}
        if bad:
            raise ValueError(f"Sektör görüşleri -1..+1 arasında olmalı: {bad}")
        return v

    @field_validator("senaryolar")
    @classmethod
    def _scenarios(cls, v: list[Senaryo]) -> list[Senaryo]:
        if sorted(s.ad for s in v) != ["baz", "olumlu", "olumsuz"]:
            raise ValueError("Senaryolar baz, olumlu ve olumsuz olmalı (birer tane)")
        total = sum(s.olasilik for s in v)
        if abs(total - 1) > 0.05:
            raise ValueError(f"Senaryo olasılıkları toplamı 1 olmalı (şu an {total:.2f})")
        return v


def validate(data: dict, band: float, sectors: set[str] | None = None) -> tuple[Analiz, list[str]]:
    """Şema + iş kuralları. Döner: (analiz, uyarılar). Kural ihlalinde ValueError."""
    a = Analiz.model_validate(data)
    errors, warnings = [], []
    over = {k: x for k, x in a.taktik.items() if abs(x) > band}
    if over:
        errors.append(f"Taktik kaydırmalar ±{band:g} puanı aşamaz: {over}")
    if sectors is not None:
        unknown = set(a.sektor_gorusleri) - sectors
        if unknown:
            errors.append(f"Paket sektör listesinde olmayan sektör(ler): {sorted(unknown)}")
    # Tutarlılık: olumsuz görüş verilen sınıfa artı kaydırma (ya da tersi) şüphelidir
    for asset, g in a.varlik_gorunumu.items():
        t = a.taktik.get(asset, 0)
        if (g.gorus == "olumsuz" and t > 0) or (g.gorus == "olumlu" and t < 0):
            warnings.append(f"{asset}: görüş '{g.gorus}' ama taktik kaydırma {t:+g}")
    if errors:
        raise ValueError("; ".join(errors))
    return a, warnings
