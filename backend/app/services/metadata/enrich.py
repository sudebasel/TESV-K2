"""Scholar verisini güvenilir metadata ile zenginleştirme (Sorumlu: Öğrenci 1).

Scholar; DOI, ISSN, yayın türü (makale/bildiri), cilt/sayı ve basım yılını güvenilir vermez.
Bu yüzden her kayıt DOI ile, yoksa başlık + yıl + yazar ile açık API'lerde eşleştirilir:

  Crossref   tür (journal-article | proceedings-article), basım ve online yılı, ISSN, cilt/sayı/sayfa, yayıncı
  OpenAlex   kaynak türü (journal | conference), derleme ayrımı, dergi ana sayfası, açık erişim PDF, W kimliği
  Unpaywall  açık erişim PDF (OpenAlex'te yoksa)

Eşleşme ölçütü: matching.is_same_work (token_set_ratio >= 92, |yıl farkı| <= 1, ortak yazar).
Yıl kuralı: basım (sayı) yılı esastır; online yıl ayrıca online_year alanında tutulur.
Bir kaynağa ulaşılamazsa diğeriyle devam edilir; hiçbiri bulunamazsa tür UNKNOWN kalır ("Kontrol gerekli").
"""
import logging
from collections.abc import Callable
from typing import TypeVar

from app.models.schemas import CitingWork, JournalInfo, Publication, WorkType
from app.services.cache import FetchError
from app.services.metadata import sources
from app.services.metadata.matching import classify, is_preprint_venue, is_same_work, title_score
from app.services.metadata.sources import Record

log = logging.getLogger(__name__)
P = TypeVar("P", bound=Publication)
T = TypeVar("T")

_PREPRINT_KINDS = {"posted-content", "preprint"}
_ARTICLE_TYPES = {WorkType.JOURNAL_ARTICLE, WorkType.REVIEW}


def _try(call: Callable[..., T], *args) -> T | None:
    try:
        return call(*args)
    except FetchError as e:
        log.warning("Metadata kaynağı atlandı: %s", e)
        return None


def best_match(work: Publication, candidates: list[Record]) -> Record | None:
    """Aynı çalışmanın kaydı; aynı başlıkta ön baskı ve dergi sürümü varsa dergi sürümü seçilir."""
    matches = [r for r in candidates
               if is_same_work(work.title, work.year, work.authors, r.title, r.year, r.authors)]
    return max(matches, default=None, key=lambda r: (
        r.kind not in _PREPRINT_KINDS, title_score(work.title, r.title), bool(r.volume)))


def find_records(work: Publication) -> tuple[Record | None, Record | None]:
    """(Crossref kaydı, OpenAlex kaydı)"""
    crossref = openalex = None
    if doi := sources.clean_doi(work.doi):
        crossref = _try(sources.crossref_by_doi, doi)
        openalex = _try(sources.openalex_by_doi, doi)
    if not crossref:
        crossref = best_match(work, _try(sources.crossref_search, work.title) or [])
    if not openalex and crossref and crossref.doi:
        openalex = _try(sources.openalex_by_doi, crossref.doi)
    if not openalex:
        openalex = best_match(work, _try(sources.openalex_search, work.title) or [])
    if openalex and openalex.doi and (not crossref or crossref.kind in _PREPRINT_KINDS) \
            and openalex.kind not in _PREPRINT_KINDS:
        crossref = _try(sources.crossref_by_doi, openalex.doi) or crossref
    return crossref, openalex


def _authors(current: list[str], *found: list[str]) -> list[str]:
    """En eksiksiz liste. Kendine atıf tespiti buna bağlıdır; Scholar uzun listeleri '...' ile keser."""
    return max([*(f for f in found if f), current], key=len)


def _journal(work: Publication, crossref: Record | None, openalex: Record | None) -> JournalInfo | None:
    records = [r for r in (crossref, openalex) if r]

    def first(attr: str):
        return next((v for r in records if (v := getattr(r, attr))), None)

    title = next((r.venues[0] for r in records if r.venues), None) or work.venue
    if not title:
        return work.journal
    info = work.journal.model_copy() if work.journal else JournalInfo(title=title)
    info.title = title
    info.issn = first("issn") or info.issn
    info.eissn = first("eissn") or info.eissn
    if info.eissn == info.issn:  # Crossref e-ISSN'i verip OpenAlex aynı numarayı ISSN-L olarak vermiş olabilir
        info.issn = None
    info.publisher = first("publisher") or info.publisher
    if not info.homepage_url and openalex and openalex.source_id:
        info.homepage_url = _try(sources.openalex_source_homepage, openalex.source_id)
    return info


