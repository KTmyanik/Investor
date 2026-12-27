"""Investor web arayüzü (Streamlit).

    .venv\\Scripts\\streamlit run src/investor/app.py

Sayfalar: Öneri (profil soruları + strateji → portföy), Portföy (takip ve yeniden dengeleme),
İsabet (geçmiş önerilerin sonucu), Konjonktür, Geçmiş, Veri.
Veritabanı bağlantısı her işlemde açılıp kapatılır; böylece veri güncellemesi ayrı bir süreçte çalışabilir.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import yaml

from investor import store
from investor.config import ROOT
from investor.engine import data as D
from investor.engine.profile import Profile
from investor.engine.report import render, valor
from investor.engine.rules import ASSET_CLASSES, ASSET_LABELS, FACTORS, load_rules
from investor.engine.run import RUNS_DIR, load_analysis, recommend, save
from investor.izleme import bildirim as B
from investor.izleme import isabet as IS
from investor.izleme import portfoy as PF
from investor.izleme import uyari as UY
from investor.izleme.fiyat import TURLER
from investor.konjonktur import paket as P

LAST_PROFILE = ROOT / "data" / "son_profil.yaml"
DEFAULT_PROFILE = ROOT / "profiles" / "ornek.yaml"
DISCLAIMER = ("Bu uygulama kişisel bir karar destek aracıdır; çıktıları yatırım tavsiyesi değildir. "
              "Son karar ve sorumluluk kullanıcıya aittir.")
FACTOR_LABELS = {"degerleme": "Değerleme", "karlilik": "Kârlılık", "bilanco": "Bilanço", "buyume": "Büyüme",
                 "momentum": "Momentum", "temettu": "Temettü", "konjonktur": "Konjonktür uyumu"}
# Strateji seçeneklerinin üzerine gelince görünen açıklamalar (ağırlıklar rules.yaml'dan eklenir)
STRATEGY_INFO = {
    "deger": {
        "arar": "Kazancına ve özkaynağına göre ucuz fiyatlanan şirketler: sektörüne göre düşük F/K, PD/DD, FD/FAVÖK.",
        "kazandirir": "Piyasa şirketi yeniden değerlediğinde fiyatın makul değere yaklaşması; üstüne temettü.",
        "zaman": "Dip ve toparlanma dönemleri, faiz indirimlerinin başladığı dönemler.",
        "risk": "Değer tuzağı: ucuz olan ucuz kalabilir. Getirinin gelmesi uzun sürebilir.",
    },
    "kalite": {
        "arar": "Özsermaye kârlılığı ve FAVÖK marjı yüksek, borcu düşük, bilançosu sağlam şirketler.",
        "kazandirir": "İstikrarlı kâr büyümesinin zamanla fiyata yansıması; düşüşlerde genelde daha az kayıp.",
        "zaman": "Sıkı para politikası, yüksek faiz ve belirsizlik dönemleri.",
        "risk": "Çoğu zaman pahalıdır; hızlı ve geniş yükselişlerde geride kalabilir.",
    },
    "momentum": {
        "arar": "Son 12 ayda (son ay hariç) ve son 6 ayda piyasadan güçlü giden hisseler.",
        "kazandirir": "Güçlü trendlerin bir süre daha sürme eğiliminden yararlanmak.",
        "zaman": "Belirgin yükseliş trendi olan piyasalar.",
        "risk": "Trend dönünce sert kayıp. Sık yeniden dengeleme ve işlem maliyeti gerekir; düşen piyasada zayıftır.",
    },
    "temettu": {
        "arar": "Temettü verimi yüksek, bilançosu bu temettüyü taşıyabilecek şirketler.",
        "kazandirir": "Düzenli nakit temettü geliri artı fiyat getirisi; dalgalanma genelde daha düşük.",
        "zaman": "Yatay piyasalar ve düzenli nakit akışının önemli olduğu dönemler.",
        "risk": "Temettü kesilebilir; tek seferlik yüksek verim yanıltır (raporda işaretlenir). Büyüme sınırlıdır, "
                "temettüden stopaj kesilir.",
    },
    "dengeli": {
        "arar": "Tek bir tarza yaslanmadan bütün faktörlere yakın ağırlık.",
        "kazandirir": "Çeşitlendirme: bir tarz kötü giderken diğerleri dengeler.",
        "zaman": "Dönemin yönü belirsizken; varsayılan seçenek.",
        "risk": "Hiçbir dönemde en iyi sonucu vermez; sonuç ortalamaya yakın olur.",
    },
}
STRATEGY_INFO_FIELDS = {"arar": "Ne arar", "kazandirir": "Nasıl kazandırır", "zaman": "Ne zaman öne çıkar",
                        "risk": "Riski"}
BENCHMARKS = {"tl_reel": "Enflasyonun üstünde TL getiri", "usd": "Dolar bazında getiri", "bist": "BIST 100'ü geçmek"}
SHORT_LABELS = {"tl_sabit": "TL sabit", "doviz": "Döviz", "altin": "Altın", "hisse": "Hisse", "diger": "Diğer"}
REJIM_VALUES = {"sikilasma": "sıkılaşma", "sikilasma_sonu": "sıkılaşmanın sonu", "gevseme_baslangici":
                "gevşemenin başlangıcı", "gevseme": "gevşeme", "notr": "nötr", "dusus": "düşüş", "yatay": "yatay",
                "yukselis": "yükseliş", "stabil": "istikrarlı", "kontrollu_deger_kaybi": "kontrollü değer kaybı",
                "baski_altinda": "baskı altında", "yuksek": "yüksek", "dusuk": "düşük", "olumlu": "olumlu",
                "olumsuz": "olumsuz"}
REJIM_LABELS = {"para_politikasi": "Para politikası", "enflasyon": "Enflasyon", "kur": "Kur",
                "risk_istahi": "Risk iştahı"}


# --- Yardımcılar -------------------------------------------------------------------------
def tl(x: float | None) -> str:
    return "" if x is None or pd.isna(x) else f"{x:,.0f} TL".replace(",", ".")


def connect():
    try:
        return store.connect()
    except Exception as e:  # noqa: BLE001 — kilitli veritabanı (güncelleme sürüyor) vb.
        st.error(f"Veritabanı açılamadı: {e}. Veri güncellemesi sürüyorsa bitmesini bekleyin.")
        st.stop()


def last_profile() -> dict[str, Any]:
    for p in (LAST_PROFILE, DEFAULT_PROFILE):
        if p.exists():
            with open(p, encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
    return {}


def remember_profile(profile: Profile) -> None:
    LAST_PROFILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LAST_PROFILE, "w", encoding="utf-8") as f:
        yaml.safe_dump(profile.model_dump(exclude_none=True), f, allow_unicode=True, sort_keys=False)


@st.cache_data(ttl=600)
def sector_list() -> list[str]:
    con = connect()
    try:
        return [r[0] for r in con.execute("SELECT DISTINCT sector FROM stocks WHERE sector IS NOT NULL ORDER BY 1").fetchall()]
    finally:
        con.close()


def current_analysis() -> tuple[dict[str, Any] | None, str | None]:
    """(analiz, hata) — geçersiz ya da hiç yoksa analiz None."""
    try:
        return load_analysis("son"), None
    except FileNotFoundError as e:
        return None, str(e)
    except Exception as e:  # noqa: BLE001 — şema hatası
        return None, f"En son analiz geçersiz, kullanılmayacak: {e}"


def strategy_info(name: str, strategies: dict) -> dict | None:
    """Stratejinin açıklaması ve rules.yaml'daki en yüksek üç faktör ağırlığı."""
    if name not in STRATEGY_INFO:
        return None
    w = sorted(((strategies[name].get(f, 0), f) for f in FACTORS), reverse=True)[:3]
    agirlik = "Ağırlıklar: " + ", ".join(f"{FACTOR_LABELS[f].lower()} %{v}" for v, f in w if v)
    return {**STRATEGY_INFO[name], "agirlik": agirlik}


