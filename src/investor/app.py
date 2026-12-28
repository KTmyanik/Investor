"""Investor web arayüzü (Streamlit).

    .venv\\Scripts\\streamlit run src/investor/app.py

Sayfalar: Genel Bakış, Öneri (profil soruları + strateji → portföy), Portföy (takip ve yeniden dengeleme),
İsabet (geçmiş önerilerin sonucu), Konjonktür, Geçmiş, Veri.
Veritabanı bağlantısı her işlemde açılıp kapatılır; böylece veri güncellemesi ayrı bir süreçte çalışabilir.
"""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import yaml

from investor import gorsel as G
from investor import store
from investor.config import ROOT
from investor.engine import data as D
from investor.engine.profile import Profile
from investor.engine.report import render, valor
from investor.engine.rules import ASSET_CLASSES, ASSET_LABELS, FACTORS, load_rules
from investor.engine.run import RUNS_DIR, load_analysis, recommend, save
from investor.gorsel import SINIF_AD as SHORT_LABELS
from investor.gorsel import tl
from investor.izleme import bildirim as B
from investor.izleme import fiyat as FY
from investor.izleme import gecmis as GC
from investor.izleme import isabet as IS
from investor.izleme import karsilastir as KR
from investor.izleme import kontrol as KL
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
# Strateji seçilince görünen açıklamalar (ağırlıklar rules.yaml'dan gelir)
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
REJIM_VALUES = {"sikilasma": "sıkılaşma", "sikilasma_sonu": "sıkılaşmanın sonu", "gevseme_baslangici":
                "gevşemenin başlangıcı", "gevseme": "gevşeme", "notr": "nötr", "dusus": "düşüş", "yatay": "yatay",
                "yukselis": "yükseliş", "stabil": "istikrarlı", "kontrollu_deger_kaybi": "kontrollü değer kaybı",
                "baski_altinda": "baskı altında", "yuksek": "yüksek", "dusuk": "düşük", "olumlu": "olumlu",
                "olumsuz": "olumsuz"}
REJIM_LABELS = {"para_politikasi": "Para politikası", "enflasyon": "Enflasyon", "kur": "Kur",
                "risk_istahi": "Risk iştahı"}


# --- Yardımcılar -------------------------------------------------------------------------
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
ADIMLAR = {1: "1 · Profil", 2: "2 · Strateji", 3: "3 · Kısıtlar"}


def draft() -> dict[str, Any]:
    """Formun cevapları. Ekranda olmayan adımın bileşenleri silindiği için cevaplar ayrıca burada tutulur."""
    if "taslak" not in st.session_state:
        prev = last_profile()
        st.session_state["taslak"] = {
            "cevaplar": dict(prev.get("cevaplar", {})), "getiri": prev.get("getiri_olcutu", "tl_reel"),
            "tutar": float(prev.get("tutar") or 0), "faizsiz": bool(prev.get("faizsiz", False)),
            "strateji": prev.get("strateji", "dengeli"), "ozel": bool(prev.get("strateji_agirliklari")),
            "agirliklar": prev.get("strateji_agirliklari") or {}, "haric_sektor": prev.get("haric_sektorler", []),
            "haric_hisse": ", ".join(prev.get("haric_hisseler", [])), "konjonktur": True,
        }
    return st.session_state["taslak"]


def seed(key: str, value: Any) -> str:
    """Bileşenin ilk değerini verir; kullanıcı değiştirdiyse dokunmaz."""
    st.session_state.setdefault(key, value)
    return key


# Bileşen anahtarı -> taslaktaki adı
FORM_FIELDS = {"f_getiri": "getiri", "f_tutar": "tutar", "f_faizsiz": "faizsiz", "f_strateji": "strateji",
               "f_ozel": "ozel", "f_sektor": "haric_sektor", "f_hisse": "haric_hisse", "f_konjonktur": "konjonktur"}


def collect() -> None:
    """Ekrandaki cevapları taslağa yazar. Adım değişmeden önce çağrılır; yoksa son değişiklik kaybolabilir."""
    t, state = draft(), st.session_state
    for key, name in FORM_FIELDS.items():
        if key in state:
            t[name] = state[key]
    for key in state:
        if str(key).startswith("q_"):
            t["cevaplar"][key[2:]] = state[key]
    if "w_" + FACTORS[0] in state:
        t["agirliklar"] = {f: state[f"w_{f}"] for f in FACTORS}


def go_to(step: int) -> None:
    collect()
    st.session_state["adim"] = step


def edit_answers() -> None:
    st.session_state["duzenle"] = True


def step_profile(t: dict[str, Any], rules: dict) -> None:
    st.caption("Cevapların bir sonraki çalışmada varsayılan olarak gelir; her seferinde gözden geçir.")
    cols = st.columns(2, gap="large")
    for i, (key, q) in enumerate(rules["risk_questions"].items()):
        options = list(q["secenekler"])
        old = t["cevaplar"].get(key)
        with cols[i % 2]:
            t["cevaplar"][key] = st.radio(q["soru"], options, key=seed(f"q_{key}", old if old in options else options[0]),
                                          format_func=lambda o, q=q: q["secenekler"][o]["etiket"])
    c1, c2, c3 = st.columns(3, vertical_alignment="bottom")
    t["getiri"] = c1.selectbox("Getiriyi neye göre ölçüyorsun?", list(BENCHMARKS), key=seed("f_getiri", t["getiri"]),
                               format_func=BENCHMARKS.get)
    t["tutar"] = c2.number_input("Yatırım tutarı (TL)", min_value=0.0, step=10000.0, format="%.0f",
                                 key=seed("f_tutar", t["tutar"]), help="0 bırakırsan yalnızca ağırlıklar verilir")
    t["faizsiz"] = c3.toggle("Faizsiz ürün tercihi", key=seed("f_faizsiz", t["faizsiz"]),
                             help="Mevduat, tahvil ve banka/sigorta hisseleri yerine katılım ürünleri; "
                                  "hisseler yalnızca BIST Katılım Tüm endeksinden seçilir")


def step_strategy(t: dict[str, Any], rules: dict, analysis: dict | None) -> None:
    strategies = rules["strategies"]
    names = list(strategies)
    suggested = analysis.get("strateji_onerisi") if analysis else None
    if suggested:
        st.info(f"Konjonktür analizinin önerisi: **{strategies[suggested]['etiket']}** — "
                f"{analysis.get('strateji_gerekcesi', '')}")
    t["strateji"] = st.segmented_control(
        "Hisse seçim stratejisi", names, required=True,
        key=seed("f_strateji", t["strateji"] if t["strateji"] in names else "dengeli"),
        format_func=lambda s: strategies[s]["etiket"] + (" ★" if s == suggested else ""))
    chosen = strategies[t["strateji"]]
    info = STRATEGY_INFO.get(t["strateji"], {})
    left, right = st.columns([3, 2], gap="large")
    with left:
        for k, label in STRATEGY_INFO_FIELDS.items():
            if k in info:
                st.markdown(f"**{label}**  \n{info[k]}")
    with right:
        st.markdown("**Faktör ağırlıkları**")
        t["ozel"] = st.toggle("Ağırlıkları elle gir", key=seed("f_ozel", t["ozel"]))
        if t["ozel"]:
            old = t["agirliklar"] or chosen
            t["agirliklar"] = {f: st.number_input(FACTOR_LABELS[f], 0, 100, key=seed(f"w_{f}", int(old.get(f, 0))))
                               for f in FACTORS}
        else:
            st.echarts_chart(G.agirlik_cubuklari({f: chosen.get(f, 0) for f in FACTORS}, FACTOR_LABELS), height=230,
                             key="g_agirlik", alt="Seçili stratejinin faktör ağırlıkları")
    with st.expander("Bütün stratejileri karşılaştır"):
        st.dataframe(pd.DataFrame({strategies[s]["etiket"]: {FACTOR_LABELS[f]: strategies[s].get(f, 0) for f in FACTORS}
                                   for s in names}), width="stretch")
        for s in names:
            if s in STRATEGY_INFO:
                st.markdown(f"**{strategies[s]['etiket']}** · {STRATEGY_INFO[s]['arar']} *Riski:* {STRATEGY_INFO[s]['risk']}")
        st.caption("Bütün stratejilerde konjonktür uyumuna %10–15 pay ayrılır; hisseler önce aynı eleme "
                   "filtrelerinden geçer. Bu açıklamalar tarzların genel eğilimidir; hiçbir strateji getiriyi "
                   "garanti etmez ve geçmişte işe yaraması gelecekte de yarayacağı anlamına gelmez.")


