"""Yayın / atıf uçları gerçek modda: basım yılı kuralı ve gereksiz dergi taramasının önlenmesi."""
import pytest
from fastapi.testclient import TestClient

from app.api import routes_authors
from app.config import get_settings
from app.main import app
from app.models.schemas import CitingWork, IndexType, JournalInfo, Publication, WorkType

JOURNAL = JournalInfo(title="Dergi", issn="0196-8904")


def _work(cls=Publication, **kw):
    base = {"id": "1", "title": "T", "authors": ["Başka Yazar"], "year": 2026, "volume": "1", "issue": "2",
            "work_type": WorkType.JOURNAL_ARTICLE, "journal": JOURNAL}
    return cls(**base | kw)


@pytest.fixture
def api(monkeypatch):
    """(istemci, taranan dergiler, sağlayıcı verisi)"""
    data, scanned = {"pubs": [], "citing": []}, []

    class Provider:
        def list_publications(self, scholar_id):
            return data["pubs"]

        def list_citing_works(self, pub, year):
            return data["citing"]

    def resolve(journal, data_year=None, refresh=False):
        scanned.append((journal.issn, data_year))
        return journal.model_copy(update={"indexes": [IndexType.SCIE],
                                          "index_evidence_urls": {"SCIE": "https://mjl.clarivate.com/kanit"}})

    monkeypatch.setattr(get_settings(), "scholar_provider", "playwright")
    monkeypatch.setattr(get_settings(), "require_db_login", False)
    monkeypatch.setattr(routes_authors, "get_provider", Provider)
    monkeypatch.setattr("app.services.metadata.enrich.enrich_publication", lambda p: data.get("enriched", {}).get(p.id, p))
    monkeypatch.setattr("app.services.metadata.enrich.enrich_citing_work", lambda w: w)
    monkeypatch.setattr("app.services.index.resolver.resolve_indexes", resolve)
    return TestClient(app), scanned, data


def test_article_online_2025_printed_2026_is_listed_under_2026(api):
    client, scanned, data = api
    data["pubs"] = [_work(year=2025), _work(id="2", year=2020)]
    data["enriched"] = {"1": _work(year=2026, online_year=2025)}
    rows = client.get("/api/authors/X/publications", params={"year": 2026}).json()
    assert [r["publication"]["id"] for r in rows] == ["1"]
    assert rows[0]["evaluation"]["decision"] == "accepted"
    assert "Erken görünüm 2025" in rows[0]["evaluation"]["reasons"][0]
    assert scanned == [("0196-8904", 2026)]
    index_item = next(i for i in rows[0]["evaluation"]["evidence_plan"] if i["kind"] == "index_screenshot")
    assert index_item["source_url"] == "https://mjl.clarivate.com/kanit"


def test_journal_is_scanned_once_and_only_for_citations_that_can_count(api):
    client, scanned, data = api
    data["pubs"] = [_work()]
    citing = {"cls": CitingWork, "cited_publication_id": "1"}
    data["citing"] = [_work(**citing, id="a"), _work(**citing, id="b"),
                      _work(**citing, id="bildiri", work_type=WorkType.PROCEEDINGS),
                      _work(**citing, id="kendine", authors=["Ayşe Örnek"], journal=JournalInfo(title="K", issn="1111-1111")),
                      _work(**citing, id="erken", volume=None, journal=JournalInfo(title="E", issn="2222-2222"))]
    rows = client.get("/api/authors/X/citations", params={"year": 2026, "author_name": "Ayşe Örnek"}).json()
    assert [r["evaluation"]["decision"] for r in rows] == ["accepted", "accepted", "rejected", "rejected", "rejected"]
    assert scanned == [("0196-8904", 2026)]


def test_unreachable_shared_browser_gives_503(api, monkeypatch):
    client, _, data = api
    data["pubs"] = [_work()]

    def broken(*a, **kw):
        raise ConnectionError("browser")

    monkeypatch.setattr("app.services.index.resolver.resolve_indexes", broken)
    r = client.get("/api/authors/X/publications", params={"year": 2026})
    assert r.status_code == 503 and "tarayıcı" in r.json()["detail"]
