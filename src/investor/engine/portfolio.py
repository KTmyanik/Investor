"""Varlık dağılımını somut ürünlere çevirme ve portföy kuralları."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from . import funds as F
from .profile import Profile
from .rules import ASSET_CLASSES, ASSET_LABELS
from .scoring import reasons as stock_reasons

SLEEVE_ORDER = {a: i for i, a in enumerate(ASSET_CLASSES)}


BIST_SETTLEMENT_DAYS = 2  # hisse ve BYF satış bedeli T+2'de geçer


def _sell_days(row: pd.Series) -> int | None:
    if row["fund_type"] == "BYF":
        return BIST_SETTLEMENT_DAYS
    v = row.get("sell_days")
    return None if v is None or pd.isna(v) else int(v)


@dataclass
class Build:
    positions: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=dict)   # uygulanan son dilim ağırlıkları


def _move(w: dict[str, float], src: str, dst: str) -> float:
    moved = w[src]
    w[dst] += moved
    w[src] = 0.0
    return moved


def select_stocks(scored: pd.DataFrame, direct_weight: float, rules: dict[str, Any]) -> pd.DataFrame:
    """Skor sırasıyla hisse seçer; sektör sınırını gözetir ve ağırlıkları atar."""
    pr, cnt = rules["portfolio_rules"], rules["stock_count"]
    if direct_weight <= 0 or scored.empty:
        return scored.iloc[0:0]
    target = min(cnt["max"], max(cnt["min"], math.ceil(direct_weight / pr["max_single_stock"])))
    per_sector = max(1, math.floor(target * pr["max_sector_share_of_equity"] / 100))
    chosen, by_sector = [], {}
    for idx, row in scored.iterrows():
        if by_sector.get(row["sector"], 0) >= per_sector:
            continue
        chosen.append(idx)
        by_sector[row["sector"]] = by_sector.get(row["sector"], 0) + 1
        if len(chosen) >= target:
            break
    sel = scored.loc[chosen].copy()
    if rules.get("weighting") == "score":
        raw = sel["skor"] / sel["skor"].sum() * direct_weight
    else:
        raw = pd.Series(direct_weight / len(sel), index=sel.index)
    sel["agirlik"] = _cap(raw, pr["max_single_stock"])
    return sel


def _cap(w: pd.Series, cap: float) -> pd.Series:
    """Tavanı aşan ağırlıkları kırpar, artanı diğerlerine orantılı dağıtır (dağıtılamayan kısım düşer)."""
    w = w.copy()
    for _ in range(len(w)):
        over = w > cap + 1e-9
        if not over.any():
            break
        excess = (w[over] - cap).sum()
        w[over] = cap
        room = (cap - w[~over]).clip(lower=0)
        if room.sum() <= 0:
            break
        w[~over] += room / room.sum() * min(excess, room.sum())
    return w


def build(final_w: dict[str, float], buffer: float, profile: Profile, rules: dict[str, Any],
          stocks_scored: pd.DataFrame, funds_eligible: pd.DataFrame, factor_weights: dict[str, float]) -> Build:
    b = Build()
    w = dict(final_w)
    pr = rules["portfolio_rules"]
    rf = F.risk_free_rate(funds_eligible, rules)
    b.notes.append(f"Fon Sharpe oranı için risksiz getiri: para piyasası fonlarının stopaj sonrası 1 yıllık medyanı "
                   f"%{rf * 100:.1f}".replace(".", ","))

    # 1) Fon bulunamayan dilimleri yedek dilime aktar
    cands: dict[str, pd.DataFrame] = {}
    for sleeve in ["doviz", "diger", "altin", "hisse", "tl_sabit"]:
        c = F.candidates(funds_eligible, sleeve, profile, rules)
        cands[sleeve] = F.score_funds(c, rf, rules) if not c.empty else c
        if c.empty and w[sleeve] > 0 and sleeve != "hisse":
            target = rules["sleeves"][sleeve].get("fallback", "tl_sabit")
            moved = _move(w, sleeve, target)
            b.notes.append(f"{ASSET_LABELS[sleeve]} için uygun fon yok; %{moved:.1f} → {ASSET_LABELS[target]}")

    # 2) Hisse dilimi: doğrudan hisse + hisse fonu
    eq = rules["equity_implementation"]
    H = w["hisse"]
    direct = H * eq["direct_share"] if H >= eq["min_direct_weight"] else 0.0
    if 0 < H < eq["min_direct_weight"]:
        b.notes.append(f"Hisse dilimi %{H:.1f} küçük olduğu için yalnızca fonla karşılanıyor")
    if cands["hisse"].empty and direct < H:
        direct = H  # hisse fonu yoksa tamamı doğrudan hisse
        b.notes.append("Uygun hisse fonu yok; hisse diliminin tamamı doğrudan hisseyle karşılanıyor")
    stocks = select_stocks(stocks_scored, direct, rules)
    if direct > 0 and len(stocks) < rules["stock_count"]["min"]:
        b.warnings.append(f"Elemeyi geçen hisse sayısı az ({len(stocks)}); çeşitlendirme hedefinin altında")
    used_direct = float(stocks["agirlik"].sum()) if not stocks.empty else 0.0
    equity_funds_w = H - used_direct
    if equity_funds_w > 1e-9 and cands["hisse"].empty:
        w["tl_sabit"] += equity_funds_w
        b.warnings.append(f"Hisse diliminin %{equity_funds_w:.1f}'i ürünle karşılanamadı → TL sabit getiri")
        equity_funds_w = 0.0
    for _, r in stocks.iterrows():
        b.positions.append({
            "dilim": "hisse", "tur": "hisse", "kod": r["symbol"], "ad": r["name"], "sektor": r["sector"],
            "agirlik": float(r["agirlik"]), "fiyat": float(r["last_price"]), "skor": round(float(r["skor"]), 1),
            "gerekce": stock_reasons(r, factor_weights)
                       + ([rules["sector_notes"][r["sector"]]] if r["sector"] in rules.get("sector_notes", {}) else []),
            "eksik_veri": r["eksik_faktorler"] or None, "satis_valoru": BIST_SETTLEMENT_DAYS,
        })

    # 3) Fon dilimleri
    sleeve_weights = {**w, "hisse": equity_funds_w}
    for sleeve in ASSET_CLASSES:
        sw = sleeve_weights[sleeve]
        if sw <= 1e-9:
            continue
        cfg = rules["sleeves"][sleeve]
        scored = cands[sleeve]
        n = F.fund_count(sw, pr["max_single_fund"], cfg["max_funds"], len(scored))
        if sleeve == "tl_sabit":
            picked = _pick_tl_sabit(scored, n, sw, buffer, rules)
        else:
            picked = F.pick(scored, n)
            if not picked.empty:
                picked["agirlik"] = sw / len(picked)
        if picked.empty:
            b.warnings.append(f"{ASSET_LABELS[sleeve]} dilimi (%{sw:.1f}) için fon seçilemedi")
            continue
        if (picked["agirlik"] > pr["max_single_fund"] + 1e-9).any():
            b.warnings.append(f"{ASSET_LABELS[sleeve]}: yeterli aday olmadığı için tek fon sınırı "
                              f"(%{pr['max_single_fund']}) aşıldı")
        for _, r in picked.iterrows():
            if status := F.closed_status(r):
                b.warnings.append(f"{r['code']}: TEFAS'taki durumu \"{status}\". Alınamayabilir ya da yalnızca kurucusundan "
                                  "alınır; işlemden önce kontrol et.")
            b.positions.append({
                "dilim": sleeve, "tur": "byf" if r["fund_type"] == "BYF" else "fon", "kod": r["code"],
                "ad": r["title"], "kategori": r["category"], "agirlik": float(r["agirlik"]),
                "fiyat": float(r["last_price"]), "skor": round(float(r["skor"]), 1),
                "gerekce": [F.fund_reason(r), F.valor_text(r)], "satis_valoru": _sell_days(r),
                "stopaj": float(r["stopaj"]), "net_1y": float(r["net_1y"]),
                "likidite_fonu": bool(r.get("likidite_fonu", False)),
            })

    b.positions.sort(key=lambda p: (SLEEVE_ORDER[p["dilim"]], -p["agirlik"]))
    b.weights = {a: sum(p["agirlik"] for p in b.positions if p["dilim"] == a) for a in ASSET_CLASSES}
    return b


def _pick_tl_sabit(scored: pd.DataFrame, n: int, sw: float, buffer: float, rules: dict[str, Any]) -> pd.DataFrame:
    """En iyi para piyasası fonu likidite fonu olur ve en az tampon kadar ağırlık alır."""
    liq_cats = rules["liquidity_fund_categories"]
    liq = scored[scored["category"].isin(liq_cats)]
    if liq.empty:
        picked = F.pick(scored, n)
        if not picked.empty:
            picked["agirlik"] = sw / len(picked)
        return picked
    first = liq.iloc[[0]].copy()
    first["likidite_fonu"] = True
    rest = F.pick(scored[scored["code"] != first["code"].iloc[0]], n - 1,
                  exclude_founders={F.founder(first["title"].iloc[0])}) if n > 1 else scored.iloc[0:0]
    if rest.empty:
        first["agirlik"] = sw
        return first
    liq_w = max(buffer, sw / (len(rest) + 1))
    first["agirlik"] = min(liq_w, sw)
    rest = rest.copy()
    rest["agirlik"] = (sw - first["agirlik"].iloc[0]) / len(rest)
    rest["likidite_fonu"] = False
    return pd.concat([first, rest[rest["agirlik"] > 1e-9]], ignore_index=True)


def apply_amounts(positions: list[dict], amount: float) -> tuple[list[dict], list[str]]:
    """TL tutarlarını ve hisse adetlerini hesaplar; küsurat likidite fonuna eklenir."""
    notes: list[str] = []
    leftover = 0.0
    for p in positions:
        target = amount * p["agirlik"] / 100
        if p["tur"] == "hisse":
            adet = math.floor(target / p["fiyat"]) if p["fiyat"] > 0 else 0
            p["adet"] = adet
            p["tutar"] = round(adet * p["fiyat"], 2)
            leftover += target - p["tutar"]
        else:
            p["tutar"] = round(target, 2)
    liq = next((p for p in positions if p.get("likidite_fonu")), None)
    if leftover > 0.01:
        if liq:
            liq["tutar"] = round(liq["tutar"] + leftover, 2)
            notes.append(f"Hisse adetlerinin yuvarlanmasından kalan {leftover:,.0f} TL likidite fonuna ({liq['kod']}) eklendi")
        else:
            notes.append(f"Hisse adetlerinin yuvarlanmasından {leftover:,.0f} TL nakitte kaldı")
    for p in positions:
        p["gercek_agirlik"] = round(p["tutar"] / amount * 100, 2)
        if p["tur"] == "byf":
            p["not"] = "Borsada lot ile alınır; tutar yaklaşıktır"
    return positions, notes
