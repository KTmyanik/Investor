"""İki kayıtlı önerinin farkı: hangi ürün girdi, hangisi çıktı, ağırlıklar nasıl değişti."""
from __future__ import annotations

from typing import Any

import pandas as pd

from ..engine.rules import ASSET_CLASSES

ORDER = {"girdi": 0, "çıktı": 1, "değişti": 2, "aynı": 3}


def weights(run: dict[str, Any]) -> dict[str, float]:
    """Varlık sınıfı ağırlıkları, pozisyonların gerçek (lot sonrası) ağırlıklarından."""
    return {a: sum(p.get("gercek_agirlik") or p["agirlik"] for p in run["pozisyonlar"] if p["dilim"] == a)
            for a in ASSET_CLASSES}


def compare(old: dict[str, Any], new: dict[str, Any], tolerance: float = 0.5) -> pd.DataFrame:
    """Ürün bazında eski ve yeni ağırlık (%). `tolerance` puandan küçük fark 'aynı' sayılır."""
    rows: dict[str, dict[str, Any]] = {}
    for col, run in (("eski", old), ("yeni", new)):
        for p in run["pozisyonlar"]:
            r = rows.setdefault(p["kod"], {"dilim": p["dilim"], "kod": p["kod"], "ad": p["ad"], "eski": 0.0, "yeni": 0.0})
            r[col] += p.get("gercek_agirlik") or p["agirlik"]
    df = pd.DataFrame(list(rows.values()), columns=["dilim", "kod", "ad", "eski", "yeni"])
    df["fark"] = df["yeni"] - df["eski"]
    df["durum"] = ["girdi" if e == 0 else "çıktı" if y == 0 else "değişti" if abs(y - e) >= tolerance else "aynı"
                   for e, y in zip(df["eski"], df["yeni"])]
    return df.sort_values(["durum", "fark"], key=lambda s: s.map(ORDER) if s.name == "durum" else -s.abs()).reset_index(drop=True)
