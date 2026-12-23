"""Yatırımcı profili ve risk sınıfı."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from .rules import FACTORS


class Profile(BaseModel):
    """Her çalışmada yeniden doldurulan profil."""

    cevaplar: dict[str, str]
    getiri_olcutu: Literal["tl_reel", "usd", "bist"] = "tl_reel"
    faizsiz: bool = False
    tutar: float | None = Field(default=None, gt=0)
    strateji: str = "dengeli"
    strateji_agirliklari: dict[str, float] | None = None
    haric_sektorler: list[str] = []
    haric_hisseler: list[str] = []

    @model_validator(mode="after")
    def _check_weights(self) -> "Profile":
        if self.strateji_agirliklari:
            bad = set(self.strateji_agirliklari) - set(FACTORS)
            if bad:
                raise ValueError(f"Bilinmeyen faktör: {sorted(bad)}; geçerli: {FACTORS}")
            if sum(self.strateji_agirliklari.values()) <= 0:
                raise ValueError("Strateji ağırlıklarının toplamı sıfırdan büyük olmalı")
        return self


class RiskResult(BaseModel):
    score: int
    class_from_score: int
    risk_class: int
    caps: list[str]          # sınıfı sınırlayan nedenler
    notes: list[str]


def validate_answers(profile: Profile, rules: dict[str, Any]) -> None:
    questions = rules["risk_questions"]
    missing = set(questions) - set(profile.cevaplar)
    if missing:
        raise ValueError(f"Cevaplanmamış sorular: {sorted(missing)}")
    for q, a in profile.cevaplar.items():
        if q not in questions:
            raise ValueError(f"Bilinmeyen soru: {q}")
        if a not in questions[q]["secenekler"]:
            raise ValueError(f"'{q}' için geçersiz cevap '{a}'; seçenekler: {list(questions[q]['secenekler'])}")


def risk_class(profile: Profile, rules: dict[str, Any]) -> RiskResult:
    validate_answers(profile, rules)
    questions = rules["risk_questions"]
    score = sum(questions[q]["secenekler"][a]["puan"] for q, a in profile.cevaplar.items())

    from_score = rules["score_to_class"][-1]["class"]
    for row in rules["score_to_class"]:
        if score <= row["max_score"]:
            from_score = row["class"]
            break

    final, caps = from_score, []
    for cap in rules["class_caps"]:
        if profile.cevaplar.get(cap["soru"]) == cap["cevap"] and cap["max_class"] < final:
            final = cap["max_class"]
            caps.append(f"{cap['neden']} → en fazla sınıf {cap['max_class']}")

    notes = [f"Risk puanı {score} → sınıf {from_score}"]
    if caps:
        notes.append(f"Sınırlayan cevap(lar) nedeniyle sınıf {final}: " + "; ".join(caps))
    return RiskResult(score=score, class_from_score=from_score, risk_class=final, caps=caps, notes=notes)


def strategy_weights(profile: Profile, rules: dict[str, Any]) -> tuple[str, dict[str, float]]:
    """(etiket, faktör ağırlıkları — toplamı 1) döndürür."""
    if profile.strateji_agirliklari:
        raw = {f: float(profile.strateji_agirliklari.get(f, 0)) for f in FACTORS}
        label = "Özel ağırlıklar"
    else:
        preset = rules["strategies"].get(profile.strateji)
        if preset is None:
            raise ValueError(f"Bilinmeyen strateji '{profile.strateji}'; seçenekler: {list(rules['strategies'])}")
        raw = {f: float(preset.get(f, 0)) for f in FACTORS}
        label = preset.get("etiket", profile.strateji)
    total = sum(raw.values())
    return label, {f: v / total for f, v in raw.items()}
