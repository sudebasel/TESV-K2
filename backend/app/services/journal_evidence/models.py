"""Dergi kanıtı sonuç modelleri (API ve arayüz bu yapıyı kullanır)."""
from pydantic import BaseModel, Field


class JournalQuery(BaseModel):
    issn: str | None = Field(None, description="Basılı ISSN, ör. 1300-0527")
    eissn: str | None = Field(None, description="Elektronik ISSN, ör. 2149-0120")
    title: str | None = Field(None, description="Dergi adı (ISSN yoksa ya da doğrulama için)")
    dergipark_url: str | None = Field(None, description="Biliniyorsa DergiPark dergi adresi")
    homepage_url: str | None = Field(None, description="Biliniyorsa dergi web sitesi (DergiPark dışı)")
    data_year: int | None = Field(None, description="Teşvik veri yılı: 5 yıl kuralı bu yıla göre hesaplanır")
    # site: dergi web sitesi - yalnızca dergi DergiPark'ta bulunamazsa çalışır
    sources: list[str] = Field(default_factory=lambda: ["wos", "scopus", "dergipark", "trdizin", "site"])

    @property
    def issns(self) -> list[str]:
        return [i for i in (self.issn, self.eissn) if i]


class ShotOut(BaseModel):
    file: str
    label: str
    url: str
    evidence: str
    highlighted: dict[str, int] = {}


class SourceResult(BaseModel):
    source: str  # wos | scopus | dergipark | site
    name: str
    status: str  # found | not_found | guided | error | skipped
    detail: str = ""
    fields: dict[str, str | int | list[str] | None] = {}
    indexes: list[str] = []  # IndexType değerleri (SCIE, SCOPUS, TR_DIZIN ...)
    shots: list[ShotOut] = []
    notes: list[str] = []
    strategy: list[str] = []  # hangi uyarlanabilir strateji işe yaradı
    guided_instructions: list[str] = []


class JournalEvidenceReport(BaseModel):
    query: JournalQuery
    title: str | None = None
    indexes: list[str] = []
    primary_index: str | None = None
    founded_year: int | None = None
    age_ok: bool | None = None  # derginin en az 5 yıldır yayımlandığı (kılavuz s.7, s.27)
    guide_requirements: list[str] = []  # bu dizin için kılavuzun istediği belgeler ve durumu
    sources: list[SourceResult] = []
    pdf: str | None = None  # tüm kanıtların birleştirildiği tek PDF (data_dir'e göre)
    report_json: str | None = None
    folder: str | None = None