def strategy_hover_css(names: list[str], strategies: dict) -> None:
    """Strateji radyo seçeneklerinin üzerine gelince açılan açıklama kutuları (yalnızca CSS)."""
    root = '.st-key-strateji_secim div[role="radiogroup"] > *'
    rules = [f"{root} {{ position: relative; }}",
             f"{root}:hover::after {{ position: absolute; top: calc(100% + 6px); z-index: 1000; width: 360px;"
             " white-space: pre-line; padding: 10px 12px; border-radius: 8px; background: #262730; color: #fafafa;"
             " font-size: 0.82rem; line-height: 1.45; font-weight: 400; box-shadow: 0 4px 14px rgba(0,0,0,.25);"
             " pointer-events: none; }"]
    for i, s in enumerate(names, start=1):
        info = strategy_info(s, strategies)
        if not info:
            continue
        text = "\n".join([strategies[s]["etiket"].upper()]
                         + [f"▸ {STRATEGY_INFO_FIELDS[k]}: {info[k]}" for k in STRATEGY_INFO_FIELDS]
                         + [info["agirlik"]])
        css_text = json.dumps(text, ensure_ascii=False).replace("\\n", "\\A ")
        side = "left: 0;" if i <= (len(names) + 1) // 2 else "right: 0;"
        rules.append(f"{root}:nth-child({i}):hover::after {{ content: {css_text}; {side} }}")
    st.html("<style>" + "\n".join(rules) + "</style>")


