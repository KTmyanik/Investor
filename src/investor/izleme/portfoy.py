"""Gerçek portföy: işlem kaydı, eldeki pozisyonlar ve güncel değerleme.

İşlemler data/portfoy/islemler.csv dosyasında tutulur (elle de düzenlenebilir):
    tarih, tur, kod, islem (al/sat), adet, fiyat, not
Hedef: data/portfoy/ayar.yaml içindeki `hedef_oneri` (data/runs altındaki bir öneri klasörü).
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import yaml

from ..config import ROOT
from ..engine.rules import ASSET_CLASSES, load_rules
from ..sources.tefas import classify_fund
from . import fiyat

PORTFOY_DIR = ROOT / "data" / "portfoy"
RUNS_DIR = ROOT / "data" / "runs"
COLUMNS = ["tarih", "tur", "kod", "islem", "adet", "fiyat", "not"]


# --- İşlem kaydı -------------------------------------------------------------------------

def load_transactions(base: Path = PORTFOY_DIR) -> pd.DataFrame:
    p = base / "islemler.csv"
    if not p.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(p, dtype={"kod": str, "not": str}, keep_default_na=False)
    return normalize(df)


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Boş satırları atar, türleri düzeltir, geçersiz satırlarda ValueError verir."""
    df = df.reindex(columns=COLUMNS).copy()
    df = df[df["kod"].astype(str).str.strip().ne("") & df["kod"].notna()]
    df["tarih"] = pd.to_datetime(df["tarih"]).dt.date
    df["tur"] = df["tur"].astype(str).str.strip().str.lower()
    df["kod"] = df["kod"].astype(str).str.strip().str.upper()
    df["islem"] = df["islem"].astype(str).str.strip().str.lower()
    df["adet"] = pd.to_numeric(df["adet"])
    df["fiyat"] = pd.to_numeric(df["fiyat"])
    df["not"] = df["not"].fillna("").astype(str)
    bad = []
    for i, r in df.iterrows():
        if r["tur"] not in fiyat.TURLER:
            bad.append(f"{r['kod']}: tür '{r['tur']}' geçersiz ({', '.join(fiyat.TURLER)})")
        if r["islem"] not in ("al", "sat"):
            bad.append(f"{r['kod']}: işlem 'al' ya da 'sat' olmalı")
        if not (r["adet"] > 0) or not (r["fiyat"] > 0):
            bad.append(f"{r['kod']}: adet ve fiyat pozitif olmalı")
    if bad:
        raise ValueError("; ".join(bad))
    return df.sort_values(["tarih", "kod"]).reset_index(drop=True)


def save_transactions(df: pd.DataFrame, base: Path = PORTFOY_DIR) -> Path:
    df = normalize(df)
    base.mkdir(parents=True, exist_ok=True)
    p = base / "islemler.csv"
    df.to_csv(p, index=False)
    return p


