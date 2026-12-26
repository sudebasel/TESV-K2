"""Dergi web sitesi kanıtları - akışın (Öğrenci 4) çağırdığı arayüz (Sorumlu: Öğrenci 3).

Kılavuz s.6-7, s.23, s.26-27, s.30-31:
  * "5 senedir yayınlandığını gösteren kanıt (arşivde eklenebilir)"  -> FOUNDED_YEAR_SCREENSHOT
  * "editör/yayın kurulunun yabancı olduğunu gösteren kısım"          -> EDITORIAL_BOARD_SCREENSHOT
  * "uluslararası kitap olduğunu gösteren belge"                      -> BOOK_PROOF_SCREENSHOT
("tarandığı dizinler" INDEX_SCREENSHOT türüdür: services.index.resolver.capture_evidence üretir.)

Kazımayı journal_evidence paketi yapar: DergiPark dergileri dergipark.py, diğerleri journal_site.py, kitap book.py.
Aynı dergi birçok atıfta geçtiği için görüntüler Redis'te 30 gün hatırlanır.
"""
import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import redis
from playwright.sync_api import Page, sync_playwright

from app.config import get_settings
from app.core.rules import MIN_JOURNAL_AGE_YEARS
from app.models.schemas import EvidenceItem, EvidenceKind, JournalInfo, Publication
from app.services.dbsession.common import GuidedStepRequired
from app.services.evidence.screenshot import USER_AGENT, relabel
from app.services.journal_evidence import dergipark, journal_site
from app.services.journal_evidence.adaptive import full_url
from app.services.journal_evidence.countries import country_line, foreign_countries

log = logging.getLogger(__name__)

SHOTS_PREFIX = "journal_site_shots:"
SHOTS_TTL_SECONDS = 30 * 24 * 3600
FOUNDED, BOARD = EvidenceKind.FOUNDED_YEAR_SCREENSHOT.value, EvidenceKind.EDITORIAL_BOARD_SCREENSHOT.value


@contextmanager
def _open_page() -> Iterator[Page]:
    """Giriş gerektirmeyen siteler için bağımsız headless tarayıcı (kullanıcının sekmelerine dokunmaz)."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            yield browser.new_context(user_agent=USER_AGENT, locale="tr-TR",
                                      viewport={"width": 1366, "height": 900}).new_page()
        finally:
            browser.close()


def _guided(url: str | None, what: str) -> GuidedStepRequired:
    return GuidedStepRequired("dergipark", [
        f"Gömülü tarayıcıda {what} gösteren sayfayı açın",
        "Ardından 'Bu ekranı kanıt olarak kaydet'e basın"], url)


# --------------------------------------------------------------------------- tekil sorgular
def find_journal_pages(homepage_url: str) -> dict[str, str]:
    """{'indexing': url, 'editorial_board': url, 'archive': url, 'about': url} (bulunamayan anahtar yer almaz)"""
    if slug := dergipark.slug_from_url(homepage_url):
        base = f"{dergipark.BASE}/tr/pub/{slug}"
        return {"indexing": f"{base}/indexes", "editorial_board": f"{base}/board", "archive": f"{base}/archive",
                "about": base}
    with _open_page() as page:
        journal_site.open_url(page, homepage_url)
        if journal_site.blocked(page):
            raise _guided(homepage_url, "doğrulamayı tamamlayıp derginin yayın kurulunu")
        return journal_site.discover(page, homepage_url)[0]


def founded_year(journal: JournalInfo) -> int | None:
    """'Founded/Since/Başlangıç' ifadesinden veya arşivdeki ilk cilt yılından kuruluş yılı."""
    if journal.founded_year or not journal.homepage_url:
        return journal.founded_year
    pages = find_journal_pages(journal.homepage_url)
    with _open_page() as page:
        if dergipark.slug_from_url(journal.homepage_url):
            return dergipark.parse_archive(journal_site.open_url(page, pages["archive"]))[0]
        for url in dict.fromkeys([journal.homepage_url, pages.get("about")]):
            if url and (year := journal_site.founded_year(journal_site.open_url(page, url))):
                return year
        if "archive" in pages:
            return journal_site.first_volume_year(journal_site.open_url(page, pages["archive"]))
    return None


def foreign_board_members(editorial_board_url: str) -> list[str]:
    """Yayın kurulunda Türkiye dışındaki üye satırları (işaretlenecek metinler)."""
    with _open_page() as page:
        text = journal_site.open_url(page, editorial_board_url)
    if dergipark.slug_from_url(editorial_board_url):
        return [f"{m['name']} — {m['affiliation']}" for m in dergipark.parse_board(text) if m["foreign"]]
    return foreign_lines(text)


def foreign_lines(text: str) -> list[str]:
    """Yabancı ülke geçen satırlar. Ülke tek başına satırdaysa üyenin adını/kurumunu taşıyan önceki satır eklenir."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    found = []
    for i, line in enumerate(lines):
        if len(line) > 250 or not (country_line(line) or foreign_countries(line)):
            continue
        found.append(f"{lines[i - 1]}, {line}" if country_line(line) and i else line)
    return list(dict.fromkeys(found))


# --------------------------------------------------------------------------- kanıt görüntüleri
def _redis() -> redis.Redis:
    return redis.from_url(get_settings().redis_url)


def _shots_key(journal: JournalInfo) -> str:
    return SHOTS_PREFIX + (journal.issn or journal.eissn or re.sub(r"\W+", "_", journal.title.lower()))