def run_label(run_id: str) -> str:
    """'20261223-085604' -> '23.12.2026 08:56 · sınıf 5 · Kalite · 1.000.000 TL'"""
    try:
        r = PF.load_run(run_id)
        when = dt.datetime.strptime(run_id, "%Y%m%d-%H%M%S").strftime("%d.%m.%Y %H:%M")
        amount = r.get("profil", {}).get("tutar")
        return f"{when} · sınıf {r['risk']['risk_class']} · {r['strateji']['etiket']}" + (f" · {tl(amount)}" if amount else "")
    except Exception:  # noqa: BLE001
        return run_id


def analysis_day() -> dt.date | None:
    p = P.latest_analysis()
    return dt.date.fromisoformat(p.parent.name) if p else None


# --- Öneri sayfası -------------------------------------------------------------------------
def page_oneri() -> None:
    rules = load_rules()
    prev = last_profile()
    prev_answers = prev.get("cevaplar", {})
    analysis, analysis_err = current_analysis()

    st.title("Portföy önerisi")
    st.caption(DISCLAIMER)

    with st.form("profil"):
        st.subheader("1. Profil")
        st.caption("Sorular her çalışmada yeniden sorulur; bir önceki cevapların varsayılan olarak gelir.")
        answers: dict[str, str] = {}
        cols = st.columns(2)
        for i, (key, q) in enumerate(rules["risk_questions"].items()):
            options = list(q["secenekler"])
            default = prev_answers.get(key)
            with cols[i % 2]:
                answers[key] = st.radio(
                    q["soru"], options, index=options.index(default) if default in options else 0,
                    format_func=lambda o, q=q: q["secenekler"][o]["etiket"], key=f"q_{key}")

        c1, c2, c3 = st.columns(3)
        bench_opts = list(BENCHMARKS)
        getiri = c1.selectbox("Getiriyi neye göre ölçüyorsun?", bench_opts,
                              index=bench_opts.index(prev.get("getiri_olcutu", "tl_reel")),
                              format_func=BENCHMARKS.get)
        tutar = c2.number_input("Yatırım tutarı (TL)", min_value=0.0, step=10000.0,
                                value=float(prev.get("tutar") or 0), help="0 bırakırsan yalnızca ağırlıklar verilir")
        faizsiz = c3.toggle("Faizsiz ürün tercihi", value=bool(prev.get("faizsiz", False)),
                            help="Mevduat, tahvil ve banka/sigorta hisseleri yerine katılım ürünleri; "
                                 "hisseler yalnızca BIST Katılım Tüm endeksinden seçilir")

        st.subheader("2. Strateji")
        strategies = rules["strategies"]
        names = list(strategies)
        suggested = analysis.get("strateji_onerisi") if analysis else None
        if suggested:
            st.info(f"Konjonktür analizinin önerisi: **{strategies[suggested]['etiket']}** — "
                    f"{analysis.get('strateji_gerekcesi', '')}")
        default_strategy = prev.get("strateji", "dengeli")
        with st.container(key="strateji_secim"):
            strategy_hover_css(names, strategies)
            strateji = st.radio(
                "Hisse seçim stratejisi", names, horizontal=True,
                index=names.index(default_strategy) if default_strategy in names else names.index("dengeli"),
                format_func=lambda s: strategies[s]["etiket"] + (" ★" if s == suggested else ""),
                help="Bir seçeneğin üzerine gelince ne aradığı, nasıl kazandırdığı ve riski görünür. "
                     "Hepsi yan yana: \"Stratejiler ne anlama geliyor?\" bölümü.")
        with st.expander("Stratejiler ne anlama geliyor?"):
            for s in names:
                info = strategy_info(s, strategies)
                if info:
                    st.markdown(f"**{strategies[s]['etiket']}** · {info['agirlik']}\n\n"
                                + "\n".join(f"- *{STRATEGY_INFO_FIELDS[k]}:* {info[k]}" for k in STRATEGY_INFO_FIELDS))
            st.caption("Bütün stratejilerde konjonktür uyumuna %10–15 pay ayrılır; hisseler önce aynı eleme "
                       "filtrelerinden geçer. Bu açıklamalar tarzların genel eğilimidir; hiçbir strateji getiriyi "
                       "garanti etmez ve geçmişte işe yaraması gelecekte de yarayacağı anlamına gelmez.")
        with st.expander("Faktör ağırlıkları"):
            st.dataframe(
                pd.DataFrame({strategies[s]["etiket"]: {FACTOR_LABELS[f]: strategies[s].get(f, 0) for f in FACTORS}
                              for s in names}),
                use_container_width=True)
            custom = st.checkbox("Elle ağırlık gir (seçili stratejinin yerine geçer)",
                                 value=bool(prev.get("strateji_agirliklari")))
            prev_w = prev.get("strateji_agirliklari") or strategies[strateji]
            wcols = st.columns(len(FACTORS))
            custom_w = {f: wcols[i].number_input(FACTOR_LABELS[f], 0, 100, int(prev_w.get(f, 0)), key=f"w_{f}")
                        for i, f in enumerate(FACTORS)}

        st.subheader("3. Kısıtlar ve konjonktür")
        k1, k2 = st.columns(2)
        haric_sektor = k1.multiselect("Hariç tutulacak sektörler", sector_list(),
                                      default=[s for s in prev.get("haric_sektorler", []) if s in sector_list()])
        haric_hisse = k2.text_input("Hariç tutulacak hisseler (virgülle)", ", ".join(prev.get("haric_hisseler", [])))
        if analysis:
            use_analysis = st.toggle(
                f"Konjonktür analizini uygula ({analysis['tarih']}, {analysis['yas_gun']} gün önce)", value=True)
        else:
            use_analysis = False
            st.warning(analysis_err or "Konjonktür analizi yok")

        submitted = st.form_submit_button("Öneri üret", type="primary", use_container_width=True)

    if submitted:
        try:
            profile = Profile(
                cevaplar=answers, getiri_olcutu=getiri, faizsiz=faizsiz, tutar=tutar or None, strateji=strateji,
                strateji_agirliklari={k: v for k, v in custom_w.items() if v} if custom else None,
                haric_sektorler=haric_sektor,
                haric_hisseler=[s.strip().upper() for s in haric_hisse.split(",") if s.strip()])
        except Exception as e:  # noqa: BLE001
            st.error(f"Profil geçersiz: {e}")
            return
        con = connect()
        try:
            with st.spinner("Hisseler ve fonlar taranıyor (10–20 sn)…"):
                result = recommend(profile, con, analysis=analysis if use_analysis else None)
        finally:
            con.close()
        run_dir = save(result)
        remember_profile(profile)
        st.session_state["sonuc"] = result
        st.session_state["sonuc_dizin"] = str(run_dir)

    if "sonuc" in st.session_state:
        show_result(st.session_state["sonuc"], st.session_state.get("sonuc_dizin"))