def step_limits(t: dict[str, Any], rules: dict, analysis: dict | None, analysis_err: str | None) -> None:
    sectors = sector_list()
    k1, k2 = st.columns(2, gap="large")
    t["haric_sektor"] = k1.multiselect("Hariç tutulacak sektörler", sectors, placeholder="Sektör seç",
                                       key=seed("f_sektor", [s for s in t["haric_sektor"] if s in sectors]))
    t["haric_hisse"] = k2.text_input("Hariç tutulacak hisseler (virgülle)", key=seed("f_hisse", t["haric_hisse"]),
                                     placeholder="THYAO, GARAN")
    if analysis:
        t["konjonktur"] = st.toggle(f"Konjonktür analizini uygula ({G.gun(analysis['tarih'])}, {analysis['yas_gun']} gün önce)",
                                    key=seed("f_konjonktur", t["konjonktur"]))
    else:
        st.warning(analysis_err or "Konjonktür analizi yok")
    questions = rules["risk_questions"]
    st.markdown("**Seçimlerin**")
    st.markdown("\n".join([f"- {q['soru']} **{q['secenekler'][t['cevaplar'][k]]['etiket']}**"
                           for k, q in questions.items() if t["cevaplar"].get(k) in q["secenekler"]]
                          + [f"- Tutar: **{tl(t['tutar']) if t['tutar'] else 'girilmedi, yalnızca ağırlıklar verilir'}**",
                             f"- Strateji: **{rules['strategies'][t['strateji']]['etiket']}**"
                             + (" (ağırlıklar elle)" if t["ozel"] else ""),
                             f"- Faizsiz: **{'evet' if t['faizsiz'] else 'hayır'}**"]))


def produce(t: dict[str, Any], analysis: dict | None) -> bool:
    """Taslaktan öneri üretir, kaydeder ve oturuma koyar."""
    try:
        profile = Profile(
            cevaplar=t["cevaplar"], getiri_olcutu=t["getiri"], faizsiz=t["faizsiz"], tutar=t["tutar"] or None,
            strateji=t["strateji"],
            strateji_agirliklari=({k: v for k, v in t["agirliklar"].items() if v} or None) if t["ozel"] else None,
            haric_sektorler=t["haric_sektor"],
            haric_hisseler=[s.strip().upper() for s in t["haric_hisse"].split(",") if s.strip()])
    except Exception as e:  # noqa: BLE001
        st.error(f"Profil geçersiz: {e}")
        return False
    con = connect()
    try:
        with st.spinner("Hisseler ve fonlar taranıyor (10–20 sn)…"):
            result = recommend(profile, con, analysis=analysis if t["konjonktur"] else None)
    finally:
        con.close()
    st.session_state["sonuc_dizin"] = str(save(result))
    st.session_state["sonuc"] = result
    st.session_state["duzenle"] = False
    remember_profile(profile)
    return True


def page_oneri() -> None:
    if "sonuc" in st.session_state and not st.session_state.get("duzenle"):
        show_result(st.session_state["sonuc"], st.session_state.get("sonuc_dizin"))
        return
    rules = load_rules()
    analysis, analysis_err = current_analysis()
    t = draft()
    for key, q in rules["risk_questions"].items():  # adım atlanırsa ekranda ilk seçenek ne ise o geçerli
        if t["cevaplar"].get(key) not in q["secenekler"]:
            t["cevaplar"][key] = next(iter(q["secenekler"]))
    if t["strateji"] not in rules["strategies"]:
        t["strateji"] = "dengeli"

    st.title("Portföy önerisi")
    st.caption(DISCLAIMER)
    step = st.segmented_control("Adım", list(ADIMLAR), format_func=ADIMLAR.get, key=seed("adim", 1), required=True,
                                label_visibility="collapsed", width="stretch", on_change=collect)
    with st.container(border=True):
        if step == 1:
            step_profile(t, rules)
        elif step == 2:
            step_strategy(t, rules, analysis)
        else:
            step_limits(t, rules, analysis, analysis_err)

    with st.container(horizontal=True, horizontal_alignment="right"):
        if "sonuc" in st.session_state and st.button("Sonuca dön", key="sonuca_don"):
            st.session_state["duzenle"] = False
            st.rerun()
        if step > 1:
            st.button("Geri", key="geri", on_click=go_to, args=(step - 1,))
        if step < 3:
            st.button("Devam", key="devam", type="primary", on_click=go_to, args=(step + 1,))
        elif st.button("Öneri üret", key="uret", type="primary", icon=":material/auto_awesome:"):
            if produce(t, analysis):
                st.rerun()


# --- Öneri sonucu ---------------------------------------------------------------------------
@st.cache_data(ttl=600, show_spinner=False)
def price_series(items: tuple[tuple[str, str], ...]) -> dict[str, pd.Series]:
    """(tür, kod) çiftleri için fiyat serileri; hisselerde temettü düzeltmeli."""
    con = connect()
    try:
        return {kod: FY.series(con, tur, kod, adjusted=True) for tur, kod in items}
    finally:
        con.close()


@st.cache_data(ttl=600, show_spinner=False)
def benchmark_series() -> dict[str, pd.Series]:
    con = connect()
    try:
        return {"BIST 100": FY.series(con, "hisse", "XU100"), "USD/TRY": FY.series(con, "doviz", "USD")}
    finally:
        con.close()


def price_kind(p: dict[str, Any]) -> tuple[str, str]:
    return ("hisse" if p["tur"] == "hisse" else "fon", p["kod"])


def show_detail(p: dict[str, Any], factors: dict[str, float] | None) -> None:
    """Tek pozisyonun ayrıntısı (yandan açılan panelin içeriği)."""
    st.caption(" · ".join(x for x in (p["ad"], p.get("sektor"), SHORT_LABELS[p["dilim"]]) if x))
    c = st.columns(4)
    c[0].metric("Ağırlık", G.yuzde(p.get("gercek_agirlik", p["agirlik"])))
    c[1].metric("Tutar", tl(p.get("tutar")) or "–")
    c[2].metric("Puan", G.sayi(p.get("skor")), help="100 üzerinden; kendi grubundaki ürünlere göre")
    c[3].metric("Valör", valor(p), help="Satış bedelinin hesaba geçme süresi (iş günü)")

    main_series = price_series((price_kind(p),))[p["kod"]]
    if len(main_series.dropna()) > 1:
        a, b = st.columns(2, vertical_alignment="bottom")
        period = a.segmented_control("Dönem", list(G.DONEMLER), default="1Y", required=True, key=f"donem_{p['kod']}")
        versus = b.pills("Kıyas", list(G.KIYAS_RENK), selection_mode="multi", key=f"kiyas_{p['kod']}",
                         default=["BIST 100"] if p["dilim"] == "hisse" else [])
        bench = benchmark_series()
        returns = G.getiri_serileri({p["kod"]: main_series} | {k: bench[k] for k in versus}, G.DONEMLER[period])
        if returns:
            st.markdown("**Dönem getirisi:** " + " · ".join(
                f"{k} {G.yuzde(s.iloc[-1] * 100)}" for k, s in returns.items()))
            st.echarts_chart(G.getiri_grafigi(returns), height=280, key=f"g_getiri_{p['kod']}",
                             alt=f"{p['kod']} getirisi ve kıyaslar")
            note = "Temettü düzeltmeli. " if p["tur"] == "hisse" else "Stopaj düşülmemiş. "
            first = next(iter(returns.values())).index[0]
            st.caption(f"{note}{first:%d.%m.%Y} tarihinden bu yana. Geçmiş getiri gelecek için gösterge değildir.")
    else:
        st.caption("Bu ürünün fiyat geçmişi yok.")

    if factors:
        st.markdown("**Faktör puanları**")
        st.echarts_chart(G.radar(factors, FACTOR_LABELS), height=300, key=f"g_radar_{p['kod']}",
                         alt="Faktör puanları: " + ", ".join(f"{FACTOR_LABELS[f]} {v:.0f}" for f, v in factors.items()))
    st.markdown("**Neden seçildi**")
    for g in p.get("gerekce", []):
        st.markdown(f"- {g}")
    if p.get("eksik_veri"):
        st.caption(f"Eksik veri (nötr, 50 puan sayıldı): {p['eksik_veri']}")
    if p.get("not"):
        st.caption(p["not"])


