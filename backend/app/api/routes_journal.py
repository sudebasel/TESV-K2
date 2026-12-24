"""Dergi dizin kanıtları (WoS MJL + Scopus + DergiPark + dergi sitesi) ve üretilen dosyaların sunulması."""
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import get_settings
from app.services.journal_evidence.citing import citing_work_evidence
from app.services.journal_evidence.collector import collect_journal_evidence
from app.services.journal_evidence.models import JournalEvidenceReport, JournalQuery

router = APIRouter(tags=["Dergi kanıtları"])
SERVED_DIRS = ("journal_evidence", "captures", "output")  # arayüze açılan data alt klasörleri


@router.post("/journal-evidence", response_model=JournalEvidenceReport)
def journal_evidence(q: JournalQuery):
    """Derginin dizin kanıtlarını toplar (1-3 dk sürer; kullanıcı gömülü tarayıcıdan izleyebilir).

    Not (Öğrenci 4): uçtan uca iş akışında bu çağrı Celery işine (pipeline.tasks) taşınacak.
    """
    if not (q.issns or q.title):
        raise HTTPException(422, "ISSN, e-ISSN ya da dergi adından en az biri gerekli.")
    try:
        return collect_journal_evidence(q)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Paylaşımlı tarayıcıya ulaşılamadı: {e}") from e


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
def data_file(path: str):
    """data klasöründeki kanıt dosyası (PNG/PDF/JSON). Yalnızca izinli alt klasörler; '..' ile dışarı çıkılamaz."""
    root = Path(get_settings().data_dir).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or target.relative_to(root).parts[:1] not in [(d,) for d in SERVED_DIRS]:
        raise HTTPException(404, "Dosya bulunamadı.")
    if not target.is_file():
        raise HTTPException(404, "Dosya bulunamadı.")
    return FileResponse(target)
