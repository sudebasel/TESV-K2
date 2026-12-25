"""Belge hazırlama akışı (Sorumlu: Öğrenci 4): seçilen kayıtlar -> kayıt başına tek PDF -> ZIP.

Makale: her kayıt kendi kanıt planıyla (kılavuz s.3-7).
Atıf  : önce Yol B (açık WoS/Scopus oturumundan filtreli atıf listesi, s.9-13), sonra listede bulunduğu DOĞRULANMAYAN
        her atıf için Yol A (atıf yapan makalenin kendisi, s.14-31). Doğrulanamayan atıf atlanmaz; fazla belge, eksik
        belgeden iyidir.
"""
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytesseract
from PIL import Image, UnidentifiedImageError
from rapidfuzz import fuzz
from unidecode import unidecode

from app.config import get_settings
from app.core.rules import WOS_INDEXES, citation_evidence_plan, database_citation_plan, primary_index
from app.models.schemas import (
    CitationRow,
    Decision,
    EvaluationResult,
    EvidenceItem,
    EvidenceKind,
    IndexType,
    JobKind,
    PublicationRow,
)
from app.pipeline.evidence import PDF_KINDS, Sources, mark_pdf, open_sources, produce
from app.pipeline.models import (
    ItemResult,
    ItemStatus,
    PrepareRequest,
    PrepareResult,
    RecordResult,
    RecordStatus,
    ScanResult,
    citation_key,
)
from app.pipeline.scan import reevaluate
from app.services.index.resolver import indexes_besides_scopus, link_evidence_urls
from app.services.pdf.assemble import build_record_pdf, build_zip, output_dir, record_path
from app.services.pdf.fetch import is_pdf
from app.services.pdf.ocr import OcrError, ensure_text_layer
from app.services.pdf.references import ReferenceNotFoundError

Row = PublicationRow | CitationRow
Save = Callable[[PrepareResult, int, str], None]
DB_NAMES = {"wos": "Web of Science", "scopus": "Scopus"}
MANUAL_NOTE = "Elle yüklenen belge."


class NothingToPrepare(RuntimeError):
    """Seçilen kayıtların hiçbiri için hazırlanacak belge yok."""


class InvalidUpload(ValueError):
    """Yüklenen dosya kullanılamaz (tür, bozuk dosya)."""


# --------------------------------------------------------------------------- seçim
def row_key(row: Row) -> str:
    return citation_key(row) if isinstance(row, CitationRow) else row.publication.id


def select_rows(scan: ScanResult, req: PrepareRequest) -> list[Row]:
    """İstenen kayıtlar. Karar burada yeniden hesaplanır; reddedilen kayıt istense de hazırlanmaz."""
    wanted, chosen = set(req.item_ids), []
    for row in scan.publications if req.kind == JobKind.ARTICLES else scan.citations:
        key = row_key(row)
        if fix := req.fixes.get(key):
            row = reevaluate(row, fix, req.author_name, req.data_year)
        decision = row.evaluation.decision
        if wanted:
            asked = key in wanted or (isinstance(row, CitationRow) and row.citing.id in wanted)
        else:
            asked = decision == Decision.ACCEPTED
        if asked and decision != Decision.REJECTED and row.evaluation.evidence_plan:
            chosen.append(row)
    return chosen


# --------------------------------------------------------------------------- kayıtlar
def _items(plan: list[EvidenceItem]) -> list[ItemResult]:
    return [ItemResult(id=n, evidence=e.model_copy(deep=True)) for n, e in enumerate(plan, 1)]


def _record(row: Row, number: int) -> RecordResult:
    citation = isinstance(row, CitationRow)
    work = row.citing if citation else row.publication
    return RecordResult(
        key=row_key(row), kind="citation" if citation else "article", number=number, title=work.title,
        subtitle=" · ".join(str(p) for p in (work.journal.title if work.journal else work.venue, work.year) if p),
        work=work, cited=row.cited if citation else None, items=_items(row.evaluation.evidence_plan))


def _target(result: PrepareResult, record: RecordResult) -> Path:
    """Öğrenci 3'ün adlandırma şablonu, işin kendi klasöründe (eski işlerin dosyaları ezilmez)."""
    cited = record.cited or (record.work if record.kind == "database_report" else None)
    path = record_path(Path(), "x", result.data_year, record.number, record.work, cited)
    relative = path.relative_to(output_dir(Path(), "x", result.data_year))
    if record.kind == "database_report":
        relative = relative.with_name(f"{record.number:02d}_{re.sub(r'[^A-Za-z0-9]+', '-', record.subtitle)}.pdf")
    return get_settings().data_dir / result.out_dir / relative


