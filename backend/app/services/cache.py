"""Ortak HTTP önbelleği ve hız sınırlayıcı (Sorumlu: Öğrenci 1; Öğrenci 2 ve 3 de kullanır).

Hızlı kullanım:
    from app.services.cache import cached_get, cached_json, cached_fetch, polite_delay

    veri  = cached_json("https://api.crossref.org/works", {"query.bibliographic": "..."})  # açık API
    html  = cached_get("https://ornek-dergi.org/indexing", polite=True)                    # web sitesi (bekler)
    html  = cached_fetch("scholar:...", lambda: sayfayi_playwright_ile_getir(url))         # tarayıcı ile

Davranış:
  * Önce http_cache tablosuna bakılır; CACHE_TTL_HOURS'tan yeni kayıt varsa ağa çıkılmaz.
  * 429/5xx ve bağlantı hatalarında 3 deneme, üstel bekleme. 404 -> None (o da önbelleklenir).
  * API anahtarı ve e-posta önbellek anahtarına, tabloya, loga ve hata mesajına YAZILMAZ.
  * Veritabanına ulaşılamazsa uyarı loglanır ve önbelleksiz devam edilir.
  * polite_delay / polite_slot backend ve worker arasında ortaktır (DATA_DIR/locks altında dosya kilidi):
    aynı siteye paralel istek gitmez, istekler arasında SCRAPE_MIN..MAX_DELAY_SEC beklenir.
"""
import hashlib
import json
import logging
import random
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from sqlalchemy import DateTime, Engine, String, Text, create_engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import get_settings

try:
    import fcntl
except ImportError:  # Windows'ta container dışında test çalıştırılırsa: yalnızca süreç içi bekleme
    fcntl = None

log = logging.getLogger(__name__)

SECRET_PARAMS = {"api_key", "apikey", "mailto", "email"}
RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_ATTEMPTS = 3
RETRY_WAIT = wait_exponential(multiplier=2, min=2, max=30)


# --------------------------------------------------------------------------- Tablo
class Base(DeclarativeBase):
    pass


class HttpCache(Base):
    """Şema göçü: migrations/versions/0001_http_cache.py"""

    __tablename__ = "http_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256
    url: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


@lru_cache(maxsize=4)
def _engine(url: str) -> Engine:
    # Tablo yoksa ilk kullanımda oluşturulur; göç de "if not exists" olduğundan ikisi çakışmaz.
    args = {"connect_timeout": 5} if url.startswith("postgresql") else {}
    engine = create_engine(url, pool_pre_ping=True, connect_args=args)
    try:
        Base.metadata.create_all(engine)
    except (IntegrityError, SQLAlchemyError):
        Base.metadata.create_all(engine)  # iki süreç aynı anda oluşturduysa ikinci deneme tabloyu görür
    return engine


