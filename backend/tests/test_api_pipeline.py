"""Gerçek modda akış kararları: Yol A / Yol B seçimi, hata -> kullanıcı adımı eşlemesi, dosya paylaşımı."""
from pathlib import Path

import pytest

from app.config import get_settings
from app.models.schemas import (
    CitationRow,
    CitingWork,
    EvidenceKind,
    IndexType,
    JobKind,
    JournalInfo,
    Publication,
    WorkType,
)
from app.core.rules import evaluate_citation
from app.pipeline import evidence, prepare
from app.pipeline.mock_evidence import MockSources, draw_article, draw_screen
from app.pipeline.models import PrepareRequest, ScanResult
from app.services.dbsession.browser import DbLoginRequired
from app.services.dbsession.common import GuidedStepRequired
from app.services.pdf.fetch import PdfUnavailableError

CITED = Publication(id="p", title="Performance analysis of solar assisted heat pumps", authors=["Ayşe Örnek"], year=2020,
                    work_type=WorkType.JOURNAL_ARTICLE)


def _row(n: int, *indexes: IndexType, cited=CITED) -> CitationRow:
    citing = CitingWork(id=f"c{n}", title=f"Fictional citing study about topic number {n * 1111}", authors=["Can Tan"],
                        year=2026, volume="1", issue="1", work_type=WorkType.JOURNAL_ARTICLE, cited_publication_id=cited.id,
                        journal=JournalInfo(title=f"Dergi {n}", issn=f"0000-000{n}", indexes=list(indexes)))
    return CitationRow(citing=citing, cited=cited, evaluation=evaluate_citation(citing, cited, "Ayşe Örnek", 2026))


class ListSources(MockSources):
    """Atıf listesi görüntüsünde yalnızca ``shown`` başlıkları bulunur."""

    shown: list[str] = []
    second_page: list[str] = []
    error: Exception | None = None

    def report(self, item, out_dir, cited, applicant, year):
        if self.error:
            raise self.error
        path = draw_screen(out_dir / "rapor.png", item.label, self.shown, f"PUBYEAR IS {year}")
        if self.second_page:
            draw_screen(out_dir / "rapor_s2.png", item.label, self.second_page, "2. sayfa")
        item.file_path, item.done = str(path), True
        return path


@pytest.fixture
def run(isolated, monkeypatch):
    def go(rows, databases, **attrs):
        for name, value in ({"shown": [], "second_page": [], "error": None} | attrs).items():
            monkeypatch.setattr(ListSources, name, value)
        monkeypatch.setattr(prepare, "open_sources", ListSources)
        req = PrepareRequest(kind=JobKind.CITATIONS, scholar_id="X", author_name="Ayşe Örnek", data_year=2026)
        job = prepare.Preparation("job-1", req, lambda *a: None)
        return job.run(ScanResult(kind=JobKind.CITATIONS, citations=rows), databases)

    return go


def _keys(result):
    return [r.key for r in result.records]


def test_citation_seen_in_wos_list_is_not_documented_twice(run):
    rows = [_row(1, IndexType.SCIE), _row(2, IndexType.SCIE), _row(3, IndexType.TR_DIZIN)]
    result = run(rows, ["wos"], shown=[rows[0].citing.title])
    # c2 listede görünmüyor, c3 WoS dışı -> ikisi de Yol A
    assert _keys(result) == ["wos:SCIE:p", "p::c2", "p::c3"]
    assert "1 atıf" in result.notes[0]


def test_wos_index_filter_is_single_so_each_index_gets_its_own_list(run):
    rows = [_row(1, IndexType.SCIE), _row(2, IndexType.SSCI)]
    assert _keys(run(rows, ["wos"], shown=[r.citing.title for r in rows])) == ["wos:SCIE:p", "wos:SSCI:p"]


