"""İş akışına özgü modeller (Sorumlu: Öğrenci 4).

Ortak sözleşme olan models/schemas.py değiştirilmez (4 onay ister); JobRequest ve JobStatus burada genişletilir.
"""
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

from app.models.schemas import (
    CitationRow,
    EvidenceItem,
    IndexType,
    JobKind,
    JobRequest,
    JobStatus,
    Publication,
    PublicationRow,
    WorkType,
)
from app.services.journal_evidence.models import JournalEvidenceReport

TERMINAL_STATES = {"SUCCESS", "FAILURE"}


def citation_key(row: CitationRow) -> str:
    """Aynı çalışma hocanın birden fazla yayınına atıf yapabilir: kayıt anahtarı ikisini birlikte taşır."""
    return f"{row.cited.id}::{row.citing.id}"


# --------------------------------------------------------------------------- istekler
class ManualFix(BaseModel):
    """'Kontrol gerekli' kaydında kullanıcının düzeltmesi. Boş bırakılan alan değişmez."""

    work_type: WorkType | None = None
    index: IndexType | None = None
    volume: str | None = Field(None, max_length=40)
    issue: str | None = Field(None, max_length=40)
    pages: str | None = Field(None, max_length=40)


class ScanRequest(BaseModel):
    kind: JobKind
    scholar_id: str
    author_name: str
    data_year: int
    refresh: bool = Field(False, description="Yakın zamanda yapılmış taramayı kullanma, yeniden tara")


class PrepareRequest(JobRequest):
    """item_ids: makalede yayın kimliği; atıfta 'atıf alan::atıf yapan' (yalnızca atıf yapanın kimliği de kabul edilir)."""

    scan_id: str | None = Field(None, description="Ekranda görülen tarama; verilmezse yeniden taranır")
    fixes: dict[str, ManualFix] = Field(default_factory=dict, description="Kayıt anahtarı -> elle düzeltme")
    database_reports: bool = Field(True, description="Atıfta Yol B: açık WoS/Scopus oturumundan atıf listesi")


# --------------------------------------------------------------------------- sonuçlar
class ItemStatus(str, Enum):
    PENDING = "pending"
    DONE = "done"
    UPLOAD = "upload"  # PDF bulunamadı / kaynakçada atıf bulunamadı: kullanıcı dosya yükler
    GUIDED = "guided"  # kullanıcı gömülü tarayıcıda tamamlayıp ekranı kaydeder
    LOGIN = "login"  # oturum düşmüş
    ERROR = "error"


class ItemResult(BaseModel):
    """Kayıttaki tek belge: kanıt planı kalemi + üretim durumu."""

    id: int
    evidence: EvidenceItem
    status: ItemStatus = ItemStatus.PENDING
    message: str | None = None
    instructions: list[str] = []
    database: str | None = None  # yönlendirmeli adımın açılacağı tarayıcı sekmesi
    url: str | None = None
    extra_files: list[str] = []  # çok sayfalı atıf listesinin 2. ve sonraki görüntüleri
    # Scopus atıf listesine eklenen dizin kanıtında dergi kayıttaki yayının değil, atıf yapanın dergisidir
    journal_of: Publication | None = None


class RecordStatus(str, Enum):
    DONE = "done"
    PARTIAL = "partial"  # kullanıcı eksik belgeyle oluşturmayı seçti
    NEEDS_ACTION = "needs_action"


class RecordResult(BaseModel):
    """Tek PDF'e karşılık gelen kayıt (makale, atıf ya da veri tabanı atıf listesi)."""

    key: str
    kind: str  # article | citation | database_report
    number: int
    title: str
    subtitle: str = ""
    work: Publication
    cited: Publication | None = None
    items: list[ItemResult] = []
    status: RecordStatus = RecordStatus.NEEDS_ACTION
    file: str | None = None  # data_dir'e göre
    optional: bool = False  # Yol B listesi alınamadı ama atıflar Yol A ile de belgelendi
    notes: list[str] = []


class PrepareResult(BaseModel):
    out_dir: str  # data_dir'e göre
    author_name: str
    data_year: int
    records: list[RecordResult] = []
    zip_file: str | None = None
    notes: list[str] = []


class ScanResult(BaseModel):
    kind: JobKind
    publications: list[PublicationRow] = []
    citations: list[CitationRow] = []


class JobDetail(JobStatus):
    """GET /api/jobs/{id}: ortak JobStatus + kayıt ayrıntıları."""

    kind: str
    author_name: str | None = None
    data_year: int | None = None
    created_at: datetime
    error_code: str | None = None  # ör. db_login_required -> arayüz giriş adımına döner
    result: PrepareResult | None = None


class ScanStatus(JobStatus):
    kind: str
    created_at: datetime
    error_code: str | None = None
    result: ScanResult | None = None


class JournalJobStatus(JobStatus):
    error_code: str | None = None
    report: JournalEvidenceReport | None = None


class JobSummary(BaseModel):
    """'Önceki işlerim' listesindeki satır."""

    job_id: str
    kind: str
    scholar_id: str | None
    author_name: str | None
    data_year: int | None
    state: str
    message: str | None
    created_at: datetime
    record_count: int = 0
    done_count: int = 0
    zip_file: str | None = None
