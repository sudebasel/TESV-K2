# Öğrenci 2 — İlerleme Notları

Dal: `ogrenci2/dizin-ve-oturum` · Son güncelleme: 24.12.2026 · Görev tanımı: `GOREV_DAGILIMI.md` bölüm 8 (Öğrenci 2)

Durum işaretleri: ✅ tamam ve doğrulandı · 🟡 kod hazır, gerçek hesapla doğrulama bekliyor

## 1. Özet

| Madde | Görev | Durum |
|---|---|---|
| 0 | Ortak kurulum | ✅ smoke test 10/10 OK |
| 1 | Kurum erişimi | 🟡 WoS kurum girişi eklendi; MAKÜ giriş formuna kadar canlı doğrulandı, şifreli giriş denenmedi |
| 2 | Scopus atıf raporu | 🟡 sayfalama, 0 atıf ve okunamayan sayfa eklendi; taklit sayfalarla test edildi |
| 3 | WoS atıf raporu | 🟡 filtreler "Refined By" satırından doğrulanıyor; taklit sayfalarla test edildi |
| 4 | Yönlendirmeli yol + OCR | ✅ `/capture` yanıtında `check` alanı |
| 5 | Oturum sağlığı | ✅ geçici sekmede canlı yoklama; çerezler tarayıcı yeniden başlayınca korunuyor (test çereziyle) |
| 6 | Dergi matrisi | ✅ 25 dergi, 25 OK (bölüm 4) |
| 7 | Scopus kapsam / discontinued | ✅ |
| 8 | TR Dizin | ✅ |
| 9 | `resolve_indexes` + `capture_evidence` | ✅ |
| 10 | Testler | ✅ 151 test geçiyor (66'sı Öğrenci 1'in), lint temiz |

## 2. Öğrenci 1'in Öğrenci 2'yi beklediği için yarım kalan işleri

- ✅ **Gerçek modda uçlar çöküyordu:** `resolve_indexes` yazılmamıştı; artık çalışıyor.
- ✅ **Basım yılı kuralı (madde 5):** yıl filtresi zenginleştirmeden önce uygulanıyordu; 2025'te online, 2026'da basılan makale
  kayboluyordu. `routes_authors.py` artık `enrich_publications_for_year` kullanıyor.
- ✅ **Gereksiz dergi taraması:** bildiri, kendine atıf, erken görünüm gibi zaten elenen atıfların dergisi taranmıyor;
  aynı dergi bir istekte bir kez taranıyor.
- Öğrenci 1'in diğer maddeleri kodda mevcut ve testleri geçiyor. Canlı Google Scholar araması bu çalışmada denenmedi.

## 3. Yapılan işlemler

1. Önceki depodaki Öğrenci 2 çalışması bu depoya taşındı ve denetlendi.
2. **TR Dizin:** dergi birebir ISSN ile seçiliyor (Türkçe/İngilizce ad farkı sorun olmuyor). Veri yılının rozeti yeşilse dizin
   sayılıyor; griyse "kontrol gerekli" deniyor.
3. **Scopus:** kesintili kapsam okunuyor; yıl kapsam dışındaysa Scopus sayılmıyor. "Discontinued" dergide yıl belirleyici.
4. **Birleştirme:** DergiPark'taki beyan, Scopus / TR Dizin'in kendi sonucunu ezmiyor.
5. **Önbellek:** dergi + veri yılı bazında 30 gün; hata ya da CAPTCHA olan eksik tarama önbelleğe yazılmıyor.
6. **Kanıt görüntüsü:** taramadaki işaretli görüntü kılavuz etiketiyle kullanılıyor; boş arama sayfası kanıt sayılmıyor.
   MJL adresten ISSN'i sildiği için dergilerin görüntüleri karışabiliyordu; düzeltildi.
7. **WoS raporu:** ilk filtreden sonra yanlış öğeye tıklanıp bildiri filtresi atlanıyordu; düzeltildi.
8. **Kurum girişi:** WoS için Clarivate → YETKİM → MAKÜ. Şifre yalnızca kullanıcının kendi kurumunun sunucusuna yazılır, saklanmaz.
   Arayüzdeki kurum formuna "Web of Science" seçeneği eklendi.
9. **Worker:** `kombu` 5.7 yüzünden hiç açılmıyordu; `requirements.txt`'te `kombu==5.4.2` sabitlendi, açıldığı doğrulandı.

Orijinal `.md` dosyalarında, `schemas.py`, `rules.py` ve `years.py` dosyalarında değişiklik yapılmadı.

## 4. Dergi matrisi (canlı, veri yılı 2026; kaynaklar: MJL, Scopus, TR Dizin)

