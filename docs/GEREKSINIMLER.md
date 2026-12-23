# Investor — Gereksinim ve Kriter Taslağı

> Durum: **TASLAK v2**. ✅ verilen kararları, ❓ karar bekleyen maddeleri gösterir. Açık maddelerde varsayılan değerlerle başlanır; hepsi ayar dosyasından değiştirilebilir.
> Kullanım: yalnızca kişisel kullanım, karar destek aracı. Nihai yatırım kararı kullanıcıya aittir; uygulama çıktısı yatırım tavsiyesi değildir.

## 1. Amaç ve kapsam

- **Kullanıcı:** tek kullanıcı (sahibi).
- **Pazar:** yalnızca Türkiye (BIST, TEFAS, Türk devlet ve özel sektör borçlanma araçları, TL ve döviz mevduat, altın).
- **Çıktı:** belirli ürünler (hisse, fon, ETF, tahvil/bono, kira sertifikası, mevduat vb.) ve bu ürünlerin portföy ağırlıkları, her kalemin gerekçesiyle birlikte.
- **Platform:** web uygulaması.
- **Analiz:** her öneri çalışmasının sonunda piyasa ve konjonktür analizi yapılır, öneri buna göre ayarlanır.

## 2. Ana akış

```
[1] Profil ve hedef ──► [2] Stratejik dağılım (risk sınıfına göre)
                                │
[3] Konjonktür analizi ─────────┤  (taktik kaydırma, sınırlı bantlar içinde)
                                ▼
                    [4] Ürün evreni ve tarama (hisse / fon / ETF / sabit getiri)
                                ▼
                    [5] Skorlama ve ürün seçimi
                                ▼
                    [6] Portföy kuralları (yoğunlaşma, likidite, nakit)
                                ▼
                    [7] Rapor: dağılım + ürünler + gerekçe + riskler + izleme planı
```

**Temel tasarım ilkesi:** Konjonktür analizi risk profilini **ezemez**. Yalnızca stratejik dağılımı önceden tanımlı bantlar içinde kaydırabilir (örnek: her varlık sınıfı için ±10 puan). Bu kural, piyasa hikâyelerine kapılıp profilin dışına çıkmayı engeller.

**Motor ile dil modeli arasındaki iş bölümü:**
- Hesaplamalar, filtreler, skorlar ve ağırlıklar **deterministik kural motorunda** yapılır. Aynı girdi her seferinde aynı sonucu verir.
- Dil modeli **konjonktür yorumunu** ve **açıklama metnini** üretir. Taktik ayar önerebilir, ama motor bu öneriyi bantlara göre kırpar ve kayda geçirir.
- Her çalışma; girdileriyle, kullanılan verinin tarihiyle ve çıktısıyla birlikte saklanır. Böylece geriye dönük hesap verebilirlik sağlanır.

## 3. Kriterler

### 3.A Profil ve hedef

✅ **Karar:** Profil sabit tutulmaz. Aşağıdaki sorular **her öneri çalışmasının başında** yeniden sorulur, çünkü farklı dönemlerde farklı amaçlarla yatırım yapılabilir. Uygulama bir önceki çalışmanın cevaplarını varsayılan olarak getirir, gerekirse değiştirilir.

| Kriter | Seçenekler / not | Karar |
|---|---|---|
| Yatırım vadesi | <1 yıl / 1–3 / 3–5 / 5+ | ❓ |
| Kayba dayanma eşiği | Bir yılda en fazla kabul edilebilir düşüş: %5 / %10 / %20 / %30+ | ❓ |
| Hedef | Sermayeyi koruma (reel) / dengeli büyüme / agresif büyüme / düzenli gelir | ❓ |
| Getiri ölçütü | TÜFE + x% (reel) mi, USD bazlı mı, BIST100'ü geçmek mi? | ❓ |
| Likidite ihtiyacı | Portföyün ne kadarına kısa sürede ihtiyaç olabilir? | ❓ |
| Faizsiz tercih | Evet ise: mevduat, faizli fon ve tahvil yerine katılma hesabı, kira sertifikası ve katılım endeksi | ❓ |
| Düzenli katkı | Aylık ekleme var mı? Var ise kademeli alım planı | ❓ |
| Portföy büyüklüğü aralığı | Lot ve minimum tutarlar, çeşitlendirme derinliği için | ❓ |
| Hariç tutulanlar | Sektör veya şirket bazlı istisnalar | ❓ |