def test_citation_on_second_list_page_counts_and_page_is_in_pdf(run):
    rows = [_row(1, IndexType.SCIE), _row(2, IndexType.SCIE)]
    result = run(rows, ["wos"], shown=[rows[0].citing.title], second_page=[rows[1].citing.title])
    assert _keys(result) == ["wos:SCIE:p"]
    import pymupdf

    with pymupdf.open(get_settings().data_dir / result.records[0].file) as doc:
        assert doc.page_count == 3  # ilk sayfa + 2 liste sayfası


def test_scopus_list_also_proves_another_index(run):
    """Kılavuz s.13 m.5: yalnız Scopus'ta taranan derginin atıfı bu yolla belgelenemez."""
    rows = [_row(1, IndexType.SCOPUS, IndexType.TR_DIZIN), _row(2, IndexType.SCOPUS)]
    result = run(rows, ["scopus"], shown=[r.citing.title for r in rows])
    assert _keys(result) == ["scopus:SCOPUS:p", "p::c2"]
    added = result.records[0].items[2]
    assert added.evidence.kind == EvidenceKind.INDEX_SCREENSHOT and added.journal_of.id == "c1"
    assert "TRdizin" in added.evidence.label and result.records[0].file


def test_failed_list_falls_back_to_articles_and_becomes_optional(run):
    result = run([_row(1, IndexType.SCIE)], ["wos"], error=GuidedStepRequired("wos", ["Filtreleri uygulayın"], "https://x"))
    assert _keys(result) == ["wos:SCIE:p", "p::c1"]
    assert result.records[0].optional and result.records[0].items[1].instructions == ["Filtreleri uygulayın"]
    assert result.records[1].status.value == "done"


def test_no_open_database_means_only_articles(run):
    assert _keys(run([_row(1, IndexType.SCIE)], [])) == ["p::c1"]


@pytest.mark.parametrize(("error", "status"), [
    (PdfUnavailableError("https://x", ["HTTP 403"]), "upload"),
    (DbLoginRequired("süre doldu"), "login"),
    (RuntimeError("beklenmeyen"), "error"),
])
def test_errors_become_user_steps(isolated, monkeypatch, tmp_path, error, status):
    def fail(*a, **kw):
        raise error

    monkeypatch.setattr(evidence, "download_pdf", fail)
    record = prepare._record(_row(1, IndexType.SCIE), 1)
    item = record.items[0]
    evidence.produce(item, record, evidence.Sources(tmp_path), tmp_path / "out", "Ayşe Örnek", 2026)
    assert item.status.value == status and item.message


def test_pdf_is_downloaded_once_per_article(isolated, monkeypatch, tmp_path):
    row, calls = _row(1, IndexType.SCIE), []

    def download(url, dst: Path):
        calls.append(url)
        return draw_article(row.citing, CITED, dst)

    monkeypatch.setattr(evidence, "download_pdf", download)
    record, sources = prepare._record(row, 1), evidence.Sources(tmp_path)
    for item in record.items[:2]:
        evidence.produce(item, record, sources, tmp_path / "out", "Ayşe Örnek", 2026)
    assert [i.status.value for i in record.items[:2]] == ["done", "done"] and len(calls) == 1


def test_manually_chosen_index_without_proof_is_a_guided_step(isolated, monkeypatch, tmp_path):
    """Dizin elle seçildi ama taramada kanıtı yok: kanıtsız belge üretilmez, kullanıcı sayfayı kaydeder."""
    def no_proof(*a, **kw):
        raise ValueError("kanıt sayfası yok")

    monkeypatch.setattr("app.services.index.resolver.capture_evidence", no_proof)
    record = prepare._record(_row(1, IndexType.SCIE), 1)
    item = record.items[2]
    evidence.produce(item, record, evidence.Sources(tmp_path), tmp_path / "out", "Ayşe Örnek", 2026)
    assert item.status.value == "guided" and item.database == "mjl"


def test_short_title_is_never_treated_as_listed():
    assert not prepare.listed("Energy policy in the European Union", "Energy")
    assert prepare.listed("1  Fictional citing study\nabout topic number 1111  2026", "Fictional citing study about topic number 1111")
