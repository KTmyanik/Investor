"""config/rules.yaml yükleme."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from ..config import CONFIG_DIR

ASSET_CLASSES = ["tl_sabit", "doviz", "altin", "hisse", "diger"]
ASSET_LABELS = {
    "tl_sabit": "TL sabit getiri",
    "doviz": "Döviz ve eurobond",
    "altin": "Altın",
    "hisse": "Hisse",
    "diger": "Diğer (değişken, karma, fon sepeti)",
}
FACTORS = ["degerleme", "karlilik", "bilanco", "buyume", "momentum", "temettu", "konjonktur"]


@lru_cache(maxsize=4)
def load_rules(path: str | None = None) -> dict[str, Any]:
    p = Path(path) if path else CONFIG_DIR / "rules.yaml"
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)