def pick_row(key: str, codes: list[str]) -> None:
    """Tabloda tıklanan satırı paneli açmak üzere kaydeder; tablo sonra seçimsiz yeniden çizilir."""
    cells = st.session_state[key].selection.cells
    if cells:
        st.session_state["detay"] = codes[cells[0][0]]
        st.session_state["tablo_no"] = st.session_state.get("tablo_no", 0) + 1


def show_positions(positions: list[dict[str, Any]], total: dict[str, float]) -> None:
    prices = price_series(tuple(price_kind(p) for p in positions))
    no = st.session_state.get("tablo_no", 0)
    for a in ASSET_CLASSES:
        group = [p for p in positions if p["dilim"] == a]
        if not group:
            continue
        amount = sum(p.get("tutar") or 0 for p in group)
        with st.container(border=True):
            st.markdown(
                f'<span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:{G.SINIF_RENK[a]};'
                f'margin-right:8px"></span><b>{ASSET_LABELS[a]}</b> <span style="color:{G.SOLUK}">· '
                f'{G.yuzde(total.get(a))}{" · " + tl(amount) if amount else ""}</span>', unsafe_allow_html=True)
            rows = []
            for p in group:
                s = prices[p["kod"]].dropna()
                s = s[s.index >= s.index[-1] - pd.Timedelta(days=182)] if len(s) else s
                rows.append({
                    "Kod": p["kod"], "Ad": p["ad"], "Ağırlık": p.get("gercek_agirlik", p["agirlik"]),
                    "Tutar": p.get("tutar"), "Adet": "" if p.get("adet") is None else G.adet(p["adet"]), "Puan": p.get("skor"),
                    "Son 6 ay": s.iloc[::5].round(4).tolist(), "6 ay": (s.iloc[-1] / s.iloc[0] - 1) * 100 if len(s) > 1 else None,
                    "Valör": valor(p), "Tür": {"hisse": "Hisse", "fon": "Fon", "byf": "BYF"}[p["tur"]],
                })
            df = pd.DataFrame(rows)
            df = df.drop(columns=[c for c in ("Tutar", "Adet", "Puan") if df[c].isna().all() or (df[c] == "").all()])
            key = f"pozisyon_{a}_{no}"
            st.dataframe(
                G.tablo(df, ["6 ay"], {"Ağırlık": 1, "Tutar": 0}), hide_index=True, width="stretch",
                key=key, on_select=lambda key=key, codes=df["Kod"].tolist(): pick_row(key, codes),
                selection_mode="single-cell", column_config={
                    "Kod": st.column_config.TextColumn(width=60),
                    "Ad": st.column_config.TextColumn(width=210),
                    "Ağırlık": st.column_config.NumberColumn("Ağırlık %", width=75),
                    "Tutar": st.column_config.NumberColumn("Tutar (TL)", width=85),
                    "Adet": st.column_config.TextColumn(width=60, alignment="right"),
                    "Puan": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f", width=100,
                                                            help="100 üzerinden; kendi grubundaki ürünlere göre"),
                    "Son 6 ay": st.column_config.LineChartColumn(width=110),
                    "6 ay": st.column_config.NumberColumn("6 ay %", width=65),
                    "Valör": st.column_config.TextColumn(width=55, help="Satış bedelinin hesaba geçme süresi (iş günü)"),
                    "Tür": st.column_config.TextColumn(width=50),
                })


def show_result(r: dict[str, Any], run_dir: str | None) -> None:
    risk, dag, positions = r["risk"], r["dagilim"], r["pozisyonlar"]
    amount = r.get("profil", {}).get("tutar")
    vt = r["veri_tarihleri"]
    left, right = st.columns([3, 2], vertical_alignment="bottom")
    left.title("Portföy önerisi")
    with right.container(horizontal=True, horizontal_alignment="right"):
        st.button("Cevapları değiştir", key="degistir", icon=":material/tune:", on_click=edit_answers)
        st.download_button("Raporu indir", render(r), file_name="rapor.md", mime="text/markdown",
                           icon=":material/download:", on_click="ignore")
    st.caption(DISCLAIMER)

    m = st.columns(4)
    with m[0].container(border=True, height="stretch"):
        st.metric("Risk sınıfı", f"{risk['risk_class']} / 7", help=f"Risk puanı {risk['score']}")
        st.html(G.risk_cubugu(risk["risk_class"]))
    with m[1].container(border=True, height="stretch"):
        st.metric("Tutar", tl(amount) or "Girilmedi")
        st.caption(f"{len(positions)} pozisyon")
    with m[2].container(border=True, height="stretch"):
        st.metric("Strateji", r["strateji"]["etiket"])
        st.caption("Konjonktür analizi " + ("uygulandı" if r.get("konjonktur") else "uygulanmadı"))
    with m[3].container(border=True, height="stretch"):
        st.metric("Uyarı", len(r["uyarilar"]))
        st.caption(f"Fiyatlar {G.gun(vt.get('fiyatlar'))}")
    for w in r["uyarilar"]:
        st.warning(w)
    for c in risk["caps"]:
        st.caption(f"Sınırlama: {c}")

    # Tam lota sığmayan tutar likidite fonuna eklenir; bu yüzden sonuç hedeften biraz sapabilir
    done = {a: sum(p.get("gercek_agirlik", p["agirlik"]) for p in positions if p["dilim"] == a) for a in ASSET_CLASSES}
    drift = any(abs(done[a] - dag["gerceklesen"][a]) >= 0.5 for a in ASSET_CLASSES)
    c1, c2 = st.columns([2, 3])
    with c1.container(border=True, height="stretch"):
        st.subheader("Varlık dağılımı")
        st.echarts_chart(G.halka(done, tl(amount) or "Dağılım"), height=290, key="g_halka",
                         alt="Varlık dağılımı: " + ", ".join(f"{SHORT_LABELS[a]} {G.yuzde(done[a])}" for a in ASSET_CLASSES))
    with c2.container(border=True, height="stretch"):
        st.subheader("Stratejik ağırlıkla karşılaştırma")
        st.echarts_chart(G.hedef_cubuklari(dag["stratejik"], done), height=250, key="g_hedef",
                         alt="Stratejik ve önerilen ağırlıklar")
        shift = {a: v for a, v in dag["taktik_uygulanan"].items() if v}
        st.caption("Konjonktür kaydırması (puan): " + ", ".join(f"{SHORT_LABELS[a]} {G.degisim(v, 0)}" for a, v in shift.items())
                   + "." if shift else "Konjonktür kaydırması yok.")
        if drift:
            st.caption("Tam lota sığmayan tutar likidite fonuna eklendiği için ağırlıklar hedeften sapıyor.")

    st.subheader("Pozisyonlar")
    st.caption("Grafik, faktör puanları ve gerekçe için bir satıra tıkla.")
    show_positions(positions, done)

    reasons, table, candidates, trail, rejected = st.tabs(
        ["Gerekçeler", "Dağılım tablosu", "Aday hisseler", "Karar izi", "Elenenler"])
    with reasons:
        for p in positions:
            st.markdown(f"**{p['kod']}** · {p['ad']}\n" + "\n".join(f"- {g}" for g in p.get("gerekce", [])))
    with table:
        st.dataframe(G.tablo(pd.DataFrame({
            "Varlık sınıfı": [ASSET_LABELS[a] for a in ASSET_CLASSES],
            "Stratejik %": [dag["stratejik"][a] for a in ASSET_CLASSES],
            "Kaydırma": [dag["taktik_uygulanan"].get(a, 0) for a in ASSET_CLASSES],
            "Hedef %": [dag["gerceklesen"][a] for a in ASSET_CLASSES],
            "Önerilen %": [done[a] for a in ASSET_CLASSES],
        }), ["Kaydırma"], {"Stratejik %": 1, "Hedef %": 1, "Önerilen %": 1}), hide_index=True, width="stretch")
    cand = pd.DataFrame(r["aday_hisseler"])
    with candidates:
        st.caption("Elemeyi geçen, puanı en yüksek 25 hisse.")
        if not cand.empty:
            show = cand[["symbol", "name", "sector", "skor", *[f"F_{f}" for f in FACTORS if f"F_{f}" in cand]]]
            bars = {c: st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f", width=90)
                    for c in ["Puan", *FACTOR_LABELS.values()]}
            st.dataframe(show.rename(columns={"symbol": "Kod", "name": "Ad", "sector": "Sektör", "skor": "Puan",
                                              **{f"F_{f}": FACTOR_LABELS[f] for f in FACTORS}}),
                         hide_index=True, width="stretch", column_config=bars)
    with trail:
        for line in r["karar_izi"]:
            st.markdown(f"- {line}")
    with rejected:
        e1, e2 = st.columns(2)
        e1.dataframe(pd.Series(r["elenme_ozeti"]["hisse"], name="Hisse").rename_axis("Neden"))
        e2.dataframe(pd.Series(r["elenme_ozeti"]["fon"], name="Fon").rename_axis("Neden"))
    st.caption(f"Veri tarihleri: fiyatlar {G.gun(vt.get('fiyatlar'))}, fonlar {G.gun(vt.get('fonlar'))}, "
               f"bilançolar {vt.get('bilancolar')}, pazar ve tedbirler {G.gun(vt.get('pazar_tedbir')) or 'yok'}."
               + (f" Kaydedildi: {run_dir}" if run_dir else ""))

    code = st.session_state.pop("detay", None)
    p = next((x for x in positions if x["kod"] == code), None)
    if p:
        row = cand[cand["symbol"] == code] if p["tur"] == "hisse" and not cand.empty else cand.iloc[:0]
        factors = {f: float(row.iloc[0][f"F_{f}"]) for f in FACTORS
                   if f"F_{f}" in row and not G.yok(row.iloc[0][f"F_{f}"])} if len(row) else None
        st.dialog(code, width=760, position="right")(show_detail)(p, factors)


