"""Kaynakçada atıf bulma ve atıf PDF'i (Öğrenci 3, madde 5-6)."""
from pathlib import Path

import pymupdf
import pytest

from app.models.schemas import CitingWork, EvidenceItem, EvidenceKind, Publication
from app.services.pdf import references
from app.services.pdf.evidence import capture_pdf_evidence
from app.services.pdf.references import ReferenceNotFoundError, locate_reference, mark_reference_pages, process_citation

PDFS = Path(__file__).parent / "fixtures" / "pdf"
SOLAR = Publication(id="1", title="Güneş enerjisi destekli ısı pompalarında çevre koşullarının sistem performansına "
                                  "etkisinin deneysel olarak incelenmesi", authors=["Ahmet Yılmaz"], year=2020)


def pub(title: str, **kw) -> Publication:
    return Publication(id="x", title=title, **kw)


@pytest.mark.parametrize("name, cited, start, lines", [
    ("elsevier", pub("Occupational exposure to pesticides and thyroid function in Brazilian soybean farmers", year=2019),
     "Bernieri", 3),
    ("ieee", pub("Introduction of the South African SARS-CoV-2 variant 501Y.V2 into the UK", year=2021), "[8]", 3),
    ("springer", pub("Bayesian optimization for conformer generation", year=2019, authors=["Lucian Chan"]), "8. Chan", 2),
    ("copernicus", pub("Surface ozone trend details and interpretations in Beijing, 2001-2006", year=2009), "Tang", 4),
    ("frontiers", pub("Application of Ground-Source Heat Pump-Floor Heat Dissipation System in Greenhouse Winter Heating",
                      year=2008), "Hui", 3),
    ("plos", pub("On Calibration of Modern Neural Networks", year=2017, authors=["Chuan Guo"]), "9.", 2),
    ("dergipark_kurgusal", SOLAR, "Yılmaz, A., Şahin", 3),
])
def test_whole_entry_is_located(name, cited, start, lines):
    with pymupdf.open(PDFS / f"{name}.pdf") as doc:
        match = locate_reference(doc, cited)
    assert match is not None and match.text.startswith(start)
    assert sum(len(r) for r in match.rects.values()) == lines


def test_doi_wins():
    with pymupdf.open(PDFS / "copernicus.pdf") as doc:
        match = locate_reference(doc, pub("Farklı yazılmış başlık", doi="https://doi.org/10.1016/j.atmosenv.2006.09.023"))
    assert match.method == "doi" and match.text.startswith("Geng")


def test_absent_work_is_not_guessed(tmp_path):
    missing = pub("Rüzgâr türbinlerinde kanat açısının verime etkisi", year=2020, authors=["Ahmet Yılmaz"])
    with pymupdf.open(PDFS / "dergipark_kurgusal.pdf") as doc:
        assert locate_reference(doc, missing) is None
    with pytest.raises(ReferenceNotFoundError):
        mark_reference_pages(PDFS / "dergipark_kurgusal.pdf", missing, tmp_path / "o.pdf")


def test_similar_title_of_same_author_is_not_confused():
    with pymupdf.open(PDFS / "dergipark_kurgusal.pdf") as doc:
        match = locate_reference(doc, pub("Güneş enerjisi destekli kurutma sistemleri", year=2019))
    assert "2019" in match.text and "2020" not in match.text


def test_process_citation_produces_both_parts(tmp_path):
    result = process_citation(PDFS / "dergipark_kurgusal.pdf", SOLAR, tmp_path)
    with pymupdf.open(result.reference_pdf) as ref, pymupdf.open(result.first_page_pdf) as first:
        assert ref.page_count == first.page_count == 1
        assert sum(a.type[1] == "Highlight" for a in ref[0].annots()) == 3
        assert references.REFERENCE_LABEL.split()[0] in ref[0].get_text()


def test_capture_pdf_evidence_fills_item(tmp_path):
    item = EvidenceItem(order=2, kind=EvidenceKind.PDF_REFERENCE_PAGE, label="kaynakça", note="önceki")
    path = capture_pdf_evidence(item, PDFS / "dergipark_kurgusal.pdf", tmp_path, cited=SOLAR)
    assert item.done and item.file_path == str(path) and path.is_file() and item.note.startswith("önceki")
    with pytest.raises(ValueError):
        capture_pdf_evidence(EvidenceItem(order=1, kind=EvidenceKind.INDEX_SCREENSHOT, label="x"), path, tmp_path)


def test_grobid_coordinates_are_parsed():
    tei = ('<TEI><biblStruct coords="3,50.0,100.0,200.0,10.0;3,50.0,112.0,150.0,10.0"><title>On Calibration of Modern '
           'Neural Networks</title></biblStruct><biblStruct coords="1,1,1,1,1"><title>Other</title></biblStruct></TEI>')
    match = references.parse_grobid(tei, pub("On calibration of modern neural networks"))
    assert match.rects == {2: [pymupdf.Rect(50, 100, 250, 110), pymupdf.Rect(50, 112, 200, 122)]}
    assert references.parse_grobid(tei, pub("Completely different work")) is None


def test_citing_work_is_a_publication():
    assert isinstance(CitingWork(id="c", title="t", cited_publication_id="1"), Publication)
