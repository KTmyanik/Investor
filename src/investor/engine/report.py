"""Öneri sonucunu okunur Markdown rapora çevirir."""
from __future__ import annotations

from typing import Any

from .rules import ASSET_CLASSES, ASSET_LABELS

DISCLAIMER = ("> Bu rapor kişisel karar destek aracının kural tabanlı çıktısıdır; yatırım tavsiyesi değildir. "
              "Veriler gayriresmî kaynaklardan gelir ve gecikmeli olabilir. Son karar sana aittir.")


def _tl(x: float | None) -> str:
    return "–" if x is None else f"{x:,.0f}".replace(",", ".") + " TL"


def _p(x: float | None, digits: int = 1) -> str:
    return "–" if x is None else f"%{x:.{digits}f}".replace(".", ",")


def valor(p: dict[str, Any]) -> str:
    v = p.get("satis_valoru")
    return "–" if v is None else f"T+{v}"


REJIM_LABELS = {
    "para_politikasi": "Para politikası", "enflasyon": "Enflasyon", "kur": "Kur", "risk_istahi": "Risk iştahı",
}


def _konjonktur(k: dict[str, Any], used_strategy: str) -> list[str]:
    L = ["", "## Konjonktür analizi", "",
         f"Analiz tarihi {k.get('tarih')} ({k.get('yas_gun', '?')} gün önce) · dosya: {k.get('kaynak')}", ""]
    if k.get("ozet"):
        L += [k["ozet"], ""]
    rj = k.get("rejim") or {}
    if rj:
        L.append("**Rejim:** " + ", ".join(f"{REJIM_LABELS[f]} {rj[f].replace('_', ' ')}" for f in REJIM_LABELS if f in rj))
        if rj.get("aciklama"):
            L += ["", rj["aciklama"]]
        L.append("")
    vg = k.get("varlik_gorunumu") or {}
    if vg:
        L += ["| Varlık sınıfı | Görüş | Gerekçe |", "|---|---|---|"]
        for a in ASSET_CLASSES:
            if a in vg:
                L.append(f"| {ASSET_LABELS[a]} | {vg[a]['gorus']} | {vg[a]['gerekce']} |")
        L.append("")
    if k.get("sektor_gorusleri"):
        L.append("**Sektör görüşleri** (−1 olumsuz … +1 olumlu): "
                 + ", ".join(f"{s} {v:+g}".replace(".", ",") for s, v in sorted(k["sektor_gorusleri"].items(), key=lambda x: -x[1])))
        L.append("")
    if k.get("strateji_onerisi"):
        L.append(f"**Analizin önerdiği strateji:** {k['strateji_onerisi']} — {k.get('strateji_gerekcesi', '')} "
                 f"(bu çalışmada kullanılan: {used_strategy})")
        L.append("")
    if k.get("senaryolar"):
        L += ["| Senaryo | Olasılık | Açıklama | Portföy etkisi |", "|---|---|---|---|"]
        for s in k["senaryolar"]:
            L.append(f"| {s['ad']} | %{s['olasilik'] * 100:.0f} | {s['aciklama']} | {s['portfoy_etkisi']} |")
        L.append("")
    if k.get("riskler"):
        L += ["**Riskler:**"] + [f"- {x}" for x in k["riskler"]] + [""]
    if k.get("izlenecekler"):
        L += ["**İzlenecekler:**"] + [f"- {i['tarih'] or 'tarih yok'}: {i['olay']}" for i in k["izlenecekler"]] + [""]
    if k.get("kaynaklar"):
        L += ["**Kaynaklar:**"] + [f"- [{s['baslik']}]({s['url']})" + (f" ({s['tarih']})" if s.get("tarih") else "")
                                   for s in k["kaynaklar"]]
    return L


