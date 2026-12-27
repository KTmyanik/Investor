"""Öneri çalıştırma.

    python -m investor.engine.run --profil profiles/ornek.yaml
    python -m investor.engine.run --profil profiles/ornek.yaml --strateji momentum --tutar 250000
    python -m investor.engine.run --profil profiles/ornek.yaml --analiz data/runs/<...>/analiz.json

Çıktılar data/runs/<zaman>/ altına yazılır: oneri.json (tam kayıt) ve rapor.md (okunur rapor).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import duckdb
import yaml

from .. import store
from ..config import ROOT
from ..sources.kap import MEASURE_LABELS
from ..sources.prices import to_yahoo
from . import allocation as A
from . import data as D
from . import funds as F
from . import scoring as S
from .portfolio import apply_amounts, build
from .profile import Profile, risk_class, strategy_weights
from .report import render
from .rules import ASSET_CLASSES, load_rules
from ..konjonktur.paket import latest_analysis
from ..konjonktur.schema import validate as validate_analysis

RUNS_DIR = ROOT / "data" / "runs"
CANDIDATE_COLUMNS = ["symbol", "name", "sector", "skor", "F_degerleme", "F_karlilik", "F_bilanco", "F_buyume",
                     "F_momentum", "F_temettu", "F_konjonktur", "pe", "pb", "pb_own", "roe", "margin_trend",
                     "rev_growth", "ni_growth", "ret_12_1", "div_yield", "div_continuity",
                     "eksik_faktorler"]


ANALYSIS_MAX_AGE_DAYS = 7


def load_analysis(path: Path | str | None) -> dict[str, Any]:
    """Konjonktür analizini şemaya göre doğrulayıp yükler. path == "son" ise en son analiz kullanılır.

    Geçersiz analiz kullanılmaz (hata verir); eski analiz uyarıyla kullanılır.
    """
    if not path:
        return {}
    if str(path) == "son":
        path = latest_analysis()
        if path is None:
            raise FileNotFoundError("Henüz konjonktür analizi yok; önce Claude Code'da /konjonktur çalıştırın")
    path = Path(path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    sectors = None
    pkg = path.parent / "paket.json"
    if pkg.exists():
        with open(pkg, encoding="utf-8") as f:
            sectors = set(json.load(f)["talimat"]["sektorler"])
    a, warnings = validate_analysis(data, load_rules()["tactical_band"], sectors)
    age = (dt.date.today() - a.tarih).days
    if age > ANALYSIS_MAX_AGE_DAYS:
        warnings.append(f"Konjonktür analizi {age} günlük; yenilenmesi önerilir")
    out = a.model_dump(mode="json")
    out["kaynak"] = str(path)
    out["yas_gun"] = age
    out["uyarilar"] = warnings
    return out


def recommend(profile: Profile, con: duckdb.DuckDBPyConnection, rules: dict[str, Any] | None = None,
              analysis: dict[str, Any] | None = None, as_of: dt.date | None = None) -> dict[str, Any]:
    rules = rules or load_rules()
    analysis = analysis or {}
    audit: list[str] = []

    # 1) Risk sınıfı
    risk = risk_class(profile, rules)
    audit += risk.notes

    # 2) Dağılım: stratejik -> profil düzeltmesi -> taktik -> likidite tamponu
    w0 = A.strategic(risk.risk_class, rules)
    w1, n = A.apply_profile(w0, profile, rules)
    audit += n
    w2, tilts, n = A.apply_tactical(w1, analysis.get("taktik"), rules["tactical_band"])
    audit += n
    buffer = A.liquidity_buffer(profile, rules)
    w3, n = A.ensure_buffer(w2, buffer)
    audit += n

    # 3) Hisse tarama ve skorlama
    label, fw = strategy_weights(profile, rules)
    audit.append(f"Strateji: {label}")
    stocks = D.load_stocks(con, as_of)
    pm = D.price_metrics(con, [to_yahoo(s) for s in stocks["symbol"]], as_of)
    pm["symbol"] = pm["yahoo"].str.removesuffix(".IS")
    fm = D.financial_metrics(con, stocks["symbol"].tolist())
    universe = stocks.merge(pm, on="symbol", how="left").merge(fm, on="symbol", how="left")
    universe = universe.merge(D.pb_history(con, stocks, as_of), on="symbol", how="left")
    passed, rejected = S.screen(universe, profile, rules)
    audit.append(f"Hisse evreni {len(universe)}; elemeyi geçen {len(passed)}")
    scored = S.score(S.add_derived(passed, analysis.get("sektor_gorusleri")), fw)

    # 4) Fonlar
    funds_all = D.load_funds(con, as_of, rules["fund_filters"].get("foreign_asset_codes"))
    funds_ok, funds_rej = F.screen_funds(funds_all, rules)
    audit.append(f"Fon evreni {len(funds_all)}; elemeyi geçen {len(funds_ok)}")

    # 5) Portföy
    b = build(w3, buffer, profile, rules, scored, funds_ok, fw)
    audit += b.notes
    b.warnings += measure_warnings(b.positions, scored) + jump_warnings(b.positions, scored)
    if profile.faizsiz and stocks["katilim"].isna().all():
        b.warnings.append("BIST Katılım endeksi listesi alınmamış; faizsiz filtre yalnızca sektöre bakıyor. Verileri güncelle.")
    dates = D.data_as_of(con)
    if w := measures_age_warning(dates["pazar_tedbir"], rules, as_of):
        b.warnings.append(w)
    allocated = sum(b.weights.values())
    if allocated < 99.5:
        b.warnings.append(
            f"Dağılımın yalnızca %{allocated:.1f}'i ürüne bağlanabildi (elemeyi geçen hisse {len(scored)}, "
            f"fon {len(funds_ok)}). Kalan kısım için uygun ürün yok; veriyi güncelle ya da eleme eşiklerini gözden geçir."
            .replace(".", ",", 1))
    positions = b.positions
    if profile.tutar:
        positions, n = apply_amounts(positions, profile.tutar)
        audit += n

    return {
        "olusturma": dt.datetime.now().isoformat(timespec="seconds"),
        "veri_tarihleri": dates,
        "profil": profile.model_dump(),
        "risk": risk.model_dump(),
        "dagilim": {
            "stratejik": w0, "profil_sonrasi": w1, "taktik_uygulanan": tilts,
            "likidite_tamponu": buffer, "hedef": w3, "gerceklesen": b.weights,
        },
        "strateji": {"etiket": label, "agirliklar": fw},
        "konjonktur": {k: v for k, v in analysis.items() if k != "taktik"} or None,
        "pozisyonlar": positions,
        "aday_hisseler": _records(scored.head(25), CANDIDATE_COLUMNS),
        "elenme_ozeti": {
            "hisse": rejected["elenme_nedeni"].value_counts().to_dict(),
            "fon": funds_rej["elenme_nedeni"].value_counts().to_dict(),
        },
        "karar_izi": audit,
        "uyarilar": b.warnings + (analysis.get("uyarilar") or []),
    }


def measure_warnings(positions: list[dict], scored) -> list[str]:
    """Önerilen hisselerde süren, elemeyi gerektirmeyen tedbirler."""
    held = {p["kod"] for p in positions if p["tur"] == "hisse"}
    hit = scored[scored["symbol"].isin(held) & scored["measure"].notna()]
    return [f"{r.symbol}: Borsa İstanbul tedbiri var, {MEASURE_LABELS[r.measure]} "
            f"(son gün {r.measure_end:%d.%m.%Y})" for r in hit.itertuples()]


def jump_warnings(positions: list[dict], scored) -> list[str]:
    """Fiyat geçmişinde açıklanamayan sıçrama olan önerilen hisseler."""
    held = {p["kod"] for p in positions if p["tur"] == "hisse"}
    hit = scored[scored["symbol"].isin(held) & scored["price_jump"].notna()]
    return [f"{r.symbol}: fiyat geçmişinde açıklanamayan sıçrama var ({r.price_jump:%d.%m.%Y}); momentum puanı nötr sayıldı"
            for r in hit.itertuples()]


def measures_age_warning(updated: str | None, rules: dict[str, Any], as_of: dt.date | None = None) -> str | None:
    if not updated:
        return "Pazar ve tedbir verisi (KAP) hiç alınmamış; Yakın İzleme ve tedbir filtresi çalışmadı. Verileri güncelle."
    age = ((as_of or dt.date.today()) - dt.date.fromisoformat(updated)).days
    if age > rules["stock_filters"]["measures_max_age_days"]:
        return (f"Pazar ve tedbir verisi (KAP) {age} günlük; Yakın İzleme ve tedbir filtresi güncel olmayabilir. "
                "Verileri güncelle.")
    return None


def _records(df, cols: list[str]) -> list[dict]:
    cols = [c for c in cols if c in df.columns]
    out = json.loads(df[cols].to_json(orient="records", force_ascii=False))
    for r in out:
        for k, v in r.items():
            if isinstance(v, float):
                r[k] = round(v, 4)
    return out


def save(result: dict[str, Any], runs_dir: Path = RUNS_DIR) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    d = runs_dir / stamp
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "oneri.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, default=str)
    (d / "rapor.md").write_text(render(result), encoding="utf-8")
    return d


def load_profile(path: Path, overrides: dict[str, Any]) -> Profile:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    data.update({k: v for k, v in overrides.items() if v is not None})
    return Profile(**data)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Investor öneri motoru")
    ap.add_argument("--profil", required=True, type=Path)
    ap.add_argument("--strateji")
    ap.add_argument("--tutar", type=float)
    ap.add_argument("--analiz", help="konjonktür analizi: analiz.json yolu ya da 'son'")
    ap.add_argument("--kaydetme", action="store_true", help="data/runs altına yazma")
    args = ap.parse_args(argv)

    profile = load_profile(args.profil, {"strateji": args.strateji, "tutar": args.tutar})
    con = store.connect()
    result = recommend(profile, con, analysis=load_analysis(args.analiz))
    print(render(result))
    if not args.kaydetme:
        print(f"\nKaydedildi: {save(result)}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
