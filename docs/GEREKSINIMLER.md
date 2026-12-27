# Investor — Gereksinimler ve Kriterler

> Durum: **v4** (2026-12-27), uygulanan değerlerle eşitlendi. ✅ kullanıcının verdiği karar · ☑ varsayılan değerle uygulandı, ayrıca onaylanmadı · ⬜ uygulanmadı, açık iş.
> Eşiklerin ve ağırlıkların asıl kaynağı `config/rules.yaml` dosyasıdır; belgeyle çelişirse o dosya geçerlidir.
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
| Yatırım vadesi | <1 yıl / 1–3 / 3–5 / 5+ | ☑ `vade`; 1 yıldan kısa vade sınıfı en fazla 2, 1–3 yıl en fazla 4 yapar |
| Kayba dayanma eşiği | Bir yılda en fazla kabul edilebilir düşüş: %5 / %10 / %20 / %30+ | ☑ `max_kayip`; %5 → en fazla sınıf 2, %10 → 3, %20 → 5 |
| Hedef | Sermayeyi koruma (reel) / dengeli büyüme / agresif büyüme / düzenli gelir | ☑ `hedef` |
| Getiri ölçütü | TÜFE + x% (reel) mi, USD bazlı mı, BIST100'ü geçmek mi? | ☑ Üç seçenek de var. Dağılımı yalnızca USD değiştirir: TL sabitten dövize 10 puan |
| Likidite ihtiyacı | Portföyün ne kadarına kısa sürede ihtiyaç olabilir? | ☑ `likidite`; asgari para piyasası payı %5 / %10 / %20; yüksek ihtiyaçta en fazla sınıf 3 |
| Faizsiz tercih | Evet ise: mevduat, faizli fon ve tahvil yerine katılma hesabı, kira sertifikası ve katılım endeksi | ☑ Hisseler BIST Katılım Tüm (XKTUM) endeksi üyeliğine göre seçilir, katılım fonları kullanılır (2026-12-27). Üyelik listesi hiç alınmamışsa sektör bazlı yaklaşık filtre devreye girer |
| Düzenli katkı | Aylık ekleme var mı? Var ise kademeli alım planı | ⬜ Uygulanmadı |
| Portföy büyüklüğü aralığı | Lot ve minimum tutarlar, çeşitlendirme derinliği için | ☑ Aralık yerine isteğe bağlı TL tutarı; lot hesabında kullanılır, hisse sayısını etkilemez |
| Hariç tutulanlar | Sektör veya şirket bazlı istisnalar | ☑ Sektör ve hisse bazında |
| Deneyim | Az / birkaç yıllık / uzun yıllar | ☑ `deneyim`; sonradan eklendi, risk puanına girer |

Profil sonunda **1–7 arası risk sınıfı** hesaplanır.

### 3.B Stratejik dağılım (model portföyler)

| Risk sınıfı | TL sabit getiri / PPF | Döviz ve eurobond | Altın | Hisse ve hisse fonu | Diğer (değişken, karma, fon sepeti) |
|---|---|---|---|---|---|
| 1 Çok muhafazakâr | 70 | 15 | 15 | 0 | 0 |
| 2 | 55 | 15 | 15 | 15 | 0 |
| 3 Muhafazakâr | 40 | 15 | 15 | 30 | 0 |
| 4 Dengeli | 30 | 10 | 15 | 40 | 5 |
| 5 | 20 | 10 | 15 | 50 | 5 |
| 6 Büyüme | 10 | 10 | 10 | 65 | 5 |
| 7 Agresif | 5 | 5 | 10 | 75 | 5 |

☑ Bu oranlar uygulanıyor (`model_portfolios`).
☑ Taktik bant: her sınıf ±10 puan (`tactical_band`).

### 3.C Hisse tarama kriterleri (BIST)

