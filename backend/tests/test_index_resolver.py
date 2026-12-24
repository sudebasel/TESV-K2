"""resolve_indexes birleşimi ve capture_evidence (Öğrenci 2, adım 9)."""
from pathlib import Path

import pytest

from app.config import get_settings
from app.models.schemas import Decision, EvaluationResult, EvidenceItem, EvidenceKind, IndexType, JournalInfo, Publication
from app.services.index import resolver
from app.services.journal_evidence.models import JournalEvidenceReport, JournalQuery, ShotOut, SourceResult


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    """Redis yerine sözlük; data_dir geçici klasör."""
    class FakeRedis(dict):
        def set(self, key, value, ex=None):
            self[key] = value.encode()

    fake = FakeRedis()
    monkeypatch.setattr(resolver, "_redis", lambda: fake)
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    return fake


def _report() -> JournalEvidenceReport:
    return JournalEvidenceReport(
        query=JournalQuery(issn="0196-8904", title="Energy Conversion and Management"),
        title="ENERGY CONVERSION AND MANAGEMENT",
        indexes=["SCIE", "SCOPUS"],
        founded_year=1976,
        sources=[
            SourceResult(
                source="wos", name="Web of Science (Master Journal List)", status="found",
                indexes=["SCIE"],
                shots=[ShotOut(file="wos.png", label="SCIE", url="https://mjl.clarivate.com/x",
                               evidence="index_screenshot")],
            ),
            SourceResult(
                source="scopus", name="Scopus (Source details)", status="found",
                indexes=["SCOPUS"],
                shots=[ShotOut(file="scopus.png", label="Scopus", url="https://www.scopus.com/x",
                               evidence="index_screenshot")],
            ),
        ],
    )


def test_resolve_indexes_maps_report_and_writes_cache(monkeypatch):
    cached: dict[str, JournalInfo] = {}
    monkeypatch.setattr(resolver, "_cache_get", lambda key: None)
    monkeypatch.setattr(resolver, "_cache_set", lambda key, value: cached.__setitem__(key, value))

    import app.services.journal_evidence.collector as collector

    monkeypatch.setattr(collector, "collect_journal_evidence", lambda q: _report())

    journal = JournalInfo(title="Energy Conversion and Management", issn="0196-8904")
    result = resolver.resolve_indexes(journal, data_year=2026)

    assert result.indexes == [IndexType.SCIE, IndexType.SCOPUS]
    assert result.founded_year == 1976
    assert result.index_evidence_urls["SCIE"] == "https://mjl.clarivate.com/x"
    assert result.index_evidence_urls["SCOPUS"] == "https://www.scopus.com/x"
    assert cached  # 30 günlük önbelleğe yazıldı


def test_resolve_indexes_uses_cache_without_touching_browser(monkeypatch):
    cached = JournalInfo(title="Cached Journal", indexes=[IndexType.TR_DIZIN], founded_year=2010)
    monkeypatch.setattr(resolver, "_cache_get", lambda key: cached)
    monkeypatch.setattr(resolver, "_cache_set", lambda key, value: pytest.fail("önbellek yazılmamalı"))

    import app.services.journal_evidence.collector as collector

    monkeypatch.setattr(collector, "collect_journal_evidence",
                        lambda q: pytest.fail("önbellek varken tarama yapılmamalı"))

    result = resolver.resolve_indexes(JournalInfo(title="Cached Journal", issn="1234-5678"))
    assert result.indexes == [IndexType.TR_DIZIN]
    assert result.title == "Cached Journal"


def test_index_evidence_urls_prefers_the_real_source_over_dergipark():
    report = JournalEvidenceReport(
        query=JournalQuery(title="X"),
        indexes=["SCOPUS", "TR_DIZIN", "OTHER_INTERNATIONAL"],
        sources=[
            SourceResult(source="dergipark", name="DergiPark", status="found",
                         indexes=["SCOPUS", "TR_DIZIN", "OTHER_INTERNATIONAL"],
                         shots=[ShotOut(file="dp.png", label="DergiPark", url="https://dergipark.org.tr/x",
                                        evidence="index_screenshot")]),
            SourceResult(source="trdizin", name="TR Dizin", status="found", indexes=["TR_DIZIN"],
                         shots=[ShotOut(file="tr.png", label="TR Dizin", url="https://search.trdizin.gov.tr/x",
                                        evidence="index_screenshot")]),
        ],
    )
    urls = resolver._index_evidence_urls(report)
    assert urls["TR_DIZIN"] == "https://search.trdizin.gov.tr/x"
    assert urls["OTHER_INTERNATIONAL"] == "https://dergipark.org.tr/x"
    assert urls["SCOPUS"] == "https://dergipark.org.tr/x"  # Scopus kaynağı yoksa destekleyici belge