def load_settings(base: Path = PORTFOY_DIR) -> dict[str, Any]:
    p = base / "ayar.yaml"
    if not p.exists():
        return {}
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_settings(data: dict[str, Any], base: Path = PORTFOY_DIR) -> None:
    base.mkdir(parents=True, exist_ok=True)
    with open(base / "ayar.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True)


# --- Öneri kayıtları ---------------------------------------------------------------------

def list_runs(runs_dir: Path = RUNS_DIR) -> list[str]:
    return sorted((p.name for p in runs_dir.glob("*") if (p / "oneri.json").exists()), reverse=True)


def load_run(run_id: str, runs_dir: Path = RUNS_DIR) -> dict[str, Any]:
    with open(runs_dir / run_id / "oneri.json", encoding="utf-8") as f:
        return json.load(f)


def transactions_from_run(run: dict[str, Any]) -> pd.DataFrame:
    """Öneriyi uyguladığını varsayarak 'al' işlemleri üretir (öneri tarihi ve öneri fiyatlarıyla).
    Fonlarda adet = tutar / fiyat (küsuratlı pay)."""
    day = dt.date.fromisoformat(run["olusturma"][:10])
    rows = []
    for p in run["pozisyonlar"]:
        if not p.get("tutar") or not p.get("fiyat"):
            continue
        tur = "hisse" if p["tur"] == "hisse" else "fon"
        adet = p.get("adet") if tur == "hisse" else round(p["tutar"] / p["fiyat"], 4)
        if not adet:
            continue
        rows.append({"tarih": day, "tur": tur, "kod": p["kod"], "islem": "al", "adet": adet,
                     "fiyat": round(float(p["fiyat"]), 6), "not": "öneriden aktarıldı"})
    return pd.DataFrame(rows, columns=COLUMNS)


# --- Pozisyonlar ve değerleme ------------------------------------------------------------

@dataclass
class Holding:
    tur: str
    kod: str
    adet: float = 0.0
    maliyet: float = 0.0          # eldeki adetlerin toplam maliyeti (ortalama maliyet yöntemi)
    gerceklesen_kar: float = 0.0
    ilk_tarih: dt.date | None = None


def holdings(tx: pd.DataFrame) -> tuple[list[Holding], list[str]]:
    """İşlemlerden eldeki pozisyonları ortalama maliyet yöntemiyle hesaplar."""
    book: dict[tuple[str, str], Holding] = {}
    notes: list[str] = []
    for r in tx.itertuples(index=False):
        h = book.setdefault((r.tur, r.kod), Holding(r.tur, r.kod))
        if r.islem == "al":
            h.adet += r.adet
            h.maliyet += r.adet * r.fiyat
            h.ilk_tarih = h.ilk_tarih or r.tarih
        else:
            qty = min(r.adet, h.adet)
            if r.adet > h.adet + 1e-9:
                notes.append(f"{r.kod}: {r.tarih} satışı eldeki adedi ({h.adet:g}) aşıyor; fazlası yok sayıldı")
            if qty > 0:
                avg = h.maliyet / h.adet
                h.gerceklesen_kar += (r.fiyat - avg) * qty
                h.maliyet -= avg * qty
                h.adet -= qty
            if h.adet <= 1e-9:
                h.adet, h.maliyet, h.ilk_tarih = 0.0, 0.0, None
    return list(book.values()), notes


def fund_class_map(con: duckdb.DuckDBPyConnection, rules: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Fon kodu -> (varlık sınıfı, fon unvanı). Kategori kuralları motorla aynı (rules.sleeves)."""
    cat_to_class = {c: sleeve for sleeve, cfg in rules["sleeves"].items() for c in cfg["categories"]}
    out = {}
    for code, title in con.execute("SELECT code, title FROM funds").fetchall():
        cat = classify_fund(title)[0]
        out[code] = (cat_to_class.get(cat, "diger"), title)
    return out


def asset_class(tur: str, kod: str, fund_map: dict[str, tuple[str, str]]) -> str:
    if tur == "hisse":
        return "hisse"
    if tur == "doviz":
        return "doviz"
    if tur == "altin":
        return "altin"
    if tur == "nakit":
        return "tl_sabit"
    return fund_map.get(kod, ("diger", ""))[0]


@dataclass
class Valuation:
    tarih: dt.date
    positions: pd.DataFrame          # pozisyon bazında değerleme
    by_class: dict[str, float]       # varlık sınıfı -> TL
    total: float
    cost: float
    realized: float
    notes: list[str] = field(default_factory=list)


def value(con: duckdb.DuckDBPyConnection, tx: pd.DataFrame, rules: dict[str, Any] | None = None) -> Valuation:
    rules = rules or load_rules()
    hs, notes = holdings(tx)
    fmap = fund_class_map(con, rules)
    names = dict(con.execute("SELECT symbol, name FROM stocks").fetchall())
    sectors = dict(con.execute("SELECT symbol, sector FROM stocks").fetchall())
    rows = []
    for h in hs:
        if h.adet <= 0:
            continue
        price, day = fiyat.at(fiyat.series(con, h.tur, h.kod))
        if price is None:
            notes.append(f"{h.kod}: güncel fiyat bulunamadı; maliyetinden değerlendi")
            price = h.maliyet / h.adet
        val = price * h.adet
        rows.append({
            "sinif": asset_class(h.tur, h.kod, fmap), "tur": h.tur, "kod": h.kod,
            "ad": names.get(h.kod) or fmap.get(h.kod, ("", ""))[1] or h.kod,
            "sektor": sectors.get(h.kod) if h.tur == "hisse" else None,
            "adet": h.adet, "ort_maliyet": h.maliyet / h.adet, "fiyat": price,
            "fiyat_tarihi": None if h.tur == "nakit" or day is None else day.date(),
            "deger": val, "maliyet": h.maliyet, "kar": val - h.maliyet,
            "kar_yuzde": (val / h.maliyet - 1) * 100 if h.maliyet else None,
            "ilk_tarih": h.ilk_tarih,
        })
    pos = pd.DataFrame(rows)
    total = float(pos["deger"].sum()) if len(pos) else 0.0
    if len(pos):
        pos["agirlik"] = pos["deger"] / total * 100
        order = {a: i for i, a in enumerate(ASSET_CLASSES)}
        pos = pos.assign(_o=pos["sinif"].map(order)).sort_values(["_o", "deger"], ascending=[True, False]).drop(columns="_o")
    by_class = {a: float(pos.loc[pos["sinif"] == a, "deger"].sum()) if len(pos) else 0.0 for a in ASSET_CLASSES}
    return Valuation(
        tarih=dt.date.today(), positions=pos.reset_index(drop=True), by_class=by_class, total=total,
        cost=float(pos["maliyet"].sum()) if len(pos) else 0.0,
        realized=sum(h.gerceklesen_kar for h in hs), notes=notes,
    )


def rebalance_plan(v: Valuation, target: dict[str, float]) -> pd.DataFrame:
    """Varlık sınıfı bazında hedef, mevcut, fark (puan) ve hedefe dönmek için TL tutarı (+ al / − sat)."""
    rows = []
    for a in ASSET_CLASSES:
        cur = v.by_class.get(a, 0.0) / v.total * 100 if v.total else 0.0
        tgt = float(target.get(a, 0.0))
        rows.append({"sinif": a, "hedef": tgt, "mevcut": cur, "fark_puan": cur - tgt,
                     "islem_tl": (tgt - cur) / 100 * v.total})
    return pd.DataFrame(rows)
