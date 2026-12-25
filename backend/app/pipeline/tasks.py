"""Arka plan işleri (Sorumlu: Öğrenci 4 - diğer modülleri birleştirir).

  run_scan            : yayın / atıf listesi + dizinler + kılavuz kararı          (pipeline.scan)
  prepare_articles    : seçilen makaleler -> kayıt başına tek PDF -> ZIP           (pipeline.prepare)
  prepare_citations   : seçilen atıflar, Yol B + Yol A                             (pipeline.prepare)
  retry_failed        : hata veren / oturum bekleyen belgeleri yeniden dener
  run_journal_evidence: tek derginin dizin kanıtları (arayüzdeki bağımsız araç)

İlerleme ve sonuç `jobs` tablosuna yazılır (pipeline.store); arayüz oradan okur.
Oturum: WoS/Scopus/MJL/DergiPark girişi iş başında CANLI yoklanır (mock modda ya da REQUIRE_DB_LOGIN=false iken atlanır).
"""
import logging
from collections.abc import Callable

from celery import Task
from celery.signals import worker_ready
from fastapi import HTTPException

from app.config import get_settings
from app.pipeline import prepare, store
from app.pipeline.models import PrepareRequest, PrepareResult, RecordStatus, ScanRequest, ScanResult
from app.pipeline.scan import is_mock, scan_citations, scan_publications
from app.models.schemas import JobKind
from app.services.dbsession import browser
from app.services.dbsession.browser import DbLoginRequired
from app.services.dbsession.common import GuidedStepRequired
from app.services.scholar.base import get_provider
from app.worker import celery_app

log = logging.getLogger(__name__)


class JobFailed(RuntimeError):
    """Kullanıcıya gösterilecek mesajla biten iş."""


@worker_ready.connect
def _close_interrupted(**_) -> None:
    if n := store.fail_interrupted():
        log.warning("Yarıda kalan %d iş 'başarısız' olarak işaretlendi", n)


def _describe(e: Exception) -> tuple[str, str | None]:
    """(mesaj, arayüzün tanıdığı kod)"""
    if isinstance(e, DbLoginRequired):
        return str(e), "db_login_required"
    if isinstance(e, GuidedStepRequired):
        return "Tarayıcıda tamamlamanız gereken bir adım var: " + "; ".join(e.instructions), "guided_step"
    if isinstance(e, HTTPException):
        return str(e.detail), None
    if isinstance(e, prepare.NothingToPrepare):
        return str(e), None
    log.exception("İş beklenmeyen hatayla durdu")
    return f"Beklenmeyen hata ({type(e).__name__}). Ayrıntı worker günlüğünde.", None


def _run(task: Task, job_id: str, work: Callable[[Callable[..., None]], tuple[dict, str]]) -> None:
    """Durum yönetimi: STARTED -> PROGRESS -> SUCCESS / FAILURE. ``work`` (sonuç, mesaj) döndürür."""
    def report(percent: int, message: str, **values) -> None:
        store.save(job_id, state="PROGRESS", progress=percent, message=message, **values)
        if not task.request.is_eager:
            task.update_state(state="PROGRESS", meta={"progress": percent, "message": message})

    store.save(job_id, state="STARTED", progress=0, message="Başlatıldı", error_code=None)
    try:
        result, message = work(report)
    except Exception as e:  # noqa: BLE001  her hata kullanıcıya anlaşılır mesajla döner
        text, code = _describe(e)
        store.save(job_id, state="FAILURE", message=text, error_code=code)
        raise JobFailed(text) from e
    store.save(job_id, state="SUCCESS", progress=100, message=message, result=result)


