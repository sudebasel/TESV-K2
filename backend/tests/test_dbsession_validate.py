"""Yönlendirmeli WoS/Scopus kanıt görüntüsünün OCR doğrulaması (kılavuz s.10-13)."""
from pathlib import Path

from app.services.dbsession import validate

WOS_TEXT = """Refined By: NOT Document Types: Early Access NOT Document Types: Proceedings Paper
NOT Researcher Profiles: Atlan, Furkan Web of Science Index: Science Citation Index Expanded
Publication Years: 2026
https://www.webofscience.com/wos/woscc/summary/abc/relevance/1
"""

SCOPUS_TEXT = """7 documents found
PUBYEAR IS 2026 AND PUBSTAGE ( final ) AND DOCTYPE ( ar OR re ) AND NOT AU - ID ( 55931223000 )
https://www.scopus.com/results/results.uri?src=s
"""


def test_wos_checklist_is_found_despite_ocr_spacing():
    result = validate.validate_checklist(WOS_TEXT, "wos", 2026, "Atlan")
    assert result.ok is True
    assert result.missing == []
    assert len(result.found) == 5


def test_scopus_checklist_matches_alternative_query_form():
    result = validate.validate_checklist(SCOPUS_TEXT, "scopus", 2026, "Atlan")
    assert result.ok is True
    assert result.missing == []


def test_missing_year_filter_is_reported():
    result = validate.validate_checklist(WOS_TEXT.replace("Publication Years: 2026", ""), "wos", 2026, "Atlan")
    assert result.ok is False
    assert "Publication Years: 2026" in result.missing


def test_validate_citation_report_uses_ocr(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(validate, "ocr_text", lambda path, lang=validate.OCR_LANG: SCOPUS_TEXT)
    result = validate.validate_citation_report(tmp_path / "kanit.png", "scopus", 2026, "Atlan")
    assert result.ok is True
    assert any("PUBYEAR IS 2026" in item for item in result.found)


def test_exclude_button_is_not_mistaken_for_an_applied_filter():
    """Scopus sol panelindeki 'Exclude' düğmesi her zaman ekrandadır; kanıt sorgudaki EXCLUDE ( ... ) ifadesidir."""
    page = "PUBYEAR IS 2026 scopus.com Limit to Exclude"
    assert validate.validate_checklist(page, "scopus", 2026, "Atlan").missing == ["NOT AU-ID|EXCLUDE"]
    assert validate.validate_checklist(page + " EXCLUDE ( AU-ID , 5593 )", "scopus", 2026, "Atlan").ok


def test_real_ocr_reads_stamped_url_and_filters(tmp_path: Path):
    from PIL import Image, ImageDraw, ImageFont

    from app.services.evidence.screenshot import FONT_PATH, stamp_header

    png = tmp_path / "wos.png"
    img = Image.new("RGB", (1440, 5000), "white")
    draw, font = ImageDraw.Draw(img), ImageFont.truetype(FONT_PATH.replace("-Bold", ""), 14)
    for i, line in enumerate(WOS_TEXT.splitlines()[:-1]):
        draw.text((40, 60 + 30 * i), line, fill="black", font=font)
    img.save(png)
    stamp_header(png, "https://www.webofscience.com/wos/woscc/summary/abc/relevance/1", "WoS atıf listesi")
    result = validate.validate_citation_report(png, "wos", 2026, "Atlan")
    assert result.ok, result.summary()
