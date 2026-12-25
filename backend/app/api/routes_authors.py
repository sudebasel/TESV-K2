from fastapi import APIRouter, Depends, Query

from app.api.routes_dbsession import ensure_db_session
from app.models.schemas import AuthorCandidate, CitationRow, PublicationRow
from app.pipeline.scan import scan_citations, scan_publications
from app.services.scholar.base import get_provider

router = APIRouter(prefix="/authors", tags=["Yazar / Yayın / Atıf"])


@router.get("/search", response_model=list[AuthorCandidate])
def search_authors(name: str = Query(..., min_length=3, description="Ad Soyad")):
    return get_provider().search_authors(name.strip())


# Aşağıdaki iki uç taramayı istek içinde yapar (Swagger'dan deneme için). Gerçek modda tarama dakikalar sürebildiğinden
# arayüz arka planda çalışan POST /api/scans'ı kullanır.
@router.get(
    "/{scholar_id}/publications",
    response_model=list[PublicationRow],
    dependencies=[Depends(ensure_db_session)],  # dizin taraması WoS/Scopus girişinden SONRA
)
def publications(scholar_id: str, year: int):
    """Seçilen yılda YAYIMLANMIŞ makaleler (basım yılı esas)."""
    return scan_publications(get_provider(), scholar_id, year)


@router.get(
    "/{scholar_id}/citations",
    response_model=list[CitationRow],
    dependencies=[Depends(ensure_db_session)],
)
def citations(scholar_id: str, year: int, author_name: str):
    """Yazarın TÜM yayınlarına (eski yayınlar dahil) seçilen YILDA yapılan atıflar."""
    return scan_citations(get_provider(), scholar_id, author_name, year)
