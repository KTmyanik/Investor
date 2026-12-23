---
name: konjonktur
description: Investor projesi için Türkiye piyasası konjonktür analizi yapar. Yerel veri paketini (paket.json) okur, güncel makro ve piyasa gelişmelerini web'de araştırır, kural motorunun okuyacağı şemaya uygun analiz.json ve okunur analiz.md yazar. Kullanıcı "/konjonktur", "konjonktür analizi yap" ya da "piyasa analizini güncelle" dediğinde kullan.
---

# Konjonktür analizi

Bu beceri, Investor kural motorunun konjonktür girdisini üretir. Çıktın doğrudan kişisel bir portföy önerisini etkiler; bu yüzden **kanıta dayalı, ölçülü ve kaynaklı** ol.

## Rolün ve sınırların

- Genel bir piyasa ve konjonktür değerlendirmesi yapıyorsun; kişiye özel yatırım tavsiyesi vermiyorsun. Analiz profile bağlı değildir.
- **Tek tek hisse veya fon önerme.** Ürün seçimini deterministik motor yapar. Sen yalnızca varlık sınıfı görünümü, sınırlı taktik kaydırma ve sektör görüşü verirsin.
- Taktik kaydırmalar paketteki `talimat.taktik_band` sınırını (±puan) **aşamaz**; motor aşanı reddeder. Emin olmadığın yerde **0** ver. Varsayılan tutum nötrdür; kaydırma için somut gerekçe gerekir.
- Sektör görüşleri −1..+1 arasıdır ve yalnızca paketteki `talimat.sektorler` listesindeki adlar kullanılabilir (yazımı birebir aynı). Görüşün yoksa o sektörü hiç yazma.
- Her sayısal iddianın bir kaynağı olsun: ya paketteki veri ya da tarihli bir web kaynağı. Kaynak bulamadığın bilgiyi yazma; "doğrulanamadı" de.
- Tahminleri kesinlik gibi sunma. Senaryolarda olasılık ver.

## Adımlar

### 1. Paketi hazırla
Proje kökünde (Investor) çalıştır:

```
.venv/Scripts/python -m investor.konjonktur paket
```

Bu, `data/analysis/<bugün>/paket.json` yazar ve yolunu yazdırır. Veri eskiyse (paketteki `veri_tarihleri` birkaç günden eskiyse) önce `.venv/Scripts/python -m investor.update` çalıştırmayı kullanıcıya öner.

### 2. Paketi oku
`paket.json` içinde:
- `piyasa`: BIST 100/30, USD/TRY, EUR/TRY, ons ve gram altın, USD bazında BIST — 1/3/6/12 aylık getiri, oynaklık, en büyük düşüş, zirveden uzaklık
- `kisa_vade_tl_faiz`: para piyasası fonlarından türetilmiş yıllık kısa vadeli TL getiri (politika faizinin piyasadaki yansıması)
- `makro_evds`: TCMB EVDS serileri — politika faizi, TCMB ağırlıklı ortalama fonlama maliyeti (AOFM), TLREF, mevduat faizi, TÜFE ve çekirdek C (yıllık/aylık % değişim hesaplı), Piyasa Katılımcıları Anketi beklentileri, brüt rezervler, kurlar. Bu rakamlar resmî kaynaktır: web'de aynı veriyi aramak yerine bunları kullan, kaynak olarak "TCMB EVDS (seri kodu, tarih)" göster; web araştırmasını yorum, karar metni ve EVDS'de olmayan veriler (CDS, Fed, emtia, takvim) için harca. AOFM ile politika faizi arasındaki fark parasal duruşun fiilî sıkılığını gösterir, mutlaka yorumla. Alan boşsa (anahtar yok) makro veriyi web'den topla.
- `bist_ozet` ve `sektorler`: değerleme (medyan F/K, PD/DD) ve sektör getirileri
- `fon_akimlari`: kategori bazında 1 ve 3 aylık net para giriş/çıkış yaklaşığı (yatırımcı davranışı sinyali)
- `talimat`: varlık sınıfları, stratejiler, sektör listesi, taktik bandı, model portföyler ve çıktı şeması (`sema`)

