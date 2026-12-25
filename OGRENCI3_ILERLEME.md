# Öğrenci 3 — İlerleme Notları

Dal: `ogrenci3/gercek-veri-duzeltmeleri` · Son güncelleme: 26.12.2026 · Görev tanımı: `GOREV_DAGILIMI.md` bölüm 8

Durum: ✅ tamam ve denendi · 🟡 kod hazır, bir kısmı denenemedi · ⛔ kurum girişi bekliyor

## 1. Öğrenci 3 görevleri

| Madde | Durum | Dosya | Nasıl denendi |
|---|---|---|---|
| 0 Ortam | ✅ | – | Smoke test 10/10 |
| 1 Test PDF'leri | ✅ | `backend/tests/fixtures/pdf/` | 6 açık erişimli makale (kırpılmış; lisanslar `KAYNAKLAR.txt`) + kurgusal Türkçe dergi makalesi + onun taranmış hâli |
| 2 PDF indirme | 🟡 | `services/pdf/fetch.py` | PLOS, Copernicus, DergiPark'tan canlı indirildi. Kurum oturumuyla indirme denenmedi (giriş gerekir) |
| 3 OCR | ✅ | `services/pdf/ocr.py` | 2 sayfalık Türkçe tarama 7 sn; OCR sonrası kaynakça girdisi bulunuyor |
| 4 İlk sayfa | ✅ | `services/pdf/highlight.py` | 12 gerçek makalede yıl ve yazar 12/12 |
| 5 Kaynakçada atıf | 🟡 | `services/pdf/references.py` | 9 makale, 439/439 girdi doğru (Crossref listesiyle). GROBID yolu yalnızca örnek yanıtla test edildi, canlı servisle denenmedi |
| 6 Atıf PDF'i | ✅ | `references.process_citation` | Gerçek PLOS makalesiyle uçtan uca |
| 7 Dergi sitesi | 🟡 | `journal/site.py`, `journal_evidence/{journal_site,countries,book,dergipark}.py` | Aşağıda |
| 8 Birleştirme, ZIP | ✅ | `services/pdf/assemble.py` | Bir makale + bir atıf kaydı uçtan uca |
| 9 Testler | ✅ | `tests/test_pdf_*.py`, `tests/test_journal_site.py` | Tüm paket geçiyor, `ruff` temiz |

### Dergi sitesi ölçümleri (madde 7)
- **Yabancı kurul üyesi:** 16 DergiPark dergisinin (15 farklı dergi, biri iki dilde) ülkesi yazan 685 üyesinde 685 doğru
  (109 yabancı). Ülkesi yazmayan 2 yabancı üye de kurum adından doğru bulundu. Kurallar bu sayfalara bakılarak
  düzeltildi; yeni dergilerde oran daha düşük olabilir.
- **Kanıt görüntüleri:** GUJS (DergiPark) ve IJEETC (kendi sitesi) için kuruluş yılı, kurul ve ikisinin birleşimi üretildi.
  ACP ve IJRER'de kurul bulundu; ACP'de kuruluş yılı, IJRER'de dizin sayfası bulunamadı.
