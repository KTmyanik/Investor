# Investor

Kişisel yatırım karar destek aracı (yalnızca Türkiye piyasası). Gereksinimler ve kriterler: [docs/GEREKSINIMLER.md](docs/GEREKSINIMLER.md).

> Bu araç kişisel karar desteği içindir; ürettiği çıktılar yatırım tavsiyesi değildir.

## Kurulum

Python 3.12 gerekir (3.14'te bazı bağımlılıklar henüz yok).

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

EVDS (TCMB makro verileri) için ücretsiz anahtar: evds3.tcmb.gov.tr'ye kaydol, Profil > "Copy API Key".
`config/secrets.example.yaml` dosyasını `config/secrets.yaml` adıyla kopyala ve anahtarı içine yaz.

## Veri güncelleme

```powershell
.venv\Scripts\python -m investor.update
```

Belirli adımlar için: `--only stocks,kap,bildirimler,prices,financials,funds,fon_bilgi,macro`.
İlk çalıştırma geçmişi çektiği için uzun sürer; sonrakiler yalnızca eksik günleri çeker.
Veriler `data/investor.duckdb` dosyasında tutulur, her çalıştırmanın sonucu `fetch_log` tablosuna yazılır.

| Adım | Kaynak | İçerik |
|---|---|---|
| stocks | İş Yatırım Temel Değerler | Tüm BIST hisseleri: sektör, piyasa değeri, halka açıklık, F/K, PD/DD, FD/FAVÖK |
| kap | KAP | Hisselerin pazarı (Yıldız, Ana, Yakın İzleme …) ve Borsa İstanbul'un VBTS tedbirleri (brüt takas vb.); BIST Katılım Tüm endeksinin hisseleri |
| bildirimler | KAP | Şirket bildirimleri (özel durum açıklamaları, finansal raporlar) ve finansal raporların son tarihleri; Portföy sayfasındaki uyarılar için |
| prices | Yahoo Finance, İş Yatırım | Hisse, endeks ve kur günlük fiyatları (gecikmeli). Günlük fiyat sınırını aşan sıçrama görülen hissenin düzeltilmiş kapanışı İş Yatırım'dan alınır |
| financials | İş Yatırım MaliTablo | Son 8 çeyreğin bilanço ve gelir tablosu; temettü sürekliliği için son 5 yılın yıllık tabloları |
| funds | TEFAS | Yatırım fonları ve borsa yatırım fonları: fiyat, büyüklük, yatırımcı sayısı, portföy dağılımı |
| fon_bilgi | TEFAS | Elemeyi geçen fonların alış ve satış valörü, son işlem saati ve TEFAS durumu (7 günde bir yenilenir) |
| macro | TCMB EVDS3 | Politika faizi, AOFM, TLREF, mevduat faizi, TÜFE, beklenti anketi, rezervler, kur (anahtar gerekir; seriler `config/settings.yaml` içinde) |

Ayarlar (eşikler, geçmiş uzunluğu, seriler): `config/settings.yaml`.

## Web arayüzü

En kolayı: `Investor.bat` dosyasına çift tıkla. Uygulama başlar ve tarayıcıda kendiliğinden açılır;
açılan pencere kapanınca uygulama durur. Zaten çalışıyorsa yalnızca tarayıcıyı açar. Elle başlatmak için:

```powershell
.venv\Scripts\streamlit run src/investor/app.py
```

Tarayıcıda http://localhost:8501 açılır. Sayfalar:
- **Genel bakış:** piyasa özeti, portföyün değeri ve getirisi, son öneri, dikkat isteyen uyarılar, veri tazeliği.
- **Öneri:** profil soruları (her seferinde, son cevaplar varsayılan), getiri ölçütü, tutar, faizsiz tercih,
  strateji (konjonktür analizinin önerisi ★ ile işaretli) ya da elle faktör ağırlıkları, hariç sektör/hisse.
  Form üç adımdır. Sonuç: risk sınıfı, varlık dağılımı, pozisyonlar (TL tutarı ve lot), gerekçeler, karar izi; rapor
  indirilebilir. Bir satıra tıklayınca fiyat grafiği, endeks kıyası ve faktör puanları açılır.
- **Portföy:** gerçek işlemlerin kaydı (al/sat), güncel değer ve kâr/zarar, BIST 100 ve para piyasasıyla
  getiri kıyası (zaman ağırlıklı, temettü hariç), kural kontrol listesi, hedef öneriye göre sapma ve
  hedefe dönmek için TL tutarları, yeniden dengeleme ve gözden geçirme uyarıları. Bir öneriyi tek tıkla aktarabilirsin.
- **İsabet:** her geçmiş öneri bugüne kadar tutulsaydı ne getirirdi; aynı dağılımın endekslerle kurulmuş hâliyle
  (pasif kıyas), BIST 100, para piyasası, USD/TRY ve gram altınla karşılaştırma.
- **Konjonktür:** geçerli analizin görünümü, ağırlık kaydırmaları, senaryoları ve tam raporu; veri paketi oluşturma.
- **Geçmiş:** kaydedilmiş önerilerin raporları ve iki önerinin karşılaştırması.
- **Veri:** her kaynağın tarihi ve güncelliği, güncelleme kaydı ve "Verileri güncelle" düğmesi.

## Öneri üretme (kural motoru)

```powershell
.venv\Scripts\python -m investor.engine.run --profil profiles/ornek.yaml
```

Seçenekler: `--strateji deger|kalite|momentum|temettu|dengeli`, `--tutar 500000`,
`--analiz <konjonktür analizi JSON>`, `--kaydetme` (yalnızca ekrana yaz).
Sonuç `data/runs/<zaman>/` altına `oneri.json` (tam kayıt) ve `rapor.md` (okunur rapor) olarak yazılır.

Akış: profil → risk sınıfı (1–7) → stratejik dağılım → getiri ölçütü düzeltmesi → konjonktür kaydırması
(±10 puanla sınırlı) → likidite tamponu → hisse eleme ve faktör skoru → fon eleme ve skoru → portföy kuralları
→ TL tutarı ve lot hesabı. Tüm eşik ve ağırlıklar `config/rules.yaml` dosyasındadır.

## Konjonktür analizi

API ücreti olmadan, Claude Code aboneliğiyle çalışır:

1. `.venv\Scripts\python -m investor.konjonktur paket` → `data/analysis/<tarih>/paket.json` (piyasa, faiz, sektör, fon akımı verileri)
2. Claude Code'da bu klasörde `/konjonktur` → aynı klasöre `analiz.json` (motorun okuduğu) ve `analiz.md` (okunur rapor)
3. `.venv\Scripts\python -m investor.konjonktur dogrula` → şema ve kural kontrolü
4. `.venv\Scripts\python -m investor.engine.run --profil profiles/ornek.yaml --analiz son`

Analiz profile bağlı değildir; bir kez yapılır, farklı profillerle kullanılabilir. Şemaya uymayan analiz
reddedilir, taktik kaydırmalar ±10 puanı aşamaz, 7 günden eski analiz uyarıyla kullanılır.
Şema: `src/investor/konjonktur/schema.py`, beceri: `.claude/skills/konjonktur/SKILL.md`.

## İzleme

```powershell
.venv\Scripts\python -m investor.izleme durum
```

- `durum`: portföy değeri, hedef dağılıma göre sapma ve uyarılar
- `hedef <öneri>`: hedef öneriyi seç (`data/runs` altındaki klasör adı, ör. `20261223-085604`)
- `aktar <öneri>`: öneriyi "al" işlemleri olarak boş portföye aktar
- `isabet`: geçmiş önerilerin bugüne kadarki getirisi

İşlemler `data/portfoy/islemler.csv` dosyasında tutulur (tarih, tur, kod, islem, adet, fiyat, not); elle de
düzenlenebilir. Türler: `hisse` (THYAO), `fon` (TEFAS kodu), `doviz` (USD, EUR), `altin` (GRAM), `nakit` (TL).
Maliyet ortalama maliyet yöntemiyle hesaplanır. Uyarı eşikleri `config/rules.yaml > monitoring` altındadır:
varlık sınıfında ±5 puan sapma, 90 günlük gözden geçirme, alış maliyetinin %20 altına inen hisse, motorun
elemesini artık geçemeyen hisse, tek hisse/fon/sektör sınırları. İsabet ölçümü 20 günden kısa dönemde yorumlanmaz.

## Testler

```powershell
.venv\Scripts\python -m pytest            # çevrimdışı testler
.venv\Scripts\python -m pytest -m live    # kaynakların hâlâ aynı biçimde yanıt verdiğini kontrol eder
```

Arayüz testleri (`tests/test_app.py`) sayfaları tarayıcı açmadan, sentetik bir veritabanıyla çalıştırır;
gerçek `data/` klasörüne dokunmaz. Görünüm (hizalama, sütun genişliği) yine tarayıcıda gözle denenir.

Kaynakların hiçbiri resmî ve belgelenmiş bir API değildir (EVDS hariç). Bir kaynak biçim değiştirirse
canlı testler bunu gösterir; düzeltme yalnızca `src/investor/sources/` altındaki ilgili modülde yapılır.
