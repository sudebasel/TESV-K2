import json
from pathlib import Path

import pytest

from app.core.rules import evaluate_citation, evaluate_publication
from app.models.schemas import CitingWork, Decision, Publication, WorkType
from app.services.cache import FetchError
from app.services.metadata import enrich, matching, sources
from app.services.metadata.sources import Record

JSON = Path(__file__).parent / "fixtures" / "json"
TITLE = "Heat pumps & solar collectors in cold climates"


def crossref_record(**changes) -> Record:
    item = json.loads((JSON / "crossref_article.json").read_text("utf-8"))["message"]
    return sources.parse_crossref({**item, **changes})


def openalex_record() -> Record:
    return sources.parse_openalex(json.loads((JSON / "openalex_article.json").read_text("utf-8")))


@pytest.fixture
def api(monkeypatch):
    """Tüm dış kaynaklar 'bulunamadı' der; test gerekeni değiştirir."""
    for name, value in {"crossref_by_doi": None, "openalex_by_doi": None, "crossref_search": [],
                        "openalex_search": [], "openalex_source_homepage": None, "unpaywall_pdf": None}.items():
        monkeypatch.setattr(sources, name, lambda *_, v=value: v)
    return lambda name, value: monkeypatch.setattr(sources, name, lambda *_: value)


def citing(**kw) -> CitingWork:
    return CitingWork(**{"id": "c", "title": TITLE, "authors": ["A Yılmaz"], "year": 2026,
                         "cited_publication_id": "p", **kw})


def test_crossref_parsing():
    r = crossref_record()
    assert r.title == "Heat pumps & <i>solar</i> collectors in cold climates"
    assert (r.doi, r.print_year, r.online_year) == ("10.5555/demo.1", 2026, 2025)
    assert (r.issn, r.eissn) == ("1234-5678", "8765-4321")
    assert r.authors == ["Ahmet Yılmaz", "Mehmet Kaya", "Demo Consortium"]


def test_openalex_parsing():
    r = openalex_record()
    assert (r.openalex_id, r.source_id, r.source_type) == ("W100", "S1", "journal")
    assert r.pages == "100-110" and r.authors == ["Ahmet Yılmaz", "Mehmet Kaya"]


def test_early_view_article_is_listed_in_print_year_with_note(api):
    """Madde 5 kontrolü: 2025'te online, 2026'da basılan makale 2026'da listelenir ve gerekçede not görünür."""
    api("crossref_search", [crossref_record()])
    api("openalex_by_doi", openalex_record())
    api("openalex_source_homepage", "https://example.org/journal")
    pub = Publication(id="p", title=TITLE, authors=["A Yılmaz"], year=2025)

    assert enrich.enrich_publications_for_year([pub], 2025) == []
    [p] = enrich.enrich_publications_for_year([pub], 2026)
    assert (p.year, p.online_year, p.volume, p.issue, p.pages) == (2026, 2025, "12", "3", "100-110")
    assert p.work_type == WorkType.JOURNAL_ARTICLE and p.openalex_id == "W100"
    assert p.pdf_url == "https://example.org/demo1.pdf"
    assert (p.journal.issn, p.journal.eissn, p.journal.homepage_url) == (
        "1234-5678", "8765-4321", "https://example.org/journal")
    assert any("Erken görünüm 2025" in r for r in evaluate_publication(p, 2026).reasons)
    assert pub.year == 2025  # girdi değişmez


def test_scholar_issue_year_kept_when_publisher_gives_only_online_date(api):
    api("crossref_search", [crossref_record(**{"published-print": None})])
    p = enrich.enrich_publication(Publication(id="p", title=TITLE, year=2026))
    assert (p.year, p.online_year) == (2026, 2025)


def test_unmatched_or_unreachable_stays_unknown(api, monkeypatch):
    def down(*_):
        raise FetchError("HTTP 503")

    monkeypatch.setattr(sources, "crossref_search", down)
    w = enrich.enrich_citing_work(citing(venue="Some Journal"))
    assert w.work_type == WorkType.UNKNOWN
    assert evaluate_citation(w, Publication(id="p", title="x"), "Zeynep Ak", 2026).decision == Decision.MANUAL_CHECK


def test_preprint_twin_does_not_overwrite_journal_version(api):
    pre = Record(title=TITLE, authors=["Ahmet Yılmaz", "Mehmet Kaya"], kind="preprint", any_year=2025,
                 venues=["arXiv"], openalex_id="W9")
    api("openalex_search", [pre])
    w = enrich.enrich_citing_work(citing(venue="Demo Journal of Energy"))
    assert w.work_type == WorkType.UNKNOWN and w.year == 2026 and w.venue == "Demo Journal of Energy"
    assert enrich.enrich_citing_work(citing(venue="arXiv preprint")).work_type == WorkType.PREPRINT
    api("openalex_search", [pre, openalex_record()])
    assert enrich.enrich_citing_work(citing()).openalex_id == "W100"