def show_result(r: dict[str, Any], run_dir: str | None) -> None:
    st.divider()
    st.header("Sonuç")
    risk, dag = r["risk"], r["dagilim"]
    m = st.columns(3)
    m[0].metric("Risk sınıfı", f"{risk['risk_class']} / 7", help=f"Risk puanı {risk['score']}")
    m[1].metric("Strateji", r["strateji"]["etiket"])
    m[2].metric("Pozisyon sayısı", len(r["pozisyonlar"]))
    vt = r["veri_tarihleri"]
    st.caption(f"Veri tarihleri: fiyatlar {vt.get('fiyatlar')}, fonlar {vt.get('fonlar')}, bilançolar {vt.get('bilancolar')}, "
               f"pazar ve tedbirler {vt.get('pazar_tedbir') or 'yok'}")
    for c in risk["caps"]:
        st.caption(f"Sınırlama: {c}")
    for w in r["uyarilar"]:
        st.warning(w)

    st.subheader("Varlık dağılımı")
    alloc = pd.DataFrame({
        "Varlık sınıfı": [ASSET_LABELS[a] for a in ASSET_CLASSES],
        "Stratejik %": [dag["stratejik"][a] for a in ASSET_CLASSES],
        "Kaydırma": [dag["taktik_uygulanan"].get(a, 0) for a in ASSET_CLASSES],
        "Gerçekleşen %": [dag["gerceklesen"][a] for a in ASSET_CLASSES],
    })
    st.dataframe(alloc, hide_index=True, use_container_width=True, column_config={
        "Varlık sınıfı": st.column_config.TextColumn(width="medium"),
        "Stratejik %": st.column_config.NumberColumn(format="%.0f", width="small"),
        "Kaydırma": st.column_config.NumberColumn(format="%+.0f", width="small",
                                                  help="Konjonktür analizinden gelen puan kaydırması"),
        "Gerçekleşen %": st.column_config.NumberColumn(format="%.1f", width="small"),
    })

    st.subheader("Pozisyonlar")
    rows = []
    for p in r["pozisyonlar"]:
        rows.append({
            "Dilim": SHORT_LABELS[p["dilim"]], "Tür": {"hisse": "Hisse", "fon": "Fon", "byf": "BYF"}[p["tur"]],
            "Kod": p["kod"], "Ad": p["ad"], "Ağırlık %": p.get("gercek_agirlik", p["agirlik"]),
            "Valör": valor(p), "Tutar": tl(p.get("tutar")), "Adet": "" if p.get("adet") is None else f"{p['adet']:,}".replace(",", "."),
            "Skor": "" if p.get("skor") is None else f"{p['skor']:.0f}",
        })
    pos = pd.DataFrame(rows)
    if not any(pos["Tutar"]):
        pos = pos.drop(columns=["Tutar", "Adet"])
    st.dataframe(pos, hide_index=True, use_container_width=True, height=36 * (len(pos) + 1) + 3, column_config={
        "Dilim": st.column_config.TextColumn(width="small"),
        "Tür": st.column_config.TextColumn(width=40),
        "Kod": st.column_config.TextColumn(width=60),
        "Ad": st.column_config.TextColumn(width=150),
        "Ağırlık %": st.column_config.NumberColumn(format="%.1f", width=70),
        "Tutar": st.column_config.TextColumn(width=80),
        "Adet": st.column_config.TextColumn(width=60),
        "Skor": st.column_config.TextColumn(width=45),
        "Valör": st.column_config.TextColumn(width=50, help="Satış bedelinin hesaba geçme süresi (iş günü)"),
    })

    st.subheader("Gerekçeler")
    for p in r["pozisyonlar"]:
        with st.expander(f"{p['kod']} — {p['ad']} (%{p.get('gercek_agirlik', p['agirlik']):.1f})".replace(".", ",")):
            for g in p.get("gerekce", []):
                st.markdown(f"- {g}")
            if p.get("eksik_veri"):
                st.caption(f"Eksik veri (nötr sayıldı): {p['eksik_veri']}")
            if p.get("not"):
                st.caption(p["not"])

    with st.expander("Aday hisseler (ilk 25)"):
        cand = pd.DataFrame(r["aday_hisseler"])
        if not cand.empty:
            st.dataframe(cand.rename(columns={f"F_{f}": FACTOR_LABELS[f] for f in FACTORS}),
                         hide_index=True, use_container_width=True)
    with st.expander("Karar izi"):
        for line in r["karar_izi"]:
            st.markdown(f"- {line}")
    with st.expander("Elenenler"):
        c1, c2 = st.columns(2)
        c1.dataframe(pd.Series(r["elenme_ozeti"]["hisse"], name="Hisse").rename_axis("Neden"))
        c2.dataframe(pd.Series(r["elenme_ozeti"]["fon"], name="Fon").rename_axis("Neden"))

    st.download_button("Raporu indir (Markdown)", render(r), file_name="rapor.md", mime="text/markdown")
    if run_dir:
        st.caption(f"Kaydedildi: {run_dir}")
    st.caption(DISCLAIMER)


