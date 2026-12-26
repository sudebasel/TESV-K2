"""Kanıt planındaki tek bir belgeyi üretme: Öğrenci 2 ve 3'ün fonksiyonları tek arayüzde (Sorumlu: Öğrenci 4).

Hiçbir belge hatası işi durdurmaz: sonuç ItemResult'a "yükleyin", "tarayıcıda tamamlayın", "tekrar giriş yapın" ya da
"hata" olarak yazılır ve diğer belgelerle devam edilir.
"""
import logging
import re
from pathlib import Path

from app.models.schemas import EvidenceItem, EvidenceKind, Publication
from app.pipeline.models import ItemResult, ItemStatus, RecordResult
from app.pipeline.scan import is_mock
from app.services.dbsession.browser import DbLoginRequired
from app.services.dbsession.common import GuidedStepRequired
from app.services.pdf.evidence import capture_pdf_evidence
from app.services.pdf.fetch import PdfUnavailableError, download_pdf
from app.services.pdf.ocr import OcrError, ensure_text_layer
from app.services.pdf.references import ReferenceNotFoundError

log = logging.getLogger(__name__)

PDF_KINDS = {EvidenceKind.PDF_FIRST_PAGE, EvidenceKind.PDF_REFERENCE_PAGE}
SITE_KINDS = {EvidenceKind.FOUNDED_YEAR_SCREENSHOT, EvidenceKind.EDITORIAL_BOARD_SCREENSHOT,
              EvidenceKind.BOOK_PROOF_SCREENSHOT}


def tab_for(url: str | None) -> str:
    """Yönlendirmeli adımın açılacağı tarayıcı sekmesi. Tanınmayan siteler DergiPark sekmesinde açılır."""
    url = (url or "").lower()
    return next((db for part, db in (("mjl.clarivate", "mjl"), ("webofscience", "wos"), ("scopus.com", "scopus"))
                 if part in url), "dergipark")


class Sources:
    """Gerçek kaynaklar. Aynı makalenin PDF'i bir işte bir kez indirilir; indirilememesi de hatırlanır."""

    def __init__(self, work_dir: Path):
        self.work_dir = work_dir
        self._pdfs: dict[str, Path | Exception] = {}

    def pdf(self, work: Publication, cited: Publication | None = None) -> Path:
        if work.id not in self._pdfs:
            try:
                dst = self.work_dir / "pdf" / f"{len(self._pdfs) + 1:03d}.pdf"
                self._pdfs[work.id] = ensure_text_layer(self._fetch(work, cited, dst))
            except (PdfUnavailableError, OcrError) as e:
                self._pdfs[work.id] = e
        found = self._pdfs[work.id]
        if isinstance(found, Exception):
            raise found
        return found

    def _fetch(self, work: Publication, cited: Publication | None, dst: Path) -> Path:
        """Önce bilinen PDF adresi, olmazsa DOI'nin açtığı makale sayfası (sayfadaki citation_pdf_url)."""
        try:
            return download_pdf(work.pdf_url, dst)
        except PdfUnavailableError:
            if not work.doi:
                raise
        return download_pdf(_doi_url(work), dst)

    def index(self, item: EvidenceItem, out_dir: Path, work: Publication, year: int) -> Path:
        from app.services.index.resolver import capture_evidence

        try:
            return capture_evidence(item, out_dir, journal=work.journal, data_year=year)
        except ValueError as e:  # dizin elle seçildi ya da taramada görüntü alınamadı
            raise GuidedStepRequired(tab_for(item.source_url), [
                f"Gömülü tarayıcıda \"{work.journal.title if work.journal else work.venue}\" dergisini aratın",
                "Derginin dizinini gösteren sayfayı açın", "Ardından 'Bu ekranı kanıt olarak kaydet'e basın",
            ], item.source_url) from e

    def report(self, item: EvidenceItem, out_dir: Path, cited: Publication, applicant: str, year: int) -> Path:
        from app.services.index.resolver import capture_evidence

        return capture_evidence(item, out_dir, cited=cited, applicant_name=applicant, data_year=year)

    def site(self, item: EvidenceItem, out_dir: Path, work: Publication, year: int) -> Path:
        from app.services.journal.site import capture_journal_evidence

        if item.kind != EvidenceKind.BOOK_PROOF_SCREENSHOT and not work.journal:
            raise GuidedStepRequired("dergipark", ["Derginin web sitesini açın", f"İstenen sayfa: {item.label}",
                                                   "Ardından 'Bu ekranı kanıt olarak kaydet'e basın"])
        return capture_journal_evidence(item, out_dir, journal=work.journal, data_year=year, work=work)