# --- Konjonktür sayfası --------------------------------------------------------------------
OUTLOOK_COLOR = {"olumlu": "green", "olumsuz": "red", "notr": "gray"}


def refresh_analysis_help() -> None:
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


def page_konjonktur() -> None:
    st.title("Konjonktür analizi")
    analysis, err = current_analysis()
    if err:
        st.warning(err)
    if not analysis:
        with st.container(border=True):
            refresh_analysis_help()
        return
    age, limit = analysis["yas_gun"], load_rules()["monitoring"]["analysis_max_age_days"]
    st.badge(f"{G.gun(analysis['tarih'])} · {age} gün önce" + (" · yenile" if age > limit else ""),
             icon=":material/warning:" if age > limit else ":material/check:", color="orange" if age > limit else "green")
    for w in analysis.get("uyarilar", []):
        st.warning(w)
    with st.expander("Analizi yenile", icon=":material/refresh:", expanded=age > limit):
        refresh_analysis_help()

    regime = analysis["rejim"]
    for col, (k, label) in zip(st.columns(len(REJIM_LABELS)), REJIM_LABELS.items()):
        with col.container(border=True, height="stretch"):
            st.caption(label)
            st.markdown(f"**{REJIM_VALUES.get(regime[k], regime[k]).capitalize()}**")
    if regime.get("aciklama"):
        st.markdown(regime["aciklama"])

    shifts = analysis.get("taktik") or {}
    left, right = st.columns([3, 2])
    with left.container(border=True, height="stretch"):
        st.subheader("Varlık sınıfı görünümü")
        for a in ASSET_CLASSES:
            view = analysis["varlik_gorunumu"][a]
            c1, c2 = st.columns([4, 1])
            c1.markdown(f"**{ASSET_LABELS[a]}**")
            c2.badge(REJIM_VALUES.get(view["gorus"], view["gorus"]), color=OUTLOOK_COLOR.get(view["gorus"], "gray"))
            if view.get("gerekce"):
                st.caption(view["gerekce"])
    with right.container(border=True, height="stretch"):
        st.subheader("Ağırlık kaydırması")
        st.echarts_chart(G.fark_cubuklari({SHORT_LABELS[a]: shifts.get(a, 0) for a in ASSET_CLASSES}, hane=0), height=190,
                         key="g_taktik", alt="Taktik kaydırma, puan")
        st.caption(f"Stratejik ağırlığa eklenen puan; en çok ±{load_rules()['tactical_band']}.")
        sectors = analysis.get("sektor_gorusleri") or {}
        if sectors:
            st.subheader("Sektör görüşleri")
            st.echarts_chart(G.fark_cubuklari(dict(sorted(sectors.items(), key=lambda x: -x[1])), hane=2),
                             height=50 + 32 * len(sectors), key="g_sektor", alt="Sektör görüşleri, -1 ile +1 arası")
            st.caption("−1 olumsuz, +1 olumlu. Hisselerin konjonktür uyumu puanını etkiler.")
    if analysis.get("strateji_onerisi"):
        label = load_rules()["strategies"][analysis["strateji_onerisi"]]["etiket"]
        st.info(f"**Önerilen strateji: {label}.** {analysis.get('strateji_gerekcesi', '')}")

    scenarios = analysis.get("senaryolar") or []
    if scenarios:
        st.subheader("Senaryolar")
        for col, s in zip(st.columns(len(scenarios)), scenarios):
            with col.container(border=True, height="stretch"):
                st.metric(f"{s['ad'].capitalize()} senaryo", G.yuzde(s["olasilik"] * 100, 0))
                st.progress(float(s["olasilik"]))
                st.markdown(s["aciklama"])
                st.caption(f"**Portföye etkisi:** {s['portfoy_etkisi']}")

    md = Path(analysis["kaynak"]).with_name("analiz.md")
    if md.exists():
        with st.expander("Tam rapor", icon=":material/article:"):
            st.markdown(md.read_text(encoding="utf-8"))


