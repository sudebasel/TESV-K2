"""Paylaşımlı tarayıcıya bağlanma ve WoS / Scopus / DergiPark oturum durumu.

Akış:
  1. a) ORCID ile otomatik giriş (orcid.py): kullanıcı ORCID e-posta/şifresini BİR kez girer;
        DergiPark ve Web of Science'a sistem giriş yapar.
     b) Kurum girişi (institution.py): Scopus ORCID desteklemez -> MAKÜ kimlik sunucusu.
     c) Elle giriş: kullanıcı arayüzdeki gömülü tarayıcıda (noVNC) kendisi giriş yapar (open_login).
  2. check_login(): sayfa içeriğinden giriş ve erişim düzeyi (tam / sınırlı) anlaşılır; sonuç Redis'e yazılır.
     Algılama yanılırsa kullanıcı "Girişi yaptım" ile onaylar (confirm_login).
  3. Worker, aynı tarayıcıya CDP ile bağlanarak (shared_context) oturumlu tarama yapar.

Erişim düzeyi: ORCID kimliği DOĞRULAR ama WoS/Scopus aboneliğini kurum ağı (kampüs IP'si, VPN) ya da
kurum girişi verir. Giriş var ama abonelik yoksa access="limited" yazılır (ör. WoS "free session",
"Scopus Preview"): dergi kanıtları (MJL, Scopus Sources) alınabilir, atıf raporları alınamaz.
"""
import json
import re
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx
import redis
from playwright.sync_api import BrowserContext, Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.config import get_settings
from app.services.evidence.screenshot import stamp_header


@dataclass(frozen=True)
class Database:
    key: str
    name: str
    login_url: str
    domain: str  # ana alan adı (sonuç sayfaları)
    login_domains: tuple[str, ...]  # giriş sırasında geçilen alan adları (yönlendirmeler)
    denied_patterns: tuple[str, ...]  # erişim YOK göstergeleri (URL veya sayfa metni)
    granted_patterns: tuple[str, ...]  # erişim VAR göstergeleri (sayfa metni)
    granted_selectors: tuple[str, ...] = ()  # erişim VAR göstergeleri (ör. çıkış bağlantısı)
    limited_patterns: tuple[str, ...] = ()  # giriş var, kurum aboneliği YOK göstergeleri
    citation_source: bool = True  # atıf raporu kaynağı mı (WoS/Scopus) - giriş kapısı bunlara bakar


DATABASES = {
    "wos": Database(
        key="wos",
        name="Web of Science",
        login_url="https://www.webofscience.com/wos/woscc/basic-search",
        domain="webofscience.com",
        login_domains=("webofscience.com", "clarivate.com", "webofknowledge.com"),
        denied_patterns=(
            "access.clarivate.com/login",
            "do not have access",
            "don't have access",
            "erişiminiz yok",
            "sign in to continue",
        ),
        granted_patterns=("Web of Science Core Collection", "Search in:", "Documents", "Researchers"),
        # Abonelik yoksa Core Collection sayfaları /wos/error'a yönlenir (giriş yapılmış olsa da)
        limited_patterns=("free session of the Web of Science", "roaming access to the Web of Science has expired",
                          "functionality may be limited", "webofscience.com/wos/error"),
    ),
    "scopus": Database(
        key="scopus",
        name="Scopus",
        login_url="https://www.scopus.com/search/form.uri?display=basic",
        domain="scopus.com",
        login_domains=("scopus.com", "elsevier.com"),
        denied_patterns=(
            "id.elsevier.com",
            "Scopus Preview",
            "Check access",
            "Sign in to Scopus",
        ),
        granted_patterns=("Search within", "Documents", "Advanced document search", "Search history"),
    ),
    # Master Journal List: Yol 1'de atıf yapan derginin WoS dizini buradan kanıtlanır (ORCID ile giriş; ücretsiz)
    "mjl": Database(
        key="mjl",
        name="Master Journal List",
        login_url="https://mjl.clarivate.com/login;createAccount=false;referrer=%2Fhome",
        domain="mjl.clarivate.com",
        login_domains=("mjl.clarivate.com", "access.clarivate.com"),
        denied_patterns=("mjl.clarivate.com/login",),
        granted_patterns=("Welcome,", "Log Out"),
        citation_source=False,
    ),
    # DergiPark: atıf raporu kaynağı değil; dergi kanıtları (dizinler, kurullar, arşiv) ve ORCID ile giriş için
    "dergipark": Database(
        key="dergipark",
        name="DergiPark",
        login_url="https://dergipark.org.tr/tr/login",
        domain="dergipark.org.tr",
        login_domains=("dergipark.org.tr",),
        denied_patterns=("dergipark.org.tr/tr/login", "dergipark.org.tr/en/login"),
        granted_patterns=(),
        granted_selectors=("a[href*='/logout']", "a[href*='/user/panel']"),
        citation_source=False,
    ),
}
CITATION_DATABASES = tuple(k for k, db in DATABASES.items() if db.citation_source)


