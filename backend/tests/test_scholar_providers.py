import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import CitingWork, Publication
from app.services.metadata import sources
from app.services.metadata.sources import Record
from app.services.scholar import base, citations, playwright_provider, serpapi_provider
from app.services.scholar.base import FallbackProvider, ScholarBlockedError, ScholarError, get_provider
from app.services.scholar.playwright_provider import LoginRequired, PlaywrightScholarProvider
from app.services.scholar.serpapi_provider import SerpApiProvider

OLD_PUB = Publication(id="p1", title="Eski yayın hakkında bir çalışma", year=2015, cited_by_count=3,
                      cited_by_url="https://scholar.google.com/scholar?cites=42")


@pytest.fixture(autouse=True)
def reset(isolated, monkeypatch):
    monkeypatch.setattr(FallbackProvider, "_blocked_until", 0.0)
    monkeypatch.setattr(citations, "openalex_citing_works", lambda pub, year: [])


@pytest.fixture
def pages(monkeypatch):
    """fetch_page yerine kayıtlı sayfalar: (url parçası, html ya da hata) sırayla denenir."""
    routes, fetched = [], []

    def fake(url):
        fetched.append(url)
        for part, reply in routes:
            if part in url:
                if isinstance(reply, Exception):
                    raise reply
                return reply
        raise AssertionError(url)

    monkeypatch.setattr(playwright_provider, "fetch_page", fake)
    return routes, fetched


def rows(count: int, start: int = 0) -> str:
    return "<table>" + "".join(
        f'<tr class="gsc_a_tr"><td><a class="gsc_a_at" href="/citations?citation_for_view=U:{i}">Yayın {i}</a></td></tr>'
        for i in range(start, start + count)) + "</table>"


# ---------------------------------------------------------------- Playwright
def test_author_search_page(pages, html):
    pages[0].append(("view_op=search_authors", html("scholar_author_search.html")))
    assert len(PlaywrightScholarProvider().search_authors("Ahmet Yılmaz")) == 2


def test_author_search_uses_public_profiles_when_login_required(pages, html):
    pages[0].extend([("view_op=search_authors", LoginRequired("giriş")),
                     ("q=author", html("scholar_cites.html")),
                     ("user=AAAAAAAAAAAJ", html("scholar_profile.html"))])
    [a] = PlaywrightScholarProvider().search_authors("Ahmet Yılmaz")
    assert a.scholar_id == "AAAAAAAAAAAJ" and a.affiliation


def test_publication_list_paging_and_cache(pages):
    pages[0].extend([("cstart=0", rows(100)), ("cstart=100", rows(20, 100))])
    provider = PlaywrightScholarProvider()
    assert len(provider.list_publications("U")) == 120
    assert len(provider.list_publications("U")) == 120
    assert len(pages[1]) == 2  # ikinci çağrı önbellekten


def test_citations_of_old_publication_filtered_by_year(pages, html):
    """Madde 6 kontrolü: 2015 yayınına 2026'da yapılan atıflar istenir."""
    pages[0].append(("cites=42", html("scholar_cites.html")))
    works = PlaywrightScholarProvider().list_citing_works(OLD_PUB, 2026)
    assert len(works) == 3 and all(w.year == 2026 for w in works)
    assert "as_ylo=2026&as_yhi=2026" in pages[1][0]


def test_uncited_publication_is_not_requested(pages):
    pub = OLD_PUB.model_copy(update={"cited_by_count": 0})
    assert PlaywrightScholarProvider().list_citing_works(pub, 2026) == [] and pages[1] == []


# ---------------------------------------------------------------- SerpAPI
def test_serpapi(monkeypatch):
    def fake(**p):
        if p["engine"] == "google_scholar_author":
            return {"author": {"name": "Ahmet Yılmaz", "affiliations": "Örnek Üniversitesi",
                               "email": "Verified email at ornek.edu.tr", "thumbnail": "https://example.org/f.png",
                               "interests": [{"title": "Enerji"}]},
                    "cited_by": {"table": [{"citations": {"all": 1412, "since_2021": 900}}, {"h_index": {"all": 9}}]},
                    "articles": [{"title": "Demo", "citation_id": "U:1", "authors": "A Yılmaz, M Kaya",
                                  "publication": "Demo Journal 12 (3), 100-110, 2026", "year": "2026",
                                  "cited_by": {"value": 5, "cites_id": "42"}},
                                 {"title": "Atıfsız", "citation_id": "U:2", "year": "", "cited_by": {"value": None}}]}
        return {"organic_results": [{
            "title": "Atıf", "result_id": "r1", "link": "https://example.org/r1",
            "publication_info": {"summary": "A Yılmaz, B Demir - Demo Energy, 2026 - Elsevier",
                                 "authors": [{"name": "A Yılmaz", "author_id": "U"}]},
            "inline_links": {"cited_by": {"total": 2, "link": "https://scholar.google.com/scholar?cites=7"}},
            "resources": [{"file_format": "PDF", "link": "https://example.org/r1.pdf"}]}]}

    monkeypatch.setattr(serpapi_provider, "_get", fake)
    p = SerpApiProvider()
    [a] = p.search_authors("Ahmet Yılmaz")
    assert (a.scholar_id, a.email_domain, a.cited_by_total) == ("U", "ornek.edu.tr", 1412)
    first, second = p.list_publications("U")
    assert (first.venue, first.volume, first.pages, first.year) == ("Demo Journal", "12", "100-110", 2026)
    assert second.cited_by_count == 0 and second.year is None
    [c] = p.list_citing_works(first, 2026)
    assert (c.authors, c.venue, c.pdf_url) == (["A Yılmaz", "B Demir"], "Demo Energy", "https://example.org/r1.pdf")


