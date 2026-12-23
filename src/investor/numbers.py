"""Türkçe biçimli sayıları ayrıştırma yardımcıları."""
from __future__ import annotations

import math
import re
from typing import Any

_MISSING = {"", "-", "A/D", "a/d", "N/A", "n/a", "nan", "None", "null"}


def tr_float(value: Any) -> float | None:
    """'1.599,8' -> 1599.8, '2,37' -> 2.37, '-15,90' -> -15.9, 'A/D' -> None.

    Sayı zaten float/int ise olduğu gibi döner. Türkçe biçimde nokta binlik, virgül ondalık ayıracıdır.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return None if isinstance(value, float) and math.isnan(value) else float(value)
    s = str(value).strip().replace("%", "").replace("\xa0", "").replace(" ", "")
    if s in _MISSING:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        # '4.560.000.000' gibi yalnızca binlik ayıracı içeren değer
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def plain_float(value: Any) -> float | None:
    """API'lerden gelen makine biçimli sayı ('559178000000', '1.5', None) -> float."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return None if isinstance(value, float) and math.isnan(value) else float(value)
    s = str(value).strip()
    if s in _MISSING:
        return None
    try:
        return float(s)
    except ValueError:
        return None
