# Yol 2: Web of Science / Scopus veri tabanından atıf listesi (kampüs ağında yapılacak)

Kılavuz karşılığı: **"Web of Science ve Scopus veri tabanlarından atıfların gösterilmesi"** (s.9–13).
Yol 1'in (Google Scholar'dan atıf + Master Journal List'ten dergi dizini) alternatifidir. Atıf alan **her yayın için tek
ekran görüntüsü**, yani filtrelenmiş atıf listesi üretir; atıf yapan her makale için ayrı belge gerekmez.

## 1. İki farklı Clarivate sitesi var (karıştırılmamalı)

| Site | Adres | Ne işe yarar | Erişim |
|---|---|---|---|
| **Master Journal List (MJL)**: Yol 1'de kullanılan | https://mjl.clarivate.com | Derginin hangi dizinde olduğu (SCIE/SSCI/AHCI/ESCI) | Herkese açık, ORCID ile giriş yeterli |
| **Web of Science Core Collection**: Yol 2 | https://www.webofscience.com/wos/woscc/basic-search | Bir yayına **kimlerin atıf yaptığı** ("Citations" listesi, filtreler) | **Kurum aboneliği (IP tabanlı)**: kampüs ağı ya da MAKÜ VPN |
| Clarivate giriş sayfası | https://access.clarivate.com/login?app=wos | WoS'a ORCID (iD düğmesi) ile giriş | ORCID kimliği doğrular, aboneliği VERMEZ |
| **Scopus**: Yol 2 | https://www.scopus.com | Scopus "Cited by" atıf listesi | Kurum girişi: e-posta → **kimlik.mehmetakif.edu.tr** (kurumsal e-posta şifresi) |

**Kampüs dışında WoS'ta görülen durum (2026-10-18):** ORCID ile giriş başarılı, ama Clarivate şunu söylüyor:
*"Your roaming access to the Web of Science has expired. You are in a free session… renew your roaming access by
signing in to Web of Science at your institution."* Bu yüzden **bir kez kampüs ağından ya da VPN'den** giriş yapılmalı; bu,
roaming erişimini birkaç ay yeniler.

## 2. Mevcut durum

| Parça | Durum | Dosya |
|---|---|---|
| Scopus kurum girişi | ✔ Çalışıyor (kullanıcı şifreyi gömülü tarayıcıda girdi; bilgi paylaşım onayı da geçildi) | `backend/app/services/dbsession/institution.py` |
| Scopus atıf listesi | ✔ **Gerçek hesapla test edildi**: 2026 yılı, Article in Press, bildiri ve kendine atıflar hariç. Örnek: "A methodology for nuclei segmentation…" → 7 atıf | `backend/app/services/dbsession/scopus.py` (`citing_report`) |
| WoS ORCID girişi | ✔ Giriş var, erişim **sınırlı** (kampüs dışı) | `backend/app/services/dbsession/orcid.py` |
| WoS atıf listesi | ✘ **Yazıldı, test EDİLEMEDİ** (abonelik yok). Seçiciler gerçek sayfaya göre düzeltilecek | `backend/app/services/dbsession/wos.py` (`citing_report`) |
| Erişim kapısı | Yol 2 adımları `require_citation_access()` ister (yalnızca `access=full` WoS/Scopus) | `backend/app/services/dbsession/browser.py` |

Kılavuzun WoS filtreleri (s.10–11), `wos.citing_report` içinde sırayla:
1. Document Types → **Early Access → Exclude**
2. Document Types → **Proceedings Paper → Exclude** (bildiri içindeki atıflar kabul edilmez)
3. Researcher Profiles → **"Atlan, Furkan" → Exclude** (kendine atıf)
4. Web of Science Index → **dizin (ör. Science Citation Index Expanded) → Refine**
5. Publication Years → **veri yılı (ör. 2026) → Refine**
6. Görüntüde sayfa başındaki `Refined By: … NOT Document Types: Early Access … NOT Researcher Profiles …` satırı ve URL görünmeli.

