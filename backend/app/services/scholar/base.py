"""Google Scholar veri sağlayıcı arayüzü (Sorumlu: Öğrenci 1).

Üç gerçekleme vardır, .env içindeki SCHOLAR_PROVIDER ile seçilir:
    mock       -> fixtures/mock_data.json (arayüz geliştirme / test)
    playwright -> scholar.google.com headless Chromium ile (ücretsiz, yavaş, CAPTCHA riski)
                  SERPAPI_KEY de tanımlıysa engellenince otomatik olarak SerpAPI'ye geçer
    serpapi    -> serpapi.com Google Scholar API (en güvenilir)
"""
import logging
import time
from abc import ABC, abstractmethod

from fastapi import HTTPException

from app.models.schemas import AuthorCandidate, CitingWork, Publication

log = logging.getLogger(__name__)


class ScholarError(HTTPException):
    """Scholar verisi alınamadı. HTTPException olduğu için API'de anlaşılır mesajla döner (500 değil)."""

    status = 502

    def __init__(self, message: str):
        super().__init__(status_code=self.status, detail=message)

    def __str__(self) -> str:
        return self.detail


class ScholarBlockedError(ScholarError):
    """Scholar robot doğrulaması (CAPTCHA) ya da giriş istedi. Atlatılmaz; iş durdurulur."""

    status = 503


class ScholarProvider(ABC):
    @abstractmethod
    def search_authors(self, name: str) -> list[AuthorCandidate]:
        """Ad-soyad ile profil ara. Fotoğraf, kurum, doğrulanmış e-posta alanı döndür."""

    @abstractmethod
    def list_publications(self, scholar_id: str) -> list[Publication]:
        """Yazarın TÜM yayınları (yıl filtresi çağıran tarafta uygulanır)."""

    @abstractmethod
    def list_citing_works(self, publication: Publication, year: int) -> list[CitingWork]:
        """Verilen yayına, verilen YILDA atıf yapan çalışmalar.

        Scholar: cited_by bağlantısına &as_ylo=YIL&as_yhi=YIL eklenir.
        Eski bir yayına bu yıl yapılan atıflar da böylece bulunur.
        """


class FallbackProvider(ScholarProvider):
    """Önce birincil sağlayıcı; engellenirse yedek. Engelden sonra bir süre birincil hiç denenmez."""

    COOLDOWN_SEC = 30 * 60
    _blocked_until = 0.0

    def __init__(self, primary: ScholarProvider, backup: ScholarProvider):
        self.primary, self.backup = primary, backup

    def _call(self, method: str, *args):
        if time.monotonic() >= FallbackProvider._blocked_until:
            try:
                return getattr(self.primary, method)(*args)
            except ScholarBlockedError as e:
                log.warning("Scholar engelledi, SerpAPI'ye geçiliyor: %s", e)
                FallbackProvider._blocked_until = time.monotonic() + self.COOLDOWN_SEC
        return getattr(self.backup, method)(*args)

    def search_authors(self, name: str) -> list[AuthorCandidate]:
        return self._call("search_authors", name)

    def list_publications(self, scholar_id: str) -> list[Publication]:
        return self._call("list_publications", scholar_id)

    def list_citing_works(self, publication: Publication, year: int) -> list[CitingWork]:
        return self._call("list_citing_works", publication, year)


def get_provider() -> ScholarProvider:
    from app.config import get_settings

    settings = get_settings()
    name = settings.scholar_provider
    if name == "mock":
        from app.services.scholar.mock_provider import MockProvider

        return MockProvider()
    if name == "playwright":
        from app.services.scholar.playwright_provider import PlaywrightScholarProvider

        if not settings.serpapi_key:
            return PlaywrightScholarProvider()
        from app.services.scholar.serpapi_provider import SerpApiProvider

        return FallbackProvider(PlaywrightScholarProvider(), SerpApiProvider())
    if name == "serpapi":
        from app.services.scholar.serpapi_provider import SerpApiProvider

        return SerpApiProvider()
    raise ValueError(f"Bilinmeyen SCHOLAR_PROVIDER: {name}")
