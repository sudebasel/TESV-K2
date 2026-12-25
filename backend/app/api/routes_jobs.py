"""Tarama, belge hazırlama, iş geçmişi ve kullanıcının tamamladığı belgeler (Sorumlu: Öğrenci 4)."""
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from celery import Task
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.exc import NoResultFound

from app.api.routes_dbsession import call_browser, check_capture, ensure_db_session
from app.models.schemas import CitationRow, EvidenceKind, JobKind, JobStatus, PublicationRow
from app.pipeline import prepare, store, tasks
from app.pipeline.models import (
    TERMINAL_STATES,
    ItemResult,
    ItemStatus,
    JobDetail,
    JobSummary,
    ManualFix,
    PrepareRequest,
    PrepareResult,
    RecordResult,
    RecordStatus,
    ScanRequest,
    ScanStatus,
)
from app.pipeline.evidence import tab_for
from app.pipeline.scan import is_mock, reevaluate
from app.services.dbsession import browser

router = APIRouter(tags=["Belge Hazırlama İşleri"])
MAX_UPLOAD_BYTES = 60 * 1024 * 1024


def start(row: store.JobRecord, task: Task, *args) -> None:
    """Kuyruğa ekler. Redis kapalıysa iş 'bekliyor' görünümünde asılı kalmaz."""
    try:
        task.apply_async((row.id, *args), task_id=row.id, retry=False)
    except Exception as e:  # noqa: BLE001  kombu/redis bağlantı hataları
        message = "İş kuyruğuna ulaşılamadı (redis/worker çalışıyor mu?)."
        store.save(row.id, state="FAILURE", message=message)
        raise HTTPException(503, message) from e


def _files(result: PrepareResult) -> list[str]:
    return [f for f in (result.zip_file, *(r.file for r in result.records)) if f]


def _detail(row: store.JobRecord) -> JobDetail:
    result = PrepareResult.model_validate(row.result) if row.result else None
    return JobDetail(job_id=row.id, state=row.state, progress=row.progress, message=row.message, kind=row.kind,
                     author_name=row.author_name, data_year=row.data_year, created_at=row.created_at,
                     error_code=row.error_code, result=result, output_files=_files(result) if result else [])


# --------------------------------------------------------------------------- tarama
def _scan_status(row: store.JobRecord) -> ScanStatus:
    return ScanStatus(job_id=row.id, state=row.state, progress=row.progress, message=row.message, kind=row.kind,
                      created_at=row.created_at, error_code=row.error_code, result=row.result)


@router.post("/scans", response_model=ScanStatus, dependencies=[Depends(ensure_db_session)])
def create_scan(req: ScanRequest):
    """Yayın / atıf taramasını arka planda başlatır. Aynı tarama sürüyorsa ya da yeniyse onu döndürür (refresh hariç)."""
    # Mock verisi anında gelir ve geliştirme sırasında değişir: eski sonucu göstermek yanıltıcı olur
    row = None if req.refresh or is_mock() else store.reusable_scan(req.kind.value, req.scholar_id, req.data_year)
    if row is None:
        row = store.create("scan", req.kind.value, scholar_id=req.scholar_id, author_name=req.author_name,
                           data_year=req.data_year)
        start(row, tasks.run_scan, req.model_dump(mode="json"))
    return _scan_status(row)


@router.get("/scans/{scan_id}", response_model=ScanStatus)
def scan_status(scan_id: str):
    if not (row := store.get(scan_id, "scan")):
        raise HTTPException(404, "Tarama bulunamadı.")
    return _scan_status(row)


class EvaluateRequest(BaseModel):
    """publication ya da citation'dan biri verilir."""

    publication: PublicationRow | None = None
    citation: CitationRow | None = None
    author_name: str
    data_year: int
    fix: ManualFix


@router.post("/evaluate", response_model=CitationRow | PublicationRow)
def evaluate(req: EvaluateRequest):
    """'Kontrol gerekli' kaydında kullanıcının tür / dizin düzeltmesiyle karar yeniden hesaplanır."""
    row = req.citation or req.publication
    if row is None:
        raise HTTPException(422, "Yayın ya da atıf gerekli.")
    return reevaluate(row, req.fix, req.author_name, req.data_year)


