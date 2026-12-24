"""PDF indirme, OCR, birleştirme ve ZIP (Öğrenci 3, madde 2, 3, 8). Ağa çıkılmaz."""
import shutil
import zipfile
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from app.models.schemas import CitingWork, EvidenceItem, EvidenceKind, Publication
from app.services.pdf import fetch, ocr
from app.services.pdf.assemble import MissingEvidenceError, build_record_pdf, build_zip, png_to_pdf, record_path, slug
from app.services.pdf.fetch import PdfUnavailableError, download_pdf, is_pdf, pdf_link_in_html
from app.services.pdf.references import locate_reference

PDFS = Path(__file__).parent / "fixtures" / "pdf"
PLOS = (PDFS / "plos.pdf").read_bytes()


# ------------------------------------------------------------------ indirme
def use(monkeypatch, **strategies):
    monkeypatch.setattr(fetch, "STRATEGIES", tuple(strategies.items()))


def fail(message):
    def strategy(url):
        raise ValueError(message)
    return strategy


def test_strategies_are_tried_in_order(monkeypatch, tmp_path):
    use(monkeypatch, HTTP=fail("HTTP 403"), tarayici=lambda url: PLOS, oturum=fail("çağrılmamalı"))
    assert is_pdf(download_pdf("https://example.org/a.pdf", tmp_path / "a.pdf").read_bytes())


def test_every_reason_is_reported_and_no_file_is_left(monkeypatch, tmp_path):
    use(monkeypatch, HTTP=fail("HTTP 403"), oturum=lambda url: b"%PDF-1.4 yarim")
    with pytest.raises(PdfUnavailableError) as e:
        download_pdf("https://example.org/a.pdf", tmp_path / "a.pdf")
    assert "HTTP 403" in str(e.value) and "elle yükleyin" in str(e.value) and len(e.value.reasons) == 2
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("url", [None, "", "file:///etc/passwd", "ftp://x/a.pdf"])
def test_bad_addresses_are_refused(url, tmp_path):
    with pytest.raises(PdfUnavailableError):
        download_pdf(url, tmp_path / "a.pdf")


def test_article_page_leads_to_pdf(monkeypatch, tmp_path):
    page = b'<html><meta name="citation_pdf_url" content="/tr/download/article-file/1"></html>'
    answers = {"https://d.org/article/5": page, "https://d.org/tr/download/article-file/1": PLOS}
    monkeypatch.setattr(fetch, "_http_get", lambda url: (answers[url], url))
    use(monkeypatch, HTTP=fetch._via_http)
    assert download_pdf("https://d.org/article/5", tmp_path / "a.pdf").stat().st_size == len(PLOS)
    assert pdf_link_in_html("<html></html>", "https://d.org") is None


# ------------------------------------------------------------------ OCR
def test_only_scanned_pages_need_ocr():
    assert ocr.pages_needing_ocr(PDFS / "taranmis_kurgusal.pdf") == ([0, 1], [])
    assert ocr.pages_needing_ocr(PDFS / "dergipark_kurgusal.pdf") == ([], [])


def test_text_pdf_is_returned_unchanged():
    assert ocr.ensure_text_layer(PDFS / "plos.pdf") == PDFS / "plos.pdf"


@pytest.mark.skipif(not shutil.which("ocrmypdf"), reason="ocrmypdf yalnızca Docker imajında kurulu")
def test_scanned_reference_is_found_after_ocr(tmp_path):
    src = Path(shutil.copy(PDFS / "taranmis_kurgusal.pdf", tmp_path / "tarama.pdf"))
    out = ocr.ensure_text_layer(src)
    assert out.name == "tarama_ocr.pdf" and sorted(p.name for p in tmp_path.iterdir()) == ["tarama.pdf", "tarama_ocr.pdf"]
    cited = Publication(id="1", title="Toprak kaynaklı sistemlerde kış işletmesi", year=2021)
    with pymupdf.open(out) as doc:
        assert doc.page_count == 2 and "Zengin" in locate_reference(doc, cited).text