## 3. Okulda yapılacaklar (sıra)

1. Bilgisayarı **MAKÜ kampüs ağına** ya da **MAKÜ VPN'ine** bağlayın.
2. Docker Desktop'ı açın; proje klasöründe `docker compose up -d` çalıştırın.
3. Claude Code'u açın ve **aşağıdaki prompt'u** yapıştırın.

## 4. Hazır prompt (kopyalayıp yapıştırın)

```text
Okuldayım, bilgisayarım MAKÜ kampüs ağına/VPN'ine bağlı ve Docker servisleri açık.
YOL2_WOS_SCOPUS_ATIF.md dosyasını ve GOREV_DAGILIMI.md'deki 3.4 bölümünü oku; Yol 2'yi (WoS/Scopus veri
tabanından atıf listesi, kılavuz s.9-13) tamamla:

1. Paylaşımlı tarayıcıda WoS oturumunu yenile (gerekirse orcid.py ile ORCID girişi; kimlik bilgilerim
   sifreler.md'de, dosyayı repoya ekleme, içeriğini hiçbir çıktıya yazma). browser.check_login('wos')
   ile erişimin access=full olduğunu doğrula. Hâlâ "limited" ise dur ve bana söyle.
2. wos.citing_report'u benim yayınlarımla test et (ORCID 0000-0003-1602-1941; Scopus'ta 7 atıf bulunan
   "A methodology for nuclei segmentation in H&E images using EfficientNetB7 guided U-Net and multiple data
   augmentation strategies" ve "The effect of noise removal filters on classifying different types of
   medical images"), veri yılı 2026. Kılavuzdaki 5 filtreyi sırayla uygula; seçiciler (RECORD_TITLE,
   CITING_LINK, _facet) gerçek sayfayla uyuşmuyorsa adaptif yöntemle (adaptive.py: metinle bulma) düzelt.
   Ekran görüntüsünde "Refined By" satırı ve filtreler işaretli olsun, URL damgalı olsun (kılavuz s.11).
3. Scopus atıf listesini de aynı iki yayın için tekrar üret (oturum düşmüşse kurum girişini gömülü
   tarayıcıda benim yapmamı iste, şifremi isteme).
4. Her yayın için kılavuzdaki Yol 2 belgesini üret: "başvuru sahibinin atıf alan çalışmasının ilk sayfası" +
   filtreli atıf listesi görüntüsü -> tek PDF (rules.database_citation_plan, pdf/assemble.merge_pdfs).
   PDF'in ilk sayfasını Unpaywall/OpenAlex açık erişim bağlantısından al; yoksa bana söyle.
5. Kampüs ağındayken bir kez girilen WoS roaming erişiminin evden de çalıştığını sonradan test edebilmem
   için durumu (access, tarih) dokümana yaz. Testleri ve lint'i çalıştır, GOREV_DAGILIMI.md'yi güncelle,
   sonuçları özetle. Commit etme, önce bana göster.
```

## 5. Kabul ölçütleri

- `browser.check_login('wos')` → `logged_in=True, access="full"`.
- Her test yayını için: WoS ve Scopus filtreli atıf listesi PNG'si (filtreler işaretli, URL + tarih damgalı) ve kılavuz s.11/s.13 görünümüne denk.
- Yayının ilk sayfası + atıf listesi tek PDF.
- Atıf sayıları Scopus'ta elle görülen sayılarla aynı (kendine atıflar ve bildiriler hariç).

## 6. Güvenlik notları

- `sifreler.md` git'e gitmez (`.gitignore`). Kurumsal e-posta şifresi hiçbir dosyaya yazılmamalı; kurum girişi
  gömülü tarayıcıda (http://localhost:6080/vnc.html) kullanıcı tarafından yapılır.
- Gömülü tarayıcı ortak bir oturumdur: webmail gibi kişisel sekmeleri iş bitince kapatın.
