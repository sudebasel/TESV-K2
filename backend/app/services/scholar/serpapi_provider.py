"""Google Scholar - SerpAPI gerçeklemesi (Sorumlu: Öğrenci 1).

  Yazar arama : engine=google_scholar&q=author:"<ad>"  -> organic_results[].publication_info.authors[].author_id
                sonra her aday için engine=google_scholar_author -> author{name, affiliations, email, thumbnail}
                (Eski 'google_scholar_profiles' motoru kapatıldı: Google profil araması için giriş istiyor.)
  Yayınlar    : engine=google_scholar_author&author_id=<id>&num=100&start=0&sort=pubdate -> articles[]
  Atıflar     : engine=google_scholar&cites=<cites_id>&as_ylo=<yıl>&as_yhi=<yıl>&num=20 -> organic_results[]
"""
import re

from app.config import get_settings
from app.models.schemas import AuthorCandidate, CitingWork, Publication
from app.services.cache import FetchError, cached_json
from app.services.scholar import parsing
from app.services.scholar.base import ScholarError, ScholarProvider
from app.services.scholar.citations import combine_citing_works

ENDPOINT = "https://serpapi.com/search.json"
PUBS_PER_PAGE = 100
CITES_PER_PAGE = 20
MAX_PAGES = 100
MAX_CANDIDATES = 6
NO_RESULTS = re.compile(r"hasn't returned any results", re.I)


def _get(**params) -> dict:
    key = get_settings().serpapi_key
    if not key:
        raise ScholarError("SCHOLAR_PROVIDER=serpapi için .env dosyasında SERPAPI_KEY tanımlanmalı.")
    try:
        data = cached_json(ENDPOINT, {**params, "hl": "tr", "api_key": key}, timeout=60) or {}
    except FetchError as e:
        reason = {401: "API anahtarı geçersiz", 429: "aylık kota doldu"}.get(e.status, str(e))
        raise ScholarError(f"SerpAPI isteği başarısız: {reason}.") from None
    if (error := data.get("error")) and not NO_RESULTS.search(error):
        raise ScholarError(f"SerpAPI hatası: {error}")
    return data


def _author_page(scholar_id: str, start: int = 0) -> dict:
    return _get(engine="google_scholar_author", author_id=scholar_id, num=PUBS_PER_PAGE, start=start, sort="pubdate")


def _candidate(scholar_id: str, data: dict) -> AuthorCandidate | None:
    author = data.get("author") or {}
    if not author.get("name"):
        return None
    table = (data.get("cited_by") or {}).get("table") or []
    total = next((v.get("all") for row in table for v in row.values() if isinstance(v, dict)), None)
    return AuthorCandidate(
        scholar_id=scholar_id,
        name=author["name"],
        affiliation=author.get("affiliations"),
        email_domain=parsing.email_domain(author.get("email")),
        photo_url=author.get("thumbnail"),
        cited_by_total=total,
        interests=[i["title"] for i in author.get("interests") or [] if i.get("title")],
    )


def _publication(article: dict) -> Publication:
    cited = article.get("cited_by") or {}
    year = parsing.find_year(str(article.get("year") or ""))
    # "Journal of X 12 (3), 100-110, 2026": sondaki yıl ayrı alanda zaten var
    venue = re.sub(rf",?\s*{year}$", "", article.get("publication") or "") if year else article.get("publication")
    cites = cited.get("cites_id")
    return Publication(
        id=article["citation_id"],
        title=article["title"],
        authors=parsing.split_authors(article.get("authors")),
        year=year,
        scholar_url=article.get("link"),
        cited_by_url=f"{parsing.BASE}/scholar?cites={cites}" if cites else None,
        cited_by_count=cited.get("value") or 0,
        **parsing.parse_venue(venue or None),
    )


def _citing(result: dict, cited_id: str, year: int) -> CitingWork:
    info = result.get("publication_info") or {}
    authors, venue, found_year = parsing.parse_byline(info.get("summary"))
    cited = (result.get("inline_links") or {}).get("cited_by") or {}
    pdf = next((r.get("link") for r in result.get("resources") or [] if r.get("file_format") == "PDF"), None)
    # publication_info.authors yalnızca profili olanları içerebilir; tam liste özet satırındadır
    return CitingWork(
        id=result.get("result_id") or result.get("link") or result["title"],
        title=result["title"],
        authors=authors or [a["name"] for a in info.get("authors") or []],
        year=found_year or year,
        venue=venue,
        scholar_url=result.get("link"),
        cited_by_url=cited.get("link"),
        cited_by_count=cited.get("total") or 0,
        pdf_url=pdf,
        cited_publication_id=cited_id,
    )


class SerpApiProvider(ScholarProvider):
    def search_authors(self, name: str) -> list[AuthorCandidate]:
        data = _get(engine="google_scholar", q=f'author:"{name}"', num=CITES_PER_PAGE)
        counts: dict[str, int] = {}
        for result in data.get("organic_results") or []:
            for a in (result.get("publication_info") or {}).get("authors") or []:
                if a.get("author_id") and parsing.name_matches(name, a.get("name") or ""):
                    counts[a["author_id"]] = counts.get(a["author_id"], 0) + 1
        ids = sorted(counts, key=counts.get, reverse=True)[:MAX_CANDIDATES]
        found = [_candidate(i, _author_page(i)) for i in ids]
        return [c for c in found if c and parsing.name_matches(name, c.name)]

    def list_publications(self, scholar_id: str) -> list[Publication]:
        pubs: dict[str, Publication] = {}
        for page in range(MAX_PAGES):
            articles = _author_page(scholar_id, page * PUBS_PER_PAGE).get("articles") or []
            pubs.update((a["citation_id"], _publication(a)) for a in articles)
            if len(articles) < PUBS_PER_PAGE:
                break
        return list(pubs.values())

    def list_citing_works(self, publication: Publication, year: int) -> list[CitingWork]:
        works: list[CitingWork] = []
        cites = parsing.cites_id(publication.cited_by_url)
        if cites and publication.cited_by_count != 0:
            for page in range(MAX_PAGES):
                results = _get(engine="google_scholar", cites=cites, as_ylo=year, as_yhi=year,
                               num=CITES_PER_PAGE, start=page * CITES_PER_PAGE).get("organic_results") or []
                works += [_citing(r, publication.id, year) for r in results]
                if len(results) < CITES_PER_PAGE:
                    break
        return combine_citing_works(publication, year, works)