# --- Konjonktür sayfası --------------------------------------------------------------------
def page_konjonktur() -> None:
    st.title("Konjonktür analizi")
    st.markdown(
        "Analiz, Claude Code aboneliğinle yapılır (API ücreti yok):\n"
        "1. Aşağıdaki düğmeyle güncel **veri paketini** oluştur.\n"
        "2. Claude Code'da bu proje klasöründe `/konjonktur` yaz (ya da \"konjonktür analizi yap\" de).\n"
        "3. Analiz bittiğinde bu sayfa ve Öneri sayfası onu otomatik kullanır.")
    if st.button("Veri paketini oluştur"):
        con = connect()
        try:
            with st.spinner("Paket hazırlanıyor…"):
                path = P.write(P.build(con))
        finally:
            con.close()
        st.success(f"Paket yazıldı: {path}")

    analysis, err = current_analysis()
    if err:
        st.warning(err)
    if not analysis:
        return
    st.divider()
    age = analysis["yas_gun"]
    (st.warning if age > 7 else st.success)(f"Geçerli analiz: {analysis['tarih']} ({age} gün önce)")
    for w in analysis.get("uyarilar", []):
        st.warning(w)
    rj = analysis["rejim"]
    st.markdown("  \n".join(f"**{label}:** {REJIM_VALUES.get(rj[k], rj[k])}" for k, label in REJIM_LABELS.items()))
    st.caption(rj.get("aciklama", ""))
    taktik = analysis.get("taktik") or {}
    st.dataframe(pd.DataFrame([{
        "Varlık sınıfı": ASSET_LABELS[a], "Görüş": REJIM_VALUES.get(analysis["varlik_gorunumu"][a]["gorus"]),
        "Taktik (puan)": taktik.get(a, 0),
    } for a in ASSET_CLASSES]), hide_index=True, use_container_width=True)
    st.caption("Gerekçeler aşağıdaki tam raporda.")

    md = Path(analysis["kaynak"]).with_name("analiz.md")
    if md.exists():
        with st.expander("Tam rapor", expanded=True):
            st.markdown(md.read_text(encoding="utf-8"))


