"""Stratejik dağılım, profil düzeltmeleri ve sınırlı taktik kaydırma."""
from __future__ import annotations

from typing import Any

from .profile import Profile
from .rules import ASSET_CLASSES, ASSET_LABELS


def strategic(risk_cls: int, rules: dict[str, Any]) -> dict[str, float]:
    mp = rules["model_portfolios"][risk_cls]
    w = {a: float(mp.get(a, 0)) for a in ASSET_CLASSES}
    if abs(sum(w.values()) - 100) > 1e-6:
        raise ValueError(f"Model portföy {risk_cls} toplamı 100 değil: {sum(w.values())}")
    return w


def _move(w: dict[str, float], src: str, dst: str, points: float) -> float:
    moved = min(points, w[src])
    w[src] -= moved
    w[dst] += moved
    return moved


def apply_profile(w: dict[str, float], profile: Profile, rules: dict[str, Any]) -> tuple[dict[str, float], list[str]]:
    w, notes = dict(w), []
    adj = (rules.get("benchmark_adjustments") or {}).get(profile.getiri_olcutu)
    if adj:
        moved = _move(w, adj["from"], adj["to"], adj["points"])
        if moved:
            notes.append(f"{adj['neden']}: {ASSET_LABELS[adj['from']]} → {ASSET_LABELS[adj['to']]} {moved:g} puan")
    return w, notes


def liquidity_buffer(profile: Profile, rules: dict[str, Any]) -> float:
    return float(rules["liquidity_buffer"][profile.cevaplar["likidite"]])


def ensure_buffer(w: dict[str, float], buffer: float) -> tuple[dict[str, float], list[str]]:
    """TL sabit dilimi en az likidite tamponu kadar olsun; eksikse en büyük riskli dilimlerden alınır."""
    w, notes = dict(w), []
    short = buffer - w["tl_sabit"]
    if short <= 0:
        return w, notes
    for a in sorted((a for a in ASSET_CLASSES if a != "tl_sabit"), key=lambda a: -w[a]):
        if short <= 0:
            break
        short -= _move(w, a, "tl_sabit", short)
    notes.append(f"Likidite tamponu (%{buffer:g}) için TL sabit dilimi %{w['tl_sabit']:g}'e çıkarıldı")
    return w, notes


def apply_tactical(w: dict[str, float], tilts: dict[str, float] | None, band: float,
                   ) -> tuple[dict[str, float], dict[str, float], list[str]]:
    """Konjonktür analizinden gelen kaydırmaları uygular.

    - Her kaydırma ±band ile kırpılır.
    - Kaydırmaların toplamı sıfır değilse fark TL sabit dilimine yazılır (orada da band uygulanır).
    - Hiçbir dilim sıfırın altına inemez; sonuç yeniden 100'e ölçeklenir.
    Döner: (yeni ağırlıklar, uygulanan kaydırmalar, notlar)
    """
    if not tilts:
        return dict(w), {}, []
    notes: list[str] = []
    applied: dict[str, float] = {}
    for a, t in tilts.items():
        if a not in ASSET_CLASSES:
            notes.append(f"Bilinmeyen varlık sınıfı '{a}' için taktik öneri yok sayıldı")
            continue
        clipped = max(-band, min(band, float(t)))
        if clipped != t:
            notes.append(f"{ASSET_LABELS[a]} için önerilen {t:+g} puan, ±{band:g} sınırına kırpıldı → {clipped:+g}")
        applied[a] = clipped
    net = sum(applied.values())
    if abs(net) > 1e-9:
        applied["tl_sabit"] = max(-band, min(band, applied.get("tl_sabit", 0) - net))
    new = {a: max(0.0, w[a] + applied.get(a, 0)) for a in ASSET_CLASSES}
    total = sum(new.values())
    new = {a: v * 100 / total for a, v in new.items()}
    for a, t in applied.items():
        if t:
            notes.append(f"Taktik: {ASSET_LABELS[a]} {t:+.1f} puan".replace(".", ","))
    return new, applied, notes