Profil sonunda **1–7 arası risk sınıfı** hesaplanır.

### 3.B Stratejik dağılım (model portföyler) — taslak

| Risk sınıfı | TL sabit getiri / PPF | Döviz ve eurobond | Altın | Hisse ve hisse fonu | Diğer (girişim, GYO vb.) |
|---|---|---|---|---|---|
| 1 Çok muhafazakâr | 70 | 15 | 15 | 0 | 0 |
| 2 | 55 | 15 | 15 | 15 | 0 |
| 3 Muhafazakâr | 40 | 15 | 15 | 30 | 0 |
| 4 Dengeli | 30 | 10 | 15 | 40 | 5 |
| 5 | 20 | 10 | 15 | 50 | 5 |
| 6 Büyüme | 10 | 10 | 10 | 65 | 5 |
| 7 Agresif | 5 | 5 | 10 | 75 | 5 |

❓ Oranlar bir başlangıç önerisidir. Birlikte gözden geçirilecek.
Taktik bant: her sınıf ±10 puan (❓).

### 3.C Hisse tarama kriterleri (BIST)

**Eleme filtreleri (geçemeyen hisse değerlendirmeye girmez):**
- Son 3 ayın ortalama günlük işlem hacmi > X milyon TL ❓
- Piyasa değeri > X milyar TL ❓ (veya yalnızca BIST100 üyeleri)
- Fiili dolaşımdaki pay oranı > %15 ❓
- Yakın İzleme Pazarı, tedbirli paylar ve brüt takasa alınmış paylar hariç
- Son 12 ayda zarar eden ve negatif özsermayeli şirketler hariç ❓

✅ **Karar:** Faktör ağırlıkları sabit değildir; **her çalışmada strateji seçilir**. Hazır ön ayarlardan biri seçilir ya da ağırlıklar elle girilir. Konjonktür analizi, döneme uygun gördüğü stratejiyi gerekçesiyle önerir, ama son seçim kullanıcınındır.

**Strateji ön ayarları (ağırlık %, taslak):**

| Strateji | Değerleme | Kârlılık | Bilanço | Büyüme | Momentum | Temettü | Konjonktür uyumu |
|---|---|---|---|---|---|---|---|
| Değer | 35 | 15 | 15 | 5 | 5 | 15 | 10 |
| Kalite | 10 | 30 | 25 | 15 | 5 | 5 | 10 |
| Momentum | 10 | 10 | 10 | 15 | 40 | 0 | 15 |
| Temettü / gelir | 15 | 15 | 20 | 0 | 5 | 35 | 10 |
| Dengeli | 20 | 20 | 15 | 10 | 15 | 10 | 10 |

**Skor bileşenleri:**

