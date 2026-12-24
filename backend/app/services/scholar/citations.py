"""Scholar atıf listesini OpenAlex ile tamamlama ve tekilleştirme (Sorumlu: Öğrenci 1)."""
import logging

from app.models.schemas import CitingWork, JournalInfo, Publication
from app.services.cache import FetchError
from app.services.metadata import sources
from app.services.metadata.enrich import best_match
from app.services.metadata.matching import classify, is_same_work
from app.services.metadata.sources import Record

log = logging.getLogger(__name__)


def _same(a: CitingWork, b: CitingWork) -> bool:
    da, db = sources.clean_doi(a.doi), sources.clean_doi(b.doi)
    if da and db:
        return da == db
    return is_same_work(a.title, a.year, a.authors, b.title, b.year, b.authors)


def _merge(old: CitingWork, new: CitingWork) -> CitingWork:
    """old esas alınır, boş alanları new'den doldurulur; yazar listesinin uzunu tutulur."""
    merged = old.model_copy()
    for name in ("doi", "openalex_id", "venue", "journal", "volume", "issue", "pages", "pdf_url",
                 "scholar_url", "cited_by_url"):
        if not getattr(merged, name):
            setattr(merged, name, getattr(new, name))
    merged.authors = max(old.authors, new.authors, key=len)
    return merged


def dedupe(works: list[CitingWork]) -> list[CitingWork]:
    unique: list[CitingWork] = []
    for work in works:
        for i, seen in enumerate(unique):
            if _same(seen, work):
                unique[i] = _merge(seen, work)
                break
        else:
            unique.append(work)
    return unique


def _to_citing(r: Record, cited_id: str) -> CitingWork:
    venue = r.venues[0] if r.venues else None
    return CitingWork(
        id=f"openalex:{r.openalex_id}",
        title=r.title,
        authors=r.authors,
        year=r.year,
        venue=venue,
        doi=r.doi,
        work_type=classify(openalex_type=r.kind, source_type=r.source_type, venues=r.venues),
        journal=JournalInfo(title=venue, issn=r.issn, eissn=r.eissn, publisher=r.publisher)
        if venue and r.source_type == "journal" else None,
        volume=r.volume, issue=r.issue, pages=r.pages,
        pdf_url=r.pdf_url,
        openalex_id=r.openalex_id,
        cited_publication_id=cited_id,
    )


def openalex_citing_works(pub: Publication, year: int) -> list[CitingWork]:
    """OpenAlex'e göre aynı yıldaki atıflar. Çapraz kontrol olduğu için hata Scholar sonucunu düşürmez."""
    try:
        work_id = pub.openalex_id
        if not work_id:
            doi = sources.clean_doi(pub.doi)
            record = sources.openalex_by_doi(doi) if doi else None
            record = record or best_match(pub, sources.openalex_search(pub.title))
            work_id = record.openalex_id if record else None
        if not work_id:
            return []
        return [_to_citing(r, pub.id) for r in sources.openalex_citing(work_id, year) if r.title]
    except FetchError as e:
        log.warning("OpenAlex atıf çapraz kontrolü atlandı: %s", e)
        return []


def combine_citing_works(pub: Publication, year: int, scholar: list[CitingWork]) -> list[CitingWork]:
    """Scholar + OpenAlex, seçilen yıl, tekrarsız."""
    works = [*scholar, *openalex_citing_works(pub, year)]
    return dedupe([w for w in works if w.year == year])