# --- Geçmiş sayfası ------------------------------------------------------------------------
def page_gecmis() -> None:
    st.title("Geçmiş öneriler")
    runs = sorted((d for d in RUNS_DIR.glob("*") if (d / "rapor.md").exists()), reverse=True) if RUNS_DIR.exists() else []
    if not runs:
        st.info("Henüz kaydedilmiş öneri yok.")
        return

    choice = st.selectbox("Çalışma", runs, format_func=lambda d: run_label(d.name))
    st.markdown((choice / "rapor.md").read_text(encoding="utf-8"))


# --- Portföy sayfası ----------------------------------------------------------------------
def show_alerts(alerts: list[dict[str, str]]) -> None:
    for a in alerts:
        (st.warning if a["seviye"] == "uyari" else st.info)(f"**{a['konu']}:** {a['mesaj']}")


def show_disclosures(df: pd.DataFrame) -> None:
    days = load_rules()["monitoring"]["disclosure_days"]
    st.subheader("Şirket bildirimleri")
    if df.empty:
        st.caption(f"Son {days} günde gösterilecek KAP bildirimi yok.")
        return
    st.dataframe(pd.DataFrame({
        "Tarih": df["published_at"], "Kod": df["symbol"], "KAP": df["url"], "Konu": df["subject"],
        "Özet": df["summary"].where(df["summary"] != "", df["period"]),
    }), hide_index=True, use_container_width=True, column_config={
        "Tarih": st.column_config.DatetimeColumn(format="DD.MM.YYYY", width="small"),
        "Kod": st.column_config.TextColumn(width=60),
        "Konu": st.column_config.TextColumn(width="medium"),
        "Özet": st.column_config.TextColumn(width="large"),
        "KAP": st.column_config.LinkColumn(display_text="aç", width=50),
    })
    st.caption(f"Son {days} gün. Tahvil kuponu, günlük pay geri alımı gibi rutin konular gösterilmez "
               "(config/rules.yaml > monitoring > gurultu_bildirimler).")


TUR_HELP = "hisse: THYAO · fon: TEFAS kodu (HVT, ZTR) · doviz: USD, EUR · altin: GRAM · nakit: TL (fiyat 1)"


