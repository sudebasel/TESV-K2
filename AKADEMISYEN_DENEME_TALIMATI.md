# Akademisyen Deneme Talimatı

Bu dosya, uygulamayı **gerçek veriyle ve hocanın kendi WoS / Scopus girişiyle** denerken neyin değiştirileceğini ve
hangi adımların izleneceğini anlatır.

**Python ya da arayüz kodunda değişiklik gerekmez.** Yalnızca proje klasöründeki `.env` ayar dosyası değişir.

> Şifreleri yalnızca hoca, kendisi girer. Şifre ve API anahtarları hiçbir dosyaya (`.env` içindeki `SERPAPI_KEY` ve
> `OPENALEX_API_KEY` dışında), mesaja, ekran görüntüsüne ya da GitHub'a yazılmaz. `.env` GitHub'a gönderilmez.

## 1. Hazırlık (öğrenci yapar)

Docker Desktop açık olmalı. Proje klasöründe PowerShell açın:

```powershell
git pull
```

`.env` dosyası yoksa oluşturun (varsa bu komutu **çalıştırmayın**, ayarlarınız silinir):

```powershell
copy .env.example .env
```

## 2. `.env` dosyasında değiştirilecek satırlar

```powershell
notepad .env
```

| Satır | `.env.example` değeri | Hocayla denemede | Neden |
|---|---|---|---|
| `SCHOLAR_PROVIDER` | `mock` | `serpapi` | `mock` kurgusal veri gösterir: kim aranırsa aransın "Ahmet Yılmaz" gelir |
| `SERPAPI_KEY` | boş | kendi anahtarınız | https://serpapi.com adresinden alınır; aylık kotası vardır |
| `REQUIRE_DB_LOGIN` | `true` | `true` | Giriş yapılmadan tarama başlamaz. Girişsiz denemek için `false` yapıldıysa **`true`'ya geri alın** |
| `CONTACT_EMAIL` | örnek adres | gerçek bir e-posta | OpenAlex / Crossref / Unpaywall isteklerinde iletişim adresi olarak gönderilir |
| `OPENALEX_API_KEY` | boş | önerilir (ücretsiz) | https://openalex.org/settings/api ; anahtarsız günlük kota düşüktür |

Son hâli şöyle görünmeli:

```text
SCHOLAR_PROVIDER=serpapi
SERPAPI_KEY=buraya_kendi_anahtariniz
REQUIRE_DB_LOGIN=true
CONTACT_EMAIL=buraya_e_posta
OPENALEX_API_KEY=buraya_varsa_anahtar
```

Diğer satırlara dokunmayın. `COMPOSE_PROJECT_NAME` satırı varsa silmeyin.

## 3. Ayarları yükleme

`.env` değişikliği `restart` ile **yüklenmez**; konteynerler yeniden oluşturulmalı:

```powershell
docker compose up -d --build
```

```powershell
docker compose up -d --force-recreate backend worker
```

```powershell
docker compose exec backend alembic upgrade head
```

```powershell
docker compose exec backend python scripts/smoke_test.py
```

Son komutta tüm satırlar OK olmalı. Uygulama: http://localhost:5173

## 4. Hocanın yapacakları

1. Ad soyadını yazıp aratır, listeden kendini seçer.
2. Yılı seçer. 2026 başvurusu için veri yılı **2025**'tir.
3. "Veri tabanı girişleri" ekranında girişi **kendisi** yapar:
   - **Web of Science / DergiPark:** ORCID ile giriş ya da kurum girişi.
   - **Scopus:** kurum girişi (ORCID desteklemez).
   - Otomatik giriş olmazsa **Elle giriş** ile ekrandaki tarayıcıda giriş yapılır, sonra **Girişi kontrol et**'e basılır.
   - "Robot değilim" doğrulaması çıkarsa hoca kendisi tamamlar.
4. "Sınırlı erişim" yazıyorsa kurum aboneliği açılmamıştır: atıf listeleri alınamaz, kurum girişi yeniden denenmelidir.
5. Önce **bir makale**, sonra **bir atıf** seçip belge hazırlatır. Hepsini birden seçmeyin.

## 5. WoS / Scopus atıf listesi denemesi (öğrenci yapar, hoca girişliyken)

Bu bölüm gerçek kurum oturumuyla **henüz hiç denenmedi**; hata çıkması olağandır. DOI, ad ve yılı hocaya göre değiştirin:

```powershell
docker compose exec backend python scripts/try_scopus.py --doi "10.xxxx/yyyy" --author "Ad Soyad" --year 2025
```

```powershell
docker compose exec backend python scripts/try_wos.py --doi "10.xxxx/yyyy" --author "Ad Soyad" --year 2025 --index SCIE
```

Görüntüler `data\scopus_test` ve `data\wos_test` klasörlerine kaydedilir. Kılavuz s.11 (WoS) ve s.13 (Scopus) ile karşılaştırın.
"OTURUM GEREKLİ" yazarsa giriş yapılmamış ya da süresi dolmuştur.

## 6. Kontrol listesi

- [ ] İlk sayfada yıl ve hocanın adı doğru işaretli
- [ ] Dizin belgesi doğru dergiye ait
- [ ] Yayın kurulu / 5 yıl belgesi okunuyor
- [ ] Atıfta, kaynakçadaki doğru yayın işaretli
- [ ] WoS / Scopus listesinde yıl, dizin ve "kendine atıf hariç" filtreleri görünüyor
- [ ] Hoca belgeyi başvuru için yeterli buluyor

## 7. Sık karşılaşılan durumlar

| Durum | Yapılacak |
|---|---|
| Hep "Ahmet Yılmaz" çıkıyor | `SCHOLAR_PROVIDER` hâlâ `mock`; 2. ve 3. bölümü tekrarlayın |
| "aylık kota doldu" | SerpAPI kotası bitmiş. Atıf taraması yayın başına en az bir sorgu harcar |
| "PDF otomatik indirilemedi" | Hata değil: yayıncı izin vermiyor. PDF'i indirip ekrandan yükleyin |
| Tarama uzun sürüyor | Dergi başına 1-3 dakika olağandır; işler sırayla yapılır, ikinci tarama bekler |
| "Tekrar giriş yapın" | Oturum düşmüş; giriş ekranına dönüp hoca yeniden girer |

Hata çıkarsa ekran görüntüsünü ve şu komutun çıktısını saklayın (paylaşmadan önce içinde anahtar olmadığına bakın):

```powershell
docker compose logs --tail 200 worker
```

## 8. Deneme bitince

- Ortak bilgisayarda hoca, ekrandaki tarayıcıda WoS / Scopus / ORCID hesaplarından **çıkış yapmalıdır**.
- Hazırlanan belgeler `data\output` klasöründedir; kişisel veri içerir, GitHub'a yüklenmez.