def _issue_year(scholar: int | None, printed: int | None, other: int | None) -> int | None:
    """Basım yılı. Yayıncı basım tarihini bildirmemişse ve Scholar daha geç bir yıl gösteriyorsa (2025 online,
    2026 sayısı) o yıl basım yılıdır; aksi halde online/yayın yılı kullanılır."""
    return printed or max((y for y in (scholar, other) if y), default=None)


def _enrich(work: P) -> P:
    crossref, openalex = find_records(work)
    records = [r for r in (crossref, openalex) if r]
    work = work.model_copy(deep=True)

    # Yalnızca ön baskı kaydı bulundu ama Scholar başka bir kaynak (dergi/kongre) gösteriyor:
    # yayımlanmış sürümün bilgisi yok demektir, ön baskı bilgisini yayına yazma.
    if records and all(r.kind in _PREPRINT_KINDS for r in records) and work.venue \
            and not is_preprint_venue(work.venue):
        if openalex:
            work.openalex_id = openalex.openalex_id
        work.authors = _authors(work.authors, *(r.authors for r in records))
        work.work_type = classify(venues=[work.venue])
        return work

    # Kaynaklardan biri ön baskıyı, diğeri yayımlanmış sürümü gösteriyorsa yayımlanmış olan kullanılır
    if any(r.kind not in _PREPRINT_KINDS for r in records):
        records = [r for r in records if r.kind not in _PREPRINT_KINDS]
        crossref = crossref if crossref in records else None
        openalex = openalex if openalex in records else None

    venues = [v for r in records for v in r.venues] + ([work.venue] if work.venue else [])
    work.work_type = classify(crossref.kind if crossref else None, openalex.kind if openalex else None,
                              openalex.source_type if openalex else None, venues)
    if not records:
        return work

    def first(attr: str):
        return next((v for r in records if (v := getattr(r, attr))), None)

    work.doi = first("doi") or work.doi
    work.openalex_id = (openalex.openalex_id if openalex else None) or work.openalex_id
    work.authors = _authors(work.authors, *(r.authors for r in records))
    work.year = _issue_year(work.year, first("print_year"), first("online_year") or first("any_year"))
    work.online_year = first("online_year") or work.online_year
    work.venue = next((r.venues[0] for r in records if r.venues), None) or work.venue
    work.volume = first("volume") or work.volume
    work.issue = first("issue") or work.issue
    work.pages = first("pages") or work.pages
    if work.work_type in _ARTICLE_TYPES or work.work_type == WorkType.UNKNOWN:
        work.journal = _journal(work, crossref, openalex)
    if not work.pdf_url:
        work.pdf_url = first("pdf_url") or (_try(sources.unpaywall_pdf, work.doi) if work.doi else None)
    return work


def enrich_publication(pub: Publication) -> Publication:
    """Başvuru sahibinin yayınını tamamlar. Girdi değiştirilmez, yeni nesne döner."""
    return _enrich(pub)


def enrich_citing_work(work: CitingWork) -> CitingWork:
    """Atıf yapan çalışmayı tamamlar; özellikle work_type (makale/bildiri) ve eksiksiz yazar listesi."""
    return _enrich(work)


def enrich_publications_for_year(pubs: list[Publication], year: int) -> list[Publication]:
    """Basım yılı `year` olan yayınlar, zenginleştirilmiş olarak.

    Scholar'daki yıl çoğu zaman erken görünüm yılıdır. Bu yüzden önce komşu yıllar da aday alınır, basım yılı
    Crossref'ten doğrulanır ve ANCAK SONRA yıl filtresi uygulanır (2025'te online, 2026'da basılan makale 2026'dadır).
    """
    candidates = [p for p in pubs if p.year is None or abs(p.year - year) <= 1]
    return [p for p in map(enrich_publication, candidates) if p.year == year]