# --------------------------------------------------------------------------- belge hazırlama
@router.post("/jobs", response_model=JobStatus, dependencies=[Depends(ensure_db_session)])
def create_job(req: PrepareRequest):
    row = store.create("prepare", req.kind.value, scholar_id=req.scholar_id, author_name=req.author_name,
                       data_year=req.data_year)
    task = tasks.prepare_articles if req.kind == JobKind.ARTICLES else tasks.prepare_citations
    start(row, task, req.model_dump(mode="json"))
    return JobStatus(job_id=row.id, state=row.state)


@router.get("/jobs", response_model=list[JobSummary])
def job_history(scholar_id: str | None = None):
    """Önceki işlerim (yeniden eskiye, en çok 20)."""
    found = []
    for row in store.history(scholar_id):
        records = (row.result or {}).get("records", [])
        found.append(JobSummary(
            job_id=row.id, kind=row.kind, scholar_id=row.scholar_id, author_name=row.author_name,
            data_year=row.data_year, state=row.state, message=row.message, created_at=row.created_at,
            record_count=len(records), done_count=sum(r["status"] == RecordStatus.DONE.value for r in records),
            zip_file=(row.result or {}).get("zip_file")))
    return found


def _job(job_id: str) -> store.JobRecord:
    if not (row := store.get(job_id, "prepare")):
        raise HTTPException(404, "İş bulunamadı.")
    return row


@router.get("/jobs/{job_id}", response_model=JobDetail)
def job_status(job_id: str):
    return _detail(_job(job_id))


@router.post("/jobs/{job_id}/retry", response_model=JobDetail, dependencies=[Depends(ensure_db_session)])
def retry_job(job_id: str):
    """Hata veren ya da oturum düştüğü için alınamayan belgeleri yeniden dener."""
    with _editing(job_id) as (row, _):
        row.state, row.progress, row.message = "PENDING", 0, "Yeniden deneme sırada"
    # Yeni Celery kimliği: aynı kimlikle ikinci görev, ilkinin sonucuyla karışır
    try:
        tasks.retry_failed.apply_async((job_id,), retry=False)
    except Exception as e:  # noqa: BLE001
        store.save(job_id, state="SUCCESS", progress=100)  # önceki sonuç hâlâ geçerli
        raise HTTPException(503, "İş kuyruğuna ulaşılamadı (redis/worker çalışıyor mu?).") from e
    return _detail(_job(job_id))


# --------------------------------------------------------------------------- kullanıcının tamamladığı belgeler
@contextmanager
def _editing(job_id: str) -> Iterator[tuple[store.JobRecord, PrepareResult]]:
    """İş bittikten sonra sonucu değiştirme: worker ile aynı anda yazılmaz."""
    try:
        with store.locked(job_id) as row:
            if row.task != "prepare":
                raise HTTPException(404, "İş bulunamadı.")
            if row.state not in TERMINAL_STATES:
                raise HTTPException(409, "İş sürüyor: tamamlanınca tekrar deneyin.")
            if not row.result:
                raise HTTPException(409, "Bu işin tamamlanacak belgesi yok.")
            result = PrepareResult.model_validate(row.result)
            yield row, result
            row.result = result.model_dump(mode="json")
            if row.state == "SUCCESS":
                row.message = tasks._summary(result)
    except NoResultFound:
        raise HTTPException(404, "İş bulunamadı.") from None


def _find(result: PrepareResult, number: int, item_id: int) -> tuple[RecordResult, ItemResult]:
    if not (found := prepare.find(result, number, item_id)):
        raise HTTPException(404, "Belge bulunamadı.")
    return found


def _new_file(job_id: str, number: int, item_id: int, suffix: str) -> Path:
    folder = prepare.work_dir(job_id) / f"{number:03d}" / "kullanici"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{item_id:02d}_{datetime.now():%H%M%S%f}{suffix}"