**Eleme filtreleri (geçemeyen hisse değerlendirmeye girmez):**
- ☑ Son 3 ayın ortalama günlük işlem hacmi en az 50 milyon TL
- ☑ Piyasa değeri en az 10 milyar TL (BIST100 üyeliği aranmaz)
- ☑ Fiili dolaşımdaki pay oranı en az %15
- ☑ Fiyat geçmişi en az 250 gün
- ✅ Yakın İzleme Pazarı'ndaki paylar hariç (2026-12-23, `exclude_markets`)
- ✅ Brüt takas, emir paketi ya da tek fiyat tedbiri uygulanan paylar hariç (2026-12-23, `exclude_measures`). Yalnızca açığa satış ve kredili işlem yasağı olan paylar elenmez, önerilirse raporda uyarı olur
- ☑ Son 12 ayda zarar eden şirketler hariç
- ✅ Son bilançoda özsermayesi sıfır ya da negatif olan şirketler hariç (2026-12-23, `exclude_negative_equity`)

✅ **Karar:** Faktör ağırlıkları sabit değildir; **her çalışmada strateji seçilir**. Hazır ön ayarlardan biri seçilir ya da ağırlıklar elle girilir. Konjonktür analizi, döneme uygun gördüğü stratejiyi gerekçesiyle önerir, ama son seçim kullanıcınındır.

**Strateji ön ayarları (ağırlık %)** ☑ `strategies`:

| Strateji | Değerleme | Kârlılık | Bilanço | Büyüme | Momentum | Temettü | Konjonktür uyumu |
|---|---|---|---|---|---|---|---|
| Değer | 35 | 15 | 15 | 5 | 5 | 15 | 10 |
| Kalite | 10 | 30 | 25 | 15 | 5 | 5 | 10 |
| Momentum | 10 | 10 | 10 | 15 | 40 | 0 | 15 |
| Temettü / gelir | 15 | 15 | 20 | 0 | 5 | 35 | 10 |
| Dengeli | 20 | 20 | 15 | 10 | 15 | 10 | 10 |

**Skor bileşenleri:**

Ağırlıklar yukarıdaki strateji tablosundan gelir. Her ölçüt, elemeyi geçen hisseler arasında yüzdelik sıraya çevrilir.

| Faktör | Uygulanan ölçütler ☑ | Uygulanmayan ⬜ |
|---|---|---|
| Değerleme | F/K, PD/DD, FD/FAVÖK; sektör medyanına göre. PD/DD'nin kendi son 2 yıldaki ara dönem medyanına oranı | – |
| Kârlılık | Özsermaye kârlılığı, FAVÖK marjı, marj trendi (yılbaşından bugüne, geçen yılın aynı dönemine göre) | Reel özsermaye kârlılığı |
| Bilanço sağlamlığı | Net borç / FAVÖK, net döviz pozisyonu / özsermaye, cari oran; finansallarda özkaynak / aktif | – |
| Büyüme | Reel satış ve kâr büyümesi | – |
| Momentum | 6 aylık getiri ve son ay hariç 12 aylık getiri | 3 aylık getiri |
| Temettü | Temettü verimi, temettü sürekliliği (son 5 yılın kaçında ödendi; en az 3 yıllık veri gerekir) | – |
| Konjonktür uyumu | Konjonktür analizindeki sektör görüşü; analiz yoksa nötr | – |

✅ Yeni ölçütler (geçmişine göre PD/DD, marj trendi, reel büyüme, temettü sürekliliği) mevcut faktörlerin ortalamasına girer; strateji ağırlıkları değişmedi (2026-12-27).

✅ Fiyat geçmişinde günlük sınırı aşan ve İş Yatırım serisiyle de düzelmeyen sıçrama olan hisse elenmez; momentum puanı nötr (50) sayılır ve önerilirse raporda uyarı olur (2026-12-27).