# --- Geçmiş sayfası ------------------------------------------------------------------------
def show_comparison(runs: list[str]) -> None:
    a, b = st.columns(2)
    old_id = a.selectbox("Eski öneri", runs, index=min(1, len(runs) - 1), format_func=run_label, key="k_eski")
    new_id = b.selectbox("Yeni öneri", runs, index=0, format_func=run_label, key="k_yeni")
    if old_id == new_id:
        st.info("Karşılaştırmak için iki farklı öneri seç.")
        return
    old, new = PF.load_run(old_id), PF.load_run(new_id)
    df = KR.compare(old, new)
    m = st.columns(4)
    m[0].metric("Giren ürün", int((df["durum"] == "girdi").sum()), border=True)
    m[1].metric("Çıkan ürün", int((df["durum"] == "çıktı").sum()), border=True)
    m[2].metric("Ağırlığı değişen", int((df["durum"] == "değişti").sum()), border=True)
    m[3].metric("Aynı kalan", int((df["durum"] == "aynı").sum()), border=True)
    left, right = st.columns([2, 3])
    with left.container(border=True, height="stretch"):
        st.subheader("Varlık dağılımı")
        st.echarts_chart(G.hedef_cubuklari(KR.weights(old), KR.weights(new), ("Eski", "Yeni")), height=250,
                         key="g_karsilastir", alt="Eski ve yeni varlık dağılımı")
    with right.container(border=True, height="stretch"):
        st.subheader("Koşullar")
        yes = {True: "evet", False: "hayır"}
        rows = [(name, str(f(old)), str(f(new))) for name, f in {
            "Risk sınıfı": lambda r: r["risk"]["risk_class"], "Strateji": lambda r: r["strateji"]["etiket"],
            "Tutar": lambda r: tl(r["profil"].get("tutar")) or "–", "Faizsiz": lambda r: yes[bool(r["profil"].get("faizsiz"))],
            "Konjonktür analizi": lambda r: G.gun((r.get("konjonktur") or {}).get("tarih")) or "yok",
            "Fiyat tarihi": lambda r: G.gun(r["veri_tarihleri"].get("fiyatlar"))}.items()]
        st.dataframe(pd.DataFrame([(n, x, y, "●" if x != y else "") for n, x, y in rows],
                                  columns=["", "Eski", "Yeni", "Farklı"]), hide_index=True, width="stretch")
        st.caption("Koşullar farklıysa ürün değişimi yalnızca piyasadan kaynaklanmaz.")
    st.dataframe(G.tablo(pd.DataFrame({
        "Durum": df["durum"].str.capitalize(), "Sınıf": df["dilim"].map(SHORT_LABELS), "Kod": df["kod"], "Ad": df["ad"],
        "Eski %": df["eski"], "Yeni %": df["yeni"], "Fark (puan)": df["fark"],
    }), ["Fark (puan)"], {"Eski %": 1, "Yeni %": 1}), hide_index=True, width="stretch", height=36 * (len(df) + 1) + 3)


def page_gecmis() -> None:
    st.title("Geçmiş öneriler")
    runs = [r for r in PF.list_runs() if (RUNS_DIR / r / "rapor.md").exists()]
    if not runs:
        st.info("Henüz kaydedilmiş öneri yok.")
        return
    # st.tabs değil: gizli sekmede çizilen grafik sıfır genişlikle başlıyor ve çubukları görünmüyor
    view = st.segmented_control("Görünüm", ["Rapor", "Karşılaştır"], default="Rapor", required=True, key="gecmis_gorunum",
                                label_visibility="collapsed")
    if view == "Karşılaştır":
        if len(runs) < 2:
            st.info("Karşılaştırma için en az iki kayıtlı öneri gerekir.")
        else:
            show_comparison(runs)
        return
    a, b = st.columns([4, 1], vertical_alignment="bottom")
    choice = a.selectbox("Çalışma", runs, format_func=run_label)
    if b.button("Grafiklerle aç", icon=":material/pie_chart:", width="stretch",
                help="Bu öneriyi Öneri sayfasındaki sonuç ekranında gösterir"):
        st.session_state.update(sonuc=PF.load_run(choice), sonuc_dizin=str(RUNS_DIR / choice), duzenle=False)
        if "oneri" in PAGES:
            st.switch_page(PAGES["oneri"])
    with st.container(border=True):
        st.markdown((RUNS_DIR / choice / "rapor.md").read_text(encoding="utf-8"))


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
    }), hide_index=True, width="stretch", column_config={
        "Tarih": st.column_config.DatetimeColumn(format="DD.MM.YYYY", width="small"),
        "Kod": st.column_config.TextColumn(width=60),
        "Konu": st.column_config.TextColumn(width="medium"),
        "Özet": st.column_config.TextColumn(width="large"),
        "KAP": st.column_config.LinkColumn(display_text="aç", width=50),
    })
    st.caption(f"Son {days} gün. Tahvil kuponu, günlük pay geri alımı gibi rutin konular gösterilmez "
               "(config/rules.yaml > monitoring > gurultu_bildirimler).")


TUR_HELP = "hisse: THYAO · fon: TEFAS kodu (HVT, ZTR) · doviz: USD, EUR · altin: GRAM · nakit: TL (fiyat 1)"


def target_run_id(runs: list[str], settings: dict[str, Any]) -> str | None:
    """Portföyün izlendiği öneri; seçilmemişse en yenisi."""
    current = settings.get("hedef_oneri")
    return current if current in runs else (runs[0] if runs else None)


@st.cache_data(ttl=600, show_spinner="Portföy değerleniyor…")
def portfolio_state(tx: pd.DataFrame, run_id: str | None, today: dt.date, analysis: dt.date | None) -> dict[str, Any]:
    """Değerleme, geçmiş, uyarılar ve bildirimler. Portföy boşsa bildirimler hedef önerideki hisseler içindir."""
    run = PF.load_run(run_id) if run_id else None
    con = connect()
    try:
        if tx.empty:
            symbols = [p["kod"] for p in run["pozisyonlar"] if p["tur"] == "hisse"] if run else []
            return {"v": None, "gecmis": None, "uyarilar": B.alerts(con, symbols), "bildirimler": B.recent(con, symbols),
                    "hisseler": symbols}
        v = PF.value(con, tx)
        held = v.positions.loc[v.positions["tur"] == "hisse", "kod"].tolist() if len(v.positions) else []
        return {"v": v, "gecmis": GC.history(con, tx), "uyarilar": UY.check(con, v, run, analysis),
                "bildirimler": B.recent(con, held), "hisseler": held}
    finally:
        con.close()


def portfolio_metrics(v: PF.Valuation, history: pd.DataFrame) -> None:
    pnl = v.total - v.cost
    c = st.columns(4)
    c[0].metric("Portföy değeri", tl(v.total), border=True, height="stretch")
    c[1].metric("Kâr / zarar", tl(pnl) or "–", f"{G.degisim(pnl / v.cost * 100, 2)} %" if v.cost else None, border=True,
                height="stretch", help=f"Eldeki pozisyonlar, maliyet {tl(v.cost)}")
    last = history.iloc[-1]
    c[2].metric("Getiri", G.yuzde(last["portfoy"] * 100), border=True, height="stretch",
                delta=None if G.yok(last["bist100"]) else
                f"{G.degisim((last['portfoy'] - last['bist100']) * 100)} puan, BIST 100'e göre",
                help="İlk işlemden bu yana, zaman ağırlıklı: eklenen ve çekilen para getiri sayılmaz")
    c[3].metric("Gerçekleşen kâr", tl(v.realized), border=True, height="stretch", help="Satışlardan, ortalama maliyetle")


def portfolio_chart(history: pd.DataFrame, key: str) -> None:
    """Portföyün getiri kıyası ya da TL değeri."""
    if len(history) < 2:
        st.caption("Grafik, ilk işlemden sonraki ikinci günden itibaren çizilir.")
        return
    view = st.segmented_control("Görünüm", ["Getiri kıyası", "TL değeri"], default="Getiri kıyası", required=True,
                                key=f"{key}_gorunum", label_visibility="collapsed")
    if view == "TL değeri":
        st.echarts_chart(G.deger_grafigi(history["deger"], history["yatirilan"]), height=300, key=f"{key}_deger",
                         alt="Portföy değeri ve net yatırılan para")
        return
    lines = {"Portföy": history["portfoy"], "BIST 100": history["bist100"], "Para piyasası": history["para_piyasasi"]}
    lines = {k: pd.to_numeric(s).dropna() for k, s in lines.items()}
    st.echarts_chart(G.getiri_grafigi({k: s for k, s in lines.items() if len(s) > 1}), height=300, key=f"{key}_getiri",
                     alt="Portföy, BIST 100 ve para piyasası getirisi")
    st.caption(f"{history.index[0]:%d.%m.%Y} tarihinden bu yana, zaman ağırlıklı. Hisse temettüleri dahil değildir. "
               "Para piyasası: büyük para piyasası fonlarının medyanı, stopaj düşülmemiş.")


CHECK_STYLE = {"gecti": (":material/check_circle:", "green", "Geçti"), "uyari": (":material/warning:", "orange", "Dikkat"),
               "bilgi": (":material/info:", "blue", "Bilgi"), "atlandi": (":material/remove:", "gray", "Uygulanmaz")}