def test_proceedings_citation_is_rejected(api):
    """Madde 7 kontrolü."""
    api("crossref_search", [crossref_record(type="proceedings-article")])
    w = enrich.enrich_citing_work(citing())
    result = evaluate_citation(w, Publication(id="p", title="x"), "Zeynep Ak", 2026)
    assert result.decision == Decision.REJECTED and "bildiri" in result.reasons[0]


def test_self_citation_found_through_completed_author_list(api):
    api("crossref_search", [crossref_record()])
    w = enrich.enrich_citing_work(citing())  # Scholar yalnızca ilk yazarı göstermişti
    result = evaluate_citation(w, Publication(id="p", title="x"), "Mehmet Kaya", 2026)
    assert result.decision == Decision.REJECTED and "Kendine atıf" in result.reasons[0]


@pytest.mark.parametrize("args,expected", [
    ({"crossref_type": "journal-article", "venues": ["Energy"]}, WorkType.JOURNAL_ARTICLE),
    ({"crossref_type": "journal-article", "openalex_type": "review"}, WorkType.REVIEW),
    ({"crossref_type": "proceedings-article"}, WorkType.PROCEEDINGS),
    ({"crossref_type": "journal-article", "source_type": "conference"}, WorkType.PROCEEDINGS),
    ({"crossref_type": "journal-article", "venues": ["Journal of Physics: Conference Series"]}, WorkType.PROCEEDINGS),
    ({"crossref_type": "book-chapter", "venues": ["Lecture Notes", "Proceedings of the 5th Symposium"]},
     WorkType.PROCEEDINGS),
    ({"venues": ["9. Ulusal Enerji Sempozyumu"]}, WorkType.PROCEEDINGS),
    ({"venues": ["Bildiriler Kitabı"]}, WorkType.PROCEEDINGS),
    ({"venues": ["Uluslararası Mühendislik Kongresi"]}, WorkType.PROCEEDINGS),
    # Adında Proceedings geçen gerçek dergiler
    ({"crossref_type": "journal-article", "venues": ["Proceedings of the National Academy of Sciences"]},
     WorkType.JOURNAL_ARTICLE),
    ({"crossref_type": "journal-article", "venues": ["Proceedings of the IEEE"]}, WorkType.JOURNAL_ARTICLE),
    ({"crossref_type": "journal-article", "venues": ["Proceedings of the IEEE Conference on Vision"]},
     WorkType.PROCEEDINGS),
    ({"crossref_type": "journal-article", "venues": ["Procedia Computer Science"]}, WorkType.UNKNOWN),
    ({"crossref_type": "book-chapter"}, WorkType.BOOK_CHAPTER),
    ({"crossref_type": "monograph"}, WorkType.BOOK),
    ({"openalex_type": "dissertation"}, WorkType.THESIS),
    ({"openalex_type": "article", "source_type": "journal"}, WorkType.JOURNAL_ARTICLE),
    ({"openalex_type": "article", "source_type": "repository"}, WorkType.UNKNOWN),
    ({"venues": ["arXiv preprint arXiv:2601.00001"]}, WorkType.PREPRINT),
    ({"venues": ["Some Journal"]}, WorkType.UNKNOWN),
    ({}, WorkType.UNKNOWN),
])
def test_classification(args, expected):
    assert matching.classify(**args) == expected


def test_same_work():
    def same(title, year=2026, authors=()):
        return matching.is_same_work(TITLE, 2026, ["A Yılmaz"], title, year, list(authors))

    assert same("Heat Pumps &amp; Solar Collectors in Cold Climates".replace("&amp;", "and"), 2025)
    assert same(TITLE, 2026, ["Yilmaz, Ahmet"])
    assert not same(TITLE, 2024)
    assert not same("Heat pumps")  # alt küme eşleşmesi
    assert not same(TITLE, 2026, ["Jane Doe"])


def test_openalex_citing_reads_all_pages(isolated, monkeypatch):
    pages = {1: [{"id": f"https://openalex.org/W{i}", "title": "t"} for i in range(100)],
             2: [{"id": "https://openalex.org/W100", "title": "t"}]}
    seen = []

    def fake(url, params):
        seen.append(params["filter"])
        return {"meta": {"count": 101}, "results": pages[params["page"]]}

    monkeypatch.setattr(sources, "cached_json", fake)
    assert len(sources.openalex_citing("W1", 2026)) == 101
    assert seen == ["cites:W1,publication_year:2026"] * 2
