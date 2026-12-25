"""DergiPark dergi kanıtları - "diğer uluslararası / TR Dizin" dergiler için (kılavuz s.6-7, s.20, s.26-27).

Kılavuzun istediği ve DergiPark'tan alınan belgeler:
  * "tarandığı dizinler"                               -> Dizinler (Indexes) sayfası
  * "editör/yayın kurulunun yabancı olduğunu gösteren kısım" -> Kurullar (Journal Boards) sayfası
  * "5 senedir yayınlandığını gösteren kanıt (arşivde eklenebilir)" -> Arşiv sayfasındaki ilk sayı
  * dergi künyesi (ad, ISSN/e-ISSN, yayıncı)            -> dergi ana sayfası
Not: DergiPark dizin listesi dergi beyanıdır ("dizin durumu her veri tabanından kontrol edilmelidir").
Asıl dizin kanıtı MJL (WoS) / Scopus / TR Dizin'den alınır; bu liste destekleyici belgedir.

Dergi adresi (slug) stratejileri - DergiPark araması Cloudflare doğrulaması isteyebildiği için aramasız yollar önce:
  1. Kullanıcının verdiği adres (ör. makalenin DergiPark bağlantısı)
  2. Crossref (crossref.py): derginin son makalelerinin yayıncı bağlantısı (resource.primary.URL). DergiPark bu bağlantıyı
     /doi/<DOI> biçiminde verir; tarayıcıda açılınca /pub/<slug>/article/... adresine yönlenir -> slug
     Crossref bağlantıları BAŞKA bir siteyi gösteriyorsa dergi DergiPark'ta değildir -> journal_site.py
  3. DergiPark dergi araması - yalnızca Crossref'te kayıt yoksa (doğrulama çıkarsa kullanıcı gömülü
     tarayıcıda tamamlar -> GuidedStepRequired)
Sayfa bağlantıları menü METNİNDEN bulunur (TR/EN); bulunamazsa bilinen sabit yollar denenir.
"""
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page
from rapidfuzz import fuzz

from app.services.dbsession.common import GuidedStepRequired
from app.services.journal_evidence.adaptive import (
    detect_challenge,
    dismiss_overlays,
    find_link,
    fold,
    full_url,
    issn_key,
    labeled_value,
    settle,
    snap,
)
from app.services.journal_evidence.countries import country_line
from app.services.journal_evidence.crossref import publisher_links
from app.services.journal_evidence.models import JournalQuery, ShotOut, SourceResult

BASE = "https://dergipark.org.tr"
SLUG_RE = re.compile(r"dergipark\.org\.tr/(?:tr/|en/)?pub/([a-z0-9][a-z0-9_-]*)", re.I)
RESERVED_SLUGS = {"page", "trends", "subjects", "announcement", "explore", "search", "journals"}
PAGES = {  # menü metinleri (TR + EN) ve yedek sabit yol
    "indexes": (["Dizinler", "Indexes", "İndeksler", "Endeksler", "Indexing"], "indexes"),
    "board": (["Kurullar", "Journal Boards", "Dergi Kurulları", "Editorial Board", "Yayın Kurulu"], "board"),
    "archive": (["Arşiv", "Archive", "Tüm Sayılar", "All Issues"], "archive"),
}
INDEX_MAP = {"scopus": "SCOPUS", "tr dizin": "TR_DIZIN", "trdizin": "TR_DIZIN", "ulakbim": "TR_DIZIN"}
WOS_HINTS = ("web of science", "emerging sources", "esci", "science citation", "social sciences citation")
INDEX_PAGE_SKIP = ("dizinler", "indexes", "atif dizinleri", "citation indexes", "diger dizinler", "other indexes",
                   "dizin durumu", "index status", "son guncelleme", "last update")
ROLE_RE = re.compile(r"(editor|editör|board|kurul|reviewer|hakem|danışma|advisory)", re.I)
ACADEMIC_TITLE = re.compile(
    r"^(Prof\.|Assoc\.|Asst\.|Assist\.|Dr\.|Doç\.|Doc\.|Dr\. Öğr|Öğr\.|Arş\.|Res\.|Lect\.|Lecturer|Professor|Instructor|Okutman|"
    r"Doktora|Doctoral|Ph\.?D(?!\.? in\b)|Öğretim|Araştırma|Uzman)", re.I)
