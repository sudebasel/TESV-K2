"""Dergi web sitesi kanıtları - DergiPark'ta OLMAYAN dergiler için (kılavuz s.5-7, s.26-27, s.30-31).

Kılavuz WoS dizinli dergide "Editorial board", diğer uluslararası dergide ayrıca "tarandığı dizinler", "editör/yayın
kurulunun yabancı olduğunu gösteren kısım" ve "5 senedir yayınlandığını gösteren kanıt" ister.

Her yayıncının sitesi farklı olduğu için tamamen uyarlanabilir çalışır:
  1. Site: kullanıcı verdiyse homepage_url; yoksa Crossref'teki son makalenin yayıncı sayfası (DOI yönlendirmesi)
  2. Sayfalar (kurul, dizinler, arşiv, hakkında): makale sayfasında ve dergi ana sayfası adaylarında menü METNİ
     puanlanarak bulunur ("Editorial Board", "Abstracting and Indexing", "Arşiv" ...)
  3. Yabancı üyeler: sayfada geçen Türkiye dışı ülke adları işaretlenir (yayıncıdan bağımsız, sağlam ipucu)
  4. Kuruluş yılı: arşivdeki 1. cilt, yoksa "Founded / Since / Başlangıç" ifadesi
Dizin listesi derginin KENDİ beyanıdır: Scopus / TR Dizin sonucu asıl kaynaktan gelir (collector.merge_indexes).
"""
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page

from app.core.rules import MIN_JOURNAL_AGE_YEARS
from app.services.journal_evidence.adaptive import (
    click_menu,
    detect_challenge,
    dismiss_overlays,
    expand_panels,
    find_link,
    settle,
    snap,
)
from app.services.journal_evidence.countries import COUNTRIES, foreign_countries  # noqa: F401
from app.services.journal_evidence.crossref import publisher_links
from app.services.journal_evidence.models import JournalQuery, ShotOut, SourceResult

BOARD_KEYWORDS = ["Editorial Board", "Editorial Team", "Editors", "Editorial Staff", "Yayın Kurulu", "Editörler",
                  "Kurullar"]  # yalnız "Board" değil: yayınevinin "Board of Directors" sayfası kurul kanıtı olamaz
MENU_ONLY = {"editorial_board": ["Boards"]}  # derginin kendi menüsünde TAM metin olarak aranır
LINK_KEYWORDS = {
    "editorial_board": BOARD_KEYWORDS,
    "indexing": ["Abstracting and Indexing", "Indexing and Abstracting", "Indexing", "Abstracting", "Indexed in",
                 "Abstracted", "Indexes", "Dizinler", "Dizinleme", "Tarandığı Dizinler", "Tarandığı İndeksler",
                 "İndeksler"],
    "archive": ["Archive", "Archives", "All Issues", "Past Issues", "Back Issues", "Volumes and Issues",
                "Browse Issues", "Published Issues", "Arşiv", "Tüm Sayılar"],
    "about": ["About the Journal", "About this Journal", "Journal Information", "Aims and Scope", "About",
              "Dergi Hakkında", "Hakkında", "Amaç ve Kapsam"],
}
# "since 1978" makale başlığında da geçer: yalnızca satır başında ya da yayınla ilgili bir ifadeden sonra sayılır
FOUNDED_RE = re.compile(
    r"(?:Founded|Established|First published|Year of first publication|Launched|Başlangıç|Kuruluş|Yayın hayatına"
    r"|(?:^[ \t]*|(?:publish|open access|online|issn|yayın)[^\n]{0,40}\b)since)\b[^\d\n]{0,25}\n?[^\d\n]{0,10}((?:19|20)\d{2})\b",
    re.I | re.M)
FIRST_VOLUME_RE = re.compile(r"\b(?:Vol(?:ume)?|Cilt)\.?\s*:?\s*0?1\b(?!\s*[-–]\s*\d)[^\n]{0,60}?\b((?:19|20)\d{2})\b"
                             r"|\b((?:19|20)\d{2})\b[^\n\d]{0,20}\b(?:Vol(?:ume)?|Cilt)\.?\s*:?\s*0?1\b", re.I)