def test_capture_evidence_index_screenshot(monkeypatch, tmp_path: Path):
    from app.services.evidence import screenshot

    def fake_capture(url, out_png, terms, label, full_page=False):
        out_png.write_bytes(b"png")
        return len(terms)

    monkeypatch.setattr(screenshot, "capture", fake_capture)
    item = EvidenceItem(order=3, kind=EvidenceKind.INDEX_SCREENSHOT, label="atıf veren makalenin SCIE olduğu",
                        highlight_terms=["Science Citation Index Expanded"],
                        source_url="https://mjl.clarivate.com/search-results?issn=0196-8904")
    path = resolver.capture_evidence(item, tmp_path)
    assert path.exists() and path.suffix == ".png"


def test_capture_evidence_database_report_uses_session(monkeypatch, tmp_path: Path):
    from app.services.dbsession import browser

    calls = {}

    def fake_capture_current(db, out_png, label, full_page=True):
        calls["db"] = db
        out_png.write_bytes(b"png")
        return out_png

    monkeypatch.setattr(browser, "capture_current", fake_capture_current)
    item = EvidenceItem(order=2, kind=EvidenceKind.DATABASE_CITATION_REPORT, label="Scopus atıf listesi",
                        source_url="https://www.scopus.com/results/results.uri?src=s")
    path = resolver.capture_evidence(item, tmp_path)
    assert path.exists()
    assert calls["db"] == "scopus"


def test_capture_evidence_rejects_pdf_kinds(tmp_path: Path):
    item = EvidenceItem(order=1, kind=EvidenceKind.PDF_FIRST_PAGE, label="ilk sayfa")
    with pytest.raises(ValueError, match="üretmez"):
        resolver.capture_evidence(item, tmp_path)


def _collector(monkeypatch, report, calls=None):
    import app.services.journal_evidence.collector as collector

    monkeypatch.setattr(collector, "collect_journal_evidence",
                        lambda q: (calls.append(q) if calls is not None else None) or report)


JOURNAL = JournalInfo(title="Energy Conversion and Management", issn="0196-8904")


def test_cache_is_per_data_year(monkeypatch):
    """Scopus / TR Dizin kararı yıla bağlı: 2026 sonucu 2015 için kullanılamaz."""
    calls = []
    _collector(monkeypatch, _report(), calls)
    for year in (2026, 2026, 2015):
        resolver.resolve_indexes(JOURNAL, data_year=year)
    assert [q.data_year for q in calls] == [2026, 2015]


@pytest.mark.parametrize("status", ["error", "guided"])
def test_incomplete_scan_is_not_cached(monkeypatch, status):
    """Geçici ağ hatası / CAPTCHA dergiyi 30 gün 'dizinsiz' göstermemeli."""
    report, calls = _report(), []
    report.sources[1].status = status
    _collector(monkeypatch, report, calls)
    resolver.resolve_indexes(JOURNAL, data_year=2026)
    resolver.resolve_indexes(JOURNAL, data_year=2026)
    assert len(calls) == 2


def test_journal_without_issn_and_title_is_not_scanned(monkeypatch):
    calls = []
    _collector(monkeypatch, _report(), calls)
    assert resolver.resolve_indexes(JournalInfo(title=" ")).indexes == []
    assert not calls


def test_index_evidence_is_the_marked_shot_with_guide_label(monkeypatch, tmp_path: Path):
    """Plandaki boş MJL arama sayfası yerine taramada alınan işaretli görüntü, kılavuz etiketiyle kullanılır."""
    from PIL import Image

    from app.services.evidence.screenshot import stamp_header

    Image.new("RGB", (800, 400), "yellow").save(tmp_path / "wos.png")
    stamp_header(tmp_path / "wos.png", "https://mjl.clarivate.com/x", "eski etiket", "01.12.2026 10:00")
    _collector(monkeypatch, _report())
    journal = resolver.resolve_indexes(JOURNAL, data_year=2026)
    item = EvidenceItem(order=2, kind=EvidenceKind.INDEX_SCREENSHOT, label="SCIE indeksi gösteren belge",
                        source_url="https://mjl.clarivate.com/search-results")
    evaluation = EvaluationResult(decision=Decision.ACCEPTED, index=IndexType.SCIE, evidence_plan=[item])
    resolver.link_evidence_urls(evaluation, journal)
    assert item.source_url == "https://mjl.clarivate.com/x"

    path = resolver.capture_evidence(item, tmp_path / "out")
    with Image.open(path) as img:
        assert img.info["ev_url"] == "https://mjl.clarivate.com/x"
        assert img.info["ev_taken_at"] == "01.12.2026 10:00"  # çekim tarihi değişmez
        assert img.height == 400 + int(img.info["ev_band"])
    assert item.done and item.file_path == str(path)