def show_checklist(items: list[dict[str, Any]]) -> None:
    done = [i for i in items if i["durum"] != "atlandi"]
    st.markdown(f"**{len(done)} kuraldan {sum(i['durum'] == 'gecti' for i in done)} tanesi geçti.** "
                "Kurallar karar vermez, neye bakman gerektiğini gösterir.")
    for group in dict.fromkeys(i["grup"] for i in items):
        with st.container(border=True):
            st.markdown(f"**{group}**")
            for i in (x for x in items if x["grup"] == group):
                icon, color, label = CHECK_STYLE[i["durum"]]
                a, b = st.columns([1, 5])
                a.badge(label, icon=icon, color=color)
                b.markdown(i["kural"] + "".join(f"\n- {m}" for m in i["mesajlar"]))
    st.caption("Eşikler: config/rules.yaml > monitoring ve portfolio_rules.")


def show_drift(v: PF.Valuation, run: dict[str, Any]) -> None:
    plan = PF.rebalance_plan(v, run["dagilim"]["gerceklesen"])
    limit = load_rules()["monitoring"]["class_drift_points"]
    now, target = dict(zip(plan["sinif"], plan["mevcut"])), dict(zip(plan["sinif"], plan["hedef"]))
    a, b = st.columns([2, 3])
    with a.container(border=True, height="stretch"):
        st.subheader("Mevcut dağılım")
        st.echarts_chart(G.halka(now, tl(v.total)), height=290, key="g_mevcut",
                         alt="Mevcut dağılım: " + ", ".join(f"{SHORT_LABELS[k]} {G.yuzde(x)}" for k, x in now.items()))
    with b.container(border=True, height="stretch"):
        st.subheader("Hedefle karşılaştırma")
        st.echarts_chart(G.hedef_cubuklari(target, now, ("Hedef", "Mevcut")), height=250, key="g_sapma",
                         alt="Hedef ve mevcut ağırlıklar")
        off = plan[plan["fark_puan"].abs() >= limit]
        st.caption(f"Yeniden dengeleme eşiği ±{limit} puan. " + (
            "Eşiği aşan: " + ", ".join(f"{SHORT_LABELS[r.sinif]} {G.degisim(r.fark_puan)}" for r in off.itertuples()) + "."
            if len(off) else "Eşiği aşan sınıf yok."))
    with st.expander("Hedefe dönmek için tutarlar"):
        st.dataframe(G.tablo(pd.DataFrame({
            "Varlık sınıfı": plan["sinif"].map(SHORT_LABELS),
            "Hedef %": plan["hedef"], "Mevcut %": plan["mevcut"], "Fark (puan)": plan["fark_puan"].map(G.degisim),
            "Hedefe dönmek için": [("+" if x > 0 else "−") + tl(abs(x)) if abs(x) >= 1 else "" for x in plan["islem_tl"]],
        }), sayilar={"Hedef %": 1, "Mevcut %": 1}), hide_index=True, width="stretch")
        st.caption("+ ekle, − azalt.")


def show_holdings(p: pd.DataFrame) -> None:
    if p.empty:
        st.info("Elde pozisyon yok.")
        return
    st.dataframe(G.tablo(pd.DataFrame({
        "Sınıf": p["sinif"].map(SHORT_LABELS), "Kod": p["kod"], "Ad": p["ad"], "Değer (TL)": p["deger"],
        "Ağırlık %": p["agirlik"], "K/Z (TL)": p["kar"], "K/Z %": p["kar_yuzde"],
        "Adet": p["adet"], "Ort. maliyet": p["ort_maliyet"], "Fiyat": p["fiyat"], "Fiyat tarihi": p["fiyat_tarihi"].map(G.gun),
    }), ["K/Z %"], {"Değer (TL)": 0, "Ağırlık %": 1, "K/Z (TL)": 0, "Adet": -1, "Ort. maliyet": -1, "Fiyat": -1}),
        hide_index=True, width="stretch", height=36 * (len(p) + 1) + 3,
        column_config={"Ad": st.column_config.TextColumn(width=190), "Kod": st.column_config.TextColumn(width=60),
                       "Sınıf": st.column_config.TextColumn(width=70)})