# Uluslararası alan dizinleri / veri tabanları. Google Scholar, Crossref, ResearchGate vb. dizin SAYILMAZ.
KNOWN_INDEXES = {
    "Scopus": "SCOPUS", "TR Dizin": "TR_DIZIN", "ULAKBIM": "TR_DIZIN", "ULAKBİM": "TR_DIZIN",
    "Science Citation Index": "WOS", "SCIE": "WOS", "Social Sciences Citation Index": "WOS", "SSCI": "WOS",
    "Arts & Humanities Citation Index": "WOS", "AHCI": "WOS", "Emerging Sources Citation Index": "WOS", "ESCI": "WOS",
    **dict.fromkeys((
        "DOAJ", "Directory of Open Access Journals", "EBSCO", "EBSCOhost", "ProQuest", "PubMed", "MEDLINE", "Embase",
        "CAB Abstracts", "CABI", "Chemical Abstracts", "CAS", "INSPEC", "Inspec", "Compendex", "Ei Compendex",
        "Engineering Village", "zbMATH", "Zentralblatt MATH", "Mathematical Reviews", "MathSciNet", "PsycINFO",
        "ERIC", "EconLit", "AGRICOLA", "AGRIS", "GeoRef", "BIOSIS", "CINAHL", "ERIH PLUS", "Index Copernicus",
        "MLA International Bibliography", "RePEc", "J-Gate", "Ulrichsweb", "Ulrich's", "EMBASE", "GEOBASE",
    ), "OTHER_INTERNATIONAL"),
}


# Arşivdeki sayı satırı: "Vol 11, No 1: January 2013", "Cilt 5 Sayı 2 (2019)"
ISSUE_RE = re.compile(r"\b(?:Vol(?:ume)?|Cilt)\.?\s*:?\s*\d+\b[^\n]{0,60}?\b((?:19|20)\d{2})\b", re.I)
CHALLENGE_PAGE_CHARS = 1_500


# --------------------------------------------------------------------------- ayrıştırıcılar
def founded_year(text: str) -> int | None:
    m = FOUNDED_RE.search(text)
    return int(m.group(1)) if m and int(m.group(1)) <= date.today().year else None


def first_volume_year(text: str) -> int | None:
    """Arşiv sayfasında 1. cildin yılı: 'Volume 1 (2014)', '2014 - Cilt: 1'."""
    years = [int(a or b) for a, b in FIRST_VOLUME_RE.findall(text)]
    return min((y for y in years if y <= date.today().year), default=None)


def oldest_issue(text: str) -> tuple[int, str] | None:
    """(yıl, satır): arşivde görünen en eski sayı. 1. cilt sitede yoksa derginin EN AZ o yıldan beri yayımlandığını gösterir."""
    found = [(int(m.group(1)), " ".join(m.group(0).split())) for m in ISSUE_RE.finditer(text)]
    return min(((y, s) for y, s in found if y <= date.today().year), key=lambda x: x[0], default=None)


def listed_indexes(text: str) -> tuple[list[str], list[str], list[str]]:
    """(sayfada geçen dizin adları, IndexType değerleri, WoS beyanları). Kısaltmalar büyük/küçük harfe duyarlıdır."""
    names, types, wos = [], [], []
    for name, kind in KNOWN_INDEXES.items():
        flags = 0 if name.isupper() else re.I
        if not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, flags):
            continue
        names.append(name)
        if kind == "WOS":
            wos.append(name)
        elif kind not in types:
            types.append(kind)
    return names, types, wos


def site_domain(url: str) -> str:
    """'https://www.journals.elsevier.com/x' -> 'elsevier.com'; 'https://fbe.mehmetakif.edu.tr' -> 'mehmetakif.edu.tr'"""
    parts = (urlparse(url).hostname or "").split(".")
    keep = 3 if len(parts) > 2 and len(parts[-1]) == 2 and len(parts[-2]) <= 3 else 2
    return ".".join(parts[-keep:])


def home_candidates(url: str) -> list[str]:
    p = urlparse(url)
    first = p.path.strip("/").split("/")[0] if p.path.strip("/") else ""
    roots = [f"{p.scheme}://{p.netloc}/{first}/"] if first else []
    # Open Journal Systems: .../index.php/<dergi>/article/view/12 -> .../index.php/<dergi>
    if m := re.search(r"^(.*?/index\.php/[^/]+)", p.path):
        roots.insert(0, f"{p.scheme}://{p.netloc}{m.group(1)}")
    return list(dict.fromkeys([*roots, f"{p.scheme}://{p.netloc}/"]))


# --------------------------------------------------------------------------- gezinme
def blocked(page: Page) -> bool:
    """Sayfa yerine insan doğrulaması mı gösteriliyor?

    Birçok yayıncı form koruması için içeriği tam görünen sayfaya da reCAPTCHA çerçevesi koyar; bu engel değildir.
    Gerçek doğrulama ekranında ise birkaç satırdan başka metin yoktur.
    """
    return detect_challenge(page) and len(page.inner_text("body")) < CHALLENGE_PAGE_CHARS