@router.post("/uploads", response_model=JobDetail)
def upload(job_id: str = Form(), record: int = Form(), item: int = Form(), file: UploadFile = File(),
           as_is: bool = Form(False, description="Sayfa zaten işaretli: dosyayı değiştirmeden kullan")):
    """İndirilemeyen makalenin PDF'i ya da hazır kanıt görüntüsü (PDF / PNG / JPG)."""
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Dosya 60 MB'den büyük.")
    if not data:
        raise HTTPException(422, "Dosya boş.")
    with _editing(job_id) as (_, result):
        target, wanted = _find(result, record, item)
        # Kullanıcının dosya adı yola karışmaz; tür adından değil içerikten anlaşılır
        path = _new_file(job_id, record, item, ".pdf" if data[:1024].find(b"%PDF-") >= 0 else ".img")
        path.write_bytes(data)
        try:
            prepare.use_upload(job_id, result, target, wanted, path, Path(file.filename or "dosya").name[:120], as_is)
        except prepare.InvalidUpload as e:
            path.unlink(missing_ok=True)
            raise HTTPException(422, str(e)) from e
    return _detail(_job(job_id))


@router.post("/jobs/{job_id}/records/{number}/items/{item_id}/open")
def open_item(job_id: str, number: int, item_id: int):
    """Belgenin sayfasını gömülü tarayıcıda açar. Adres istekten değil, işin kendi kaydından okunur."""
    row = _job(job_id)
    if not row.result:
        raise HTTPException(404, "Belge bulunamadı.")
    _, item = _find(PrepareResult.model_validate(row.result), number, item_id)
    url = item.url or item.evidence.source_url
    if not url or not re.match(r"https?://", url):
        raise HTTPException(422, "Bu belge için açılacak adres bilinmiyor: sayfayı gömülü tarayıcıda siz açın.")
    if is_mock() and not browser.browser_available():
        return {"opened": url}
    return call_browser(browser.goto, item.database or tab_for(url), url)


class CaptureItemRequest(BaseModel):
    append: bool = False  # çok sayfalı listenin sonraki sayfası


class CaptureItemResponse(BaseModel):
    job: JobDetail
    check: dict | None = None  # WoS/Scopus listesinde filtre ifadelerinin OCR kontrolü


@router.post("/jobs/{job_id}/records/{number}/items/{item_id}/capture", response_model=CaptureItemResponse)
def capture_item(job_id: str, number: int, item_id: int, req: CaptureItemRequest):
    """'Bu ekranı kanıt olarak kaydet': gömülü tarayıcıdaki ekranı bu belgeye bağlar ve PDF'i günceller."""
    check = None
    with _editing(job_id) as (row, result):
        record, item = _find(result, number, item_id)
        if req.append and item.status != ItemStatus.DONE:
            raise HTTPException(409, "Önce ilk sayfa kaydedilmeli.")
        label = item.evidence.label
        out = _new_file(job_id, number, item_id, ".png")
        db = item.database or tab_for(item.url or item.evidence.source_url)
        if is_mock() and not browser.browser_available():
            from app.pipeline.mock_evidence import draw_screen

            draw_screen(out, label, [record.title], "Kullanıcının kaydettiği örnek ekran")
        else:
            call_browser(browser.capture_current, db, out, label)
        if req.append:
            prepare.append_page(result, record, item, out)
        else:
            note = None
            if item.evidence.kind == EvidenceKind.DATABASE_CITATION_REPORT:
                check = check_capture(db, out, row.data_year, (row.author_name or "").split(" ")[-1])
                note = check["detail"] if check and not check["ok"] else None
            prepare.complete_with(result, record, item, out, note)
    return CaptureItemResponse(job=_detail(_job(job_id)), check=check)


@router.post("/jobs/{job_id}/records/{number}/finalize", response_model=JobDetail)
def finalize_record(job_id: str, number: int):
    """Kullanıcı eksik belgeyle devam etmek isterse: eldeki belgelerle PDF üretilir ve 'eksik' olarak işaretlenir."""
    from app.services.pdf.assemble import MissingEvidenceError

    with _editing(job_id) as (_, result):
        record = next((r for r in result.records if r.number == number), None)
        if not record:
            raise HTTPException(404, "Kayıt bulunamadı.")
        try:
            prepare.build(result, record, allow_missing=True)
        except MissingEvidenceError as e:
            raise HTTPException(409, "Bu kayıt için henüz hiçbir belge yok.") from e
        prepare.refresh_zip(result)
    return _detail(_job(job_id))