def test_generic_search_page_is_never_captured_as_evidence(tmp_path: Path):
    for url in ("https://mjl.clarivate.com/search-results", "https://search.trdizin.gov.tr/tr/dergi/ara"):
        item = EvidenceItem(order=2, kind=EvidenceKind.INDEX_SCREENSHOT, label="indeks", source_url=url)
        with pytest.raises(ValueError, match="kanıt sayfası yok"):
            resolver.capture_evidence(item, tmp_path)
        assert item.done is False


def test_database_report_runs_filtered_search_when_context_is_given(monkeypatch, tmp_path: Path):
    from contextlib import nullcontext

    from app.services.dbsession import browser, wos
    from app.services.dbsession.common import CitationReport

    calls = {}
    monkeypatch.setattr(browser, "ensure_fresh_session", lambda db: calls.__setitem__("db", db))
    monkeypatch.setattr(browser, "shared_context", lambda: nullcontext("ctx"))

    def fake(ctx, doi, title, surname, year, index, out_png):
        calls.update(surname=surname, year=year, index=index)
        return CitationReport("wos", out_png, "u", 3, notes=["not"])

    monkeypatch.setattr(wos, "citing_report", fake)
    item = EvidenceItem(order=2, kind=EvidenceKind.DATABASE_CITATION_REPORT,
                        label="Web of Science atıf listesi - Social Sciences Citation Index, 2026",
                        source_url="https://www.webofscience.com/wos/woscc/advanced-search")
    resolver.capture_evidence(item, tmp_path, cited=Publication(id="1", title="T"), applicant_name="Ayşe Nur Örnek",
                              data_year=2026)
    assert calls == {"db": "wos", "surname": "Örnek, Ayşe Nur", "year": 2026, "index": "SSCI"}
    assert item.note == "not"


def test_scopus_only_journal_needs_another_index():
    assert resolver.indexes_besides_scopus(JournalInfo(title="X", indexes=[IndexType.SCOPUS])) == []
    assert resolver.indexes_besides_scopus(
        JournalInfo(title="X", indexes=[IndexType.SCOPUS, IndexType.ESCI])) == [IndexType.ESCI]


def test_shots_of_different_journals_and_years_never_mix(store, tmp_path: Path):
    """MJL adresten ?issn= kısmını siler (canlıda görüldü): genel adres anahtar olursa dergiler karışır."""
    for name in ("a.png", "b.png"):
        (tmp_path / name).write_bytes(b"x")
    generic, tr = "https://mjl.clarivate.com/search-results", "https://search.trdizin.gov.tr/tr/dergi/ara?q=2536-4618"
    resolver._remember_shots({generic: "a.png", tr: "a.png"}, 2024)
    resolver._remember_shots({tr: "b.png"}, 2025)
    assert resolver._known_shot(generic, 2024) is None
    assert resolver._known_shot(tr, 2024).name == "a.png" and resolver._known_shot(tr, 2025).name == "b.png"
    assert resolver._known_shot(tr, None) is None  # hangi yıl olduğu belirsiz


def test_mjl_evidence_keeps_the_issn_address(monkeypatch, tmp_path: Path):
    from unittest.mock import MagicMock

    from app.services.journal_evidence import wos_mjl
    from app.services.journal_evidence.adaptive import Shot

    page = MagicMock(url="https://mjl.clarivate.com/search-results")
    page.inner_text.return_value = ("Found 1 results\nEXACT\nPublisher: X\nISSN / eISSN: 0196-8904\n"
                                    "Web of Science Core Collection: Science Citation Index Expanded\nView profile page")
    monkeypatch.setattr(wos_mjl, "settle", lambda *a, **k: None)
    monkeypatch.setattr(wos_mjl, "dismiss_overlays", lambda p: None)
    monkeypatch.setattr(wos_mjl, "snap", lambda *a, url=None, **k: Shot("f.png", "l", url or page.url, "index_screenshot"))
    res = wos_mjl.collect(page, JournalQuery(issn="0196-8904", title="Exact"), tmp_path, tmp_path)
    assert res.shots[0].url == "https://mjl.clarivate.com/search-results?issn=0196-8904"
