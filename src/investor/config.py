"""Ayar ve gizli bilgi yükleme."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"


@lru_cache(maxsize=1)
def settings() -> dict[str, Any]:
    with open(CONFIG_DIR / "settings.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def db_path() -> Path:
    p = Path(settings()["data"]["db_path"])
    return p if p.is_absolute() else ROOT / p


def evds_api_key() -> str | None:
    """Önce INVESTOR_EVDS_KEY ortam değişkeni, sonra config/secrets.yaml."""
    key = os.environ.get("INVESTOR_EVDS_KEY")
    if key:
        return key.strip()
    secrets = CONFIG_DIR / "secrets.yaml"
    if secrets.exists():
        with open(secrets, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        key = (data.get("evds_api_key") or "").strip()
        return key or None
    return None