def page_portfoy() -> None:
    st.title("Portföy takibi")
    st.caption(DISCLAIMER)
    runs = PF.list_runs()
    settings = PF.load_settings()
    tx = PF.load_transactions()

    st.subheader("Hedef öneri")
    if not runs:
        st.info("Önce Öneri sayfasında bir öneri üret; portföy o önerinin dağılımına göre izlenir.")
        run = None
    else:
        current = settings.get("hedef_oneri")
        idx = runs.index(current) if current in runs else 0
        rid = st.selectbox("Portföy hangi önerinin dağılımına göre izlensin?", runs, index=idx, format_func=run_label)
        if rid != current:
            settings["hedef_oneri"] = rid
            PF.save_settings(settings)
        run = PF.load_run(rid)
        if tx.empty:
            st.info("Portföyde işlem yok. Öneriyi uyguladıysan tek tıkla aktarabilirsin: her pozisyon öneri günü ve "
                    "öneri fiyatıyla 'al' işlemi olarak yazılır; sonra gerçek alış fiyatlarınla düzeltebilirsin.")
            if st.button("Bu öneriyi portföye aktar", disabled=not run.get("profil", {}).get("tutar")):
                PF.save_transactions(PF.transactions_from_run(run))
                st.rerun()

    st.subheader("İşlemler")
    st.caption(f"Satır ekle, düzenle ya da sil, sonra Kaydet'e bas. {TUR_HELP}. "
               "Fiyat birim fiyattır (TL). Satışlar ortalama maliyet yöntemiyle hesaplanır.")
    edited = st.data_editor(
        tx, num_rows="dynamic", hide_index=True, use_container_width=True, key="islemler",
        column_config={
            "tarih": st.column_config.DateColumn("Tarih", format="DD.MM.YYYY", required=True),
            "tur": st.column_config.SelectboxColumn("Tür", options=list(TURLER), required=True),
            "kod": st.column_config.TextColumn("Kod", required=True),
            "islem": st.column_config.SelectboxColumn("İşlem", options=["al", "sat"], required=True),
            "adet": st.column_config.NumberColumn("Adet", min_value=0.0, format="%.4f", required=True),
            "fiyat": st.column_config.NumberColumn("Fiyat (TL)", min_value=0.0, format="%.4f", required=True),
            "not": st.column_config.TextColumn("Not"),
        })
    if st.button("İşlemleri kaydet", type="primary"):
        try:
            PF.save_transactions(edited)
            st.success("Kaydedildi.")
            st.rerun()
        except Exception as e:  # noqa: BLE001 — geçersiz satır
            st.error(f"Kaydedilmedi: {e}")
    if tx.empty:
        target = [p["kod"] for p in run["pozisyonlar"] if p["tur"] == "hisse"] if run else []
        if target:
            con = connect()
            try:
                alerts, disclosures = B.alerts(con, target), B.recent(con, target)
            finally:
                con.close()
            st.subheader("Hedef önerideki hisseler")
            st.caption("Portföyde işlem olmadığı için hedef önerideki hisselerin KAP bildirimleri gösteriliyor.")
            show_alerts(alerts)
            show_disclosures(disclosures)
        return

    con = connect()
    try:
        v = PF.value(con, tx)
        alerts = UY.check(con, v, run, analysis_day())
        held = v.positions.loc[v.positions["tur"] == "hisse", "kod"].tolist() if len(v.positions) else []
        disclosures = B.recent(con, held)
    finally:
        con.close()

    st.subheader("Durum")
    c = st.columns(4)
    c[0].metric("Portföy değeri", tl(v.total))
    c[1].metric("Maliyet", tl(v.cost))
    pnl = v.total - v.cost
    c[2].metric("Kâr / zarar", tl(pnl), f"%{pnl / v.cost * 100:.2f}".replace(".", ",") if v.cost else None)
    c[3].metric("Gerçekleşen kâr", tl(v.realized))

    show_alerts(alerts)

    if run:
        st.subheader("Hedef dağılıma göre")
        plan = PF.rebalance_plan(v, run["dagilim"]["gerceklesen"])
        st.dataframe(pd.DataFrame({
            "Varlık sınıfı": plan["sinif"].map(SHORT_LABELS),
            "Hedef %": plan["hedef"].round(1), "Mevcut %": plan["mevcut"].round(1),
            "Fark (puan)": plan["fark_puan"].round(1),
            "Hedefe dönmek için": [("+" if x > 0 else "−") + tl(abs(x)) if abs(x) >= 1 else "" for x in plan["islem_tl"]],
        }), hide_index=True, use_container_width=True)
        st.caption(f"Yeniden dengeleme eşiği ±{load_rules()['monitoring']['class_drift_points']} puan "
                   "(config/rules.yaml > monitoring). + ekle, − azalt.")

    st.subheader("Pozisyonlar")
    p = v.positions
    st.dataframe(pd.DataFrame({
        "Sınıf": p["sinif"].map(SHORT_LABELS), "Kod": p["kod"], "Değer": p["deger"].map(tl),
        "Ağırlık %": p["agirlik"].round(1), "K/Z %": p["kar_yuzde"].round(1),
        "Adet": p["adet"].round(4), "Ort. maliyet": p["ort_maliyet"].round(4), "Fiyat": p["fiyat"].round(4),
        "Fiyat tarihi": p["fiyat_tarihi"], "Ad": p["ad"],
    }), hide_index=True, use_container_width=True)
    if held:
        show_disclosures(disclosures)