def build(result: PrepareResult, record: RecordResult, allow_missing: bool = False) -> None:
    """Belgeler tamamsa tek PDF'i üretir. Eksik varsa yalnızca kullanıcı isterse (allow_missing) üretilir."""
    parts: list[EvidenceItem] = []
    for item in record.items:
        done = item.status == ItemStatus.DONE
        parts.append(item.evidence if done else item.evidence.model_copy(update={"file_path": None}))
        parts += [item.evidence.model_copy(update={"file_path": f}) for f in item.extra_files if done]
    complete = all(i.status == ItemStatus.DONE for i in record.items)
    if not complete and not allow_missing:
        record.status = RecordStatus.NEEDS_ACTION
        return
    path = build_record_pdf(parts, _target(result, record), allow_missing=allow_missing)
    record.file = str(path.relative_to(get_settings().data_dir))
    record.status = RecordStatus.DONE if complete else RecordStatus.PARTIAL


def refresh_zip(result: PrepareResult) -> None:
    data_dir = get_settings().data_dir
    result.zip_file = str(build_zip(data_dir / result.out_dir).relative_to(data_dir)) \
        if any(r.file for r in result.records) else None


# --------------------------------------------------------------------------- Yol B
def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", unidecode(text).lower()).strip()


def _ocr(png: Path, tile: int = 3000, overlap: int = 200) -> str:
    """Tüm liste okunur (validate.ocr_text yalnızca sayfa başındaki filtreleri okur); uzun sayfa parçalara bölünür."""
    with Image.open(png) as original:
        img = original.convert("L")
    texts = []
    for top in range(0, img.height, tile - overlap):
        part = img.crop((0, top, img.width, min(img.height, top + tile)))
        part = part.resize((part.width * 2, part.height * 2), Image.Resampling.LANCZOS)
        texts.append(pytesseract.image_to_string(part, lang="eng"))
    return " ".join(texts)


def listed(text: str, title: str) -> bool:
    """Atıf yapan makale atıf listesinde GÖRÜNÜYOR mu? Kısa başlık başka kayda benzeyebilir: doğrulanmamış sayılır."""
    title = _plain(title)
    return len(title) >= 20 and fuzz.partial_ratio(title, _plain(text)) >= 92


def _report_groups(rows: list[CitationRow], databases: list[str]) -> list[tuple[str, IndexType, list[CitationRow]]]:
    """Atıf alan her yayın için hangi listeler gerekli? WoS filtresi tek dizinliktir: her dizin ayrı liste."""
    by_cited: dict[str, list[CitationRow]] = {}
    for row in rows:
        if row.evaluation.decision == Decision.ACCEPTED and row.citing.journal:
            by_cited.setdefault(row.cited.id, []).append(row)
    groups = []
    for cited_rows in by_cited.values():
        for db in databases:
            if db == "wos":
                for index in sorted(WOS_INDEXES, key=lambda i: i.value):
                    if group := [r for r in cited_rows if r.evaluation.index == index]:
                        groups.append((db, index, group))
            elif group := [r for r in cited_rows if IndexType.SCOPUS in r.citing.journal.indexes]:
                groups.append((db, IndexType.SCOPUS, group))
    return groups


def _other_index_items(record: RecordResult, rows: list[CitationRow]) -> None:
    """Kılavuz s.13 m.5: Scopus listesindeki her atıfın dergisinin başka dizinde olduğu ayrıca belgelenir."""
    seen: set[str] = set()
    for row in rows:
        journal = row.citing.journal
        if (name := journal.issn or journal.eissn or journal.title) in seen:
            continue
        seen.add(name)
        index = primary_index(indexes_besides_scopus(journal))
        plan = EvaluationResult(decision=Decision.ACCEPTED, index=index,
                                evidence_plan=citation_evidence_plan(row.citing, row.cited, index))
        evidence = next(e for e in link_evidence_urls(plan, journal).evidence_plan
                        if e.kind == EvidenceKind.INDEX_SCREENSHOT)
        number = len(record.items) + 1
        record.items.append(ItemResult(id=number, journal_of=row.citing,
                                       evidence=evidence.model_copy(update={"order": number})))


