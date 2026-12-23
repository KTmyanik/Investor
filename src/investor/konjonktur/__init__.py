"""Konjonktür analizi: veri paketi (uygulama) ↔ analiz (Claude Code /konjonktur becerisi).

Akış:
    1. python -m investor.konjonktur paket      -> data/analysis/<tarih>/paket.json
    2. Claude Code'da /konjonktur                -> data/analysis/<tarih>/analiz.json + analiz.md
    3. python -m investor.konjonktur dogrula      -> şemaya uygunluk kontrolü
    4. python -m investor.engine.run --profil ... --analiz son

Analiz profile bağlı değildir: bir kez yapılır, farklı profiller için tekrar kullanılabilir.
"""
