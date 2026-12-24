from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.routes_dbsession import ensure_db_session
from app.config import get_settings
from app.core.rules import evaluate_citation, evaluate_publication
from app.core.years import is_in_data_year
from app.models.schemas import (
    AuthorCandidate,
    CitationRow,
    Decision,
    EvaluationResult,
    IndexType,
    JournalInfo,
    Publication,
    PublicationRow,
)
from app.services.dbsession.browser import DbLoginRequired
from app.services.dbsession.common import GuidedStepRequired
from app.services.scholar.base import get_provider

router = APIRouter(prefix="/authors", tags=["Yazar / Yayın / Atıf"])


def _enrich_enabled() -> bool:
    # Mock verisi zaten zenginleştirilmiş gelir; gerçek sağlayıcılarda OpenAlex/Crossref/indeks adımı çalışır.
    return get_settings().scholar_provider != "mock"


@router.get("/search", response_model=list[AuthorCandidate])
def search_authors(name: str = Query(..., min_length=3, description="Ad Soyad")):
    return get_provider().search_authors(name.strip())


@router.get(
    "/{scholar_id}/publications",
    response_model=list[PublicationRow],
    dependencies=[Depends(ensure_db_session)],  # dizin taraması WoS/Scopus girişinden SONRA
)
def publications(scholar_id: str, year: int):
    """Seçilen yılda YAYIMLANMIŞ makaleler (basım yılı esas)."""
    pubs = get_provider().list_publications(scholar_id)
    if _enrich_enabled():
        from app.services.metadata.enrich import enrich_publications_for_year

        # Yıl filtresi zenginleştirmeden SONRA: Scholar çoğu zaman erken görünüm yılını verir (2025 online, 2026 basım)
        pubs = enrich_publications_for_year(pubs, year)
        resolve = _index_resolver(year)
        for p in pubs:
            resolve(p, lambda p=p: evaluate_publication(p, year))
    else:
        pubs = [p for p in pubs if is_in_data_year(p.year, year)]
    return [PublicationRow(publication=p, evaluation=_linked(evaluate_publication(p, year), p)) for p in pubs]


def _index_resolver(year: int) -> Callable[[Publication, Callable[[], EvaluationResult]], None]:
    """Yayının dergi dizinlerini dolduran fonksiyon (dergi taraması 1-3 dk sürer; gereksiz tarama yapılmaz).

    * Karar dizinden bağımsızsa (kendine atıf, bildiri, erken görünüm, yıl dışı) dergi taranmaz.
    * Aynı dergi bir istekte bir kez taranır; kalıcı önbellek resolve_indexes içindedir.
    """
    from app.services.index.resolver import resolve_indexes

    seen: dict[tuple, JournalInfo] = {}

    def resolve(work: Publication, evaluate: Callable[[], EvaluationResult]) -> None:
        if not work.journal:
            return
        original = work.journal
        work.journal = original.model_copy(update={"indexes": [IndexType.SCIE]})
        index_matters = evaluate().decision == Decision.ACCEPTED
        work.journal = original
        if not index_matters:
            return
        key = (original.issn, original.eissn, original.title)
        if key not in seen:
            try:
                seen[key] = resolve_indexes(original, data_year=year)
            except (DbLoginRequired, GuidedStepRequired):
                raise  # main.py 409 + talimat olarak döndürür
            except Exception as e:  # noqa: BLE001  tek kaynağın hatası resolve_indexes'te yutulur; buraya altyapı hatası gelir
                raise HTTPException(503, f"Dergi dizinleri taranamadı (paylaşımlı tarayıcı): {type(e).__name__}") from e
        work.journal = seen[key].model_copy(deep=True)

    return resolve


def _linked(evaluation: EvaluationResult, work: Publication) -> EvaluationResult:
    from app.services.index.resolver import link_evidence_urls

    return link_evidence_urls(evaluation, work.journal)


@router.get(
    "/{scholar_id}/citations",
    response_model=list[CitationRow],
    dependencies=[Depends(ensure_db_session)],
)
def citations(scholar_id: str, year: int, author_name: str):
    """Yazarın TÜM yayınlarına (eski yayınlar dahil) seçilen YILDA yapılan atıflar."""
    provider = get_provider()
    pubs = provider.list_publications(scholar_id)
    if not pubs:
        raise HTTPException(404, "Yazara ait yayın bulunamadı")
    enrich = _enrich_enabled()
    resolve = _index_resolver(year) if enrich else None
    rows: list[CitationRow] = []
    for pub in pubs:
        works = provider.list_citing_works(pub, year)
        if works and enrich:
            from app.services.metadata.enrich import enrich_citing_work, enrich_publication

            pub = enrich_publication(pub)  # kanıt planı atıf alan yayının türünü ve PDF bağlantısını kullanır
            works = [enrich_citing_work(w) for w in works]
        for citing in works:
            if resolve:
                resolve(citing, lambda c=citing, p=pub: evaluate_citation(c, p, author_name, year))
            evaluation = evaluate_citation(citing, pub, author_name, year)
            rows.append(CitationRow(citing=citing, cited=pub, evaluation=_linked(evaluation, citing)))
    return rows