def live_sessions(report: Callable[..., None]) -> tuple[list[str], list[str]]:
    """(atıf raporu alınabilecek veri tabanları, uyarılar). Hiçbir oturum geçerli değilse ``DbLoginRequired``."""
    if is_mock():
        return [], []
    try:
        known = browser.require_login()
    except DbLoginRequired:
        if get_settings().require_db_login:
            raise
        return [], ["Giriş yapılmadan çalıştırıldı: oturum isteyen belgeler alınamayabilir."]
    alive, warnings = [], []
    for db in known:
        name = browser.DATABASES[db].name
        report(2, f"{name} oturumu kontrol ediliyor")
        limited = browser.get_status(db)["access"] == "limited"  # abonelik yok: dergi kanıtı alınır, atıf listesi alınmaz
        try:
            if limited:
                if not browser.probe_session(db)["logged_in"]:
                    raise DbLoginRequired(f"{name} oturumu geçerli değil.")
            else:
                browser.ensure_fresh_session(db)
            alive.append(db)
        except DbLoginRequired as e:
            warnings.append(str(e))
    if not alive and get_settings().require_db_login:
        raise DbLoginRequired("Oturumların süresi dolmuş. Lütfen tekrar giriş yapın.")
    return [db for db in browser.logged_in_databases() if db in alive], warnings


def _scan(req: ScanRequest, report: Callable[..., None]) -> ScanResult:
    if req.kind == JobKind.ARTICLES:
        return ScanResult(kind=req.kind, publications=scan_publications(
            get_provider(), req.scholar_id, req.data_year, report))
    return ScanResult(kind=req.kind, citations=scan_citations(
        get_provider(), req.scholar_id, req.author_name, req.data_year, report))


@celery_app.task(bind=True, name="run_scan")
def run_scan(self, job_id: str, request: dict) -> None:
    req = ScanRequest(**request)

    def work(report):
        found = _scan(req, report)
        return found.model_dump(mode="json"), f"{len(found.publications) + len(found.citations)} kayıt bulundu"

    _run(self, job_id, work)


def _summary(result: PrepareResult) -> str:
    done = sum(r.status == RecordStatus.DONE for r in result.records)
    waiting = sum(r.status == RecordStatus.NEEDS_ACTION and not r.optional for r in result.records)
    return f"{done} belge hazır" + (f", {waiting} belge sizin tamamlamanızı bekliyor" if waiting else "")


def _prepare(task: Task, job_id: str, request: dict) -> None:
    req = PrepareRequest(**request)

    def work(report):
        databases, warnings = live_sessions(report)
        stored = store.get(req.scan_id, "scan") if req.scan_id else None
        if stored and stored.result and (stored.kind, stored.scholar_id, stored.data_year) == (
                req.kind.value, req.scholar_id, req.data_year):
            scan = ScanResult.model_validate(stored.result)
        else:
            scan = _scan(ScanRequest(kind=req.kind, scholar_id=req.scholar_id, author_name=req.author_name,
                                     data_year=req.data_year), lambda p, m: report(p // 20, m))
        job = prepare.Preparation(job_id, req, lambda result, percent, message: report(
            percent, message, result=result.model_dump(mode="json")))
        job.result.notes += warnings
        result = job.run(scan, databases)
        return result.model_dump(mode="json"), _summary(result)

    _run(task, job_id, work)


@celery_app.task(bind=True, name="prepare_articles")
def prepare_articles(self, job_id: str, request: dict) -> None:
    _prepare(self, job_id, request)


@celery_app.task(bind=True, name="prepare_citations")
def prepare_citations(self, job_id: str, request: dict) -> None:
    _prepare(self, job_id, request)


@celery_app.task(bind=True, name="retry_failed")
def retry_failed(self, job_id: str) -> None:
    def work(report):
        live_sessions(report)
        result = PrepareResult.model_validate(store.get(job_id, "prepare").result)
        prepare.retry(job_id, result, lambda r, percent, message: report(percent, message, result=r.model_dump(mode="json")))
        return result.model_dump(mode="json"), _summary(result)

    _run(self, job_id, work)


@celery_app.task(bind=True, name="run_journal_evidence")
def run_journal_evidence(self, job_id: str, query: dict) -> None:
    from app.services.journal_evidence.collector import collect_journal_evidence
    from app.services.journal_evidence.models import JournalQuery

    def work(report):
        found = collect_journal_evidence(
            JournalQuery(**query), on_source=lambda n, total, name: report(5 + 90 * n // total, f"{name} taranıyor"))
        return found.model_dump(mode="json"), "Tamamlandı"

    _run(self, job_id, work)