def open_url(page: Page, url: str) -> str:
    """Sayfayı açıp temizler, görünen metni döndürür. Sunucu hata sayfası kanıt olamaz -> RuntimeError."""
    response = page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    settle(page, idle_ms=8_000, extra_s=1)
    if response and response.status >= 400 and not blocked(page):
        raise RuntimeError(f"site HTTP {response.status} döndürdü")
    dismiss_overlays(page)
    return page.inner_text("body")


def last_archive_page(page: Page) -> str | None:
    """Sayfalara bölünmüş arşivde (Open Journal Systems) en eski sayıların olduğu son sayfa."""
    links = page.evaluate("() => [...document.querySelectorAll('a[href]')].map(a => a.href)")
    numbered = [(int(m.group(1)), u) for u in links if (m := re.search(r"[?&]issuesPage=(\d+)", u))]
    return max(numbered)[1] if numbered else None


def discover(page: Page, start: str, strategy: list[str] | None = None) -> tuple[dict[str, str], int | None]:
    """(bulunan sayfalar, ana sayfada yazan kuruluş yılı). ``page`` zaten ``start``'ta açık olmalıdır."""
    links: dict[str, str] = {}
    year = founded_year(page.inner_text("body"))

    def scan() -> None:
        for key, words in LINK_KEYWORDS.items():
            if key not in links and (url := find_link(page, words, must_contain=site_domain(page.url))):
                links[key] = url
                if strategy is not None:
                    strategy.append(f"{key}: menü metninden bulundu ({page.url})")

    def scan_menu(home: str) -> None:
        """Menüsü bağlantı değil tıklama ile çalışan siteler (ör. İstanbul Üniversitesi Yayınevi)."""
        for key, words in LINK_KEYWORDS.items():
            if key in links:
                continue
            try:
                url = click_menu(page, [*words, *MENU_ONLY.get(key, [])])
                if url and site_domain(url) == site_domain(home):
                    links[key] = url
                    if strategy is not None:
                        strategy.append(f"{key}: menüye tıklanarak bulundu ({home})")
                if page.url != home:
                    open_url(page, home)
            except Exception:  # noqa: BLE001  açılamayan menü öğesi diğerlerini engellemez
                open_url(page, home)

    site = page.url
    scan()
    if len(links) < len(LINK_KEYWORDS):
        scan_menu(site)
    for home in home_candidates(site):
        if len(links) == len(LINK_KEYWORDS):
            break
        if home.rstrip("/") == site.rstrip("/"):
            continue
        try:
            text = open_url(page, home)
        except Exception:  # noqa: BLE001  aday adres bulunmayabilir; sıradaki denenir
            continue
        if blocked(page):
            break
        year = year or founded_year(text)
        scan()
    return links, year


# --------------------------------------------------------------------------- toplayıcı
def collect(page: Page, q: JournalQuery, out_dir: Path, data_dir: Path) -> SourceResult:
    res = SourceResult(source="site", name="Dergi web sitesi", status="not_found")
    links = [] if q.homepage_url else publisher_links(q.issns)
    if links and all("dergipark.org.tr" in u for u in links):
        res.status, res.detail = "skipped", "Dergi DergiPark'ta yayımlanıyor: kurul/arşiv kanıtları DergiPark'tan alınır."
        return res
    start = q.homepage_url or next((u for u in links if "dergipark.org.tr" not in u), None)
    res.strategy.append(f"site başlangıcı: {'verilen adres' if q.homepage_url else 'Crossref yayıncı bağlantısı'}"
                        if start else "site adresi bulunamadı")
    if not start:
        res.detail = "Dergi web sitesi bulunamadı (Crossref kaydı yok): homepage_url verin."
        return res

    open_url(page, start)
    if blocked(page):
        res.status, res.detail = "guided", "Yayıncı sitesi insan doğrulaması istedi (otomatik geçilmez)."
        res.guided_instructions = ["Gömülü tarayıcıda doğrulamayı tamamlayın", "Ardından işlemi yeniden başlatın"]
        return res
    res.fields["site"] = page.url
    pages, year = discover(page, start, res.strategy)
    missing: list[str] = []

    def shoot(name: str, label: str, evidence: str, terms: list[str], full: bool = True) -> None:
        res.shots.append(ShotOut(**snap(page, out_dir / name, data_dir, label, evidence, terms, full_page=full).__dict__))
        res.status = "found"

    for key, step in (("editorial_board", _board), ("indexing", _indexing)):
        if key not in pages:
            missing.append(key)
            continue
        try:
            step(page, pages[key], res, shoot)
        except Exception as e:  # noqa: BLE001  bir sayfanın hatası diğer kanıtları engellemez
            missing.append(key)
            res.notes.append(f"{key} sayfası alınamadı: {str(e).splitlines()[0][:120]}")
    try:
        year = _founded(page, pages, year, res, shoot, q.data_year or date.today().year)
    except Exception as e:  # noqa: BLE001
        res.notes.append(f"Kuruluş yılı sayfası alınamadı: {str(e).splitlines()[0][:120]}")
    res.fields["founded_year"] = year

    if "editorial_board" in missing:
        res.notes.append("Sitede yayın kurulu (Editorial Board) sayfası bulunamadı.")
        res.guided_instructions = ["Gömülü tarayıcıda derginin 'Editorial Board' sayfasını açın",
                                   "Ardından 'Bu ekranı kanıt olarak kaydet'e basın"]
    if "indexing" in missing:
        res.notes.append("Sitede dizin (Indexing/Abstracting) sayfası bulunamadı.")
    if not year:
        res.notes.append("Kuruluş yılı / 1. cilt bulunamadı: 5 yıl koşulunu arşivden elle gösterin.")
    countries = res.fields.get("foreign_countries") or []
    res.detail = "; ".join([
        f"Yayın kurulu: {res.fields.get('editorial_board_url') or 'bulunamadı'}"
        + (f" (yabancı ülkeler: {', '.join(countries[:8])})" if countries else ""),
        f"dizinler: {', '.join(res.fields.get('site_indexes') or []) or 'bulunamadı'}",
        f"ilk yayın yılı: {year or 'bilinmiyor'}"])
    return res


