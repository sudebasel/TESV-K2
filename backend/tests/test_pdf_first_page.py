"""İlk sayfa: yayın yılı ve hocanın adının işaretlenmesi (Öğrenci 3, madde 4)."""
from pathlib import Path

import pymupdf
import pytest

from app.services.pdf.highlight import extract_pages, mark_first_page
from app.services.pdf.text import page_lines, text_key

PDFS = Path(__file__).parent / "fixtures" / "pdf"


def marked_texts(pdf: Path, page: int = 0) -> list[str]:
    """Sarı işaretlerin altındaki metinler."""
    with pymupdf.open(pdf) as doc:
        p = doc[page]
        return [" ".join(p.get_textbox(a.rect).split()) for a in p.annots() if a.type[1] == "Highlight"]


@pytest.mark.parametrize("name, year, author, surname", [
    ("elsevier", 2022, "Ayesha Qamar", "Qamar"),
    ("ieee", 2021, "John Canning", "CANNING"),
    ("springer", 2021, "Irea Mosquera-Lois", "Mosquera"),
    ("copernicus", 2021, "Jianping Huang", "Huang"),
    ("frontiers", 2022, "Zhenjun Xu", "Zhenjun"),
    ("plos", 2022, "Sameer Antani", "Antani"),
    ("dergipark_kurgusal", 2026, "Ayşe Yılmaz", "YILMAZ"),
])
def test_year_and_author_are_marked(tmp_path, name, year, author, surname):
    result = mark_first_page(PDFS / f"{name}.pdf", year, author, label="makalenin ilk sayfası", out=tmp_path / "o.pdf")
    texts = marked_texts(result.path)
    assert result.year_found and result.author_found
    assert any(str(year) in t for t in texts)
    assert any(surname in t for t in texts)
    with pymupdf.open(result.path) as doc:
        assert doc.page_count == 1
        assert "makalenin ilk sayfası" in doc[0].get_text()


def test_same_surname_other_author_is_not_marked(tmp_path):
    """Ayşe Yılmaz ararken Ahmet Can YILMAZ işaretlenmez."""
    result = mark_first_page(PDFS / "dergipark_kurgusal.pdf", 2026, "Ayşe Yılmaz", out=tmp_path / "o.pdf")
    assert not any("Can" in t for t in marked_texts(result.path))


def test_received_year_is_not_taken_as_publication_year(tmp_path):
    result = mark_first_page(PDFS / "dergipark_kurgusal.pdf", 2025, None, out=tmp_path / "o.pdf")
    assert result.notes  # künyede 2026 yazıyor: kullanıcı uyarılır


def test_unknown_author_is_reported_not_guessed(tmp_path):
    result = mark_first_page(PDFS / "plos.pdf", 2022, "Zeynep Olmayan", out=tmp_path / "o.pdf")
    assert not result.author_found and result.notes


def test_source_pdf_is_untouched(tmp_path):
    src = PDFS / "plos.pdf"
    before = src.read_bytes()
    mark_first_page(src, 2022, "Sameer Antani", out=tmp_path / "o.pdf")
    assert src.read_bytes() == before


def test_extract_pages_keeps_only_requested(tmp_path):
    with pymupdf.open(extract_pages(PDFS / "plos.pdf", [2], tmp_path / "x.pdf")) as doc:
        assert doc.page_count == 1


def test_text_key_ignores_hyphen_accent_and_case():
    assert text_key("GÜRSOY, O.") == text_key("Gursoy O") == "gursoyo"


def test_two_columns_are_not_merged():
    """IEEE: sağ sütunun ilk satırı 'REFERENCES' sol sütundaki satırla birleşmemeli."""
    with pymupdf.open(PDFS / "ieee.pdf") as doc:
        assert "REFERENCES" in [ln.text.strip() for ln in page_lines(doc[1])]