# Ülkesi yazmayan üyede kurum satırı gerçekten kurum mu? (bölüm başlığı "Technical Assistants" ya da fotoğraf yerine
# basılan "JK" baş harfleri kurum sanılıp yabancı diye işaretlenmesin)
INSTITUTION = re.compile(
    r"univ|instit|enstit|college|school|academ|akadem|hospital|hastane|cent(er|re)|laborator|polyte|politec|facult|"
    r"fakult|research|foundation|ministr|council|corporation|company|department|\b(ltd|inc|gmbh|cnrs|csic)\b", re.I)
# Türkiye'deki kurum göstergeleri (katlanmış/fold biçim). Listede olmayan kurumlar "yabancı aday" sayılır ve
# rapora "kontrol edin" notuyla yazılır; son karar kullanıcıdadır.
TR_MARKERS = (
    "turkey", "turkiye", "turkish", "universitesi", "fakultesi", "hastanesi", "bakanligi", "ankara", "istanbul", "izmir",
    "inonu", "gazi", "hacettepe", "ege ", "ataturk", "selcuk", "erciyes", "cukurova", "dokuz eylul", "pamukkale",
    "akdeniz", "uludag", "ondokuz mayis", "karadeniz", "middle east technical", "orta dogu", "bogazici", "yildiz",
    "marmara", "koc ", "sabanci", "bilkent", "baskent", "firat", "dicle", "harran", "mersin", "gaziantep",
    "kocaeli", "sakarya", "trakya", "anadolu", "eskisehir", "osmangazi", "kirikkale", "kirsehir", "nigde",
    "nevsehir", "aksaray", "karamanoglu", "erbakan", "konya", "kayseri", "sivas", "cumhuriyet", "tokat",
    "gaziosmanpasa", "amasya", "samsun", "ordu", "giresun", "rize", "recep tayyip", "trabzon", "artvin",
    "erzurum", "erzincan", "kafkas", "agri", "van ", "yuzuncu yil", "bitlis", "batman", "siirt", "mardin",
    "sirnak", "hakkari", "adiyaman", "malatya", "elazig", "bingol", "munzur", "kahramanmaras", "sutcu imam",
    "hatay", "mustafa kemal", "osmaniye", "korkut ata", "adana", "alparslan", "burdur", "mehmet akif",
    "isparta", "suleyman demirel", "afyon", "kocatepe", "usak", "kutahya", "dumlupinar", "manisa", "celal bayar",
    "aydin", "adnan menderes", "mugla", "sitki kocman", "denizli", "balikesir", "canakkale", "onsekiz mart",
    "edirne", "kirklareli", "tekirdag", "namik kemal", "bursa", "yalova", "bilecik", "seyh edebali", "duzce",
    "bolu", "abant izzet", "zonguldak", "bulent ecevit", "karabuk", "bartin", "kastamonu", "sinop", "cankiri",
    "karatekin", "corum", "hitit", "yozgat", "bozok", "medipol", "acibadem", "bezmialem", "yeditepe", "maltepe",
    "okan", "beykent", "nisantasi", "bahcesehir", "atilim", "cankaya", "tobb", "lokman hekim", "ostim",
    "hasan kalyoncu", "toros", "tarsus", "iskenderun", "ibn haldun", "fatih sultan", "mimar sinan",
    "galatasaray", "piri reis", "halic", "uskudar", "biruni", "saglik bilimleri", "tubitak", "ulakbim",
    "kilis", "igdir", "ardahan", "bayburt", "gumushane", "duzce", "kirikkale", "yalova", "istinye", "altinbas",
)


# --------------------------------------------------------------------------- dergi adresi
def slug_from_url(url: str | None) -> str | None:
    m = SLUG_RE.search(full_url(url) or "")
    return m.group(1) if m and m.group(1).lower() not in RESERVED_SLUGS else None