- **PLOS ONE:** hiçbir sayfa otomatik bulunamadı; program bunu söyler, kullanıcı gömülü tarayıcıda tamamlar.
- **Kitap:** Taylor & Francis (ISBN'li) ve IntechOpen (ISBN sayfada yok, not düşülür) çalıştı. Springer bu ağa HTTP 503
  döndürdü, Wiley insan doğrulaması istedi, Open Library'ye bu ağdan bağlanılamadı: bu durumlarda elle eklenir.

## 2. Yol boyunca bulunup düzeltilen hatalar
- DergiPark araması ilk sonucu, dergi adına bakmadan kabul ediyordu: **yanlış derginin kanıtı** alınabiliyordu. Artık
  ISSN ya da ad tutmazsa kullanılmıyor.
- `requirements.txt`: `ocrmypdf` ile yeni `pikepdf` (10+) uyumsuz, OCR çöküyordu → `pikepdf==9.4.2` sabitlendi.
- Makale başlığındaki "since 1978" derginin kuruluş yılı sanılıyordu.
- Yayıncının hata sayfası (HTTP 503) kanıt diye çekilebiliyordu.
- İçeriği görünen sayfadaki görünmez reCAPTCHA, "doğrulama gerekli" sanılıyordu. Gerçek doğrulama yine geçilmez.
- Ortak dosyalarda küçük değişiklik (Öğrenci 2 incelesin): `adaptive.find_link` gizli menüleri de okur;
  `collector.guide_requirements` dergi sitesindeki dizin listesini de sayar.

## 3. Öğrenci 2'den devredilenler (`OGRENCI2_ILERLEME.md` bölüm 5)

| İş | Durum |
|---|---|
| 1 İmajı yenileme (kombu) | ✅ Dockerfile'dan sıfırdan derlendi; `kombu==5.4.2`, `pikepdf==9.4.2`, `pip check` temiz, 239 test yeni imajda geçiyor, worker çalışıyor |
| 2 WoS/Scopus kurum girişi | ⛔ Girişi akademisyen hocamız kendisi yapmalı |
| 3 `try_scopus.py`, 4 `try_wos.py` | ⛔ Giriş bekliyor. Girişsiz çalıştırıldı: ikisi de "OTURUM GEREKLİ" diyor, yanlış onay vermiyor |
| 5 `DATABASES` kalıpları, 6 rapor testleri | ⛔ Gerçek sayfa görülmeden değiştirilmedi |
| 7 Sonuçları yazma | Orijinal .md dosyalarına dokunulmadığı için buraya yazıldı |

## 4. Sonraki yapılacaklar
1. Hoca giriş yapınca: `docker compose up -d --build` → arayüz 4. adımda WoS ve Scopus girişi → `try_scopus.py`, `try_wos.py`
   (komutlar `OGRENCI2_ILERLEME.md` bölüm 5). Görüntüleri kılavuz s.11 ve s.13 ile karşılaştırın.
2. Aynı oturumla abonelik gerektiren bir makalede `download_pdf` denenmeli.
3. PR açılıp Öğrenci 2'ye inceletilmeli.

## 5. Öğrenci 4 için kullanım

```python
pdf = ensure_text_layer(download_pdf(work.pdf_url, hedef))     # PdfUnavailableError -> "PDF'i elle yükleyin"
capture_pdf_evidence(item, pdf, klasor, year=..., author_name=...)   # hocanın makalesinin ilk sayfası
capture_pdf_evidence(item, pdf, klasor, cited=atif_alan_yayin)       # kaynakça sayfası (ReferenceNotFoundError)
capture_journal_evidence(item, klasor, journal=..., data_year=...)   # kuruluş yılı / yayın kurulu
capture_journal_evidence(item, klasor, work=atif_yapan_kitap)        # uluslararası kitap
build_record_pdf(plan, record_path(data_dir, scholar_id, yil, sira, yayin, atif_alan))   # MissingEvidenceError
build_zip(output_dir(data_dir, scholar_id, yil))
```

- Fonksiyonlar `item.file_path`, `item.done`, `item.note` alanlarını doldurur. `note` doluysa arayüzde gösterin.
- `GuidedStepRequired`: otomatik alınamadı, kullanıcı gömülü tarayıcıda tamamlar.
- Dergi taraması ilk seferde 40 sn civarı sürer, sonra 30 gün Redis'ten gelir. Celery işinde çalıştırın.
- INDEX_SCREENSHOT ve DATABASE_CITATION_REPORT için `index.resolver.capture_evidence` (Öğrenci 2).

## 6. Gerçek veriyle ilk uçtan uca deneme (26.12.2026)

Ayar: `SCHOLAR_PROVIDER=serpapi`, `REQUIRE_DB_LOGIN=false` (WoS/Scopus girişi yok). `mock` modunda kim aranırsa aransın kurgusal
"Ahmet Yılmaz" gelir. `playwright` modunda Google Scholar robot doğrulaması istedi (geçilmeye çalışılmadı).

| Deneme | Sonuç |
|---|---|
| 2025 yayın taraması (bir akademisyen) | 7 kayıt, 3'ü uygun dergi makalesi (SCIE, ESCI, diğer uluslararası) |
| Makale belgeleri | 3/3 tamam (düzeltmelerden önce 1/3) |
| Atıf belgeleri (tek yayın, 2 atıf) | 1 tamam; 1'inde yayıncı (Springer) PDF'i vermedi, elle yükleme isteniyor |

Düzeltilen hatalar:
- TR Dizin'in kısaltarak yazdığı adres (`.../pub/oku...`) gerçek adres sanılıyordu
- Menüsü tıklamayla çalışan dergi siteleri (İÜ Yayınevi) ve kapalı kurul listeleri görülmüyordu
- PDF adresi bilinmiyorsa ya da çalışmıyorsa artık DOI sayfası da deneniyor
- Arşivi sayfalara bölünmüş ya da 1. cildi sitede olmayan dergide en eski sayı 5 yıl kanıtı oluyor
- MDPI çerez bandı kanıtı kapatıyordu; "New Mexico" yabancı ülke (Meksika) sanılıyordu

Denenmeyenler: bir hocanın tüm atıflarının taranması (SerpAPI kotası harcar), WoS/Scopus atıf listeleri, abonelikli PDF'ler.

## 7. Bu dalda eklenenler (`ogrenci3/gercek-veri-duzeltmeleri`)

| Dosya | Eklenen / değişen |
|---|---|
| `journal_evidence/adaptive.py` | `full_url` (kısaltılmış adresi eler), `click_menu` (tıklamayla çalışan menü), `expand_panels` (kapalı listeleri açar), yeni çerez bandı seçicileri |
| `journal_evidence/journal_site.py` | Menüye tıklayarak sayfa bulma, `last_archive_page` (arşivin son sayfası), `oldest_issue` (en eski sayıyla 5 yıl kanıtı), Türkçe "Yayın Kurulu" işaretleme |
| `journal_evidence/countries.py` | "New Mexico" artık yabancı ülke sayılmıyor |
| `journal_evidence/dergipark.py`, `trdizin.py`, `journal/site.py` | Kısaltılmış dergi adresi kullanılmıyor |
| `pipeline/evidence.py` (Öğrenci 4'ün dosyası) | PDF adresi yoksa ya da çalışmıyorsa DOI sayfasından indirme |
| `tests/test_journal_site.py` | 4 yeni test; tüm paket: 274 geçti, 4 atlandı |
| `AKADEMISYEN_DENEME_TALIMATI.md` (yeni) | Hocayla denemede `.env` değişiklikleri, giriş adımları, kontrol listesi |

Sıradaki iş: `AKADEMISYEN_DENEME_TALIMATI.md` ile hocanın girişiyle WoS/Scopus denemesi.
