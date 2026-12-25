"""İş geçmişi (Sorumlu: Öğrenci 4): tarama ve belge hazırlama işlerinin durumu ve sonucu Postgres'te tutulur.

Celery sonucu Redis'te 24 saat sonra silinir; bu tablo sayesinde "önceki işlerim" listesi, eksik belgenin günler sonra
yüklenmesi ve ekranda görülen taramanın aynen kullanılması mümkün olur. Şifre ya da çerez buraya YAZILMAZ.
"""
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import JSON, DateTime, Integer, String, Text, or_, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.config import get_settings
from app.pipeline.models import TERMINAL_STATES
from app.services import cache


class JobRecord(cache.Base):
    """Şema göçü: migrations/versions/0002_jobs.py"""

    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # Celery görev kimliğiyle aynı
    task: Mapped[str] = mapped_column(String(20), index=True)  # prepare | scan | journal
    kind: Mapped[str] = mapped_column(String(20))
    scholar_id: Mapped[str | None] = mapped_column(String(80), index=True)
    author_name: Mapped[str | None] = mapped_column(Text)
    data_year: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(20), default="PENDING")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(40))
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _session() -> Session:
    return Session(cache._engine(get_settings().database_url), expire_on_commit=False)


def create(task: str, kind: str, *, scholar_id: str | None = None, author_name: str | None = None,
           data_year: int | None = None) -> JobRecord:
    now = _now()
    row = JobRecord(id=str(uuid4()), task=task, kind=kind, scholar_id=scholar_id, author_name=author_name,
                    data_year=data_year, state="PENDING", progress=0, created_at=now, updated_at=now)
    with _session() as s:
        s.add(row)
        s.commit()
    return row


def get(job_id: str, task: str | None = None) -> JobRecord | None:
    with _session() as s:
        row = s.get(JobRecord, job_id)
        return row if row and task in (None, row.task) else None


def save(job_id: str, **values) -> None:
    with _session() as s:
        s.execute(update(JobRecord).where(JobRecord.id == job_id).values(**values, updated_at=_now()))
        s.commit()


@contextmanager
def locked(job_id: str) -> Iterator[JobRecord]:
    """Aynı işin iki belgesi aynı anda yüklenirse ikinci istek bekler; değişiklikler blok sonunda kaydedilir."""
    with _session() as s:
        row = s.scalars(select(JobRecord).where(JobRecord.id == job_id).with_for_update()).one()
        yield row
        row.updated_at = _now()
        s.commit()


def history(scholar_id: str | None = None, limit: int = 20) -> list[JobRecord]:
    query = select(JobRecord).where(JobRecord.task == "prepare")
    if scholar_id:
        query = query.where(JobRecord.scholar_id == scholar_id)
    with _session() as s:
        return list(s.scalars(query.order_by(JobRecord.created_at.desc()).limit(limit)))


def reusable_scan(kind: str, scholar_id: str, data_year: int) -> JobRecord | None:
    """Süren ya da CACHE_TTL_HOURS'tan yeni tamamlanmış tarama (sayfayı yenilemek 1 saatlik taramayı baştan başlatmasın)."""
    limit = _now() - timedelta(hours=get_settings().cache_ttl_hours)
    query = select(JobRecord).where(
        JobRecord.task == "scan", JobRecord.kind == kind, JobRecord.scholar_id == scholar_id,
        JobRecord.data_year == data_year, JobRecord.state != "FAILURE", JobRecord.created_at >= limit,
        # Kuyruktan düşmüş (redis sıfırlanmış) iş sonsuza dek beklenmesin
        or_(JobRecord.state != "PENDING", JobRecord.created_at >= _now() - timedelta(hours=6)))
    with _session() as s:
        return s.scalars(query.order_by(JobRecord.created_at.desc()).limit(1)).first()


def fail_interrupted() -> int:
    """Worker açılırken: önceki worker'ın yarıda bıraktığı işler sonsuza dek 'sürüyor' görünmesin.

    PENDING işler kuyrukta durur ve çalışır; onlara dokunulmaz. (Tek worker servisi varsayılır, bkz. docker-compose.)
    """
    with _session() as s:
        done = s.execute(update(JobRecord).where(JobRecord.state.not_in([*TERMINAL_STATES, "PENDING"])).values(
            state="FAILURE", message="İşlem yarıda kesildi (servis yeniden başlatıldı). Tekrar başlatın.", updated_at=_now()))
        s.commit()
        return done.rowcount