> Not: 2023'ten itibaren şirketlerin çoğu enflasyon muhasebesi (TMS 29) uyguluyor ve İş Yatırım geçmiş dönemi son raporun parasıyla veriyor; bu şirketlerde büyüme zaten reeldir. Bankalar ve yabancı para esaslı şirketler (THYAO, EREGL vb.) nominal rapor verir; büyümeleri TÜFE'yle reele çevrilir. Ayrım, dönem başı nakdin yeniden yazılıp yazılmadığına bakılarak veriden yapılır ve yaklaşıktır.

### 3.D Fon ve ETF kriterleri (TEFAS, BIST'te işlem gören fonlar)

- ☑ Fon türü dilime uygun olmalı; serbest fonlar, genel yatırımcıya kapalı fonlar ve yurt dışı varlık payı %25'i aşan fonlar hariç
- ☑ Fon büyüklüğü en az 500 milyon TL, yatırımcı sayısı en az 1.000 (BYF'lere yatırımcı sınırı uygulanmaz), geçmiş en az 365 gün
- ☑ 1 yıllık getiri (ağırlık 30). ⬜ 3 ve 5 yıllık getiri, enflasyona ve kıyas ölçütüne göre getiri; fon geçmişi Kasım 2025'ten başlıyor
- ☑ 1 yıllık Sharpe (30) ve en büyük düşüş (20). ⬜ Sortino
- ☑ Yönetim ücreti fon fiyatına günlük yansıdığı için getiride zaten vardır. ⬜ Toplam gider oranı ayrıca gösterilmiyor
- ✅ Fonlar stopaj sonrası getiriyle puanlanır: bireysel yatırımcı için %17,5, hisse senedi yoğun fonlarda %0 (`fund_tax`, 2026-12-27)
- ✅ TEFAS'ta işlem görmeyen ya da alıma kapalı fonlar hariç (`exclude_closed`, 2026-12-27)
- ✅ Alış ve satış valörü yalnızca gösterilir, fon seçimini etkilemez (2026-12-27)
- ☑ Getiri tutarlılığı: 3 ve 6 aylık getiri sıralamalarının ortalaması (20). ⬜ Yönetici istikrarı

### 3.E Sabit getiri ve diğer ürünler

☑ Bu dilimler yalnızca TEFAS fonları ve BYF'lerle karşılanıyor. ⬜ Mevduat, tahvil/bono, eurobond ve kira sertifikası doğrudan önerilmiyor. Aşağıdaki liste ilk kapsamdır.

- TL: mevduat (net getiri), para piyasası fonları, DİBS (sabit, TÜFE'ye endeksli, değişken), özel sektör tahvili ve bonosu, kira sertifikası, repo
- Döviz: döviz mevduat, Türk eurobondları (Hazine ve şirket), eurobond fonları
- Altın: fiziki, banka hesabı, altın fonları ve ETF'ler, altın sertifikası
- Kriterler: reel faiz (beklenen enflasyona göre), vade uyumu, kredi riski ve notu, likidite, vergi

### 3.F Portföy kuralları

| Kural | Öneri | Karar |
|---|---|---|
| Tek hisse azami ağırlığı | %10 | ☑ %10 |
| Tek sektör azami ağırlığı | %25 | ☑ %30; portföyün tamamına değil, doğrudan hisse dilimine uygulanır |
| Tek fon azami ağırlığı | %20 | ☑ %20; yeterli aday yoksa uyarıyla aşılabilir |
| Asgari hisse sayısı (hisse dilimi varsa) | 8 | ☑ 8, en fazla 15; hisse diliminin %70'i doğrudan hisse, %30'u fon. Dilim %10'dan küçükse yalnızca fon |
| Nakit / likidite tamponu | %5 | ☑ Likidite cevabına göre %5 / %10 / %20, para piyasası fonunda |
| Yeniden dengeleme eşiği | Hedeften ±5 puan sapma veya 3 ayda bir | ☑ `monitoring` |
| Gözden geçirme tetikleyicileri | Bir hissede %20 düşüş, bilanço dönemi, kritik KAP bildirimi | ☑ %20 düşüş, elemeden çıkma, yeni finansal rapor, rapor için son tarihe 30 gün kalması ve önemli KAP bildirimleri (`monitoring`) |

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
| Pazar ve tedbirler | KAP Pazarlar sayfası ve bildirim sorgusu | Resmî ama belgesiz. Tedbirler Borsa İstanbul'un VBTS duyuru metninden okunur; sorgu en fazla 2.000 kayıt döndürür |
| Şirket bildirimleri ve bilanço takvimi | KAP bildirim ve beklenen bildirim sorguları | Resmî ama belgesiz. Takvim hisse kodu vermez, şirket unvanıyla eşleştirilir |
| Finansal tablolar | İş Yatırım MaliTablo | Her istekte 4 dönem; bankalar UFRS formatında |
| Hisse, endeks, kur fiyatları | Yahoo Finance (yfinance) | Gecikmeli, gayriresmî |
| Haber ve gündem | `/konjonktur` becerisinin web araması | Kaynak gösterimi zorunlu |
| Mevduat ve tahvil getirileri | TCMB EVDS | ☑ TL mevduat faizi (3 aya kadar) çekiliyor. ⬜ Tahvil getirileri eklenmedi |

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
   data/analysis/<tarih>/paket.json          - paketi okur
                                             - web'de güncel haber ve veri araştırır
                                             - analiz yazar
4. Analizi okur ◄────────────────────────── data/analysis/<tarih>/analiz.json
5. Taktik ayarı bantlar içinde uygular
6. Nihai rapor
```

- Abonelik bilgileri veya oturum anahtarları uygulamaya **konmaz**. Uygulama Claude'a hiç bağlanmaz, yalnızca dosya alışverişi yapar.
- Analiz dosyası sabit bir şemaya uymak zorundadır. Uygulama şemayı doğrular, uymayan analizi reddeder.
- Analiz kullanılamazsa uygulama yine çalışır: konjonktür ayarı yapılmadan, yalnızca stratejik dağılımla öneri üretir.
- İleride değerlendirilecek: Streamlit'teki bir düğmenin Claude Code'u komut satırından (`claude -p`) başlatması. Bunun abonelik koşullarına uygun olup olmadığı o aşamada doğrulanacak.

## 7. Aşamalar

1. ✅ **Kriterlerin netleşmesi** (bu belge); varsayılan değerlerle uygulandı, ☑ maddeler istendiğinde değiştirilebilir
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
- Negatif özsermayeli şirketler elenir (3.C, 2026-12-23)
- Yakın İzleme Pazarı ile brüt takas ve daha ağır tedbirli paylar elenir (3.C, 2026-12-23)
- Bilanço dönemi ve KAP bildirimleri izlenir (3.F, 2026-12-23)
- Düzenli katkı ve kademeli alım planı şimdilik yapılmayacak (3.A, 2026-12-23)
- Faizsiz tercih BIST Katılım Tüm üyeliğine bağlandı (3.A, 2026-12-27)
- Ek hisse ölçütleri mevcut faktörlere katıldı; açıklanamayan fiyat sıçramasında momentum nötr (3.C, 2026-12-27)
- Fonlar stopaj sonrası getiriyle puanlanır, valör yalnızca gösterilir (3.D, 2026-12-27)

**Varsayılanla çalışan, istenirse değiştirilecek değerler** (`config/rules.yaml`):
1. Model portföy oranları (3.B) ve taktik bant (±10 puan)
2. Hisse eleme eşikleri: işlem hacmi, piyasa değeri, halka açıklık (3.C)
3. Fon eleme eşikleri: fon büyüklüğü, yatırımcı sayısı (3.D)
4. Portföy kuralları: yoğunlaşma sınırları, yeniden dengeleme (3.F)

**Uygulanmamış işler:**
1. Düzenli katkı sorusu ve kademeli alım planı (3.A); ertelendi
2. Reel özsermaye kârlılığı ve 3 aylık getiri ölçütleri (3.C)
3. Fonların toplam gider oranı, Sortino ve 3–5 yıllık getirisi (3.D)