def slug_from_crossref(page: Page, links: list[str]) -> str | None:
    for link in [u for u in links if "dergipark.org.tr" in u][:3]:
        if slug := slug_from_url(link):
            return slug
        page.goto(link, wait_until="domcontentloaded", timeout=60_000)  # /doi/... -> /pub/<slug>/article/...
        settle(page, extra_s=1)
        if slug := slug_from_url(page.url):
            return slug
    return None


def same_journal(q: JournalQuery, title: str | None, issns: list[str | None]) -> bool:
    """Arama sonucu aranan dergi mi? Arama benzer adlı dergileri de listeler; yanlış derginin kanıtı kullanılamaz."""
    wanted, seen = {issn_key(i) for i in q.issns} - {""}, {issn_key(i) for i in issns} - {""}
    if wanted and seen:
        return bool(wanted & seen)
    return bool(q.title and title) and fuzz.ratio(fold(q.title), fold(title)) >= 92


def slug_from_search(page: Page, term: str) -> str | None:
    page.goto(f"{BASE}/tr/search?q={term}&section=journal", wait_until="domcontentloaded", timeout=60_000)
    settle(page, extra_s=3)
    if detect_challenge(page):
        raise GuidedStepRequired(
            "dergipark",
            ["Gömülü tarayıcıda DergiPark 'Gerçek kişi olduğunuzu doğrulayın' kutusunu işaretleyin",
             "Doğrulama bitince 'Dergi kanıtlarını topla'ya yeniden basın"],
            page.url,
        )
    hrefs = page.evaluate("() => [...document.querySelectorAll(\"a[href*='/pub/']\")].map(a => a.href)")
    return next((s for h in hrefs if (s := slug_from_url(h))), None)


# --------------------------------------------------------------------------- ayrıştırıcılar
def parse_indexes(text: str) -> list[str]:
    """Dizinler sayfasındaki dizin adları (başlık/açıklama satırları hariç)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    start = next((i for i, ln in enumerate(lines) if fold(ln) in ("dizinler", "indexes")), None)
    if start is None:
        return []
    names = []
    for ln in lines[start + 1:]:
        f = fold(ln)
        if f.startswith(("son guncelleme", "last update", "kesfet", "explore")):
            break
        if any(f.startswith(s) for s in INDEX_PAGE_SKIP) or len(ln) > 80:
            continue
        names.append(ln)
    return names


def classify_indexes(names: list[str]) -> tuple[list[str], list[str]]:
    """(IndexType değerleri, WoS ipuçları). WoS dizini DergiPark beyanıyla değil MJL ile kanıtlanır."""
    found, wos = [], []
    for n in names:
        f = fold(n)
        if any(h in f for h in WOS_HINTS):
            wos.append(n)
        idx = next((v for k, v in INDEX_MAP.items() if k in f), None)
        if idx and idx not in found:
            found.append(idx)
    if len(names) > len(wos) + len(found):
        found.append("OTHER_INTERNATIONAL")
    return found, wos


def is_turkish_affiliation(affiliation: str) -> bool:
    if re.search(r"[çğışöüÇĞİŞÖÜ]", affiliation):
        return True
    f = f" {fold(affiliation)} "
    return any(m in f for m in TR_MARKERS)


def parse_board(text: str) -> list[dict]:
    """Kurul üyeleri: [{'name', 'affiliation', 'role', 'country', 'foreign'}].

    Kart yapısı: ünvanlı ad -> kurum (boş olabilir) -> ülke (boş olabilir). Ülke yazıyorsa kararı o verir; yazmıyorsa
    kurum adından tahmin edilir. 16 DergiPark dergisinde kurum adı tek başına 75 yabancı üyenin 7'sini kaçırıyordu.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    def is_role(line: str) -> bool:
        return bool(ROLE_RE.search(line)) and len(line) < 70 and not ACADEMIC_TITLE.match(line)

    members, role = [], None
    for i, ln in enumerate(lines):
        if is_role(ln):
            role = ln
            continue
        if len(ln) > 90 or re.search(r"\d{4}", ln):
            continue  # kartın altındaki özgeçmiş cümlesi ("Prof. X studied physics at ... (1974-1979)")
        if not ACADEMIC_TITLE.match(ln):
            # Ünvansız üye: ad -> kurum -> ülke dizilimi yeterli kanıttır
            untitled = i + 2 < len(lines) and country_line(lines[i + 2]) is not None and country_line(ln) is None \
                and not ACADEMIC_TITLE.match(lines[i + 1]) and country_line(lines[i + 1]) is None
            if not untitled or (i and ACADEMIC_TITLE.match(lines[i - 1])):
                continue
        affiliation, country, foreign = None, None, None
        for nxt in lines[i + 1:i + 3]:
            if ACADEMIC_TITLE.match(nxt) or len(nxt) > 160:
                break
            if (foreign := country_line(nxt)) is not None:
                country = nxt
                break
            if affiliation or is_role(nxt):
                break
            affiliation = nxt
        if not affiliation and not country:
            continue  # kurum da ülke de girilmemiş üye
        if foreign is None:
            foreign = bool(INSTITUTION.search(affiliation)) and not is_turkish_affiliation(affiliation)
        members.append({"name": ln, "affiliation": affiliation or country, "role": role, "country": country,
                        "foreign": foreign})
    return members