# --------------------------------------------------------------------------- Önbellek
class FetchError(RuntimeError):
    """Kaynağa ulaşılamadı (yeniden denemelerden sonra). Mesajda gizli parametre bulunmaz."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class _Retryable(FetchError):
    pass


def cache_key(identity: str) -> str:
    return hashlib.sha256(identity.encode()).hexdigest()


def public_url(url: str, params: dict | None = None) -> str:
    """Gizli parametreleri çıkarılmış, sıralı URL (önbellek kimliği ve log için)."""
    shown = sorted((k, str(v)) for k, v in (params or {}).items() if k.lower() not in SECRET_PARAMS)
    if not shown:
        return url
    return f"{url}{'&' if '?' in url else '?'}{urlencode(shown)}"


def _read(key: str) -> str | None:
    limit = datetime.now(timezone.utc) - timedelta(hours=get_settings().cache_ttl_hours)
    try:
        with Session(_engine(get_settings().database_url)) as s:
            row = s.get(HttpCache, key)
            if row is None:
                return None
            fetched = row.fetched_at
            if fetched.tzinfo is None:  # SQLite saat dilimini saklamaz
                fetched = fetched.replace(tzinfo=timezone.utc)
            return row.body if fetched >= limit else None
    except SQLAlchemyError as e:
        log.warning("Önbellek okunamadı, önbelleksiz devam ediliyor: %s", type(e).__name__)
        return None


def _write(key: str, url: str, body: str) -> None:
    row = HttpCache(key=key, url=url, body=body.replace("\x00", ""), fetched_at=datetime.now(timezone.utc))
    try:
        with Session(_engine(get_settings().database_url)) as s:
            s.merge(row)
            s.commit()
    except IntegrityError:
        pass  # aynı kaydı başka bir süreç az önce yazdı
    except SQLAlchemyError as e:
        log.warning("Önbelleğe yazılamadı: %s", type(e).__name__)


def cached_fetch(identity: str, fetch: Callable[[], str]) -> str:
    """Önbellekte varsa onu, yoksa fetch() sonucunu döndürür. fetch() hata verirse hiçbir şey saklanmaz."""
    key = cache_key(identity)
    body = _read(key)
    if body is None:
        body = fetch()
        _write(key, identity, body)
    return body


def _request(url: str, params: dict | None, headers: dict | None, timeout: float) -> str:
    """Tek HTTP isteği. 404 -> '' (kayıt yok)."""
    shown = public_url(url, params)
    try:
        r = httpx.get(url, params=params, headers=headers, timeout=timeout, follow_redirects=True)
    except httpx.TransportError as e:
        raise _Retryable(f"Bağlantı hatası ({type(e).__name__}): {shown}") from None
    if r.status_code == 404:
        return ""
    if r.status_code in RETRY_STATUSES:
        raise _Retryable(f"HTTP {r.status_code}: {shown}", r.status_code)
    if r.status_code >= 400:
        raise FetchError(f"HTTP {r.status_code}: {shown}", r.status_code)
    return r.text


def cached_get(url: str, params: dict | None = None, *, headers: dict | None = None,
               timeout: float = 25, polite: bool = False) -> str | None:
    """Önbellekli GET. 404 -> None. polite=True: web siteleri için istekler arası bekleme + tek istek."""

    def attempt() -> str:
        if not polite:
            return _request(url, params, headers, timeout)
        with polite_slot(urlsplit(url).hostname or "site"):
            return _request(url, params, headers, timeout)

    def fetch() -> str:
        retry = Retrying(stop=stop_after_attempt(RETRY_ATTEMPTS), wait=RETRY_WAIT,
                         retry=retry_if_exception_type(_Retryable), reraise=True)
        return retry(attempt)

    return cached_fetch(public_url(url, params), fetch) or None


def cached_json(url: str, params: dict | None = None, **kwargs) -> dict | None:
    body = cached_get(url, params, **kwargs)
    if body is None:
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise FetchError(f"JSON bekleniyordu: {public_url(url, params)}") from None


# --------------------------------------------------------------------------- Hız sınırlayıcı
_last_request: dict[str, float] = {}  # fcntl olmayan ortam için


def _lock_path(site: str) -> Path:
    name = "".join(c if c.isalnum() or c in ".-" else "_" for c in site) + ".lock"
    for base in (get_settings().data_dir, Path(tempfile.gettempdir()) / "tesvik"):
        try:
            (base / "locks").mkdir(parents=True, exist_ok=True)
            path = base / "locks" / name
            path.touch()
            return path
        except OSError:
            continue
    raise OSError("Kilit dosyası oluşturulamadı")


def _wait_since(last: float) -> None:
    s = get_settings()
    low, high = sorted((s.scrape_min_delay_sec, s.scrape_max_delay_sec))
    delay = random.uniform(low, high)
    elapsed = max(0.0, time.time() - last)
    if elapsed < delay:
        time.sleep(delay - elapsed)


@contextmanager
def polite_slot(site: str = "default") -> Iterator[None]:
    """Siteye tek seferde tek istek: sırayı bekler, son istekten bu yana gereken süreyi bekler."""
    if fcntl is None:
        _wait_since(_last_request.get(site, 0.0))
        try:
            yield
        finally:
            _last_request[site] = time.time()
        return
    with open(_lock_path(site), "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            _wait_since(float(f.read().strip() or 0))
            yield
        finally:
            f.seek(0)
            f.truncate()
            f.write(str(time.time()))
            f.flush()
            fcntl.flock(f, fcntl.LOCK_UN)


def polite_delay(site: str = "default") -> None:
    """Siteye istek atmadan hemen önce çağrılır; son istekten bu yana rastgele 4-9 sn (.env) geçmesini bekler."""
    with polite_slot(site):
        pass