# Oturum yoklamasında açılan sayfa (giriş sayfasını açmak oturum açıkken de "giriş yok" gibi görünebilir)
PROBE_URLS = {"mjl": "https://mjl.clarivate.com/home", "dergipark": "https://dergipark.org.tr/tr/user/panel"}
UNVERIFIED = "Erişim otomatik doğrulanamadı. Giriş yaptıysanız 'Girişi yaptım' ile onaylayın."


class DbLoginRequired(RuntimeError):
    """WoS/Scopus girişi doğrulanmadan oturum gerektiren işlem başlatıldı."""


# --------------------------------------------------------------------------- tarayıcı bağlantısı
MAX_TABS = 6  # fazla sekme CDP bağlantısını yavaşlatır/kilitler -> bağlanmadan önce budanır


def _cdp_endpoint() -> str:
    s = get_settings()
    # Chromium, Host başlığı IP/localhost olmayan CDP isteklerini reddeder -> servis adını IP'ye çevir
    ip = socket.gethostbyname(s.browser_cdp_host)
    return f"http://{ip}:{s.browser_cdp_port}"


def prune_tabs(max_tabs: int = MAX_TABS) -> int:
    """Kayıtlı (giriş) sekmeleri koruyarak en eski fazla sekmeleri CDP HTTP uç noktasıyla kapatır.

    Neden: connect_over_cdp tüm sekmelere bağlanır; arka planda dondurulmuş/asılı bir sekme bağlantıyı
    zaman aşımına düşürebilir. HTTP uç noktası Playwright'a bağlanmadan çalıştığı için güvenlidir.
    """
    base = _cdp_endpoint()
    try:
        targets = [t for t in httpx.get(f"{base}/json/list", timeout=5).json() if t.get("type") == "page"]
    except httpx.HTTPError:
        return 0
    keep = {v.decode() for k in DATABASES if (v := _redis().get(f"{_key(k)}:tab"))}
    # /json/list en son kullanılanı başa koyar -> sondan (en eski) kapatılır
    extra = [t for t in reversed(targets) if t["id"] not in keep][: max(0, len(targets) - max_tabs)]
    for t in extra:
        httpx.get(f"{base}/json/close/{t['id']}", timeout=5)
    return len(extra)


@contextmanager
def shared_context() -> Iterator[BrowserContext]:
    """Kullanıcının giriş yaptığı paylaşımlı tarayıcının oturumlu bağlamı.

    Bağlantı kapatılınca tarayıcı KAPANMAZ (yalnızca CDP bağlantısı kopar).
    """
    prune_tabs()
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(_cdp_endpoint(), timeout=30_000)
        except PlaywrightTimeoutError:
            prune_tabs(max_tabs=1)  # asılı sekme(ler) kapatılıp bir kez daha denenir
            browser = p.chromium.connect_over_cdp(_cdp_endpoint(), timeout=30_000)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        yield ctx


def _target_id(ctx: BrowserContext, page: Page) -> str:
    """Chromium sekme kimliği: sekme farklı sitelere (kurum girişi vb.) yönlense de değişmez."""
    session = ctx.new_cdp_session(page)
    try:
        return session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        session.detach()


def find_page(ctx: BrowserContext, db: Database) -> Page | None:
    """Veri tabanı için açılan sekmeyi bulur (önce kayıtlı sekme kimliği, sonra alan adı)."""
    tab = _redis().get(f"{_key(db.key)}:tab")
    if tab:
        for page in ctx.pages:
            if _target_id(ctx, page) == tab.decode():
                return page
    for page in reversed(ctx.pages):
        if any(d in page.url for d in db.login_domains):
            return page
    return None


def remember_tab(ctx: BrowserContext, db: Database, page: Page) -> None:
    _redis().set(f"{_key(db.key)}:tab", _target_id(ctx, page))


def browser_available() -> bool:
    try:
        with shared_context():
            return True
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- oturum durumu (Redis)
def _redis() -> redis.Redis:
    return redis.from_url(get_settings().redis_url)


def _key(db_key: str) -> str:
    return f"dbsession:{db_key}"


