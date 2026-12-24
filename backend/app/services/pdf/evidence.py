"""Kanıt planındaki PDF kalemlerini üretme - akışın (Öğrenci 4) çağırdığı arayüz (Sorumlu: Öğrenci 3).

Kalem türü -> üreten fonksiyon:
  PDF_FIRST_PAGE, PDF_REFERENCE_PAGE                              -> capture_pdf_evidence (bu dosya)
  FOUNDED_YEAR / EDITORIAL_BOARD / BOOK_PROOF _SCREENSHOT          -> journal.site.capture_journal_evidence
  INDEX_SCREENSHOT, DATABASE_CITATION_REPORT                       -> index.resolver.capture_evidence (Öğrenci 2)
Hepsi ``item.file_path``'i doldurur; ardından ``assemble.build_record_pdf(plan, record_path(...))`` ve ``build_zip``.
"""
from pathlib import Path

from app.models.schemas import EvidenceItem, EvidenceKind, Publication
from app.services.pdf.highlight import mark_first_page
from app.services.pdf.references import mark_reference_pages


def capture_pdf_evidence(item: EvidenceItem, pdf: Path, out_dir: Path, *, year: int | None = None,
                         author_name: str | None = None, cited: Publication | None = None) -> Path:
    """İndirilmiş (ya da kullanıcının yüklediği) PDF'ten kalemi üretir; ``item.file_path/done/note`` doldurulur.

    İlk sayfada ``year`` ve ``author_name`` verilirse işaretlenir (hocanın kendi makalesi); atıf yapan makalenin ilk
    sayfasında verilmez. Kaynakça için ``cited`` gerekir; güvenle bulunamazsa ``ReferenceNotFoundError``.
    """
    out = out_dir / f"{item.order:02d}_{item.kind.value}.pdf"
    if item.kind == EvidenceKind.PDF_FIRST_PAGE:
        result = mark_first_page(pdf, year, author_name, label=item.label, out=out)
        notes = result.notes
    elif item.kind == EvidenceKind.PDF_REFERENCE_PAGE:
        if cited is None:
            raise ValueError("Kaynakça sayfası için atıf alan yayın (cited) gerekli.")
        notes = mark_reference_pages(pdf, cited, out, item.label).notes
    else:
        raise ValueError(f"capture_pdf_evidence bu kanıt türünü üretmez: {item.kind.value}")
    item.note = " ".join([*filter(None, [item.note]), *notes]) or None
    item.file_path, item.done = str(out), True
    return out