def parse_archive(text: str, today: date | None = None) -> tuple[int | None, str | None]:
    """(ilk yayın yılı, ilk sayının satırı). Arşivde yıllar tek başına satır olarak listelenir."""
    this_year = (today or date.today()).year
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    years = [(int(ln), i) for i, ln in enumerate(lines) if re.fullmatch(r"(19|20)\d{2}", ln) and int(ln) <= this_year]
    if not years:
        return None, None
    first_year, idx = min(years)
    first_issue = next((ln for ln in lines[idx + 1:idx + 12]
                        if re.search(r"(Volume|Cilt|Issue|Sayı)", ln, re.I)), None)
    # aynı yıl başlığının altındaki EN SON satır en eski sayıdır
    block = []
    for ln in lines[idx + 1:]:
        if re.fullmatch(r"(19|20)\d{2}", ln) or fold(ln) in ("kesfet", "explore"):
            break
        if re.search(r"(Volume|Cilt|Issue|Sayı)", ln, re.I):
            block.append(ln)
    return first_year, (block[-1] if block else first_issue)


# --------------------------------------------------------------------------- toplayıcı
def _open_section(page: Page, slug: str, key: str) -> str:
    keywords, fallback = PAGES[key]
    url = find_link(page, keywords, must_contain=f"/pub/{slug}") or f"{BASE}/tr/pub/{slug}/{fallback}"
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    settle(page, extra_s=2)
    return url