# --- İsabet sayfası ----------------------------------------------------------------------
def page_isabet() -> None:
    st.title("Önerilerin isabeti")
    st.caption("Her öneri, üretildiği günün fiyatlarıyla alınıp bugüne kadar tutulsaydı ne kazandırırdı? "
               "Pasif kıyas: aynı varlık dağılımı endekslerle kurulsaydı (TL sabit = para piyasası fonları medyanı, "
               "döviz = USD/TRY, altın = gram altın, hisse = BIST 100, diğer = yarı yarıya). "
               "Seçim katkısı = portföy − pasif kıyas, yani ürün seçiminin farkı. Hisselerde temettü düzeltmeli fiyat kullanılır.")
    con = connect()
    try:
        df = IS.evaluate_all(con)
    finally:
        con.close()
    if df.empty:
        st.info("Henüz kaydedilmiş öneri yok.")
        return
    if "hata" in df:
        for r in df[df["hata"].notna()].itertuples():
            st.caption(f"{r.oneri} okunamadı: {r.hata}")
        df = df[df["hata"].isna()]
    min_days = load_rules()["monitoring"]["min_days_for_accuracy"]
    if not df["yorumlanabilir"].any():
        st.info(f"Henüz {min_days} günü dolduran öneri yok; aşağıdaki rakamlar kısa dönemli ve yorumlanmamalı.")
    pct = lambda col: (df[col] * 100).round(1)  # noqa: E731
    st.dataframe(pd.DataFrame({
        "Öneri": df["oneri"].map(run_label), "Gün": df["gun"],
        "Portföy %": pct("portfoy"), "Pasif kıyas %": pct("pasif_kiyas"), "Seçim katkısı (puan)": pct("secim_katkisi"),
        "BIST 100 %": pct("bist100"), "Para piyasası %": pct("para_piyasasi"), "USD/TRY %": pct("usdtry"),
        "Gram altın %": pct("gram_altin"),
        "BIST 100'ü geçen hisse": [f"{b}/{n}" if n else "–" for b, n in zip(df["bist100u_gecen"], df["hisse_sayisi"])],
        "Konjonktür": df["konjonktur"].map({True: "var", False: "yok"}),
        "Yorumlanabilir": df["yorumlanabilir"].map({True: "evet", False: f"hayır (<{min_days} gün)"}),
    }), hide_index=True, use_container_width=True)

    st.subheader("Pozisyon ayrıntısı")
    rid = st.selectbox("Öneri", df["oneri"].tolist(), format_func=run_label)
    con = connect()
    try:
        e = IS.evaluate(con, rid)
    finally:
        con.close()
    pos = e["pozisyonlar"]
    st.dataframe(pd.DataFrame({
        "Dilim": pos["dilim"].map(SHORT_LABELS), "Kod": pos["kod"],
        "Ağırlık %": pos["agirlik"].round(1), "Getiri %": (pos["getiri"] * 100).round(1), "Ad": pos["ad"],
    }), hide_index=True, use_container_width=True)


# --- Veri sayfası ----------------------------------------------------------------------------
def page_veri() -> None:
    st.title("Veri durumu")
    con = connect()
    try:
        st.json(D.data_as_of(con))
        log = con.execute("""
            SELECT source AS adim, started_at AS baslangic, status AS durum, message AS mesaj
            FROM fetch_log ORDER BY started_at DESC LIMIT 20
        """).df()
    except Exception as e:  # noqa: BLE001
        log = pd.DataFrame()
        st.caption(f"Güncelleme kaydı okunamadı: {e}")
    finally:
        con.close()
    if not log.empty:
        st.subheader("Son güncellemeler")
        st.dataframe(log, hide_index=True, use_container_width=True)

    st.subheader("Güncelle")
    st.caption("Yalnızca eksik günler çekilir; genellikle 1–3 dakika sürer. Bu sırada öneri üretilemez.")
    if st.button("Verileri güncelle", type="primary"):
        with st.spinner("Güncelleniyor…"):
            proc = subprocess.run([sys.executable, "-m", "investor.update", "-q"], cwd=ROOT,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace")
        (st.success if proc.returncode == 0 else st.error)("Güncelleme bitti" if proc.returncode == 0
                                                           else "Güncellemede hata oluştu")
        st.code(proc.stdout[-3000:] + proc.stderr[-2000:])
        sector_list.clear()


def main() -> None:
    st.set_page_config(page_title="Investor", page_icon="📈", layout="wide")
    nav = st.navigation([
        st.Page(page_oneri, title="Öneri", icon=":material/pie_chart:", default=True),
        st.Page(page_portfoy, title="Portföy", icon=":material/account_balance_wallet:", url_path="portfoy"),
        st.Page(page_isabet, title="İsabet", icon=":material/target:", url_path="isabet"),
        st.Page(page_konjonktur, title="Konjonktür", icon=":material/public:", url_path="konjonktur"),
        st.Page(page_gecmis, title="Geçmiş", icon=":material/history:", url_path="gecmis"),
        st.Page(page_veri, title="Veri", icon=":material/database:", url_path="veri"),
    ])
    nav.run()


main()
