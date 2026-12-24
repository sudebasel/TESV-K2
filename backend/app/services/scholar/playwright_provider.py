"""Google Scholar - Playwright gerçeklemesi (Sorumlu: Öğrenci 1).

Kullanılan sayfalar (seçiciler: parsing.py):
  Yazar arama  : /citations?view_op=search_authors&mauthors=<ad soyad>
                 Google bu sayfayı artık çoğunlukla giriş yapmış kullanıcıya gösteriyor. Giriş istenirse
                 /scholar?q=author:"<ad soyad>" sonuçlarındaki profil bağlantılarından adaylar bulunur ve
                 her adayın herkese açık profil sayfası okunur.
  Yayın listesi: /citations?user=<id>&cstart=0&pagesize=100&sortby=pubdate
  Atıflar      : /scholar?cites=<cites_id>&as_ylo=<yıl>&as_yhi=<yıl>

Kurallar: istekler tek tek ve SCRAPE_MIN..MAX_DELAY_SEC aralıklı (cache.polite_slot), sonuçlar önbellekli.
CAPTCHA görülürse atlatmaya çalışılmaz: ScholarBlockedError -> SERPAPI_KEY varsa SerpAPI (base.get_provider).
"""
import logging
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright

from app.config import get_settings
from app.models.schemas import AuthorCandidate, CitingWork, Publication
from app.services.cache import cached_fetch, polite_slot
from app.services.scholar import parsing
from app.services.scholar.base import ScholarBlockedError, ScholarError, ScholarProvider
from app.services.scholar.citations import combine_citing_works

log = logging.getLogger(__name__)

PUBS_PER_PAGE = 100
CITES_PER_PAGE = 10
MAX_PAGES = 100
MAX_CANDIDATES = 6  # yedek yolda okunacak profil sayısı
NAV_TIMEOUT_MS = 45_000
# Container'a özel kalıcı profil (çerezler korunur; backend ve worker aynı klasörü paylaşmaz)
PROFILE_DIR = Path(tempfile.gettempdir()) / "tesvik-scholar-profile"
READY = ", ".join([parsing.RESULT, parsing.PUB_ROW, parsing.AUTHOR_CARD, parsing.PROFILE_NAME,
                   parsing.CAPTCHA, "#gs_res_ccl_mid", "#gsc_sa_ccl"])
REJECT_COOKIES = re.compile(r"^(Tümünü reddet|Reject all)$", re.I)
BLOCKED_MESSAGE = (
    "Google Scholar robot doğrulaması istedi; tarama durduruldu. Bir süre (en az 1 saat) sonra tekrar deneyin "
    "ya da .env dosyasına SERPAPI_KEY ekleyin."
)


class LoginRequired(ScholarBlockedError):
    """Sayfa yalnızca Google hesabıyla açılıyor."""


def _save_debug(page: Page, reason: str) -> None:
    folder = get_settings().data_dir / "debug"
    stem = f"scholar_{reason}_{time.strftime('%Y%m%d_%H%M%S')}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{stem}.html").write_text(page.content(), "utf-8")
        page.screenshot(path=folder / f"{stem}.png")
    except (OSError, PlaywrightError) as e:
        log.warning("Hata ayıklama kaydı alınamadı: %s", e)