def get_status(db_key: str) -> dict:
    raw = _redis().get(_key(db_key))
    base = {"database": db_key, "name": DATABASES[db_key].name, "logged_in": False, "access": None,
            "method": None, "checked_at": None, "detail": "Giriş yapılmadı", "current_url": None,
            "citation_source": DATABASES[db_key].citation_source}
    return base | json.loads(raw) if raw else base


def save_status(db_key: str, logged_in: bool, method: str, detail: str, url: str | None,
                access: str | None = None) -> dict:
    """access: 'full' (abonelik var) | 'limited' (giriş var, abonelik yok) | None (giriş yok / bilinmiyor)."""
    data = {"logged_in": logged_in, "access": access if logged_in else None, "method": method,
            "detail": detail, "current_url": url, "checked_at": datetime.now().isoformat(timespec="seconds")}
    ttl = get_settings().db_session_ttl_hours * 3600
    _redis().set(_key(db_key), json.dumps(data), ex=ttl)
    return get_status(db_key)


def logged_in_databases() -> list[str]:
    """YOL 2 için: atıf raporu alınabilecek (tam erişimli) WoS / Scopus oturumları."""
    return [k for k in CITATION_DATABASES if (s := get_status(k))["logged_in"] and s["access"] != "limited"]


def any_logged_in() -> list[str]:
    """YOL 1 için: herhangi bir platformda (ORCID ile MJL/WoS/DergiPark ya da kurum) açık oturum."""
    return [k for k in DATABASES if get_status(k)["logged_in"]]


def require_login() -> list[str]:
    """Oturum gerektiren adımların başında çağrılır.

    Yol 1 (varsayılan): atıflar Google Scholar'dan, atıf yapan derginin dizini MJL/Scopus/DergiPark'tan
    kanıtlanır -> ORCID girişi yeterli. Yol 2 (WoS/Scopus atıf listeleri) ayrıca require_citation_access ister.
    """
    dbs = any_logged_in()
    if not dbs:
        raise DbLoginRequired("Önce ORCID ile giriş yapılmalı (Master Journal List / Web of Science / DergiPark).")
    return dbs


def require_citation_access() -> list[str]:
    """Yol 2: WoS/Scopus filtreli atıf listesi için kurum erişimli oturum (kampüs ağı/VPN ya da kurum girişi)."""
    dbs = logged_in_databases()
    if not dbs:
        raise DbLoginRequired("WoS/Scopus atıf listesi için kurum erişimi gerekli (kampüs ağı/VPN ya da kurum girişi).")
    return dbs


# --------------------------------------------------------------------------- giriş akışı
def open_login(db_key: str) -> dict:
    db = DATABASES[db_key]
    with shared_context() as ctx:
        page = find_page(ctx, db) or ctx.new_page()
        remember_tab(ctx, db, page)
        page.goto(db.login_url, wait_until="domcontentloaded", timeout=60_000)
        page.bring_to_front()
        return {"opened": page.url}


def evaluate_access(page: Page, db: Database) -> tuple[bool, str | None, str]:
    """(giriş var mı, erişim düzeyi 'full' | 'limited' | None, açıklama)"""
    url = page.url
    text = page.inner_text("body", timeout=10_000)
    haystack = f"{url}\n{text}".lower()
    if db.domain not in url:
        return False, None, f"Giriş işlemi sürüyor (şu an: {url.split('/')[2] if '//' in url else url})."
    limited = next((p for p in db.limited_patterns if p.lower() in haystack), None)
    if limited:
        return True, "limited", (f"{db.name} oturumu açık ancak kurum aboneliği görünmüyor ('{limited}'). Dergi "
                                 "kanıtları alınabilir; atıf raporları için kampüs ağı/VPN ya da kurum girişi gerekir.")
    for pattern in db.denied_patterns:
        if pattern.lower() in haystack:
            return False, None, f"Erişim görünmüyor ('{pattern}'). Giriş yapın."
    if any(page.locator(sel).count() for sel in db.granted_selectors):
        return True, "full", "Giriş doğrulandı."
    if any(re.search(re.escape(p), text, re.I) for p in db.granted_patterns):
        return True, "full", "Erişim doğrulandı."
    return False, None, UNVERIFIED


def check_page(page: Page, db_key: str, method: str = "auto") -> dict:
    """Açık bir sekmede giriş durumunu değerlendirip kaydeder (aynı CDP bağlantısı içinde kullanılır)."""
    page.wait_for_load_state("domcontentloaded")
    ok, access, detail = evaluate_access(page, DATABASES[db_key])
    return save_status(db_key, ok, method, detail, page.url, access)