class Preparation:
    """Tek bir işin yürütülmesi. ``save`` her adımdan sonra çağrılır; arayüz ilerlemeyi oradan okur."""

    def __init__(self, job_id: str, req: PrepareRequest, save: Save):
        kind = "makaleler" if req.kind == JobKind.ARTICLES else "atiflar"
        name = f"{req.data_year}_{kind}_{datetime.now():%Y%m%d-%H%M}_{job_id[:4]}"
        out = output_dir(Path(), req.scholar_id, req.data_year) / name
        self.req, self._save = req, save
        self.work_dir = work_dir(job_id)
        self.sources: Sources = open_sources(self.work_dir)
        self.result = PrepareResult(out_dir=str(out), author_name=req.author_name, data_year=req.data_year)
        self._percent = 5

    def save(self, message: str, percent: int | None = None) -> None:
        self._percent = percent if percent is not None else self._percent
        self._save(self.result, self._percent, message)

    def run(self, scan: ScanResult, databases: list[str]) -> PrepareResult:
        rows = select_rows(scan, self.req)
        if not rows:
            raise NothingToPrepare("Seçilen kayıtlar arasında belge hazırlanabilecek kayıt yok. 'Kontrol gerekli' "
                                   "kayıtların tür ve dizin bilgisini düzeltip tekrar deneyin.")
        covered: set[str] = set()
        if self.req.kind == JobKind.CITATIONS and self.req.database_reports:
            covered = self._database_reports(rows, databases)
        remaining = [r for r in rows if row_key(r) not in covered]
        if covered:
            self.result.notes.append(f"{len(covered)} atıf veri tabanı listesinde görüldüğü için ayrıca makale "
                                     "üzerinden belgelenmedi.")
        start = self._percent
        for i, row in enumerate(remaining):
            record = _record(row, len(self.result.records) + 1)
            self.result.records.append(record)
            self._produce(record, start + (95 - start) * i // len(remaining), f"{i + 1}/{len(remaining)}")
        self.save("ZIP hazırlanıyor", 97)
        refresh_zip(self.result)
        return self.result

    def _produce(self, record: RecordResult, percent: int, position: str) -> None:
        for item in [i for i in record.items if i.status != ItemStatus.DONE]:
            self.save(f"Kayıt {position}: {item.evidence.label}", percent)
            produce(item, record, self.sources, self.work_dir / f"{record.number:03d}", self.req.author_name,
                    self.req.data_year)
        build(self.result, record)

    def _database_reports(self, rows: list[CitationRow], databases: list[str]) -> set[str]:
        covered: set[str] = set()
        groups = _report_groups(rows, databases)
        for i, (db, index, group) in enumerate(groups):
            cited = group[0].cited
            subtitle = f"{DB_NAMES[db]} atıf listesi" + (f" {index.value}" if db == "wos" else "")
            record = RecordResult(
                key=f"{db}:{index.value}:{cited.id}", kind="database_report", number=len(self.result.records) + 1,
                title=cited.title, subtitle=subtitle, work=cited,
                items=_items(database_citation_plan(cited, db, self.req.data_year, index)))
            self.result.records.append(record)
            percent, position = 5 + 40 * i // len(groups), f"{i + 1}/{len(groups)} ({subtitle})"
            self._produce(record, percent, position)
            report = next(x for x in record.items if x.evidence.kind == EvidenceKind.DATABASE_CITATION_REPORT)
            if report.status != ItemStatus.DONE:
                record.optional = True
                record.notes.append("Bu liste alınamadı; atıflar ayrıca makaleler üzerinden belgelendi. Tamamlamak isteğe bağlıdır.")
                continue
            self.save(f"Kayıt {position}: listedeki atıflar kontrol ediliyor")
            text = " ".join(_ocr(Path(p)) for p in [report.evidence.file_path, *report.extra_files])
            found = [r for r in group if listed(text, r.citing.title)]
            if db == "scopus":
                # Yalnızca Scopus'ta taranan derginin atıfı bu yolla belgelenemez (s.13 m.5) -> Yol A
                found = [r for r in found if indexes_besides_scopus(r.citing.journal) and row_key(r) not in covered]
                _other_index_items(record, found)
                self._produce(record, percent, position)
            covered |= {row_key(r) for r in found}
            if len(found) < len(group):
                record.notes.append(f"Seçilen {len(group)} atıftan {len(found)} tanesi bu listeyle belgelendi; kalanı "
                                    "ayrıca belgelendi.")
        return covered


# --------------------------------------------------------------------------- kullanıcının tamamladığı belgeler
def work_dir(job_id: str) -> Path:
    """Ara dosyalar (indirilen PDF, tek tek kanıtlar). Arayüze sunulmaz."""
    return get_settings().data_dir / "jobs" / job_id


def retry(job_id: str, result: PrepareResult, save: Save) -> PrepareResult:
    """Hata veren ya da oturum düştüğü için alınamayan belgeleri yeniden dener; diğerlerine dokunmaz."""
    again = {ItemStatus.ERROR, ItemStatus.LOGIN}
    sources = open_sources(work_dir(job_id) / f"retry_{datetime.now():%H%M%S}")
    records = [r for r in result.records if any(i.status in again for i in r.items)]
    for n, record in enumerate(records):
        for item in [i for i in record.items if i.status in again]:
            save(result, 5 + 90 * n // len(records), f"Yeniden deneniyor: {record.title}")
            produce(item, record, sources, work_dir(job_id) / f"{record.number:03d}", result.author_name, result.data_year)
        build(result, record)
    refresh_zip(result)
    return result


def complete_with(result: PrepareResult, record: RecordResult, item: ItemResult, file: Path, note: str | None) -> None:
    """Hazır dosyayı kaleme bağlar ve kayıt PDF'ini + ZIP'i günceller."""
    item.evidence.file_path, item.evidence.done, item.evidence.note = str(file), True, note
    item.status, item.message, item.instructions, item.extra_files = ItemStatus.DONE, None, [], []
    build(result, record)
    refresh_zip(result)


def append_page(result: PrepareResult, record: RecordResult, item: ItemResult, file: Path) -> None:
    """Çok sayfalı atıf listesinin sonraki sayfası."""
    item.extra_files.append(str(file))
    build(result, record)
    refresh_zip(result)


def use_upload(job_id: str, result: PrepareResult, record: RecordResult, item: ItemResult, file: Path,
               original_name: str, as_is: bool) -> None:
    """Kullanıcının yüklediği PDF / görüntü.

    Makale PDF'i verildiyse gereken sayfa kesilip işaretlenir; aynı makaleyi bekleyen diğer belgeler de tamamlanır.
    ``as_is``: kullanıcı sayfayı kendisi işaretlemiştir, dosya değiştirilmeden kullanılır.
    """
    data = file.read_bytes()
    if not is_pdf(data):
        complete_with(result, record, item, _stamped_image(file, item.evidence.label, original_name), MANUAL_NOTE)
        return
    _check_pdf(file)
    if as_is or item.evidence.kind not in PDF_KINDS:
        complete_with(result, record, item, file, MANUAL_NOTE)
        return
    try:
        pdf = ensure_text_layer(file)
    except OcrError as e:
        raise InvalidUpload(f"PDF okunamadı: {e}") from e
    for other in result.records:
        if other.work.id != record.work.id:
            continue
        for candidate in other.items:
            waiting = candidate.evidence.kind in PDF_KINDS and candidate.status != ItemStatus.DONE
            if not waiting and candidate is not item:
                continue
            candidate.evidence.note = None
            try:
                mark_pdf(candidate.evidence, pdf, work_dir(job_id) / f"{other.number:03d}", other, result.author_name,
                         result.data_year)
                candidate.status, candidate.message = ItemStatus.DONE, None
            except ReferenceNotFoundError as e:
                candidate.status = ItemStatus.UPLOAD
                candidate.message = (f"{e} Yüklediğiniz PDF'te yayınınız kaynakçada bulunamadı: doğru makale olduğunu "
                                     "kontrol edin ya da sayfayı elle işaretleyip 'olduğu gibi kullan' ile yükleyin.")
        build(result, other)
    refresh_zip(result)


def _check_pdf(file: Path) -> None:
    import pymupdf

    try:
        with pymupdf.open(file) as doc:
            if doc.needs_pass or not doc.page_count:
                raise InvalidUpload("PDF parola korumalı ya da boş.")
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as e:
        raise InvalidUpload("PDF bozuk, açılamadı.") from e


def _stamped_image(file: Path, label: str, original_name: str) -> Path:
    from app.services.evidence.screenshot import stamp_header

    out = file.with_name(f"{file.stem}_etiketli.png")
    try:
        with Image.open(file) as img:
            if img.format not in ("PNG", "JPEG"):
                raise InvalidUpload("Yalnızca PDF, PNG ya da JPG yüklenebilir.")
            img.convert("RGB").save(out, "PNG")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise InvalidUpload("Yalnızca PDF, PNG ya da JPG yüklenebilir.") from e
    stamp_header(out, f"Elle yüklendi: {original_name}", label)
    return out


def find(result: PrepareResult, number: int, item_id: int) -> tuple[RecordResult, ItemResult] | None:
    record = next((r for r in result.records if r.number == number), None)
    item = next((i for i in record.items if i.id == item_id), None) if record else None
    return (record, item) if item else None

