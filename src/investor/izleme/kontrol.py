"""Kural kontrol listesi: izleme kurallarının hangisi geçti, hangisi dikkat istiyor.

Sonuçlar uyari.check çıktısından türetilir (uyarının `kural` alanı); böylece liste ile uyarılar çelişemez.
"""
from __future__ import annotations

from typing import Any

from .portfoy import Valuation

GECTI, UYARI, BILGI, ATLANDI = "gecti", "uyari", "bilgi", "atlandi"


def checklist(alerts: list[dict[str, str]], v: Valuation, run: dict[str, Any] | None,
              rules: dict[str, Any]) -> list[dict[str, Any]]:
    """Her kural için: grup, kural, durum, mesajlar."""
    m, pr = rules["monitoring"], rules["portfolio_rules"]
    kinds = set(v.positions["tur"]) if len(v.positions) else set()
    stock, fund = "hisse" in kinds, "fon" in kinds
    no_run, no_stock, no_fund = "Hedef öneri seçilmedi.", "Portföyde hisse yok.", "Portföyde fon yok."
    table = [  # grup, kimlik, kural, uygulanabilir mi, değilse neden
        ("Dağılım", "sapma", f"Varlık sınıfları hedefe ±{m['class_drift_points']} puandan yakın", bool(run), no_run),
        ("Dağılım", "oneri_yasi", f"Hedef öneri {m['review_days']} günden yeni", bool(run), no_run),
        ("Yoğunlaşma", "tek_hisse", f"Tek hissenin portföydeki payı en çok %{pr['max_single_stock']}", stock, no_stock),
        ("Yoğunlaşma", "tek_fon", f"Tek fonun portföydeki payı en çok %{pr['max_single_fund']}", fund, no_fund),
        ("Yoğunlaşma", "sektor", f"Tek sektörün hisseler içindeki payı en çok %{pr['max_sector_share_of_equity']}", stock, no_stock),
        ("Hisseler", "maliyet", f"Maliyetine göre %{m['stock_drop_from_cost']} ya da daha çok düşen hisse yok", stock, no_stock),
        ("Hisseler", "eleme", "Hisseler motorun elemesini hâlâ geçiyor", stock and bool(run), no_run if stock else no_stock),
        ("Hisseler", "kap", "Bakılması gereken yeni bilanço ya da KAP bildirimi yok", stock, no_stock),
        ("Veri", "fiyat", f"Fiyatlar en çok {m['data_max_age_days']} günlük", True, ""),
        ("Veri", "konjonktur", f"Konjonktür analizi güncel (en çok {m['analysis_max_age_days']} günlük)", True, ""),
    ]
    out = []
    for group, rule_id, label, applies, why in table:
        hits = [a for a in alerts if a.get("kural") == rule_id]
        if hits:
            state = UYARI if any(a["seviye"] == "uyari" for a in hits) else BILGI
        else:
            state = GECTI if applies else ATLANDI
        out.append({"grup": group, "kural": label, "durum": state,
                    "mesajlar": [a["mesaj"] for a in hits] or ([why] if state == ATLANDI else [])})
    return out