def render(r: dict[str, Any]) -> str:
    L: list[str] = []
    risk, dag, prof = r["risk"], r["dagilim"], r["profil"]
    L += ["# Portföy önerisi", "", DISCLAIMER, ""]
    L.append(f"Oluşturma: {r['olusturma']}  ")
    vt = r["veri_tarihleri"]
    L.append(f"Veri tarihleri: fiyatlar {vt['fiyatlar']}, fonlar {vt['fonlar']}, bilançolar {vt['bilancolar']}, "
             f"pazar ve tedbirler {vt.get('pazar_tedbir') or 'yok'}, makro {vt['makro'] or 'yok'}")
    L += ["", "## Profil ve risk sınıfı", ""]
    L.append(f"**Risk sınıfı: {risk['risk_class']} / 7** (puan {risk['score']})  ")
    L.append(f"Strateji: {r['strateji']['etiket']} · Getiri ölçütü: {prof['getiri_olcutu']} · "
             f"Faizsiz: {'evet' if prof['faizsiz'] else 'hayır'}" + (f" · Tutar: {_tl(prof['tutar'])}" if prof["tutar"] else ""))
    for c in risk["caps"]:
        L.append(f"- {c}")

    L += ["", "## Varlık dağılımı", "", "| Varlık sınıfı | Stratejik | Hedef | Gerçekleşen |", "|---|---|---|---|"]
    for a in ASSET_CLASSES:
        L.append(f"| {ASSET_LABELS[a]} | {_p(dag['stratejik'][a], 0)} | {_p(dag['hedef'][a])} | {_p(dag['gerceklesen'][a])} |")
    if dag["taktik_uygulanan"]:
        L.append("")
        L.append("Konjonktür kaydırması: " + ", ".join(f"{ASSET_LABELS[a]} {v:+.1f}".replace(".", ",")
                                                     for a, v in dag["taktik_uygulanan"].items() if v))
    k = r.get("konjonktur")
    if k:
        L += _konjonktur(k, r["strateji"]["etiket"])

    L += ["", "## Pozisyonlar", ""]
    has_amount = any("tutar" in p for p in r["pozisyonlar"])
    head = "| Dilim | Kod | Ad | Ağırlık | Skor | Satış valörü |" + (" Tutar | Adet |" if has_amount else "")
    L += [head, "|" + "---|" * (head.count("|") - 1)]
    for p in r["pozisyonlar"]:
        name = p["ad"] if len(p["ad"]) <= 48 else p["ad"][:45] + "…"
        row = f"| {ASSET_LABELS[p['dilim']].split(' (')[0]} | {p['kod']} | {name} | {_p(p['agirlik'])} | {p['skor']:.0f} | {valor(p)} |"
        if has_amount:
            row += f" {_tl(p.get('tutar'))} | {p.get('adet', '') if p['tur'] == 'hisse' else ''} |"
        L.append(row)

    L += ["", "## Gerekçeler", ""]
    for p in r["pozisyonlar"]:
        L.append(f"**{p['kod']}** ({p['ad'][:60]})")
        for g in p["gerekce"]:
            L.append(f"- {g}")
        if p.get("likidite_fonu"):
            L.append("- Likidite fonu: acil nakit ihtiyacı ve küsuratlar burada tutulur")
        if p.get("eksik_veri"):
            L.append(f"- Verisi eksik faktörler nötr kabul edildi: {p['eksik_veri']}")
        if p.get("not"):
            L.append(f"- {p['not']}")
        L.append("")

    if r.get("uyarilar"):
        L += ["## Uyarılar", ""] + [f"- {u}" for u in r["uyarilar"]] + [""]

    L += ["## Karar izi", ""] + [f"{i}. {a}" for i, a in enumerate(r["karar_izi"], 1)]
    eh = r["elenme_ozeti"]["hisse"]
    if eh:
        L += ["", "Hisse elenme nedenleri: " + ", ".join(f"{k} ({v})" for k, v in eh.items())]
    ef = r["elenme_ozeti"]["fon"]
    if ef:
        L += ["", "Fon elenme nedenleri: " + ", ".join(f"{k} ({v})" for k, v in ef.items())]

    L += ["", "## Bilinen sınırlar", "",
          "- Büyüme oranları reeldir: enflasyon muhasebesi uygulamayan şirketlerin (bankalar, yabancı para esaslı şirketler) rakamları TÜFE'yle düzeltilir; bu ayrım veriden yaklaşık yapılır.",
          *([] if r.get("konjonktur") else ["- Konjonktür analizi verilmedi: taktik kaydırma yok, konjonktür uyumu faktörü herkes için nötr."]),
          "- Fon yönetim ücreti fon fiyatına zaten yansımıştır. Stopaj, bireysel yatırımcı ve bugün alınan pay için config/rules.yaml > fund_tax oranlarıyla hesaplanır; alımdan önce güncel oranı kontrol et.",
          ]
    if r["profil"]["faizsiz"]:
        L.append("- Faizsiz tercihte hisseler BIST Katılım Tüm endeksi üyeliğine, fonlar unvandaki \"KATILIM\" ibaresine göre seçilir.")
    return "\n".join(L) + "\n"