def _load(page: Page, url: str) -> str:
    response = page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    if urlsplit(page.url).hostname == "consent.google.com":
        page.get_by_role("button", name=REJECT_COOKIES).first.click()
        page.wait_for_url(lambda u: urlsplit(u).hostname != "consent.google.com", timeout=NAV_TIMEOUT_MS)
    if urlsplit(page.url).hostname == "accounts.google.com":
        raise LoginRequired("Bu Scholar sayfası Google girişi istiyor.")
    status = response.status if response else 200
    html = page.content()
    if status in (403, 429) or parsing.is_blocked(html, page.url):
        _save_debug(page, "engel")
        raise ScholarBlockedError(BLOCKED_MESSAGE)
    if status >= 400:
        _save_debug(page, f"http{status}")
        raise ScholarError(f"Google Scholar HTTP {status} döndürdü.")
    try:
        page.wait_for_selector(READY, state="attached", timeout=10_000)
    except PlaywrightError:
        _save_debug(page, "beklenmeyen")
        raise ScholarError("Google Scholar sayfası beklenen biçimde açılmadı (site yapısı değişmiş olabilir).") from None
    html = page.content()
    if parsing.is_blocked(html, page.url):
        _save_debug(page, "engel")
        raise ScholarBlockedError(BLOCKED_MESSAGE)
    return html


def fetch_page(url: str) -> str:
    """Tek sayfayı headless Chromium ile getirir. Sırasını bekler; aynı anda ikinci Scholar isteği gitmez."""
    with polite_slot("scholar.google.com"), sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                PROFILE_DIR, headless=True, locale="tr-TR", timezone_id="Europe/Istanbul",
                viewport={"width": 1366, "height": 900}, user_agent=_user_agent(p.chromium),
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                return _load(page, url)
            finally:
                context.close()
        except PlaywrightError as e:
            raise ScholarError(f"Google Scholar'a ulaşılamadı: {e.message.splitlines()[0]}") from None


_ua: str | None = None


def _user_agent(chromium) -> str:
    """Kurulu Chromium sürümüne uygun masaüstü User-Agent (elle yazılan sürüm zamanla eskir)."""
    global _ua
    if _ua is None:
        browser = chromium.launch(headless=True)
        try:
            _ua = browser.new_page().evaluate("navigator.userAgent").replace("HeadlessChrome", "Chrome")
        finally:
            browser.close()
    return _ua


def _get(path: str, **params) -> str:
    url = f"{parsing.BASE}{path}?{urlencode({**params, 'hl': 'tr'})}"
    return cached_fetch(url, lambda: fetch_page(url))


class PlaywrightScholarProvider(ScholarProvider):
    def search_authors(self, name: str) -> list[AuthorCandidate]:
        try:
            return parsing.parse_author_search(_get("/citations", view_op="search_authors", mauthors=name))
        except LoginRequired:
            log.info("Yazar arama sayfası giriş istiyor; profil bağlantılarından aranıyor")
        found = parsing.parse_profile_links(_get("/scholar", q=f'author:"{name}"'), name)
        profiles = [parsing.parse_profile(self._profile_page(user), user) for user in found[:MAX_CANDIDATES]]
        return [p for p in profiles if p and parsing.name_matches(name, p.name)]

    @staticmethod
    def _profile_page(scholar_id: str, start: int = 0) -> str:
        return _get("/citations", user=scholar_id, cstart=start, pagesize=PUBS_PER_PAGE, sortby="pubdate")

    def list_publications(self, scholar_id: str) -> list[Publication]:
        pubs: dict[str, Publication] = {}
        for page in range(MAX_PAGES):
            rows = parsing.parse_publications(self._profile_page(scholar_id, page * PUBS_PER_PAGE))
            pubs.update((p.id, p) for p in rows)
            if len(rows) < PUBS_PER_PAGE:
                break
        return list(pubs.values())

    def list_citing_works(self, publication: Publication, year: int) -> list[CitingWork]:
        works: list[CitingWork] = []
        cites = parsing.cites_id(publication.cited_by_url)
        if cites and publication.cited_by_count != 0:  # atıfsız yayın için Scholar'a gidilmez
            for page in range(MAX_PAGES):
                html = _get("/scholar", cites=cites, as_ylo=year, as_yhi=year, start=page * CITES_PER_PAGE)
                found = parsing.parse_citing_works(html, publication.id, year)
                works += found
                if len(found) < CITES_PER_PAGE:
                    break
        return combine_citing_works(publication, year, works)
