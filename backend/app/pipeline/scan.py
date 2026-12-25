"""Yayın / atıf taraması (Sorumlu: Öğrenci 4): Öğrenci 1'in verisi + Öğrenci 2'nin dizinleri + kılavuz kuralları.

Hem API uçları (routes_authors) hem Celery işi (tasks.run_scan) kullanır.
"""
from collections.abc import Callable

from fastapi import HTTPException

from app.config import get_settings
from app.core.rules import evaluate_citation, evaluate_publication
from app.core.years import is_in_data_year
from app.models.schemas import (
    CitationRow,
    CitingWork,
    Decision,
    EvaluationResult,
    IndexType,
    JournalInfo,
    Publication,
    PublicationRow,
)
from app.pipeline.models import ManualFix
from app.services.dbsession.browser import DbLoginRequired
from app.services.dbsession.common import GuidedStepRequired
from app.services.scholar.base import ScholarProvider

Progress = Callable[[int, str], None]


def is_mock() -> bool:
    return get_settings().scholar_provider == "mock"


def _silent(_percent: int, _message: str) -> None:
    pass


def _short(title: str, limit: int = 60) -> str:
    return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"


def scan_publications(provider: ScholarProvider, scholar_id: str, year: int,
                      progress: Progress = _silent) -> list[PublicationRow]:
    """Seçilen yılda YAYIMLANMIŞ makaleler (basım yılı esas)."""
    progress(2, "Yayın listesi alınıyor")
    pubs = provider.list_publications(scholar_id)
    if is_mock():  # mock verisi zenginleştirilmiş gelir
        pubs = [p for p in pubs if is_in_data_year(p.year, year)]
    else:
        from app.services.metadata.enrich import enrich_publications_for_year

        progress(10, "Yayın bilgileri OpenAlex / Crossref ile doğrulanıyor")
        # Yıl filtresi zenginleştirmeden SONRA: Scholar çoğu zaman erken görünüm yılını verir (2025 online, 2026 basım)
        pubs = enrich_publications_for_year(pubs, year)
        resolve = _index_resolver(year)
        for i, p in enumerate(pubs):
            progress(30 + 65 * i // len(pubs), f"Dergi dizini taranıyor ({i + 1}/{len(pubs)}): {_short(p.title)}")
            resolve(p, lambda p=p: evaluate_publication(p, year))
    return [PublicationRow(publication=p, evaluation=_linked(evaluate_publication(p, year), p)) for p in pubs]


def scan_citations(provider: ScholarProvider, scholar_id: str, author_name: str, year: int,
                   progress: Progress = _silent) -> list[CitationRow]:
    """Yazarın TÜM yayınlarına (eski yayınlar dahil) seçilen YILDA yapılan atıflar."""
    progress(2, "Yayın listesi alınıyor")
    pubs = provider.list_publications(scholar_id)
    if not pubs:
        raise HTTPException(404, "Yazara ait yayın bulunamadı")
    resolve = None if is_mock() else _index_resolver(year)
    rows: list[CitationRow] = []
    for i, pub in enumerate(pubs):
        progress(5 + 92 * i // len(pubs), f"Atıflar taranıyor ({i + 1}/{len(pubs)}): {_short(pub.title)}")
        works = provider.list_citing_works(pub, year)
        if works and resolve:
            from app.services.metadata.enrich import enrich_citing_work, enrich_publication

            pub = enrich_publication(pub)  # kanıt planı atıf alan yayının türünü ve PDF bağlantısını kullanır
            works = [enrich_citing_work(w) for w in works]
        for citing in works:
            if resolve:
                resolve(citing, lambda c=citing, p=pub: evaluate_citation(c, p, author_name, year))
            evaluation = evaluate_citation(citing, pub, author_name, year)
            rows.append(CitationRow(citing=citing, cited=pub, evaluation=_linked(evaluation, citing)))
    return rows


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


# --------------------------------------------------------------------------- elle düzeltme
def _apply(work: Publication, fix: ManualFix) -> Publication:
    changed = work.model_copy(deep=True, update=fix.model_dump(exclude_none=True, exclude={"index"}))
    if fix.index:
        journal = changed.journal or JournalInfo(title=changed.venue or changed.title)
        changed.journal = journal.model_copy(update={"indexes": [fix.index]})
    return changed


def reevaluate(row: PublicationRow | CitationRow, fix: ManualFix, author_name: str,
               year: int) -> PublicationRow | CitationRow:
    """Kullanıcının tür / dizin / cilt düzeltmesiyle kararı YENİDEN hesaplar; kurallar aynen geçerlidir."""
    if isinstance(row, CitationRow):
        citing: CitingWork = _apply(row.citing, fix)
        evaluation = evaluate_citation(citing, row.cited, author_name, year)
        fixed = CitationRow(citing=citing, cited=row.cited, evaluation=_linked(evaluation, citing))
    else:
        pub = _apply(row.publication, fix)
        fixed = PublicationRow(publication=pub, evaluation=_linked(evaluate_publication(pub, year), pub))
    if fix.model_dump(exclude_none=True):
        fixed.evaluation.reasons.append("Tür / dizin bilgisi elle düzeltildi.")
    return fixed
