"""Dergi dizin kanıtları (WoS MJL + Scopus + DergiPark + dergi sitesi) ve üretilen dosyaların sunulması."""
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.api.routes_jobs import start
from app.config import get_settings
from app.pipeline import store
from app.pipeline.models import JournalJobStatus
from app.pipeline.tasks import run_journal_evidence
from app.services.journal_evidence.citing import citing_work_evidence
from app.services.journal_evidence.models import JournalQuery

router = APIRouter(tags=["Dergi kanıtları"])
SERVED_DIRS = ("journal_evidence", "captures", "output")  # arayüze açılan data alt klasörleri


def _status(row: store.JobRecord) -> JournalJobStatus:
    return JournalJobStatus(job_id=row.id, state=row.state, progress=row.progress, message=row.message,
                            error_code=row.error_code, report=row.result)


@router.post("/journal-evidence", response_model=JournalJobStatus)
def journal_evidence(q: JournalQuery):
    """Derginin dizin kanıtlarını arka planda toplar (1-3 dk; kullanıcı gömülü tarayıcıdan izleyebilir)."""
    if not (q.issns or q.title):
        raise HTTPException(422, "ISSN, e-ISSN ya da dergi adından en az biri gerekli.")
    row = store.create("journal", "journal", data_year=q.data_year)
    start(row, run_journal_evidence, q.model_dump(mode="json"))
    return _status(row)


@router.get("/journal-evidence/{job_id}", response_model=JournalJobStatus)
def journal_evidence_status(job_id: str):
    if not (row := store.get(job_id, "journal")):
        raise HTTPException(404, "İş bulunamadı.")
    return _status(row)


class CitingQuery(BaseModel):
    doi: str | None = None
    title: str | None = None
    data_year: int | None = None


@router.post("/citing-evidence")
def citing_evidence(q: CitingQuery):
    """YOL 1: atıf yapan çalışma -> dergisi (Crossref) -> bildiri kuralı -> dergi dizin kanıtı (MJL öncelikli)."""
    if not (q.doi or q.title):
        raise HTTPException(422, "DOI ya da başlık gerekli.")
    r = citing_work_evidence(q.doi, q.title, q.data_year)
    return {"work": asdict(r.work) if r.work else None, "decision": r.decision, "reasons": r.reasons,
            "journal_report": r.journal_report.model_dump() if r.journal_report else None}


@router.get("/files/{path:path}")
def data_file(path: str, download: bool = False):
    """data klasöründeki kanıt dosyası. PDF/PNG tarayıcıda açılır; ZIP ya da ``download=true`` ise indirilir.

    Yalnızca izinli alt klasörler sunulur; '..' ile dışarı çıkılamaz.
    """
    root = Path(get_settings().data_dir).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or target.relative_to(root).parts[:1] not in [(d,) for d in SERVED_DIRS]:
        raise HTTPException(404, "Dosya bulunamadı.")
    if not target.is_file():
        raise HTTPException(404, "Dosya bulunamadı.")
    return FileResponse(target, filename=target.name if download or target.suffix == ".zip" else None)