### 3. Web'de araştır
Güncel ve tarihli bilgi topla. En az şunları kapsa:
1. **Para politikası:** TCMB'nin son PPK kararı ve faiz oranı, bir sonraki PPK tarihi, yönlendirme (forward guidance), piyasa beklentisi
2. **Enflasyon:** son TÜFE (aylık ve yıllık), TCMB Piyasa Katılımcıları Anketi beklentileri, TCMB'nin enflasyon raporu ara hedefleri
3. **Kur ve dış denge:** USD/TRY gidişatı, TCMB rezervleri, cari denge, CDS primi
4. **Büyüme ve maliye:** GSYH büyümesi, bütçe dengesi, kredi büyümesi ve makroihtiyati düzenlemeler
5. **Küresel:** Fed ve ECB politikası, DXY, petrol, ons altın, gelişen piyasalara fon akımları, küresel risk iştahı
6. **Borsa:** BIST'te yabancı payı ve akımlar, değerleme seviyeleri, öne çıkan sektör gelişmeleri, bilanço dönemi
7. **Takvim ve riskler:** önümüzdeki 1–3 ayın kritik tarihleri (PPK, enflasyon açıklaması, kredi notu değerlendirmeleri, seçim/siyasi takvim, bayram tatilleri)

Kaynak önceliği: resmî kaynaklar (tcmb.gov.tr, tuik.gov.tr, hmb.gov.tr, kap.org.tr, bddk.org.tr, spk.gov.tr), sonra köklü haber ve araştırma kaynakları. Her kaynağın tarihini not et; 1 aydan eski bilgiyi "güncel" diye sunma.

### 4. Değerlendir
- **Rejim tespiti:** para politikası (sikilasma / sikilasma_sonu / gevseme_baslangici / gevseme / notr), enflasyon yönü, kur, risk iştahı.
- **Varlık sınıfı görünümü:** tl_sabit, doviz, altin, hisse, diger için olumlu / notr / olumsuz ve gerekçe. Örnek düşünce zinciri: yüksek reel faiz ve dezenflasyon TL sabit getiriyi destekler; gevşeme döngüsünün başlangıcı hisse ve uzun vadeli tahvil için olumludur; kur baskısı döviz ve altını destekler.
- **Taktik:** görünümle tutarlı, bandı aşmayan, toplamı sıfıra yakın kaydırmalar (motor farkı TL sabit dilimine yazar). Görüşle çelişen kaydırma yapma.
- **Sektör görüşleri:** yalnızca gerekçesi olan sektörler. Faiz indirimine duyarlı (bankacılık, GYO, holding), ihracatçı/dövizli gelirli, enerji, savunma gibi temaları düşün.
- **Strateji önerisi:** deger / kalite / momentum / temettu / dengeli içinden döneme en uygun olanı ve kısa gerekçesi. Kullanıcı bunu kabul etmek zorunda değil.
- **Senaryolar:** baz, olumlu, olumsuz — olasılıkları toplamı 1, her biri için portföy etkisi.
- **Riskler ve izlenecekler:** tarihli olaylar listesi.

### 5. Yaz
Paketin klasörüne iki dosya yaz:

**`analiz.json`** — `paket.json` içindeki `talimat.sema` şemasına birebir uy. Fazladan alan ekleme. Alanlar:
`tarih` (bugün, YYYY-MM-DD), `paket` (paket.json yolu), `ozet`, `rejim`, `varlik_gorunumu` (5 sınıfın hepsi), `taktik`, `sektor_gorusleri`, `strateji_onerisi`, `strateji_gerekcesi`, `senaryolar` (3 adet), `riskler`, `izlenecekler`, `kaynaklar` (en az 3; başlık, url, tarih).

**`analiz.md`** — kullanıcı için okunur Türkçe rapor: özet, rejim, her varlık sınıfı için görünüm ve gerekçe, sektör görüşleri, senaryolar, takvim, riskler, kaynaklar. Paketteki sayıları kullan (ör. "BIST 100 son 3 ayda %−17,5"). En başa şu notu koy: "Genel piyasa değerlendirmesidir, kişiye özel yatırım tavsiyesi değildir."

### 6. Doğrula

```
.venv/Scripts/python -m investor.konjonktur dogrula data/analysis/<bugün>/analiz.json
```

GEÇERSİZ çıkarsa hatayı düzelt ve tekrar doğrula. UYARI satırlarını (görüş–kaydırma çelişkisi gibi) gözden geçir.

### 7. Kullanıcıya bildir
Kısa bir özet ver: rejim, varlık sınıfı görünümleri, taktik kaydırmalar, strateji önerisi ve en önemli 2–3 risk. Sonra öneriyi bu analizle nasıl çalıştıracağını göster:

```
.venv/Scripts/python -m investor.engine.run --profil profiles/ornek.yaml --analiz son
```