def _journal_shots(journal: JournalInfo, data_year: int | None) -> dict:
    """{'shots': {kanıt türü: dosya}, 'founded_year': yıl}: önbellekten ya da dergi sitesi taranarak."""
    data_dir, key = Path(get_settings().data_dir), _shots_key(journal)
    try:
        known = json.loads(_redis().get(key) or "null")
        if known and all((data_dir / f).is_file() for f in known["shots"].values()):
            return known
    except (redis.RedisError, ValueError) as e:
        log.warning("Dergi görüntüsü önbelleği okunamadı: %s", type(e).__name__)

    from app.services.journal_evidence.collector import collect_journal_evidence
    from app.services.journal_evidence.models import JournalQuery

    home = full_url(journal.homepage_url)  # eski taramalarda kısaltılmış adres kalmış olabilir
    is_dergipark = bool(dergipark.slug_from_url(home))
    report = collect_journal_evidence(JournalQuery(
        issn=journal.issn, eissn=journal.eissn, title=journal.title, data_year=data_year,
        dergipark_url=home if is_dergipark else None, homepage_url=None if is_dergipark else home,
        sources=["dergipark", "site"]))
    result = {"founded_year": report.founded_year or journal.founded_year, "shots": {},
              "foreign": any(s.fields.get("foreign_board_members") or s.fields.get("foreign_countries")
                             for s in report.sources)}
    for shot in (s for source in report.sources for s in source.shots):
        # İşaretlenen terimi bulunan görüntü esas: boş arşiv/kurul sayfası kanıt değildir
        if shot.evidence in (FOUNDED, BOARD) and any(shot.highlighted.values()):
            result["shots"].setdefault(shot.evidence, shot.file)
    if {FOUNDED, BOARD} <= set(result["shots"]):
        try:
            _redis().set(key, json.dumps(result), ex=SHOTS_TTL_SECONDS)
        except redis.RedisError as e:
            log.warning("Dergi görüntüsü önbelleği yazılamadı: %s", type(e).__name__)
    return result


def capture_journal_evidence(item: EvidenceItem, out_dir: Path, *, journal: JournalInfo | None = None,
                             data_year: int | None = None, work: Publication | None = None) -> Path:
    """Dergi sitesi / kitap kanıtını üretir; ``item.file_path``, ``done`` ve ``note`` doldurulur.

    ``journal``: FOUNDED_YEAR_SCREENSHOT ve EDITORIAL_BOARD_SCREENSHOT için; ``work``: BOOK_PROOF_SCREENSHOT için atıf
    yapan kitap (bölümü). Etiketi hem 5 yılı hem kurulu isteyen kalemde (s.27) iki görüntü tek PDF'te birleşir.
    Otomatik alınamazsa ``GuidedStepRequired`` (kullanıcı gömülü tarayıcıda tamamlar).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{item.order:02d}_{item.kind.value}.png"
    if item.kind == EvidenceKind.BOOK_PROOF_SCREENSHOT:
        path = _book_proof(item, out, work)
    elif item.kind.value in (FOUNDED, BOARD):
        if journal is None:
            raise ValueError(f"'{item.label}' için dergi bilgisi (journal) gerekli.")
        path = _journal_proof(item, out, journal, data_year)
    else:
        raise ValueError(f"capture_journal_evidence bu kanıt türünü üretmez: {item.kind.value}")
    item.file_path, item.done = str(path), True
    return path


def _journal_proof(item: EvidenceItem, out: Path, journal: JournalInfo, data_year: int | None) -> Path:
    from app.services.pdf.assemble import merge_pdfs, png_to_pdf

    wanted = [item.kind.value]
    if item.kind.value == FOUNDED and re.search(r"editör|kurul", item.label, re.I):
        wanted.append(BOARD)
    known = _journal_shots(journal, data_year)
    names = {FOUNDED: "derginin ilk sayısını / kuruluş yılını", BOARD: "derginin yayın kurulunu"}
    if missing := [w for w in wanted if w not in known["shots"]]:
        raise _guided(full_url(journal.homepage_url), " ve ".join(names[m] for m in missing))
    year = known["founded_year"]
    if FOUNDED in wanted and year and data_year and data_year - year < MIN_JOURNAL_AGE_YEARS:
        item.note = f"Dergi {year} yılında başlamış: {data_year} için 5 yıl koşulu sağlanmıyor."
    if BOARD in wanted and re.search("yabancı", item.label, re.I) and not known["foreign"]:
        item.note = " ".join(filter(None, [item.note, "Kurulda yabancı üye tespit edilemedi: elle kontrol edin."]))
    data_dir = Path(get_settings().data_dir)
    pngs = [relabel(data_dir / known["shots"][w], out.with_name(f"{out.stem}_{n}.png") if len(wanted) > 1 else out,
                    item.label) for n, w in enumerate(wanted, 1)]
    if len(pngs) == 1:
        return pngs[0]
    parts = [png_to_pdf(p, p.with_suffix(".pdf")) for p in pngs]
    merged = merge_pdfs(parts, out.with_suffix(".pdf"))
    for p in (*parts, *pngs):
        p.unlink(missing_ok=True)
    return merged


def _book_proof(item: EvidenceItem, out: Path, work: Publication | None) -> Path:
    from app.services.journal_evidence.book import BookProofUnavailable, collect_book_proof

    if work is None:
        raise ValueError("Kitap kanıtı için atıf yapan kitap (work) gerekli.")
    try:
        with _open_page() as page:
            proof = collect_book_proof(page, work, out)
    except BookProofUnavailable as e:
        log.info("%s", e)
        raise _guided(f"https://doi.org/{work.doi}" if work.doi else work.scholar_url,
                      "kitabın yayınevini ve ISBN'ini") from e
    item.note = " ".join([*filter(None, [item.note]), *proof.notes]) or None
    return proof.path