| # | Dergi | ISSN | Beklenen | Bulunan dizinler | Kanıt | Durum |
|---|---|---|---|---|---|---|
| 1 | Energy Conversion and Management | 0196-8904 | SCIE | SCIE, SCOPUS | 3 | OK |
| 2 | Turkish Journal of Chemistry | 1300-0527 | SCIE | SCIE, SCOPUS | 4 | OK |
| 3 | Journal of the Turkish Chemical Society, Section A: Chemistry | 2149-0120 | SCOPUS / TR_DIZIN | SCOPUS | 4 | OK |
| 4 | Journal of Business Research | 0148-2963 | SSCI | SSCI, SCOPUS | 3 | OK |
| 5 | Journal of Aesthetics and Art Criticism | 0021-8529 | AHCI | AHCI, SCOPUS | 3 | OK |
| 6 | Nature | 0028-0836 | SCIE | SCIE, SCOPUS | 3 | OK |
| 7 | Science | 0036-8075 | SCIE | SCIE, SCOPUS | 3 | OK |
| 8 | Cell | 0092-8674 | SCIE | SCIE, SCOPUS | 3 | OK |
| 9 | The Lancet | 0140-6736 | SCIE | SCIE, SCOPUS | 3 | OK |
| 10 | Journal of Marketing | 0022-2429 | SSCI | SSCI, SCOPUS | 3 | OK |
| 11 | Academy of Management Journal | 0001-4273 | SSCI | SSCI, SCOPUS | 3 | OK |
| 12 | American Historical Review | 0002-8762 | AHCI | SSCI, AHCI, SCOPUS | 3 | OK |
| 13 | Modern Language Quarterly | 0026-7929 | AHCI | AHCI, SCOPUS | 3 | OK |
| 14 | Turkish Journal of Analytical Chemistry | 2687-6698 | TR_DIZIN | TR_DIZIN | 3 | OK |
| 15 | Journal of Personality and Social Psychology | 0022-3514 | SSCI | SSCI, SCOPUS | 3 | OK |
| 16 | Psychological Science | 1467-9280 | SSCI | SSCI, SCOPUS | 3 | OK |
| 17 | Journal of Atmospheric and Solar-Terrestrial Physics | 1364-6826 | SCIE | SCIE, SCOPUS | 3 | OK |
| 18 | Information Processing & Management | 0306-4573 | SCIE / SSCI | SCIE, SSCI, SCOPUS | 3 | OK |
| 19 | New England Journal of Medicine | 0028-4793 | SCIE | SCIE, SCOPUS | 3 | OK |
| 20 | Archive for History of Exact Sciences | 0003-9519 | AHCI / SCIE | SCIE, AHCI, SCOPUS | 3 | OK |
| 21 | Turkish Journal of Pharmaceutical Sciences | 1304-530X | ESCI | ESCI, SCOPUS | 4 | OK |
| 22 | Procedia Computer Science | 1877-0509 | yalnız SCOPUS | SCOPUS | 3 | OK |
| 23 | Journal of the Institute of Science and Technology | 2536-4618 | TR_DIZIN | SCOPUS, TR_DIZIN | 4 | OK |
| 24 | International Journal of Recent Technology and Engineering | 2277-3878 | hiçbiri | - | 3 | OK |
| 25 | International Journal of Advanced Research in Computer Science and Software Engineering | 2277-128X | hiçbiri | - | 2 | OK |

3 numaralı dergide 2026 TR Dizin rozeti gri olduğu için TR Dizin sayılmadı.

## 5. Sonraki yapılacaklar

**Öğrenci 3'e devredilen işler** (Öğrenci 2'den kalanlar; Öğrenci 3 kendi görevlerini bitirdikten sonra yapar).
Kurum hesabı gerekir: girişi akademisyen hocamız kendisi yapar; şifre kimseyle paylaşılmaz, dosyaya ya da repoya yazılmaz.

1. İmajı yenileyin (kombu için): `docker compose up -d --build`
2. Arayüzde 4. adımda WoS ve Scopus'a kurum girişi yapın; ikisinde de "Erişim doğrulandı." görünmeli.
3. `docker compose exec backend python scripts/try_scopus.py --doi <DOI> --author "<Ad Soyad>" --year 2026`
   — 0 atıflı, bildiri atıflı, kendine atıflı ve 10'dan fazla atıflı yayınlarla; ayrıca kılavuz s.13 örneğiyle.
4. `docker compose exec backend python scripts/try_wos.py --doi <DOI> --author "<Ad Soyad>" --year 2026 --index SCIE`
   — görüntüyü kılavuz s.11 ile karşılaştırın. Seçici tutmazsa `wos.py` / `scopus.py` başındaki sabitleri düzeltin.
5. Gerçek sayfada "Erişim doğrulandı." yanlış çıkarsa `browser.py` içindeki `DATABASES` kalıplarını düzeltin (madde 1).
6. Gerçek sayfa taklit sayfadan farklı çıkarsa düzeltmeyle birlikte `backend/tests/test_dbsession_reports.py` testini güncelleyin.
7. Sonuçları bu dosyaya yazın; bölüm 1'deki 🟡 maddeleri (1, 2, 3) doğrulandıkça ✅ yapın.

Bu işler için Öğrenci 3 kendi dalında çalışır ve ayrı PR açar.

**Öğrenci 2'de kalanlar:** bu dalın PR'ını onaydan sonra birleştirmek ve Öğrenci 3'ün PR'larını incelemek (`GOREV_DAGILIMI.md` 7.3;
kimse kendi PR'ını onaylayamaz).

**Öğrenci 4 için:**
- `capture_evidence(item, out_dir, journal=..., data_year=..., cited=..., applicant_name=...)`; WoS/Scopus raporunda
  `cited`, `applicant_name` ve `data_year` verilirse filtreli liste otomatik hazırlanır.
- Rapor birden fazla sayfaysa ek görüntüler `CitationReport.extra_pages` içindedir; `capture_evidence` yalnızca ilk sayfayı döndürür.
- `indexes_besides_scopus(journal)`: Scopus atıfının başka dizinde de olduğunu gösterir (kılavuz s.13 m.5).
- Dergi taraması dergi başına 1–3 dk sürer; uçların Celery işine taşınması önerilir.

**Ekip kararı gerekir:** kendine atıf ad benzerliğiyle bulunuyor; yazar kimliğiyle bulmak `schemas.py` değişikliği (4 onay) ister.