def test_serpapi_key_and_error_messages(isolated, monkeypatch):
    with pytest.raises(ScholarError, match="SERPAPI_KEY"):
        SerpApiProvider().list_publications("U")
    monkeypatch.setattr(isolated, "serpapi_key", "GIZLI")
    monkeypatch.setattr(serpapi_provider, "cached_json",
                        lambda *a, **k: {"error": "Google hasn't returned any results for this query."})
    assert SerpApiProvider().list_publications("U") == []


# ---------------------------------------------------------------- Yedekleme
def test_fallback_after_block(isolated, monkeypatch):
    monkeypatch.setattr(isolated, "scholar_provider", "playwright")
    assert isinstance(get_provider(), PlaywrightScholarProvider)
    monkeypatch.setattr(isolated, "serpapi_key", "K")
    calls = []

    def blocked(self, name):
        calls.append(name)
        raise ScholarBlockedError("captcha")

    monkeypatch.setattr(PlaywrightScholarProvider, "search_authors", blocked)
    monkeypatch.setattr(SerpApiProvider, "search_authors", lambda self, name: ["serpapi"])
    assert get_provider().search_authors("A B") == ["serpapi"]
    assert get_provider().search_authors("A B") == ["serpapi"]
    assert calls == ["A B"]  # engelden sonra Scholar'a hemen tekrar gidilmez


def test_block_is_reported_to_user(isolated, monkeypatch, pages):
    monkeypatch.setattr(isolated, "scholar_provider", "playwright")
    pages[0].append(("", ScholarBlockedError(playwright_provider.BLOCKED_MESSAGE)))
    r = TestClient(app).get("/api/authors/search", params={"name": "Ahmet Yılmaz"})
    assert r.status_code == 503 and "SERPAPI_KEY" in r.json()["detail"]
    assert issubclass(ScholarBlockedError, base.ScholarError)


# ---------------------------------------------------------------- Çapraz kontrol / tekilleştirme
def work(i, title, **kw):
    return CitingWork(id=i, title=title, year=kw.pop("year", 2026), cited_publication_id="p1", **kw)


def test_combine_merges_duplicates_and_filters_year(monkeypatch):
    scholar = [work("s1", "Solar heat pumps in Burdur region", authors=["A Yılmaz"]),
               work("s2", "Only in Scholar results list")]
    monkeypatch.setattr(citations, "openalex_citing_works", lambda pub, year: [
        work("o1", "Solar Heat Pumps in Burdur Region", authors=["Ahmet Yılmaz", "B Kaya"], doi="10.1234/a"),
        work("o2", "Only in OpenAlex results list", doi="10.1234/b"),
        work("o3", "Published in another year entirely", year=2025)])
    result = citations.combine_citing_works(OLD_PUB, 2026, scholar)
    assert [w.id for w in result] == ["s1", "s2", "o2"]
    assert result[0].doi == "10.1234/a" and len(result[0].authors) == 2


def test_different_dois_are_different_works():
    a, b = work("1", "Editorial introduction", doi="10.1234/a"), work("2", "Editorial introduction", doi="10.1234/b")
    assert len(citations.dedupe([a, b])) == 2


def test_openalex_cross_check(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(sources, "openalex_search",
                        lambda t: [Record(title=OLD_PUB.title, any_year=2015, openalex_id="W1")])
    monkeypatch.setattr(sources, "openalex_citing", lambda w, y: [
        Record(title="Atıf yapan", any_year=y, openalex_id="W2", venues=["Demo Kongresi"], kind="article")])
    [w] = citations.openalex_citing_works(OLD_PUB, 2026)
    assert w.id == "openalex:W2" and w.work_type.value == "proceedings"
