# Öğrenci 4 — İlerleme Notları

Dal: `ogrenci4/arayuz-entegrasyon` · Son güncelleme: 25.12.2026 · Görev tanımı: `GOREV_DAGILIMI.md` bölüm 8

Durum: ✅ yapıldı ve mock veriyle denendi · 🟡 kod hazır, gerçek hesapla/veriyle denenmedi

## 1. Görevler

| Madde | Durum | Nerede |
|---|---|---|
| 1 Mock veri | ✅ | `fixtures/mock_data.json`: her kural için örnek; `simulate` bölümü PDF yok / yönlendirmeli adım durumlarını taklit eder |
| 2 Arayüz iyileştirmeleri | ✅ | iskelet ekranlar, anlaşılır hatalar, oturum düşünce 4. adıma dönüş, telefon görünümü, tam ekran tarayıcı |
| 3 Dosya uçları | ✅ | ZIP indirme, PDF önizleme |
| 3b Dergi kanıtı Celery'de | ✅ akış, 🟡 gerçek site | `POST /api/journal-evidence` iş başlatır, `GET /api/journal-evidence/{id}` ilerlemeyi verir |
| 4 Makale iş akışı | 🟡 | `pipeline/prepare.py`, `pipeline/evidence.py` |
| 5 Yönlendirmeli adım arayüzü | 🟡 | `JobPanel.tsx`; `POST /api/jobs/{id}/records/{n}/items/{m}/open` ve `/capture` |
| 6 Atıf iş akışı (Yol A + B) | 🟡 | `pipeline/prepare.py` |
| 7 Elle yükleme | ✅ | `POST /api/uploads` |
| 8 Manuel düzeltme | ✅ | `POST /api/evaluate` |
| 9 İş geçmişi | ✅ | `jobs` tablosu (`migrations/versions/0002_jobs.py`), "Önceki işlerim" |
| 10 Testler ve demo | ✅ | `tests/test_api_jobs.py`, `test_api_pipeline.py`, `test_api_e2e.py`, README |

M2 ve M3 kilometre taşları (gerçek hocayla PDF) **henüz doğrulanmadı**: kurum girişi ve gerçek Scholar verisi gerekir.

## 2. Diğer öğrencilerin beklediği işler
- Öğrenci 2: yayın/atıf taraması ve dergi taraması Celery'ye taşındı (`POST /api/scans`). Çok sayfalı WoS/Scopus listesinin
  tüm sayfaları PDF'e giriyor. Scopus listesindeki atıfın başka dizinde olduğu ayrıca belgeleniyor (s.13 m.5).
- Öğrenci 3: tüm belge fonksiyonları akışa bağlandı; `item.note` arayüzde görünüyor; "eksikle devam et" seçeneği var.

## 3. Bilinmesi gereken kararlar
- **Yol B:** bir atıf, başlığı atıf listesi görüntüsünde OCR ile **görülürse** Yol A tekrarlanmaz. Doğrulanamazsa Yol A da yapılır.
- WoS dizin filtresi tek dizinlik olduğu için her dizin (SCIE, SSCI ...) için ayrı liste alınır.
- Bir belgenin hatası işi durdurmaz; eksik kayıt sessizce üretilmez, "Sizin tamamlamanız gerekiyor" listesine düşer.
- Dosyalar iş başına ayrı klasördedir: `data/output/<scholar_id>/<yıl>/<iş>/makaleler|atiflar/...` (eski işler ezilmez).
- Aynı çalışma iki yayına atıf yapabilir: atıf kaydının anahtarı `atıf alan::atıf yapan`.
- `schemas.py`, `rules.py`, `years.py` değiştirilmedi; ek modeller `pipeline/models.py` içinde.

## 4. Ortak dosyalarda küçük değişiklikler (inceleyin)
- `docker-compose.yml`: worker `--concurrency=1`. Tek paylaşımlı tarayıcı var; iki iş aynı anda birbirinin sekmesini bozardı.
- `journal_evidence/collector.py` (Öğrenci 2): isteğe bağlı `on_source` parametresi, ilerleme çubuğu için.
- `/api/db-session/{db}/goto`: alan adı kontrolü sıkılaştırıldı (adresin içinde geçmesi yetmiyor).

## 5. Sonraki yapılacaklar
1. `docker compose up -d --build`, ardından `docker compose exec backend alembic upgrade head`.
2. `.env` → `SCHOLAR_PROVIDER=playwright`; hoca girişi kendisi yapar; bir makale ve bir atıfla M2 / M3 denenir.
3. PR'ı Öğrenci 1 inceler.
