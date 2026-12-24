"""Makale PDF'ini indirme (Sorumlu: Öğrenci 3).

Sıra: (1) düz HTTP - bağlantı makale sayfasıysa sayfadaki ``citation_pdf_url`` denenir, (2) headless tarayıcı
(JavaScript yönlendirmesi, indirme başlatan sayfalar), (3) hocanın giriş yaptığı paylaşımlı tarayıcının oturumu
(kurum aboneliği). Hiçbiri PDF vermezse ``PdfUnavailableError``: arayüz "PDF'i elle yükleyin" der.

İnsan doğrulaması (CAPTCHA) çıkarsa geçilmeye çalışılmaz.
"""
import logging
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
import pymupdf
from bs4 import BeautifulSoup

from app.services.cache import polite_slot

log = logging.getLogger(__name__)

MAX_PDF_BYTES = 150 * 1024 * 1024
TIMEOUT = httpx.Timeout(60, connect=15)
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AkademikTesvik/1.0",
           "Accept": "application/pdf,text/html;q=0.8,*/*;q=0.5"}


class PdfUnavailableError(RuntimeError):
    """PDF otomatik indirilemedi; kullanıcı elle yüklemeli."""

    def __init__(self, url: str | None, reasons: list[str]):
        super().__init__("PDF otomatik indirilemedi, elle yükleyin. " + " | ".join(reasons))
        self.url = url
        self.reasons = reasons


def is_pdf(data: bytes) -> bool:
    """'%PDF' imzası ilk 1024 bayt içinde olmalı (bazı sunucular başa boşluk/BOM ekler)."""
    return b"%PDF-" in data[:1024]


def pdf_link_in_html(html: str, base_url: str) -> str | None:
    """Makale sayfasındaki PDF adresi: Google Scholar için konan ``citation_pdf_url`` etiketi."""
    tag = BeautifulSoup(html, "lxml").find("meta", attrs={"name": "citation_pdf_url"})
    link = (tag.get("content") or "").strip() if tag else ""
    return urljoin(base_url, link) if link else None


def _save(data: bytes, dst: Path) -> Path:
    """Açılabildiği doğrulanan PDF'i yazar; yarım ya da şifreli dosya hedefe hiç yazılmaz."""
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise ValueError("PDF parola korumalı")
            if not doc.page_count:
                raise ValueError("PDF'te sayfa yok")
    except (pymupdf.FileDataError, pymupdf.EmptyFileError):
        raise ValueError("PDF bozuk") from None
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(dst)
    return dst


def _http_get(url: str) -> tuple[bytes, str]:
    """(içerik, son adres). Boyut sınırı aşılırsa indirme yarıda kesilir."""
    with polite_slot(urlsplit(url).hostname or "site"), \
            httpx.stream("GET", url, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as r:
        if r.status_code >= 400:
            raise ValueError(f"HTTP {r.status_code}")
        data = bytearray()
        for chunk in r.iter_bytes():
            data += chunk
            if len(data) > MAX_PDF_BYTES:
                raise ValueError("dosya çok büyük")
        return bytes(data), str(r.url)


def _via_http(url: str) -> bytes:
    data, final_url = _http_get(url)
    if is_pdf(data):
        return data
    link = pdf_link_in_html(data.decode("utf-8", "replace"), final_url)
    if link and link not in (url, final_url):
        data, _ = _http_get(link)
        if is_pdf(data):
            return data
    raise ValueError("bağlantı PDF değil, web sayfası döndürdü")


def _from_page(ctx, url: str) -> bytes:
    """Sayfayı açar; indirme başlarsa onu, başlamazsa sayfadaki PDF bağlantısını oturum çerezleriyle alır."""
    from playwright.sync_api import Error as PlaywrightError

    from app.services.journal_evidence.adaptive import detect_challenge

    page = ctx.new_page()
    downloads = []
    page.on("download", lambda d: downloads.append(d))
    try:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        except PlaywrightError as e:
            if "Download is starting" not in str(e) and "ERR_ABORTED" not in str(e):
                raise
        for _ in range(16):  # yönlendirme / JavaScript indirmesi için en çok 8 sn
            if downloads:
                break
            page.wait_for_timeout(500)
        if downloads:
            path = downloads[0].path()
            data = Path(path).read_bytes() if path else b""
            if is_pdf(data):
                return data
            raise ValueError("indirilen dosya PDF değil")
        if detect_challenge(page):
            raise ValueError("site insan doğrulaması istedi (otomatik geçilmez)")
        link = pdf_link_in_html(page.content(), page.url)
        for target in dict.fromkeys(filter(None, [link, page.url])):
            r = ctx.request.get(target, timeout=60_000)
            if r.ok and is_pdf(body := r.body()):
                return body
        raise ValueError("sayfada indirilebilir PDF bulunamadı")
    finally:
        page.close()


def _via_headless(url: str) -> bytes:
    from playwright.sync_api import sync_playwright

    from app.services.evidence.screenshot import USER_AGENT

    with polite_slot(urlsplit(url).hostname or "site"), sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            return _from_page(browser.new_context(user_agent=USER_AGENT, locale="tr-TR", accept_downloads=True), url)
        finally:
            browser.close()


def _via_session(url: str) -> bytes:
    """Kurum aboneliği: hocanın giriş yaptığı tarayıcının çerezleriyle istek (kullanıcının sekmelerine dokunulmaz)."""
    from app.services.dbsession.browser import any_logged_in, shared_context

    if not any_logged_in():
        raise ValueError("kurum oturumu açık değil")
    with polite_slot(urlsplit(url).hostname or "site"), shared_context() as ctx:
        r = ctx.request.get(url, timeout=60_000)
        if r.ok and is_pdf(body := r.body()):
            return body
        return _from_page(ctx, url)


STRATEGIES = (("HTTP", _via_http), ("tarayıcı", _via_headless), ("kurum oturumu", _via_session))


def download_pdf(url: str | None, dst: Path) -> Path:
    """``url``'deki PDF'i ``dst``'ye indirir. Başaramazsa her yolun nedenini taşıyan ``PdfUnavailableError``."""
    if not url:
        raise PdfUnavailableError(url, ["PDF bağlantısı bulunamadı"])
    if urlsplit(url).scheme not in ("http", "https"):
        raise PdfUnavailableError(url, ["geçersiz adres"])
    reasons = []
    for name, strategy in STRATEGIES:
        try:
            return _save(strategy(url), dst)
        except Exception as e:  # noqa: BLE001  bir yolun hatası sıradakini engellemez
            detail = str(e).splitlines()[0][:160] if str(e) else type(e).__name__
            reasons.append(f"{name}: {detail}")
            log.info("PDF indirilemedi (%s) %s: %s", name, url, detail)
    raise PdfUnavailableError(url, reasons)