| Faktör | Ölçütler | Ağırlık |
|---|---|---|
| Değerleme | F/K, PD/DD, FD/FAVÖK; sektör ortalamasına ve kendi geçmişine göre | ❓ |
| Kârlılık | Reel özsermaye kârlılığı, FAVÖK marjı, marj trendi | ❓ |
| Bilanço sağlamlığı | Net borç / FAVÖK, kur riski (net döviz pozisyonu), cari oran | ❓ |
| Büyüme | Reel satış ve kâr büyümesi | ❓ |
| Momentum | 3, 6 ve 12 aylık göreli getiri (BIST100'e göre) | ❓ |
| Temettü | Temettü verimi ve sürekliliği | ❓ |
| Konjonktür uyumu | Sektörün mevcut faiz, kur ve enflasyon ortamına duyarlılığı | ❓ |

> Not: 2023'ten itibaren finansal tablolar enflasyon muhasebesine (TMS 29) göre hazırlanıyor. Tarihsel karşılaştırmalarda bu kırılma dikkate alınmalı, nominal büyüme rakamları yanıltıcı olabilir.

### 3.D Fon ve ETF kriterleri (TEFAS, BIST'te işlem gören fonlar)

- Fon türü ve stratejisi profile uygun olmalı (para piyasası, borçlanma araçları, hisse, altın, karma, serbest, katılım vb.)
- Fon büyüklüğü > X milyon TL, yatırımcı sayısı > Y ❓
- 1, 3 ve 5 yıllık getiri; enflasyona ve kendi kıyas ölçütüne göre
- Risk ayarlı getiri: Sharpe/Sortino, maksimum düşüş, oynaklık
- Toplam gider oranı ve yönetim ücreti
- Valör ve likidite (T+1, T+2 …), stopaj ve vergi durumu
- Yönetici istikrarı ve getiri tutarlılığı (tek bir iyi yılın etkisini ayıklamak için)

### 3.E Sabit getiri ve diğer ürünler

- TL: mevduat (net getiri), para piyasası fonları, DİBS (sabit, TÜFE'ye endeksli, değişken), özel sektör tahvili ve bonosu, kira sertifikası, repo
- Döviz: döviz mevduat, Türk eurobondları (Hazine ve şirket), eurobond fonları
- Altın: fiziki, banka hesabı, altın fonları ve ETF'ler, altın sertifikası
- Kriterler: reel faiz (beklenen enflasyona göre), vade uyumu, kredi riski ve notu, likidite, vergi

### 3.F Portföy kuralları

| Kural | Öneri | Karar |
|---|---|---|
| Tek hisse azami ağırlığı | %10 | ❓ |
| Tek sektör azami ağırlığı | %25 | ❓ |
| Tek fon azami ağırlığı | %20 | ❓ |
| Asgari hisse sayısı (hisse dilimi varsa) | 8 | ❓ |
| Nakit / likidite tamponu | %5 | ❓ |
| Yeniden dengeleme eşiği | Hedeften ±5 puan sapma veya 3 ayda bir | varsayılan olarak uygulandı (`monitoring`) |
| Gözden geçirme tetikleyicileri | Bir hissede %20 düşüş, bilanço dönemi, kritik KAP bildirimi | %20 düşüş ve elemeden çıkma uygulandı; bilanço dönemi ve KAP takibi yok |

## 4. Konjonktür analizi

**Makro (Türkiye):** TCMB politika faizi ve yönü, gerçekleşen ve beklenen enflasyon (TCMB Piyasa Katılımcıları Anketi), reel faiz, USD/TRY ve kur sepeti, CDS, rezervler, cari denge, büyüme, kredi büyümesi, bütçe dengesi.

**Küresel:** Fed ve ECB politikası, DXY, petrol ve emtia, ons altın, gelişmekte olan ülkelere fon akımları, küresel risk iştahı (VIX).

**Piyasa içi:** BIST'te yabancı payı, sektör rotasyonu, değerleme seviyeleri (BIST100 F/K), işlem hacmi.

**Olay ve takvim:** PPK toplantıları, enflasyon verisi açıklamaları, bilanço dönemleri, siyasi takvim, kredi notu değerlendirmeleri, KAP bildirimleri, önemli haberler.

**Çıktı biçimi:**
1. Rejim tespiti (örnek: sıkılaşma / gevşeme başlangıcı / gevşeme; kur stabil / baskı altında)
2. Varlık sınıfı bazında görünüm (olumlu / nötr / olumsuz) ve gerekçe
3. Taktik ayar önerisi; motor bunu bantlar içinde uygular
4. Senaryolar: baz, olumlu, olumsuz; her biri için portföy etkisi
5. İzlenecek riskler ve tetikleyiciler

## 5. Veri kaynakları (ilk değerlendirme)

✅ 2026-12-22 itibarıyla canlı olarak doğrulandı:

| İhtiyaç | Kaynak | Not |
|---|---|---|
| Makro veriler | TCMB EVDS3 (`evds3.tcmb.gov.tr/igmevdsms-dis/`) | Resmî, ücretsiz; anahtar gerekir. Eski evds2 2025 sonunda kapandı |
| Fon verileri | TEFAS `/api/funds/` uçları | Nisan 2026'da yenilendi; resmî belgesi yok. Tek istekte en fazla 1 ay, sık istekte 429 |
| Hisse evreni ve oranlar | İş Yatırım Temel Değerler sayfası | Tek istekte tüm BIST: sektör, piyasa değeri, halka açıklık, F/K, PD/DD, FD/FAVÖK |
| Finansal tablolar | İş Yatırım MaliTablo | Her istekte 4 dönem; bankalar UFRS formatında |
| Hisse, endeks, kur fiyatları | Yahoo Finance (yfinance) | Gecikmeli, gayriresmî |
| Haber ve gündem | `/konjonktur` becerisinin web araması | Kaynak gösterimi zorunlu |
| Mevduat ve tahvil getirileri | TCMB EVDS, Hazine | ❓ Seriler anahtar alınınca eklenecek |

✅ **Karar:** Ücretli hizmet kullanılmayacak. Yalnızca ücretsiz kaynaklar kullanılır. Gayriresmî kaynaklar bozulabileceği için her veri kaynağı ayrı bir modülde tutulur, biri bozulursa yalnızca o modül değiştirilir. Her verinin çekildiği tarih raporda gösterilir.

## 6. Teknik yaklaşım

✅ **Kararlar:**
- **Backend:** Python
- **Arayüz:** Streamlit. Tek kullanıcı ve kişisel kullanım için en hızlı yol: tek dil, form, tablo ve grafik desteği hazır.
- **Veri saklama:** DuckDB (yerel tek dosya, analitik sorgular için hızlı)
- **Ayarlar:** eşikler, model portföyler ve strateji ön ayarları kodda değil, düzenlenebilir bir ayar dosyasında (`config/*.yaml`) tutulur
- **Yerel çalışma:** uygulama kendi bilgisayarında çalışır

### Yapay zekâ analizi: API ücreti olmadan

API, aboneliğinden ayrı ücretlendirilir. Bu nedenle konjonktür analizi uygulamanın içinden API'ye bağlanarak **yapılmaz**. Bunun yerine **Claude Code içinde** (mevcut aboneliğinle) çalışan bir proje becerisi yazılır:

```
Streamlit uygulaması                       Claude Code (abonelik)
──────────────────────                     ──────────────────────
1. Profil + strateji seçimi
2. Veri çekme, tarama, skorlama
3. Analiz paketi yazar ──────────────────► /konjonktur becerisi
   data/runs/<tarih>/paket.json              - paketi okur
                                             - web'de güncel haber ve veri araştırır
                                             - analiz yazar
4. Analizi okur ◄────────────────────────── data/runs/<tarih>/analiz.json
5. Taktik ayarı bantlar içinde uygular
6. Nihai rapor
```

- Abonelik bilgileri veya oturum anahtarları uygulamaya **konmaz**. Uygulama Claude'a hiç bağlanmaz, yalnızca dosya alışverişi yapar.
- Analiz dosyası sabit bir şemaya uymak zorundadır. Uygulama şemayı doğrular, uymayan analizi reddeder.
- Analiz kullanılamazsa uygulama yine çalışır: konjonktür ayarı yapılmadan, yalnızca stratejik dağılımla öneri üretir.
- İleride değerlendirilecek: Streamlit'teki bir düğmenin Claude Code'u komut satırından (`claude -p`) başlatması. Bunun abonelik koşullarına uygun olup olmadığı o aşamada doğrulanacak.

## 7. Aşamalar

1. **Kriterlerin netleşmesi** (bu belge) → kabul
2. ✅ **Veri katmanı:** EVDS, TEFAS ve fiyat verilerinin çekilmesi, yerelde saklanması (2026-12-22)
3. ✅ **Kural motoru:** profil → risk sınıfı → dağılım → tarama → skor → portföy (2026-12-22; ayarlar `config/rules.yaml`)
4. ✅ **Konjonktür modülü:** veri paketi, `/konjonktur` becerisi, şema doğrulama, taktik ayar (2026-12-22)
5. ✅ **Web arayüzü ve raporlama:** Streamlit; Öneri, Konjonktür, Geçmiş, Veri sayfaları (2026-12-22)
6. ✅ **İzleme:** portföy takibi, yeniden dengeleme uyarıları, öneri geçmişinin sonradan ölçülmesi (2026-12-23; Portföy ve İsabet sayfaları, `python -m investor.izleme`, eşikler `config/rules.yaml > monitoring`)

## 8. Kararlar ve açık sorular

**Verilen kararlar:**
- Profil soruları her çalışmada sorulur (3.A)
- Strateji ve faktör ağırlıkları her çalışmada seçilir (3.C)
- Arayüz Streamlit (6)
- Ücretli hizmet yok. Yapay zekâ analizi Claude Code içinde, abonelikle yapılır (5, 6)

**Hâlâ açık olanlar.** Varsayılan değerlerle başlanır, hepsi ayar dosyasından değiştirilebilir:
1. Model portföy oranları (3.B)
2. Hisse eleme eşikleri: işlem hacmi, piyasa değeri, halka açıklık (3.C)
3. Fon eleme eşikleri: fon büyüklüğü, yatırımcı sayısı (3.D)
4. Portföy kuralları: yoğunlaşma sınırları, yeniden dengeleme (3.F)
5. Taktik bant genişliği (±10 puan)
