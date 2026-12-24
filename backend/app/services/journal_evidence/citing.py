"""YOL 1 - atıf yapan çalışmanın dergisini bulma ve dizin kanıtı (hocaların elle yaptığı işin otomasyonu).

Hocaların yöntemi: Google Scholar'da "Alıntılanma sayısı"ndan atıf yapan çalışmayı görür -> dergisini bulur ->
dergiyi Master Journal List'te (mjl.clarivate.com) aratır -> dizin bilgisini ekran görüntüsüyle belgeler.
Kılavuz karşılığı: "Atıfların doğrudan atıf yapan makaleler üzerinden gösterilmesi" (s.14-31).

Bu modül:
  1. Atıf yapan çalışmayı Crossref'te bulur (DOI ya da başlık; başlıkta bulanık eşleşme) -> dergi adı, ISSN, tür, yıl
  2. Kılavuz kuralı: atıfı yapan çalışma BİLDİRİ ise (proceedings) atıf KABUL EDİLMEZ -> dergi kanıtı toplanmaz
  3. Dergi makalesiyse collect_journal_evidence: önce MJL (WoS dizini), sonra Scopus, DergiPark / dergi sitesi
Scholar'dan atıf listesini çekmek Öğrenci 1'in sağlayıcısındadır (services/scholar); bu modül her atıf için çağrılır.
"""
from dataclasses import dataclass, field

import httpx
from rapidfuzz import fuzz

from app.config import get_settings
from app.services.journal_evidence.collector import collect_journal_evidence
from app.services.journal_evidence.models import JournalEvidenceReport, JournalQuery

CROSSREF = "https://api.crossref.org/works"
JOURNAL_TYPES = {"journal-article"}
PROCEEDINGS_TYPES = {"proceedings-article", "proceedings"}
MIN_TITLE_SIMILARITY = 90


@dataclass
class CitingWorkInfo:
    title: str
    doi: str | None
    journal: str | None
    issn: str | None
    eissn: str | None
    work_type: str  # Crossref türü: journal-article | proceedings-article | book-chapter ...
    year: int | None
    match_score: float | None = None  # başlıkla bulunduysa benzerlik (0-100)
    notes: list[str] = field(default_factory=list)


def _params() -> dict:
    mail = get_settings().contact_email
    return {"mailto": mail} if mail else {}


def _info(item: dict, score: float | None = None) -> CitingWorkInfo:
    types = {t["type"]: t["value"] for t in item.get("issn-type", [])}
    issns = item.get("ISSN", [])
    date = (item.get("published-print") or item.get("published") or item.get("issued") or {}).get("date-parts", [[None]])
    return CitingWorkInfo(
        title=(item.get("title") or [""])[0],
        doi=item.get("DOI"),
        journal=(item.get("container-title") or [None])[0],
        issn=types.get("print") or (issns[0] if issns else None),
        eissn=types.get("electronic") or (issns[1] if len(issns) > 1 else None),
        work_type=item.get("type", "unknown"),
        year=date[0][0] if date and date[0] else None,
        match_score=score,
    )


def find_citing_work(doi: str | None = None, title: str | None = None) -> CitingWorkInfo | None:
    if doi:
        r = httpx.get(f"{CROSSREF}/{doi}", params=_params(), timeout=20)
        if r.status_code == 200:
            return _info(r.json()["message"])
    if not title:
        return None
    r = httpx.get(CROSSREF, params={"query.bibliographic": title, "rows": 5, **_params()}, timeout=20)
    r.raise_for_status()
    best, best_score = None, 0.0
    for item in r.json()["message"]["items"]:
        score = fuzz.token_sort_ratio(title.lower(), (item.get("title") or [""])[0].lower())
        if score > best_score:
            best, best_score = item, score
    if not best or best_score < MIN_TITLE_SIMILARITY:
        return None
    return _info(best, best_score)


@dataclass
class CitingEvidenceResult:
    work: CitingWorkInfo | None
    decision: str  # accepted_pending_index | rejected | not_found
    reasons: list[str]
    journal_report: JournalEvidenceReport | None = None


def citing_work_evidence(doi: str | None = None, title: str | None = None,
                         data_year: int | None = None) -> CitingEvidenceResult:
    work = find_citing_work(doi, title)
    if not work:
        return CitingEvidenceResult(None, "not_found", ["Atıf yapan çalışma Crossref'te bulunamadı: DOI ile deneyin."])
    reasons = []
    if work.work_type in PROCEEDINGS_TYPES:
        return CitingEvidenceResult(work, "rejected", [
            "Atıfı yapan çalışma bir BİLDİRİ: bildiri içinde yapılan atıflar kabul edilmez (dergi kanıtı toplanmadı)."])
    if work.work_type not in JOURNAL_TYPES:
        reasons.append(f"Çalışma türü '{work.work_type}': dergi makalesi değil, elle kontrol edin.")
    if data_year and work.year and work.year != data_year:
        reasons.append(f"Atıf yapan çalışmanın yılı {work.year}, seçilen yıl {data_year}: kabul edilmez.")
        return CitingEvidenceResult(work, "rejected", reasons)
    if not (work.issn or work.eissn or work.journal):
        return CitingEvidenceResult(work, "not_found", reasons + ["Derginin ISSN/adı bulunamadı."])
    report = collect_journal_evidence(JournalQuery(issn=work.issn, eissn=work.eissn, title=work.journal,
                                                   data_year=data_year))
    if not report.indexes:
        reasons.append("Atıf yapan derginin kılavuz kapsamındaki bir dizinde tarandığı gösterilemedi.")
    return CitingEvidenceResult(work, "accepted_pending_index" if report.indexes else "rejected", reasons, report)
