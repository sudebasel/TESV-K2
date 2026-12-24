"""Kayıtlı HTML fixture'larıyla WoS / Scopus / MJL / TR Dizin ayrıştırıcı testleri.

Gerçek siteye istek atılmaz; ``tests/fixtures/html/`` altındaki kayıtlı sayfalar kullanılır
(GOREV_DAGILIMI.md 6.10).
"""
from pathlib import Path

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from app.services.dbsession.scopus import applied_query_filters, parse_result_count as scopus_count
from app.services.dbsession.wos import parse_result_count as wos_count
from app.services.dbsession.wos import refined_filters
from app.services.journal_evidence.scopus_source import parse_source
from app.services.journal_evidence.trdizin import (
    _MARK_BADGE_JS,
    _ROWS_JS,
    _pick_detail,
    parse_detail,
    parse_rows,
    parse_search_count,
)
from app.services.journal_evidence.wos_mjl import parse_mjl

FIXTURES = Path(__file__).parent / "fixtures" / "html"


def page_text(name: str) -> str:
    html = (FIXTURES / name).read_text(encoding="utf-8")
    return BeautifulSoup(html, "lxml").get_text("\n")


def test_wos_citing_fixture_filters_and_count():
    text = page_text("wos_citing.html")
    filters = refined_filters(text)
    assert filters["early_access"]
    assert filters["proceedings"]
    assert filters["researcher"].startswith("Atlan, Furkan")
    assert filters["index"].startswith("Science Citation Index Expanded")
    assert filters["year"] == "2026"
    assert wos_count(text) == 7


def test_scopus_results_fixture_query_filters_and_count():
    text = page_text("scopus_results.html")
    assert scopus_count(text) == 7
    filters = applied_query_filters(text)
    assert "PUBYEAR IS 2026" in filters
    assert "PUBSTAGE(final)" in filters
    assert "DOCTYPE(ar OR re)" in filters
    assert "NOT AU-ID" in filters


def test_mjl_fixture_extracts_sci_index():
    data = parse_mjl(page_text("mjl_found.html"), "Energy Conversion and Management")
    assert data["title"] == "ENERGY CONVERSION AND MANAGEMENT"
    assert data["indexes"] == ["SCIE"]
    assert data["issn_eissn"] == "0196-8904"


def test_scopus_source_fixture_extracts_coverage():
    data = parse_source(page_text("scopus_source.html"))
    assert data["title"] == "Journal of the Turkish Chemical Society, Section A: Chemistry"
    assert (data["coverage_from"], data["coverage_to"]) == (2018, "2026")
    assert data["eissn"] == "2149-0120"
    assert data["discontinued"] is False


def test_trdizin_fixtures_search_count_and_detail():
    assert parse_search_count(page_text("trdizin_search.html")) == 2
    data = parse_detail(page_text("trdizin_detail.html"))
    assert data["title"] == "Journal of the Turkish Chemical Society, Section A: Chemistry"
    assert (data["coverage_from"], data["coverage_to"]) == (2015, 2026)
    assert data["founded_year"] == 2014
    assert data["rejected_years"] == [2014]
    assert data["eissn"] == "2149-0120" and data["issn"] is None


def test_trdizin_cards_badges_and_marking_in_browser():
    """Kart ayrımı, rozet durumu ve <label> içindeki rozetin işaretlenmesi gerçek tarayıcıda."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content((FIXTURES / "trdizin_search.html").read_text(encoding="utf-8"))
        rows = parse_rows(page.evaluate(_ROWS_JS))
        row = _pick_detail(rows, "Journal of the Institute of Science and Technology", ["2536-4618"])
        marked = page.evaluate(_MARK_BADGE_JS, {"href": row.href, "years": ["2025"]})
        texts = page.locator("[data-ev]").all_inner_texts()
        browser.close()
    assert [r.issns for r in rows] == [("2618-6004", "2636-8188"), ("2536-4618",)]
    assert row.title == "Iğdır Üniversitesi Fen Bilimleri Enstitüsü Dergisi"
    assert row.badges == {2026: "kabul", 2025: "gri durum", 2024: "kabul"}
    assert marked == 1 and [t.strip() for t in texts] == [row.title, "2025"]  # öteki derginin 2025'i işaretlenmez
