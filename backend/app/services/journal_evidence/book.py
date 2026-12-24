"""Uluslararası kitap kanıtı: yayınevi sayfası + ISBN (Sorumlu: Öğrenci 3; kılavuz s.21-23).

Kitap / kitap bölümündeki atıfta "uluslararası kitap olduğunu gösteren belge" istenir. DOI'nin yönlendirdiği yayınevi
sayfası açılır; ISBN ve yayınevi işaretlenir. Sayfada ISBN yazmıyorsa Open Library kaydı, o da yoksa kitabın adını
gösteren yayınevi sayfası (Crossref'teki ISBN not edilerek) kullanılır.
Uluslararası olup olmadığına sistem KARAR VERMEZ (rules.py: "Kontrol gerekli"); yalnızca ipuçlarını yazar.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import Page

from app.models.schemas import Publication
from app.services.cache import cached_json
from app.services.journal_evidence.adaptive import fold, snap
from app.services.journal_evidence.journal_site import blocked, open_url

LABEL = "uluslararası kitap olduğunu gösteren belge"
ISBN_RE = re.compile(r"\b97[89][-\s]?(?:\d[-\s]?){9}\d\b")
TURKISH_ISBN = ("978605", "978625", "978975", "9789944")  # Türkiye ISBN grupları


@dataclass
class BookInfo:
    title: str | None = None
    publisher: str | None = None
    location: str | None = None
    isbns: list[str] = field(default_factory=list)


@dataclass
class BookProof:
    path: Path
    url: str
    info: BookInfo
    notes: list[str] = field(default_factory=list)


class BookProofUnavailable(RuntimeError):
    """Kitap sayfası otomatik bulunamadı; kullanıcı yayınevi sayfasını elle eklemeli."""


def isbn_key(value: str) -> str:
    return re.sub(r"[^0-9X]", "", value.upper())


def book_info(work: Publication) -> BookInfo:
    data = cached_json(f"https://api.crossref.org/works/{quote(work.doi, safe='/')}") if work.doi else None
    m = (data or {}).get("message", {})
    return BookInfo(title=(m.get("container-title") or m.get("title") or [work.venue])[0], publisher=m.get("publisher"),
                    location=m.get("publisher-location"),
                    isbns=[isbn_key(i.rsplit("/", 1)[-1]) for i in m.get("ISBN") or []])


def book_notes(info: BookInfo) -> list[str]:
    notes = []
    if any(i.startswith(TURKISH_ISBN) for i in info.isbns):
        notes.append("ISBN Türkiye'de alınmış: uluslararası kitap sayılmayabilir, kontrol edin.")
    if info.publisher:
        notes.append(f"Yayınevi: {info.publisher}" + (f" ({info.location})" if info.location else "")
                     + " - uluslararası yayınevi olduğunu doğrulayın.")
    return notes


def collect_book_proof(page: Page, work: Publication, out_png: Path) -> BookProof:
    info = book_info(work)
    candidates = [f"https://doi.org/{quote(work.doi, safe='/')}"] if work.doi else []
    candidates += [f"https://openlibrary.org/isbn/{i}" for i in info.isbns[:2]]
    problems, title_only = [], None
    for url in candidates:
        try:
            text = open_url(page, url)
        except Exception as e:  # noqa: BLE001  sıradaki kaynak denenir
            problems.append(f"{url}: {str(e).splitlines()[0][:100]}")
            continue
        if blocked(page):
            problems.append(f"{url}: insan doğrulaması istendi (otomatik geçilmez)")
            continue
        printed = [m.group(0) for m in ISBN_RE.finditer(text)]
        if info.isbns and not any(isbn_key(p) in info.isbns for p in printed) or not printed:
            problems.append(f"{url}: sayfada kitabın ISBN'i yok")
            if info.title and fold(info.title) in fold(text):
                title_only = title_only or page.url
            continue
        mine = [p for p in printed if not info.isbns or isbn_key(p) in info.isbns]
        shot = snap(page, out_png, out_png.parent, LABEL, "book_proof_screenshot",
                    [*dict.fromkeys(mine[:3]), info.publisher or "", info.title or ""], full_page=True)
        return BookProof(out_png, shot.url, info, book_notes(info))
    if title_only:
        open_url(page, title_only)
        shot = snap(page, out_png, out_png.parent, LABEL, "book_proof_screenshot",
                    [info.title or "", info.publisher or ""], full_page=True)
        isbn = f" (Crossref kaydı: {', '.join(info.isbns)})" if info.isbns else ""
        return BookProof(out_png, shot.url, info, [f"Yayınevi sayfasında ISBN yazmıyor{isbn}.", *book_notes(info)])
    raise BookProofUnavailable("Kitabın yayınevi/ISBN sayfası bulunamadı, elle ekleyin. " + " | ".join(problems))