def _board(page: Page, url: str, res: SourceResult, shoot) -> None:
    text = open_url(page, url)
    if expand_panels(page):
        text = page.inner_text("body")
    countries = foreign_countries(text)
    res.fields |= {"editorial_board_url": page.url, "foreign_countries": countries}
    shoot("site_yayin_kurulu.png", "Editorial board - editör/yayın kurulunun yabancı olduğunu gösteren kısım",
          "editorial_board_screenshot", ["Editorial Board", "Editorial Team", "Yayın Kurulu", *countries[:10]])
    if not countries:
        res.notes.append("Kurul sayfasında Türkiye dışı ülke adı bulunamadı: yabancı üye olup olmadığını kontrol edin.")


def _indexing(page: Page, url: str, res: SourceResult, shoot) -> None:
    names, types, wos = listed_indexes(open_url(page, url))
    res.fields |= {"indexing_url": page.url, "site_indexes": names}
    if not names:
        res.notes.append("Dizin sayfasında bilinen bir dizin adı okunamadı (logo olabilir): sayfayı kontrol edin.")
        return
    res.indexes = types
    shoot("site_dizinler.png", "tarandığı dizinler", "index_screenshot", names)
    if wos:
        res.notes.append(f"Dergi WoS dizini beyan ediyor ({', '.join(wos)}): MJL kaydıyla doğrulanmalı.")


def _founded(page: Page, pages: dict[str, str], year: int | None, res: SourceResult, shoot, data_year: int) -> int | None:
    """Kuruluş yılını gösteren sayfayı görüntüler: önce arşivdeki 1. cilt, yoksa "Since 2009" gibi bir ifade."""
    def shot(match: re.Match, found: int) -> int:
        shoot("site_kurulus_yili.png", "5 senedir yayınlandığını gösteren kanıt (arşivde eklenebilir)",
              "founded_year_screenshot", [" ".join(match.group(0).split()), str(found)], False)
        return found

    if "archive" in pages:
        text = open_url(page, pages["archive"])
        if not first_volume_year(text) and (last := last_archive_page(page)):  # 1. cilt son sayfadadır
            text = open_url(page, last)
        if found := first_volume_year(text):
            return shot(next(m for m in FIRST_VOLUME_RE.finditer(text) if str(found) in m.group(0)), found)
        if (old := oldest_issue(text)) and data_year - old[0] >= MIN_JOURNAL_AGE_YEARS:
            shoot("site_kurulus_yili.png", "5 senedir yayınlandığını gösteren kanıt (arşivde eklenebilir)",
                  "founded_year_screenshot", [old[1], str(old[0])], False)
            res.notes.append(f"Arşivdeki en eski sayı {old[0]} yılına ait (1. cilt sitede yok): dergi en az o yıldan "
                             "beri yayımlanıyor.")
            return year or old[0]
    site = str(res.fields["site"])
    for url in dict.fromkeys(filter(None, [pages.get("about"), *([site, *home_candidates(site)] if year else [])])):
        text = open_url(page, url)
        if (found := founded_year(text)) and (m := FOUNDED_RE.search(text)):
            res.notes.append("Kuruluş yılı sitedeki bir ifadeden alındı: yayınevinin değil derginin yılı olduğunu "
                             "kontrol edin.")
            return shot(m, found)
    return year