def open_sources(work_dir: Path) -> Sources:
    if is_mock():
        from app.pipeline.mock_evidence import MockSources

        return MockSources(work_dir)
    return Sources(work_dir)


def mark_pdf(item: EvidenceItem, pdf: Path, out_dir: Path, record: RecordResult, author: str, year: int) -> None:
    """Hocanın kendi makalesinde yıl + ad işaretlenir; atıf yapan makalede yalnızca kaynakça girdisi."""
    if item.kind == EvidenceKind.PDF_REFERENCE_PAGE:
        capture_pdf_evidence(item, pdf, out_dir, cited=record.cited)
    elif record.kind == "citation":
        capture_pdf_evidence(item, pdf, out_dir)
    else:
        own_year = year if record.kind == "article" else record.work.year
        capture_pdf_evidence(item, pdf, out_dir, year=own_year, author_name=author)


def extra_pages(first: Path) -> list[Path]:
    """Çok sayfalı WoS/Scopus listesi: atıf raporu sonraki sayfaları '<ad>_s2.png', '<ad>_s3.png' diye kaydeder."""
    found = {int(m.group(1)): p for p in first.parent.glob(f"{first.stem}_s*.png")
             if (m := re.search(r"_s(\d+)$", p.stem))}
    return [found[n] for n in sorted(found)]


def produce(result: ItemResult, record: RecordResult, sources: Sources, out_dir: Path, author: str, year: int) -> None:
    """Belgeyi üretir ve ``result``'ı günceller; beklenen hiçbir hatayı yukarı iletmez."""
    item = result.evidence
    result.message, result.instructions, result.database, result.url = None, [], None, None
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        if item.kind in PDF_KINDS:
            mark_pdf(item, sources.pdf(record.work, record.cited), out_dir, record, author, year)
        elif item.kind == EvidenceKind.INDEX_SCREENSHOT:
            sources.index(item, out_dir, result.journal_of or record.work, year)
        elif item.kind == EvidenceKind.DATABASE_CITATION_REPORT:
            first = sources.report(item, out_dir, record.work, author, year)
            result.extra_files = [str(p) for p in extra_pages(first)]
        elif item.kind in SITE_KINDS:
            sources.site(item, out_dir, record.work, year)
        else:
            raise ValueError(f"Desteklenmeyen belge türü: {item.kind.value}")
        result.status = ItemStatus.DONE
    except (PdfUnavailableError, OcrError) as e:
        result.status, result.message, result.url = ItemStatus.UPLOAD, str(e), record.work.pdf_url or _doi_url(record.work)
    except ReferenceNotFoundError as e:
        result.status, result.message = ItemStatus.UPLOAD, (
            f"{e} Yayınınızı elle işaretleyip kaynakça sayfasını 'olduğu gibi kullan' seçeneğiyle yükleyin.")
        result.url = record.work.pdf_url or _doi_url(record.work)
    except GuidedStepRequired as e:
        result.status, result.instructions = ItemStatus.GUIDED, e.instructions
        result.message = "Bu belgeyi gömülü tarayıcıda siz tamamlamalısınız."
        result.database, result.url = e.database, e.url or item.source_url
    except DbLoginRequired as e:
        result.status, result.message = ItemStatus.LOGIN, str(e)
        result.database, result.url = tab_for(item.source_url), item.source_url
    except Exception as e:  # noqa: BLE001  tek belgenin beklenmeyen hatası işi durdurmaz
        log.exception("Belge üretilemedi: %s / %s", record.title, item.label)
        first_line = str(e).splitlines()[0][:200] if str(e) else ""
        result.status, result.message = ItemStatus.ERROR, f"Belge üretilemedi ({type(e).__name__}): {first_line}"
        result.database, result.url = tab_for(item.source_url), item.source_url


def _doi_url(work: Publication) -> str | None:
    return f"https://doi.org/{work.doi}" if work.doi else None