def edit_transactions(tx: pd.DataFrame) -> None:
    st.caption(f"Satır ekle, düzenle ya da sil, sonra Kaydet'e bas. {TUR_HELP}. "
               "Fiyat birim fiyattır (TL). Satışlar ortalama maliyet yöntemiyle hesaplanır.")
    edited = st.data_editor(
        tx, num_rows="dynamic", hide_index=True, width="stretch", key="islemler",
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
            st.rerun()
        except Exception as e:  # noqa: BLE001 — geçersiz satır
            st.error(f"Kaydedilmedi: {e}")


def page_portfoy() -> None:
    runs, settings, tx = PF.list_runs(), PF.load_settings(), PF.load_transactions()
    st.title("Portföy takibi")
    st.caption(DISCLAIMER)
    rid = target_run_id(runs, settings)
    if rid:
        rid = st.selectbox("Hedef öneri", runs, index=runs.index(rid), format_func=run_label,
                           help="Portföy bu önerinin dağılımına göre izlenir")
        if rid != settings.get("hedef_oneri"):
            settings["hedef_oneri"] = rid
            PF.save_settings(settings)
    else:
        st.info("Önce Öneri sayfasında bir öneri üret; portföy o önerinin dağılımına göre izlenir.")
    run = PF.load_run(rid) if rid else None
    state = portfolio_state(tx, rid, dt.date.today(), analysis_day())

    if tx.empty:
        if run:
            with st.container(border=True):
                st.markdown("**Portföyde işlem yok.** Öneriyi uyguladıysan tek tıkla aktarabilirsin: her pozisyon öneri "
                            "günü ve öneri fiyatıyla 'al' işlemi olarak yazılır; sonra gerçek alış fiyatlarınla "
                            "düzeltebilirsin.")
                if st.button("Bu öneriyi portföye aktar", type="primary", disabled=not run.get("profil", {}).get("tutar")):
                    PF.save_transactions(PF.transactions_from_run(run))
                    st.rerun()
        moves, news = st.tabs(["İşlemler", "Hedef önerideki hisselerin bildirimleri"])
        with moves:
            edit_transactions(tx)
        with news:
            show_alerts(state["uyarilar"])
            show_disclosures(state["bildirimler"])
        return

    v, checks = state["v"], KL.checklist(state["uyarilar"], state["v"], run, load_rules())
    portfolio_metrics(v, state["gecmis"])
    summary, rules_tab, held, news, moves = st.tabs(
        ["Özet", f"Kontrol listesi ({sum(c['durum'] == 'uyari' for c in checks)} dikkat)", "Pozisyonlar", "Bildirimler",
         "İşlemler"])
    with summary:
        with st.container(border=True):
            st.subheader("Zaman içinde")
            portfolio_chart(state["gecmis"], "portfoy")
        if run and v.total:
            show_drift(v, run)
    with rules_tab:
        show_checklist(checks)
    with held:
        show_holdings(v.positions)
    with news:
        show_disclosures(state["bildirimler"])
    with moves:
        edit_transactions(tx)


# --- Genel Bakış ---------------------------------------------------------------------------
PAGES: dict[str, Any] = {}  # ad -> st.Page; main() doldurur


def link(name: str, label: str) -> None:
    if name in PAGES:
        st.page_link(PAGES[name], label=label, icon=":material/arrow_forward:")


@st.cache_data(ttl=600, show_spinner=False)
def market_series() -> dict[str, pd.Series]:
    con = connect()
    try:
        out = {"BIST 100": FY.series(con, "hisse", "XU100"), "USD/TRY": FY.series(con, "doviz", "USD"),
               "EUR/TRY": FY.series(con, "doviz", "EUR"), "Gram altın": FY.series(con, "altin", "GRAM")}
        return {k: s.dropna().tail(60) for k, s in out.items() if len(s.dropna()) > 1}
    finally:
        con.close()


@st.cache_data(ttl=600, show_spinner=False)
def freshness() -> list[dict[str, Any]]:
    """Veri kaynaklarının tarihi, yaşı ve eşiği aşıp aşmadığı."""
    rules = load_rules()
    m = rules["monitoring"]
    con = connect()
    try:
        d = D.data_as_of(con)
        kap = con.execute("SELECT CAST(max(finished_at) AS DATE) FROM fetch_log WHERE source = 'bildirimler' "
                          "AND status = 'ok'").fetchone()[0]
    finally:
        con.close()
    today = dt.date.today()
    rows = [("Hisse fiyatları", d["fiyatlar"], m["data_max_age_days"]), ("Fon fiyatları", d["fonlar"], m["data_max_age_days"]),
            ("Pazar ve tedbirler", d["pazar_tedbir"], rules["stock_filters"]["measures_max_age_days"]),
            ("Şirket bildirimleri", kap, m["disclosures_max_age_days"]),
            ("Konjonktür analizi", analysis_day(), m["analysis_max_age_days"]),
            ("Şirket oranları", d["oranlar"], m["data_max_age_days"]), ("Makro veriler", d["makro"], None)]
    out = []
    for name, day, limit in rows:
        age = (today - pd.Timestamp(day).date()).days if day else None
        out.append({"ad": name, "tarih": G.gun(day) or "yok", "yas": age, "sinir": limit,
                    "eski": limit is not None and (age is None or age > limit)})
    out.append({"ad": "Son bilanço dönemi", "tarih": d["bilancolar"] or "yok", "yas": None, "sinir": None, "eski": False})
    return out


def page_genel() -> None:
    runs, settings, tx = PF.list_runs(), PF.load_settings(), PF.load_transactions()
    rid = target_run_id(runs, settings)
    state = portfolio_state(tx, rid, dt.date.today(), analysis_day())
    st.title("Genel bakış")
    st.caption(DISCLAIMER)

    market = market_series()
    if market:
        for col, (name, s) in zip(st.columns(len(market)), market.items()):
            month = s[s.index >= s.index[-1] - pd.Timedelta(days=30)]
            col.metric(name, G.sayi(s.iloc[-1], 0 if s.iloc[-1] > 1000 else 2),
                       f"{G.degisim((month.iloc[-1] / month.iloc[0] - 1) * 100)} %", delta_description="30 gün",
                       chart_data=month.round(4).tolist(), chart_type="line", border=True, height="stretch")

    left, right = st.columns([3, 2])
    with left.container(border=True, height="stretch"):
        st.subheader("Portföyüm")
        if state["v"] is None:
            st.markdown("Portföyde işlem yok. İşlemlerini girince değer, getiri ve endeks kıyası burada görünür.")
            link("portfoy", "İşlem gir ya da öneriyi aktar")
        else:
            v, last = state["v"], state["gecmis"].iloc[-1]
            c = st.columns(2)
            c[0].metric("Değer", tl(v.total),
                        f"{G.degisim((v.total / v.cost - 1) * 100, 2)} % kâr/zarar" if v.cost else None)
            c[1].metric("Getiri", G.yuzde(last["portfoy"] * 100), None if G.yok(last["bist100"]) else
                        f"{G.degisim((last['portfoy'] - last['bist100']) * 100)} puan, BIST 100'e göre")
            portfolio_chart(state["gecmis"], "genel")
            link("portfoy", "Portföy takibi")
    with right.container(border=True, height="stretch"):
        st.subheader("Son öneri")
        if not runs:
            st.markdown("Henüz öneri üretilmedi.")
        else:
            run = PF.load_run(runs[0])
            st.markdown(f"{G.gun(run['olusturma'][:10])} · **{run['strateji']['etiket']}** · risk sınıfı "
                        f"{run['risk']['risk_class']} / 7")
            st.echarts_chart(G.halka(run["dagilim"]["gerceklesen"], tl(run["profil"].get("tutar")) or "Dağılım"), height=250,
                             key="g_son_oneri", alt="Son önerinin varlık dağılımı")
        link("oneri", "Öneri üret")

    left, right = st.columns([3, 2])
    with left.container(border=True, height="stretch"):
        st.subheader("Dikkat isteyenler")
        warnings = [a for a in state["uyarilar"] if a["seviye"] == "uyari"]
        if state["v"] is None and state["hisseler"]:
            st.caption("Portföy boş olduğu için hedef önerideki hisseler izleniyor.")
        for a in warnings[:5]:
            st.markdown(f":orange[:material/warning:] **{a['konu']}** · {a['mesaj']}")
        if not warnings:
            st.markdown(":green[:material/check_circle:] Dikkat isteyen bir şey yok.")
        if len(warnings) > 5:
            st.caption(f"{len(warnings) - 5} uyarı daha var.")
        if warnings:
            link("portfoy", "Ayrıntılar")
    with right.container(border=True, height="stretch"):
        st.subheader("Veri tazeliği")
        rows = [r for r in freshness() if r["sinir"] is not None]
        for r in rows:
            a, b = st.columns([3, 2])
            a.markdown(f"{r['ad']}  \n:gray[{r['tarih']}]")
            with b:
                age_badge(r)
        if any(r["eski"] for r in rows):
            link("veri", "Verileri güncelle")


# --- İsabet sayfası ----------------------------------------------------------------------
@st.cache_data(ttl=600, show_spinner="Öneriler ölçülüyor…")
def accuracy(runs: tuple[str, ...], today: dt.date) -> pd.DataFrame:
    con = connect()
    try:
        return IS.evaluate_all(con)
    finally:
        con.close()


@st.cache_data(ttl=600, show_spinner=False)
def accuracy_detail(run_id: str, today: dt.date) -> tuple[dict[str, Any], pd.DataFrame]:
    con = connect()
    try:
        return IS.evaluate(con, run_id), IS.daily(con, PF.load_run(run_id))
    finally:
        con.close()


def page_isabet() -> None:
    st.title("Önerilerin isabeti")
    st.caption("Her öneri, üretildiği günün fiyatlarıyla alınıp bugüne kadar tutulsaydı ne kazandırırdı?")
    today = dt.date.today()
    df = accuracy(tuple(PF.list_runs()), today)
    if df.empty:
        st.info("Henüz kaydedilmiş öneri yok.")
        return
    if "hata" in df:
        for r in df[df["hata"].notna()].itertuples():
            st.caption(f"{r.oneri} okunamadı: {r.hata}")
        df = df[df["hata"].isna()]
        if df.empty:
            return
    min_days = load_rules()["monitoring"]["min_days_for_accuracy"]
    if not df["yorumlanabilir"].astype(bool).any():
        st.info(f"Henüz {min_days} günü dolduran öneri yok; aşağıdaki rakamlar kısa dönemli ve yorumlanmamalı.")

    ids = df["oneri"].tolist()
    rid = st.selectbox("Öneri", ids, index=len(ids) - 1, format_func=run_label, help="İlk açılışta en eski öneri seçilir")
    e, daily = accuracy_detail(rid, today)
    pct = lambda x: None if x is None else x * 100  # noqa: E731
    m = st.columns(4)
    m[0].metric("Öneri", G.yuzde(pct(e["portfoy"])), border=True, height="stretch", help=f"{e['gun']} günlük getiri")
    m[1].metric("Pasif kıyas", G.yuzde(pct(e["pasif_kiyas"])), border=True, height="stretch",
                help="Aynı varlık dağılımı endekslerle kurulsaydı: TL sabit = para piyasası fonları medyanı, döviz = USD/TRY, "
                     "altın = gram altın, hisse = BIST 100, diğer = yarı yarıya")
    m[2].metric("Seçim katkısı", G.degisim(pct(e["secim_katkisi"])), border=True, height="stretch",
                help="Öneri − pasif kıyas, puan: ürün seçiminin farkı")
    m[3].metric("BIST 100'ü geçen hisse", f"{e['bist100u_gecen']} / {e['hisse_sayisi']}" if e["bist100u_gecen"] is not None
                else "–", border=True, height="stretch")

    left, right = st.columns([3, 2])
    pos = e["pozisyonlar"]
    with left.container(border=True, height="stretch"):
        st.subheader("Zaman içinde")
        lines = {"Öneri": daily["portfoy"], G.PASIF: daily["pasif"], "BIST 100": daily["bist100"]}
        lines = {k: s for k, s in ((k, pd.to_numeric(s).dropna()) for k, s in lines.items()) if len(s) > 1}
        if lines:
            st.echarts_chart(G.getiri_grafigi(lines), height=320, key="g_isabet", alt="Öneri, pasif kıyas ve BIST 100 getirisi")
            st.caption(f"{e['tarih']:%d.%m.%Y} tarihinden bu yana. Hisselerde temettü düzeltmeli fiyat; stopaj düşülmemiş.")
        else:
            st.caption("Grafik için en az iki günlük fiyat gerekir.")
    with right.container(border=True, height="stretch"):
        st.subheader("Ürünlerin getirisi (%)")
        got = pos[pos["getiri"].notna()].sort_values("getiri", ascending=False)
        if len(got):
            st.echarts_chart(G.fark_cubuklari(dict(zip(got["kod"], got["getiri"] * 100))), height=max(120, 22 * len(got) + 20),
                             key="g_urunler", alt="Ürün getirileri")

    with st.expander("Ürün tablosu"):
        st.dataframe(G.tablo(pd.DataFrame({
            "Dilim": pos["dilim"].map(SHORT_LABELS), "Kod": pos["kod"], "Ad": pos["ad"],
            "Ağırlık %": pos["agirlik"], "Getiri %": pd.to_numeric(pos["getiri"]) * 100,
        }), ["Getiri %"], {"Ağırlık %": 1}), hide_index=True, width="stretch")

    st.subheader("Bütün öneriler")
    col = lambda name: pd.to_numeric(df[name]) * 100  # noqa: E731
    st.dataframe(G.tablo(pd.DataFrame({
        "Öneri": df["oneri"].map(run_label), "Gün": df["gun"],
        "Öneri %": col("portfoy"), "Pasif kıyas %": col("pasif_kiyas"), "Seçim katkısı (puan)": col("secim_katkisi"),
        "BIST 100 %": col("bist100"), "Para piyasası %": col("para_piyasasi"), "USD/TRY %": col("usdtry"),
        "Gram altın %": col("gram_altin"),
        "BIST 100'ü geçen hisse": [f"{int(b)}/{int(n)}" if n and not G.yok(b) else "–"
                                   for b, n in zip(df["bist100u_gecen"], df["hisse_sayisi"])],
        "Konjonktür": ["var" if x else "yok" for x in df["konjonktur"]],
        "Yorumlanabilir": ["evet" if x else f"hayır (<{min_days} gün)" for x in df["yorumlanabilir"]],
    }), ["Öneri %", "Pasif kıyas %", "Seçim katkısı (puan)", "BIST 100 %", "Para piyasası %", "USD/TRY %", "Gram altın %"],
        {"Gün": 0}), hide_index=True, width="stretch")


# --- Veri sayfası ----------------------------------------------------------------------------
STEP_LABELS = {"stocks": "Hisse listesi", "kap": "Pazar ve tedbirler", "prices": "Hisse fiyatları",
               "financials": "Bilançolar", "funds": "Fonlar", "fon_bilgi": "Fon valör ve durumu",
               "bildirimler": "Şirket bildirimleri", "macro": "Makro veriler"}
STATUS_LABELS = {"ok": "Tamam", "error": "Hata", "skipped": "Atlandı"}


def age_badge(r: dict[str, Any]) -> None:
    age = "yok" if r["yas"] is None else "bugün" if r["yas"] <= 0 else f"{r['yas']} gün önce"
    if r["sinir"] is None:
        st.badge(age, color="gray")
    else:
        st.badge(age, icon=":material/warning:" if r["eski"] else ":material/check:", color="orange" if r["eski"] else "green")


def page_veri() -> None:
    st.title("Veri durumu")
    rows = freshness()
    old = [r["ad"] for r in rows if r["eski"]]
    left, right = st.columns([3, 1], vertical_alignment="center")
    left.markdown(f":orange[:material/warning:] Güncellenmesi gereken: **{', '.join(old)}**" if old else
                  ":green[:material/check_circle:] Bütün veriler güncel.")
    left.caption("Yalnızca eksik günler çekilir; genellikle 1–3 dakika sürer. Bu sırada öneri üretilemez. "
                 "Konjonktür analizi buradan değil, Konjonktür sayfasındaki adımlarla yenilenir.")
    if right.button("Verileri güncelle", type="primary", icon=":material/sync:", width="stretch"):
        with st.spinner("Güncelleniyor…"):
            proc = subprocess.run([sys.executable, "-m", "investor.update", "-q"], cwd=ROOT,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace")
        st.cache_data.clear()
        st.session_state["guncelleme"] = (proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-2000:])
        st.rerun()  # kartlar yeni tarihlerle çizilsin
    if result := st.session_state.pop("guncelleme", None):
        ok, output = result
        (st.success if ok else st.error)("Güncelleme bitti" if ok else "Güncellemede hata oluştu")
        with st.expander("Güncelleme çıktısı", expanded=not ok):
            st.code(output)

    with st.container(key="veri_kartlari"):
        for i in range(0, len(rows), 4):
            for col, r in zip(st.columns(4), rows[i:i + 4]):
                with col.container(border=True, height="stretch"):
                    st.caption(r["ad"])
                    st.markdown(f"**{r['tarih']}**")
                    if r["yas"] is not None or r["sinir"] is not None:
                        age_badge(r)

    con = connect()
    try:
        log = con.execute("SELECT source, started_at, finished_at, status, message FROM fetch_log "
                          "ORDER BY started_at DESC LIMIT 30").df()
    except Exception as e:  # noqa: BLE001
        log = pd.DataFrame()
        st.caption(f"Güncelleme kaydı okunamadı: {e}")
    finally:
        con.close()
    if not log.empty:
        st.subheader("Son güncellemeler")
        st.dataframe(pd.DataFrame({
            "Zaman": log["started_at"], "Adım": log["source"].map(lambda s: STEP_LABELS.get(s, s)),
            "Durum": log["status"].map(lambda s: STATUS_LABELS.get(s, s)),
            "Süre (sn)": (log["finished_at"] - log["started_at"]).dt.total_seconds().round(), "Sonuç": log["message"],
        }), hide_index=True, width="stretch", column_config={
            "Zaman": st.column_config.DatetimeColumn(format="DD.MM.YYYY HH:mm", width=130),
            "Adım": st.column_config.TextColumn(width=140), "Durum": st.column_config.TextColumn(width=70),
            "Süre (sn)": st.column_config.NumberColumn(format="%d", width=70),
            "Sonuç": st.column_config.TextColumn(width="large")})


def main() -> None:
    st.set_page_config(page_title="Investor", page_icon=str(G.ASSETS / "simge.svg"), layout="wide")
    st.logo(str(G.ASSETS / "logo.svg"), icon_image=str(G.ASSETS / "simge.svg"), size="large")
    PAGES.update({
        "genel": st.Page(page_genel, title="Genel bakış", icon=":material/dashboard:", default=True),
        "oneri": st.Page(page_oneri, title="Öneri", icon=":material/pie_chart:", url_path="oneri"),
        "portfoy": st.Page(page_portfoy, title="Portföy", icon=":material/account_balance_wallet:", url_path="portfoy"),
        "isabet": st.Page(page_isabet, title="İsabet", icon=":material/target:", url_path="isabet"),
        "konjonktur": st.Page(page_konjonktur, title="Konjonktür", icon=":material/public:", url_path="konjonktur"),
        "gecmis": st.Page(page_gecmis, title="Geçmiş", icon=":material/history:", url_path="gecmis"),
        "veri": st.Page(page_veri, title="Veri", icon=":material/database:", url_path="veri"),
    })
    st.navigation(list(PAGES.values())).run()


main()