def test_failed_ocr_raises_and_cleans_up(monkeypatch, tmp_path):
    src = Path(shutil.copy(PDFS / "taranmis_kurgusal.pdf", tmp_path / "t.pdf"))

    def missing(*a, **k):
        raise FileNotFoundError
    monkeypatch.setattr(ocr.subprocess, "run", missing)
    with pytest.raises(ocr.OcrError):
        ocr.ensure_text_layer(src)
    assert [p.name for p in tmp_path.iterdir()] == ["t.pdf"]


# ------------------------------------------------------------------ birleştirme
def item(order: int, path: Path | None, label: str = "belge") -> EvidenceItem:
    return EvidenceItem(order=order, kind=EvidenceKind.INDEX_SCREENSHOT, label=label, file_path=str(path) if path else None)


def test_record_pdf_follows_order_and_mixes_png(tmp_path):
    png = tmp_path / "s.png"
    Image.new("RGBA", (1000, 500), (255, 0, 0, 128)).save(png)
    out = build_record_pdf([item(2, png), item(1, PDFS / "dergipark_kurgusal.pdf")], tmp_path / "k" / "01.pdf")
    with pymupdf.open(out) as doc:
        assert doc.page_count == 3 and "Örnek Fen" in doc[0].get_text()
        assert doc[2].rect.width == pytest.approx(595.28, abs=0.5) and doc[2].rect.height == pytest.approx(297.6, abs=0.5)
    assert [p.name for p in out.parent.iterdir()] == ["01.pdf"]


def test_missing_evidence_stops_unless_allowed(tmp_path):
    items = [item(1, PDFS / "plos.pdf"), item(2, None, "indeks belgesi")]
    with pytest.raises(MissingEvidenceError, match="indeks belgesi"):
        build_record_pdf(items, tmp_path / "a.pdf")
    assert build_record_pdf(items, tmp_path / "a.pdf", allow_missing=True).is_file()
    with pytest.raises(MissingEvidenceError):
        build_record_pdf([item(1, None)], tmp_path / "b.pdf", allow_missing=True)


def test_very_long_screenshot_fits_pdf_limits(tmp_path):
    Image.new("RGB", (100, 5000), "white").save(tmp_path / "u.png")
    with pymupdf.open(png_to_pdf(tmp_path / "u.png", tmp_path / "u.pdf")) as doc:
        assert doc[0].rect.height <= 14_400


def test_record_paths_and_slugs(tmp_path):
    own = Publication(id="1", title="Rüzgâr Enerjisi: bir inceleme", authors=["Işıl Güngör"])
    citing = CitingWork(id="2", title="A/B testing", authors=["Yang, X."], cited_publication_id="1")
    assert record_path(tmp_path, "ab/../c", 2025, 1, own) == \
        tmp_path / "output" / "ab____c" / "2025" / "makaleler" / "01_Gungor_Ruzgar-Enerjisi-bir-inceleme.pdf"
    assert record_path(tmp_path, "x", 2025, 3, citing, own).parts[-3:] == \
        ("atiflar", "Ruzgar-Enerjisi-bir-inceleme", "03_Yang_A-B-testing.pdf")
    for author in ("Rajaraman S", "S Rajaraman", "Rajaraman, S.", "S. Rajaraman"):
        work = Publication(id="3", title="T", authors=[author])
        assert record_path(tmp_path, "x", 2025, 1, work).name == "01_Rajaraman_T.pdf"
    with pytest.raises(ValueError):
        record_path(tmp_path, "x", 2025, 1, citing)
    assert slug(None) == "adsiz" and len(slug("kelime " * 30)) <= 40


def test_zip_keeps_folders_and_skips_temporary(tmp_path):
    base = tmp_path / "2025"
    for name in ("makaleler/01.pdf", "atiflar/x/01.pdf", "atiflar/x/.gecici.pdf"):
        (base / name).parent.mkdir(parents=True, exist_ok=True)
        (base / name).write_bytes(PLOS)
    build_zip(base)
    out = build_zip(base)  # yeniden üretim ZIP'i kendi içine koymaz
    with zipfile.ZipFile(out) as z:
        assert sorted(z.namelist()) == ["atiflar/x/01.pdf", "makaleler/01.pdf"]
    with pytest.raises(FileNotFoundError):
        build_zip(tmp_path / "yok")