def check_login(db_key: str) -> dict:
    db = DATABASES[db_key]
    with shared_context() as ctx:
        page = find_page(ctx, db)
        if page is None:
            return save_status(db_key, False, "auto", "Giriş sayfası açık değil.", None)
        return check_page(page, db_key)


def probe_session(db_key: str) -> dict:
    """Oturumu geçici bir sekmede sitenin ana sayfasını YENİDEN açarak yoklar.

    Açık duran sekmenin metni oturum düştükten sonra da eski ("giriş yapılmış") görünür; kullanıcının sekmesini
    yenilemek ise elle uyguladığı filtreleri siler. Geçici sekme aynı çerezleri kullanır, ikisini de önler.
    """
    db = DATABASES[db_key]
    previous = get_status(db_key)
    with shared_context() as ctx:
        page = ctx.new_page()
        try:
            page.goto(PROBE_URLS.get(db_key, db.login_url), wait_until="domcontentloaded", timeout=60_000)
            try:
                page.wait_for_load_state("networkidle", timeout=20_000)
            except PlaywrightTimeoutError:
                pass  # sürekli istek atan sayfalar
            time.sleep(2)
            ok, access, detail = evaluate_access(page, db)
            url = page.url
        finally:
            page.close()
    if not ok and detail == UNVERIFIED and previous["logged_in"] and previous["method"] == "manual":
        return previous  # erişim yok göstergesi de yok: kullanıcının elle verdiği onay geçerliliğini korur
    return save_status(db_key, ok, previous["method"] or "auto", detail, url, access)


def ensure_fresh_session(db_key: str) -> dict:
    """İş başlamadan önce oturumun hâlâ geçerli olduğunu CANLI doğrular (Redis'teki eski duruma güvenmez).

    Süre dolmuş, çıkış yapılmış ya da (WoS/Scopus için) kurum aboneliği kaybolmuşsa ``DbLoginRequired``
    fırlatılır; arayüz bunu 409 + "tekrar giriş yapın" olarak gösterir.
    """
    db = DATABASES[db_key]
    status = probe_session(db_key)
    if not status["logged_in"]:
        raise DbLoginRequired(
            f"{db.name} oturumu geçerli değil ({status.get('detail') or 'giriş bulunamadı'}). "
            "Lütfen gömülü tarayıcıdan tekrar giriş yapın."
        )
    if db.citation_source and status.get("access") == "limited":
        raise DbLoginRequired(
            f"{db.name} oturumu açık ancak kurum aboneliği görünmüyor. Atıf raporu için kampüs ağı/VPN "
            "ya da kurum girişiyle tam erişim sağlayın."
        )
    return status


def confirm_login(db_key: str) -> dict:
    """Otomatik algılama yanıldığında kullanıcının onayı (tarayıcının hâlâ ilgili sitede olması şartıyla)."""
    db = DATABASES[db_key]
    with shared_context() as ctx:
        page = find_page(ctx, db)
        if page is None:
            return save_status(db_key, False, "manual", f"Tarayıcıda {db.name} sayfası açık değil.", None)
        return save_status(db_key, True, "manual", "Kullanıcı girişi onayladı.", page.url, "full")


def logout(db_key: str) -> dict:
    _redis().delete(_key(db_key))
    return get_status(db_key)


# --------------------------------------------------------------------------- yönlendirmeli adımlar
def goto(db_key: str, url: str) -> dict:
    """Kullanıcıya bir sayfayı tarayıcıda göster (yarı otomatik adımlar için)."""
    with shared_context() as ctx:
        db = DATABASES[db_key]
        page = find_page(ctx, db) or ctx.new_page()
        remember_tab(ctx, db, page)
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        page.bring_to_front()
        return {"opened": page.url}


def capture_current(db_key: str, out_png: Path, label: str, full_page: bool = True) -> Path:
    """Kullanıcının tarayıcıda ulaştığı (ör. filtreleri elle uyguladığı) ekranı kanıt olarak kaydeder.

    Kılavuz: ekran görüntüsünün alındığı web adresi belge üzerinde görülmeli -> URL damgası eklenir.
    """
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with shared_context() as ctx:
        page = find_page(ctx, DATABASES[db_key])
        if page is None:
            raise DbLoginRequired(f"Tarayıcıda {DATABASES[db_key].name} sayfası açık değil.")
        try:
            page.wait_for_load_state("networkidle", timeout=20_000)
        except PlaywrightTimeoutError:
            pass  # WoS/Scopus arka planda sürekli istek atabilir; ekran yine de kaydedilir
        time.sleep(0.5)
        page.screenshot(path=str(out_png), full_page=full_page)
        url = page.url
    stamp_header(out_png, url, label)
    return out_png
