"""Scholar HTML'ini ortak modellere çevirme (Sorumlu: Öğrenci 1). Ağ erişimi yoktur.

Site değişirse yalnızca aşağıdaki seçiciler düzeltilir; testler tests/fixtures/html/scholar_*.html ile çalışır.
"""
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from app.core.names import normalize_name, same_person
from app.models.schemas import AuthorCandidate, CitingWork, Publication

BASE = "https://scholar.google.com"

# Yazar arama (view_op=search_authors)
AUTHOR_CARD = ".gsc_1usr"
AUTHOR_NAME = ".gs_ai_name a"
AUTHOR_AFFILIATION = ".gs_ai_aff"
AUTHOR_EMAIL = ".gs_ai_eml"
AUTHOR_CITED_BY = ".gs_ai_cby"
AUTHOR_INTEREST = ".gs_ai_int a"
# Profil sayfası (citations?user=...)
PROFILE_NAME = "#gsc_prf_in"
PROFILE_AFFILIATION = ".gsc_prf_il"
PROFILE_EMAIL = "#gsc_prf_ivh"
PROFILE_PHOTO = "#gsc_prf_pup-img"
PROFILE_INTEREST = "#gsc_prf_int a"
PROFILE_CITED_BY = "#gsc_rsb_st td.gsc_rsb_std"
PUB_ROW = "tr.gsc_a_tr"
PUB_TITLE = "a.gsc_a_at"
PUB_GRAY = "div.gs_gray"
PUB_CITED_BY = "a.gsc_a_ac"
PUB_YEAR = ".gsc_a_y .gsc_a_h"
# Arama sonuçları (scholar?cites=... ve scholar?q=...)
RESULT = "div.gs_r.gs_or.gs_scl"
RESULT_TITLE = "h3.gs_rt"
RESULT_BYLINE = ".gs_a"
RESULT_PDF = ".gs_or_ggsm a"
PROFILE_LINK = 'a[href*="/citations?user="]'
# Engel
CAPTCHA = "#gs_captcha_ccl, #gs_captcha_f, #captcha-form, .g-recaptcha"
BLOCK_TEXT = re.compile(r"unusual traffic|sıra ?dışı (?:bir )?trafik|not a robot|robot olmadığınızı", re.I)


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def _text(node: Tag | None) -> str | None:
    if node is None:
        return None
    text = re.sub(r"\s+", " ", node.get_text(" ", strip=True))  # \s, Scholar'ın kullandığı \xa0'ı da kapsar
    return re.sub(r" (?=[,;])", "", text).strip() or None


def _int(text: str | None) -> int | None:
    digits = re.sub(r"\D", "", text or "")
    return int(digits) if digits else None


def _query(url: str | None, name: str) -> str | None:
    return parse_qs(urlsplit(url or "").query).get(name, [None])[0]


def find_year(text: str | None) -> int | None:
    years = re.findall(r"\b(?:19|20)\d{2}\b", text or "")
    return int(years[-1]) if years else None


def email_domain(text: str | None) -> str | None:
    """'mehmetakif.edu.tr üzerinde doğrulanmış e-posta' / 'Verified email at x.edu' -> alan adı"""
    m = re.search(r"[\w-]+(?:\.[\w-]+)+", text or "")
    return m.group(0).lower() if m else None


def split_authors(text: str | None) -> list[str]:
    """'A Yılmaz, B Kaya, ...' -> ['A Yılmaz', 'B Kaya']  (Scholar'ın kısaltma işareti atılır)"""
    parts = (p.strip(" .…\xa0") for p in re.split(r"[,;]", text or ""))
    return [p for p in parts if p]


def cites_id(cited_by_url: str | None) -> str | None:
    return _query(cited_by_url, "cites")


def is_blocked(html: str, url: str = "") -> bool:
    parts = urlsplit(url)
    if parts.path.startswith("/sorry") or parts.hostname == "accounts.google.com":
        return True
    page = soup(html)
    if page.select_one(CAPTCHA):
        return True
    if page.select_one(f"{RESULT}, {PUB_ROW}, {AUTHOR_CARD}"):
        return False  # gerçek sonuç var; "unusual traffic" bir makale başlığı olabilir
    return bool(BLOCK_TEXT.search(page.get_text(" ")))


# --------------------------------------------------------------------------- Yazar
def parse_author_search(html: str) -> list[AuthorCandidate]:
    authors = []
    for card in soup(html).select(AUTHOR_CARD):
        link = card.select_one(AUTHOR_NAME)
        user = _query(link.get("href"), "user") if link else None
        if not user:
            continue
        img = card.select_one("img")
        authors.append(AuthorCandidate(
            scholar_id=user,
            name=_text(link),
            affiliation=_text(card.select_one(AUTHOR_AFFILIATION)),
            email_domain=email_domain(_text(card.select_one(AUTHOR_EMAIL))),
            photo_url=urljoin(BASE, img["src"]) if img and img.get("src") else None,
            cited_by_total=_int(_text(card.select_one(AUTHOR_CITED_BY))),
            interests=[t for a in card.select(AUTHOR_INTEREST) if (t := _text(a))],
        ))
    return authors