def collect(page: Page, q: JournalQuery, out_dir: Path, data_dir: Path) -> SourceResult:
    res = SourceResult(source="dergipark", name="DergiPark", status="not_found")
    slug, searched = slug_from_url(q.dergipark_url), False
    res.strategy.append(f"verilen adres: {'slug=' + slug if slug else 'yok'}")
    if not slug and q.issns:
        links = publisher_links(q.issns)
        slug = slug_from_crossref(page, links)
        res.strategy.append(f"Crossref yayıncı bağlantısı: {'slug=' + slug if slug else 'DergiPark bağlantısı yok'}")
        if not slug and links:  # yayıncı başka bir sitede: DergiPark'ta aramaya (ve CAPTCHA'ya) gerek yok
            host = urlparse(links[0]).netloc
            res.fields["publisher_site"] = host
            res.detail = f"Dergi DergiPark'ta yayımlanmıyor (yayıncı sitesi: {host}); kanıtlar dergi sitesinden alınır."
            return res
    if not slug and q.homepage_url:
        res.detail = "Derginin sitesi DergiPark dışında verildi; kanıtlar dergi sitesinden alınır."
        return res
    if not slug and (q.issns or q.title):
        searched = True
        try:
            slug = slug_from_search(page, q.issns[0] if q.issns else q.title)
        except GuidedStepRequired as e:
            res.strategy.append("DergiPark araması: insan doğrulaması istendi (otomatik geçilmez)")
            res.status, res.detail, res.guided_instructions = "guided", str(e), e.instructions
            return res
        res.strategy.append(f"DergiPark araması: {'slug=' + slug if slug else 'sonuç yok'}")
    if not slug:
        res.detail = "Dergi DergiPark'ta bulunamadı (DergiPark'ta yayımlanmıyor olabilir)."
        return res

    # 1) Ana sayfa: künye
    page.goto(f"{BASE}/tr/pub/{slug}", wait_until="domcontentloaded", timeout=60_000)
    settle(page, extra_s=2)
    dismiss_overlays(page)
    if "Sayfa Bulunamadı" in page.inner_text("body"):
        res.detail = f"DergiPark'ta '{slug}' dergisi bulunamadı."
        return res
    home = page.inner_text("body")
    title = page.evaluate("() => (document.querySelector('h1, .journal-title, .kt-subheader__title') || {}).innerText")
    res.fields = {
        "title": (title or "").strip() or q.title,
        "url": page.url,
        "issn": labeled_value(home, ["ISSN"]),
        "eissn": labeled_value(home, ["e-ISSN", "E-ISSN"]),
        "publisher": labeled_value(home, ["Yayıncı", "Publisher"]),
    }
    if searched and not same_journal(q, res.fields["title"], [res.fields["issn"], res.fields["eissn"]]):
        res.detail = f"DergiPark araması farklı bir dergi döndürdü ('{res.fields['title']}'): kullanılmadı."
        res.fields = {}
        return res
    res.status = "found"
    shot = snap(page, out_dir / "dergipark_1_kunye.png", data_dir, "dergi künyesi (ISSN / yayıncı)",
                "index_screenshot", [res.fields["title"] or "", "e-ISSN", "ISSN", *(q.issns)])
    res.shots.append(ShotOut(**shot.__dict__))

    # 2) Dizinler
    _open_section(page, slug, "indexes")
    names = parse_indexes(page.inner_text("body"))
    res.indexes, wos_hints = classify_indexes(names)
    res.fields["dergipark_indexes"] = names
    shot = snap(page, out_dir / "dergipark_2_dizinler.png", data_dir, "tarandığı dizinler",
                "index_screenshot", names, full_page=True)
    res.shots.append(ShotOut(**shot.__dict__))
    if wos_hints:
        res.notes.append(f"Dergi WoS dizini beyan ediyor ({', '.join(wos_hints)}): MJL kaydıyla doğrulanmalı.")

    # 3) Kurullar: yabancı üyeler
    _open_section(page, slug, "board")
    members = parse_board(page.inner_text("body"))
    foreign = [m for m in members if m["foreign"]]
    res.fields["board_members"] = len(members)
    res.fields["foreign_board_members"] = [f"{m['name']} — {m['affiliation']}" for m in foreign]
    terms = [m["affiliation"] for m in foreign][:10] or ["Editor-in-Chief", "Baş Editör"]
    shot = snap(page, out_dir / "dergipark_3_yayin_kurulu.png", data_dir,
                "editör/yayın kurulunun yabancı olduğunu gösteren kısım", "editorial_board_screenshot",
                terms, full_page=True)
    res.shots.append(ShotOut(**shot.__dict__))
    if not foreign:
        res.notes.append("Yayın kurulunda yabancı üye tespit edilemedi: kılavuz 'diğer uluslararası' dergi için "
                         "yabancı editör/yayın kurulu ister; listeyi elle kontrol edin.")
    else:
        res.notes.append(f"{len(foreign)} yabancı üye işaretlendi" + (
            "." if all(m["country"] for m in foreign) else " (bir kısmı kurum adından tahmin edildi; kontrol edin)."))

    # 4) Arşiv: ilk sayı -> 5 yıl kuralı
    _open_section(page, slug, "archive")
    first_year, first_issue = parse_archive(page.inner_text("body"))
    res.fields["founded_year"] = first_year
    res.fields["first_issue"] = first_issue
    shot = snap(page, out_dir / "dergipark_4_arsiv_ilk_sayi.png", data_dir,
                "5 senedir yayınlandığını gösteren kanıt (arşiv - ilk sayı)", "founded_year_screenshot",
                [t for t in (first_issue, str(first_year) if first_year else None) if t])
    res.shots.append(ShotOut(**shot.__dict__))

    res.detail = f"Dizinler: {', '.join(names) or 'bulunamadı'}; ilk sayı yılı: {first_year or 'bilinmiyor'}"
    return res
