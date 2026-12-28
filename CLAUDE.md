# Investor: Claude Code için devir notu

Bu dosya, projede çalışan her Claude Code oturumunun önce okuması gereken bağlamdır. Kurulum ve komutların
ayrıntısı [README.md](README.md), kriterler ve kararlar [docs/GEREKSINIMLER.md](docs/GEREKSINIMLER.md) içinde.
Son güncelleme: 2026-12-28.

## Proje nedir

Tek kullanıcılı, kişisel bir yatırım karar destek uygulaması. Yalnızca Türkiye piyasası. Kullanıcı her çalışmada
profil sorularını cevaplar ve bir hisse seçim stratejisi seçer. Uygulama somut ürünlerle (BIST hisseleri,
TEFAS fonları ve BYF'ler, altın, döviz) bir portföy önerisi üretir. Bu öneriyi isteğe bağlı bir konjonktür
analiziyle ayarlar, ardından portföyü izler.

Kullanıcıyla Türkçe konuşulur. Kullanıcı kararları kendisi verir, seçenekleri ve gerekçeleri görmek ister.

## Uyulması gereken kurallar

- **Kişisel yatırım tavsiyesi verilmez.** Claude lisanslı danışman değildir. Aracın kriterlerini ve kodunu
  kurmaya yardım eder; "şu hisseyi al" demez. Rapor ve analiz çıktılarında "yatırım tavsiyesi değildir" notu kalır.
- **Ücretli hiçbir şey yok.** Claude API dahil ücretli API ya da veri sağlayıcısı kullanılmaz. Uygulama
  Claude'a bağlanmaz ve abonelik bilgileri uygulamaya konmaz. Derin analiz, kullanıcının aboneliğiyle Claude Code
  içinde `/konjonktur` becerisiyle yapılır ([.claude/skills/konjonktur/SKILL.md](.claude/skills/konjonktur/SKILL.md)).
- **Depo herkese açık:** github.com/KTmyanik/Investor, `main` dalı. `data/` klasörü ve `config/secrets.yaml`
  asla commit edilmez; ikisi de `.gitignore` içinde. EVDS anahtarı yalnızca kullanıcı tarafından girilir;
  ekrana yazdırılmaz, loglanmaz.
- **Commit ve push yalnızca kullanıcı isteyince yapılır.** Commit mesajları Türkçedir.
- **Ürün seçimini deterministik kural motoru yapar.** Konjonktür analizi yalnızca varlık sınıfı görünümü,
  ±10 puanlık taktik kaydırma (`tactical_band`), paketteki listeden sektör görüşü ve bir strateji önerisi verir.
  Şema ([src/investor/konjonktur/schema.py](src/investor/konjonktur/schema.py)) bunun dışına çıkanı reddeder.

## Mimari

| Yer | Görev |
|---|---|
| `src/investor/sources/` | Veri kaynakları: `isyatirim` (hisse evreni, bilanço, düzeltilmiş fiyat), `kap` (pazar, VBTS tedbirleri, BIST Katılım üyeliği, şirket bildirimleri, bilanço takvimi), `prices` (Yahoo), `tefas`, `evds`. Her kaynak ayrı modülde; biri bozulursa yalnızca o değişir. |
| `src/investor/update.py`, `store.py` | Veriyi çekip `data/investor.duckdb` dosyasına yazar. Yalnızca eksik günleri çeker. |
| `src/investor/engine/` | Kural motoru: `profile` → risk sınıfı 1–7, `allocation` → dağılım ve taktik, `scoring` → hisse eleme ve faktör puanı, `funds` → fon eleme ve puanı, `portfolio` → tutar ve lot, `report` → Markdown rapor, `run` → komut satırı ve kayıt (`data/runs/<zaman>/`). |
| `src/investor/konjonktur/` | `paket` → `data/analysis/<tarih>/paket.json`, `schema` → `analiz.json` doğrulaması. |
| `src/investor/izleme/` | Portföy kaydı (`data/portfoy/islemler.csv`), değerleme, yeniden dengeleme uyarıları, KAP bildirimi ve bilanço uyarıları (`bildirim`), portföyün zaman içindeki getirisi (`gecmis`), kural kontrol listesi (`kontrol`), geçmiş önerilerin isabeti (`isabet`), iki önerinin farkı (`karsilastir`). |
| `src/investor/app.py` | Streamlit arayüzü: Genel Bakış, Öneri, Portföy, İsabet, Konjonktür, Geçmiş, Veri sayfaları. |
| `src/investor/gorsel.py`, `.streamlit/config.toml` | Koyu tema, varlık sınıfı renkleri, Türkçe sayı biçimleri, ECharts grafik tanımları. Renkler iki dosyada aynı olmalı (`test_gorsel.py` denetler). |
| `config/rules.yaml` | Bütün eşikler ve ağırlıklar: model portföyler, eleme filtreleri, stratejiler, fon kuralları, izleme eşikleri. |
| `config/settings.yaml` | Veri ayarları ve EVDS seri kodları (EVDS kataloğundan doğrulandı). |

Kaynakların hiçbiri (EVDS dışında) belgelenmiş bir API değildir; biçim değişirse `pytest -m live` bunu gösterir.

## Ortam ve komutlar

- Windows 11, Python **3.12** sanal ortamı `.venv` (3.14'te bazı paketler yok). Paket editable kurulu.
- Uygulamayı başlatmak: `Investor.bat` (masaüstünde kısayolu var). Port 8501'de açılır, tarayıcıyı kendisi açar.
  Pencere kapanınca uygulama durur.
- Kullanıcının uygulaması 8501'i tutuyorsa önizleme için `.claude/launch.json` içindeki `investor-deneme`
  ayarını kullan (port 8511). Kullanıcının çalışan uygulamasını kapatma.
- Testler: `.venv\Scripts\python -m pytest` (159 test, çevrimdışı). Canlı kaynak testleri: `-m live`.
- Veri güncelleme: `.venv\Scripts\python -m investor.update` (yaklaşık 1 dakika; ilk yükleme yaklaşık 10 dakika).
- Konjonktür analizi: kullanıcı "konjonktür analizi yap" ya da `/konjonktur` der; beceri adımları izlenir.

## Durum

Planlanan altı aşamanın hepsi tamam: gereksinimler, veri katmanı, kural motoru, konjonktür modülü, web arayüzü,
izleme. Son eklenenler (2026-12-27): bozuk fiyat geçmişinin düzeltilmesi, fonlarda stopaj ve valör, BIST Katılım
üyeliği, ek hisse ölçütleri, arayüz testleri.

- Son konjonktür analizi: **2026-12-23** (`data/analysis/2026-12-23/`). Motor 7 günden eski analiz için uyarır.
- Son veri güncellemesi: 2026-12-27.
- İlk gerçek öneriler 2026-12-22/23 tarihli. İsabet ölçümü 20 günden sonra anlamlı olur (yaklaşık 2027-01-12'den sonra).

## Bilinen sınırlar ve açık işler

- `docs/GEREKSINIMLER.md` v3 uygulanan değerlerle eşitlendi: ☑ varsayılanla uygulanan, ⬜ uygulanmayan maddeler.
  Açık işlerin listesi belgenin 8. bölümünde (ör. düzenli katkı, fon ücretleri).
- Tedbir filtresi KAP duyuru metnini kalıpla okur. Okunamayan duyuru `kap` adımını hatalı bitirir ve sonraki
  güncellemede yeniden denenir. Veri 3 günden eskiyse rapor uyarır.
- 7 hissenin bilançosu farklı formatta olduğu için alınamıyor (6 leasing/faktoring şirketi ve DO & CO).
- Yahoo bazı bölünme ve sermaye artırımlarını yanlış işliyor. Günlük %11'i aşan hareket (`max_daily_move`) görülen
  hissenin `adj_close` sütunu İş Yatırım'dan düzeltilir (`price_repairs`); `close` Yahoo'daki gibi kalır. İş Yatırım'da da
  sıçrayan hissede momentum nötrdür. %11'in altında kalan hatalar yakalanmaz.
- İş Yatırım geçmiş dönemleri yeni raporun parasıyla günceller. Bu yüzden yeni çeyrek gelince eski dönemler de yeniden
  çekilir. Büyüme reeldir; TMS 29 uygulamayan şirketler veriden yaklaşık ayırt edilir (`_inflation_adjusted`).
- Stopaj oranları `rules.yaml > fund_tax` içinde elle tutulur (son kontrol 2026-12-27, ikincil kaynaklardan). Oran
  Cumhurbaşkanı kararıyla değişebilir. Muafiyet unvandaki "HİSSE SENEDİ YOĞUN" ibaresinden anlaşılır.
- Temettü sürekliliği konsolide nakit akışına bakar; bağlı ortaklıkların azınlık paylarına ödediği temettüyü de sayar.
  Bankalarda nakit akışı olmadığı için temettü faktörü nötrdür.
- Geçmişe dönük test yapılamaz: bilanço ve oranlar yalnızca bugünün değeriyle saklanıyor; fon geçmişi Kasım 2025'ten başlıyor.
- KAP bildirimleri konu başlığına göre sınıflanır (`rules.yaml > monitoring`), metin okunmaz. "Özel Durum Açıklaması"
  konusu her şeyi kapsayabildiği için yalnızca listelenir, uyarı vermez. Bilanço takvimindeki konu kimlikleri
  `kap.py` içinde sabittir; KAP yeni bir kimlik eklerse o şirketler takvimde görünmez.
- TEFAS'ta alıma kapalı ya da işlem görmeyen fonlar elenir (`exclude_closed`, `fund_info.tefas_status`). Durum 7 günde
  bir yenilenir; durumu henüz sorulmamış fon elenmez.
- Mevduat faizi elle "al" işlemi olarak girilir.
- Görsel yenilemenin dört aşaması 2026-12-28'de bitti. Grafikler `st.tabs` içindeki ilk sekme dışında kullanılmaz: gizli
  sekmede çizilen çubuklar görünmüyor; onun yerine `st.segmented_control` ile yalnızca seçilen görünüm çizilir.
- Öneri formu adımlıdır: ekranda olmayan adımın bileşenleri silinir, cevaplar `taslak` içinde tutulur (`collect`).
- Portföy getirisi zaman ağırlıklıdır (`izleme/gecmis.py`) ve temettü düzeltmesiz fiyat kullanır; temettü ayrıca eklenmez.
- Kontrol listesi uyarılardan türetilir: yeni bir uyarı eklenince `kural` kimliği verilmeli (`izleme/kontrol.py`).
- Arayüz testleri (`tests/test_app.py`) sayfaların çalıştığını ve içeriğini denetler; görünüm tarayıcıda elle denenir.
- İleride değerlendirilecek fikir: Streamlit'teki bir düğmenin Claude Code'u `claude -p` ile başlatması.
  Abonelik koşullarına uygun olup olmadığı önce doğrulanmalı.

## Başka bilgisayara taşırken

Git'te olmayanlar elle taşınmalı:
- `data/`: veritabanı, analizler, öneri geçmişi, portföy kayıtları, son profil (`son_profil.yaml`).
  Taşınmazsa veri `investor.update` ile yeniden çekilebilir, ama geçmiş öneriler ve portföy kaybolur.
- `config/secrets.yaml`: EVDS anahtarı.
- `.venv` taşınmaz, README'deki kurulum adımlarıyla yeniden kurulur.
- Masaüstü kısayolu yeniden oluşturulur; hedefi `Investor.bat`.