def parse_profile(html: str, scholar_id: str) -> AuthorCandidate | None:
    page = soup(html)
    name = _text(page.select_one(PROFILE_NAME))
    if not name:
        return None
    img = page.select_one(PROFILE_PHOTO)
    return AuthorCandidate(
        scholar_id=scholar_id,
        name=name,
        affiliation=_text(page.select_one(PROFILE_AFFILIATION)),
        email_domain=email_domain(_text(page.select_one(PROFILE_EMAIL))),
        photo_url=urljoin(BASE, img["src"]) if img and img.get("src") else None,
        cited_by_total=_int(_text(page.select_one(PROFILE_CITED_BY))),
        interests=[t for a in page.select(PROFILE_INTEREST) if (t := _text(a))],
    )


def name_matches(query: str, candidate: str) -> bool:
    """Aranan ad-soyad adaya uyuyor mu? Unvan/ikinci ad farkı ve 'A Yılmaz' kısaltması kabul edilir."""
    q, c = set(normalize_name(query).split()), set(normalize_name(candidate).split())
    if len(q & c) >= 2 and (q <= c or c <= q):
        return True
    first = candidate.split()[0] if candidate.split() else ""
    return len(first) <= 3 and first.isupper() and same_person(query, candidate)


def parse_profile_links(html: str, name: str) -> list[str]:
    """Arama sonuçlarındaki, adı uyan yazarların Scholar kimlikleri (sıklığa göre, tekrarsız)."""
    counts: dict[str, int] = {}
    for a in soup(html).select(PROFILE_LINK):
        user = _query(a.get("href"), "user")
        if user and name_matches(name, _text(a) or ""):
            counts[user] = counts.get(user, 0) + 1
    return sorted(counts, key=counts.get, reverse=True)


# --------------------------------------------------------------------------- Yayın listesi
def parse_publications(html: str) -> list[Publication]:
    pubs = []
    for row in soup(html).select(PUB_ROW):
        link = row.select_one(PUB_TITLE)
        if not link:  # "Bu profilde makale yok" satırı
            continue
        href = urljoin(BASE, link.get("href") or link.get("data-href") or "")
        gray = row.select(PUB_GRAY)
        venue = None
        if len(gray) > 1:
            for year_span in gray[1].select(".gs_oph"):
                year_span.extract()
            venue = _text(gray[1])
        cited = row.select_one(PUB_CITED_BY)
        cited_url = urljoin(BASE, cited["href"]) if cited and cited.get("href") else None
        year = find_year(_text(row.select_one(PUB_YEAR)))
        pubs.append(Publication(
            id=_query(href, "citation_for_view") or href,
            title=_text(link),
            authors=split_authors(_text(gray[0])) if gray else [],
            year=year,
            scholar_url=href,
            cited_by_url=cited_url,
            cited_by_count=_int(_text(cited)) or 0,
            **parse_venue(venue),
        ))
    return pubs


def parse_venue(text: str | None) -> dict:
    """'Journal of X 12 (3), 100-110' -> venue, volume, issue, pages. Ayrıştırılamazsa yalnızca venue."""
    m = re.fullmatch(
        r"(?P<venue>.*?\D)\s+(?P<volume>\d{1,4})(?:\s*\((?P<issue>[^)]+)\))?(?:,\s*(?P<pages>[\w.\-–]+))?", text or "")
    if not m or not (m["issue"] or m["pages"]):
        return {"venue": text}
    return {"venue": m["venue"].rstrip(" ,"), "volume": m["volume"], "issue": m["issue"], "pages": m["pages"]}


# --------------------------------------------------------------------------- Atıflar
def parse_byline(text: str | None) -> tuple[list[str], str | None, int | None]:
    """'A Yılmaz, B Kaya… - Dergi adı, 2026 - Elsevier' -> (yazarlar, dergi, yıl)"""
    parts = re.split(r"\s+[-–]\s+", text or "")
    middle = " - ".join(parts[1:-1] if len(parts) > 2 else parts[1:])
    venue = re.sub(r"(?:^|,?\s+)(?:19|20)\d{2}$", "", middle).strip(" ,…")
    return split_authors(parts[0]), venue or None, find_year(middle)


def parse_citing_works(html: str, cited_publication_id: str, year: int) -> list[CitingWork]:
    works = []
    for result in soup(html).select(RESULT):
        heading = result.select_one(RESULT_TITLE)
        if not heading:
            continue
        for tag in heading.select(".gs_ctc, .gs_ctu"):  # [PDF], [KİTAP], [ALINTI] etiketleri
            tag.extract()
        link = heading.select_one("a")
        title = _text(link or heading)
        if not title:
            continue
        authors, venue, found_year = parse_byline(_text(result.select_one(RESULT_BYLINE)))
        cited = result.select_one('a[href*="cites="]')
        pdf = result.select_one(RESULT_PDF)
        pdf_url = pdf.get("href") if pdf and "PDF" in (_text(pdf) or "").upper() else None
        url = urljoin(BASE, link["href"]) if link and link.get("href") else None
        works.append(CitingWork(
            id=result.get("data-cid") or url or title,
            title=title,
            authors=authors,
            year=found_year or year,  # sonuçlar zaten as_ylo/as_yhi ile bu yıla sınırlı
            venue=venue,
            scholar_url=url,
            cited_by_url=urljoin(BASE, cited["href"]) if cited else None,
            cited_by_count=_int(_text(cited)) or 0 if cited else 0,
            pdf_url=pdf_url,
            cited_publication_id=cited_publication_id,
        ))
    return works
