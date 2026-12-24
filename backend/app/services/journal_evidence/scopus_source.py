"""Scopus dizin kanıtı: Scopus "Source details" sayfası (kılavuz s.6-7, s.24-27 "Scopus" dizini).

Kaynak sayfaları Scopus Preview'da girişsiz görünür; kurum girişi gerekmez (atıf raporlarının aksine).
Kanıtta işaretlenenler: dergi adı, "Years currently covered by Scopus" (kapsam yılları), ISSN/E-ISSN.
Kapsam yılları teşvik açısından önemlidir: makalenin yılı bu aralıkta olmalıdır.

Stratejiler (sırayla):
  1. Sources sayfasında ISSN araması (jQuery UI açılır menüsünden 'ISSN' seçilir; gerçek kullanıcı gibi)
  2. Aynı sayfada başlık araması ('Title')
  3. Oturumlu gelişmiş arama ISSN(...) -> sourceid (dbsession.scopus.journal_coverage ile aynı yol)
"""
import re
from pathlib import Path

from playwright.sync_api import Page

from app.services.journal_evidence.adaptive import (
    dismiss_overlays,
    fold,
    in_ranges,
    issn_key,
    labeled_value,
    settle,
    snap,
    year_ranges,
)
from app.services.journal_evidence.models import JournalQuery, ShotOut, SourceResult

SOURCES_URL = "https://www.scopus.com/sources.uri"
SOURCE_URL = "https://www.scopus.com/sourceid/{sid}"
FIELD_MENU_BUTTON = "#srcResultComboDrp-button"
FIELD_MENU_ITEMS = "#srcResultComboDrp-menu li"
SEARCH_INPUT = "#search-term"
ISSN_RE = re.compile(r"(?<!E-)ISSN:?\s*(\d{4}-\d{3}[\dXx])")
EISSN_RE = re.compile(r"E-ISSN:?\s*(\d{4}-\d{3}[\dXx])")
DISCONTINUED = ("discontinued", "no longer covered", "coverage discontinued")


def coverage_verdict(
    data_year: int | None, coverage_from: int | None, coverage_to: str | int | None,
    discontinued: bool = False, ranges: list[tuple[int, int | None]] | None = None,
) -> tuple[bool | None, str]:
    """Makalenin yılı Scopus kapsamında mı? (True/False/None, gerekçe).

    Kılavuz s.13: makalenin yılı Scopus'un kapsadığı yıllar arasında değilse atıf kabul edilmez.
    "Discontinued" dergide belirleyici olan yine yıldır: kapsamın BİTTİĞİ yıla kadarki sayılar taranmıştır.
    Bitiş yılı okunamıyorsa kabul edilmez. ``ranges``: kesintili kapsamda (ör. 1996-2004, 2018-...) tüm aralıklar.
    """
    if not ranges and coverage_from:
        ranges = [(coverage_from, int(coverage_to) if str(coverage_to or "").isdigit() else None)]
    if discontinued and (not data_year or not ranges or any(end is None for _, end in ranges)):
        return False, "Dergi Scopus'ta 'discontinued' (kapsam dışı): atıf kabul edilmez."
    if not data_year or not ranges:
        return None, "Scopus kapsam yılı bilinmiyor; dergi sayfasından elle kontrol edin."
    span = ", ".join(f"{start}-{end or 'günümüz'}" for start, end in ranges)
    if in_ranges(data_year, ranges):
        tail = " Dergi sonradan listeden çıkarılmış ('discontinued'); yıl kapsam içinde kaldığı için geçerli." \
            if discontinued else ""
        return True, f"{data_year} yılı Scopus kapsamında ({span}).{tail}"
    if data_year < min(start for start, _ in ranges):
        return False, f"{data_year} yılı Scopus kapsamından ({span}) önce: kabul edilmez."
    return False, f"{data_year} yılı Scopus kapsamı ({span}) dışında: kabul edilmez."


def _search(page: Page, field_label: str, term: str) -> list[tuple[str, str]]:
    page.goto(SOURCES_URL, wait_until="domcontentloaded", timeout=60_000)
    settle(page, extra_s=2)
    dismiss_overlays(page)
    page.click(FIELD_MENU_BUTTON)
    page.locator(FIELD_MENU_ITEMS).filter(has_text=re.compile(rf"^\s*{field_label}\s*$", re.I)).first.click()
    page.locator(SEARCH_INPUT).fill(term)
    page.locator(SEARCH_INPUT).press("Enter")
    settle(page, extra_s=4)
    rows = page.evaluate(
        "() => [...document.querySelectorAll(\"a[href*='/sourceid/']\")].map(a => [a.innerText.trim(), a.href])"
    )
    return [(t, h) for t, h in rows if t]


def _pick(rows: list[tuple[str, str]], title: str | None) -> str | None:
    if not rows:
        return None
    if title:
        want = fold(title)
        for text, href in rows:
            if fold(text) == want:
                return href
        if len(want) >= 12:
            for text, href in rows:
                t = fold(text)
                if want in t or t in want:
                    return href
        return None
    return rows[0][1] if len(rows) == 1 else None


def parse_source(text: str) -> dict:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # Başlık: "Years currently covered by Scopus" satırının üstündeki ilk anlamlı satır ("Open Access" atlanır)
    cov_i = next((i for i, ln in enumerate(lines) if ln.startswith("Years currently covered")), None)
    title = next((ln for ln in reversed(lines[:cov_i or 0]) if len(ln) > 3 and ln != "Open Access"), None)
    coverage = labeled_value(text, ["Years currently covered by Scopus"])
    ranges = year_ranges(coverage)
    # "(coverage discontinued in Scopus)" ibaresi kapsam satırında ya da hemen altındadır; sayfanın başka
    # yerindeki "discontinued" sözcüğü (yardım metni vb.) dergiyi etkilemez
    near = " ".join(lines[cov_i:cov_i + 3]).lower() if cov_i is not None else ""
    return {
        "title": title,
        "coverage": coverage,
        "coverage_from": ranges[0][0] if ranges else None,
        "coverage_to": (str(ranges[-1][1] or "Present")) if ranges else None,
        "coverage_ranges": ranges,
        "publisher": labeled_value(text, ["Publisher"]),
        "issn": (m1.group(1) if (m1 := ISSN_RE.search(text)) else None),
        "eissn": (m2.group(1) if (m2 := EISSN_RE.search(text)) else None),
        "subject_area": labeled_value(text, ["Subject area"]),
        "source_type": labeled_value(text, ["Source type"]),
        "discontinued": any(k in near for k in DISCONTINUED),
    }


def collect(page: Page, q: JournalQuery, out_dir: Path, data_dir: Path) -> SourceResult:
    res = SourceResult(source="scopus", name="Scopus (Source details)", status="not_found")
    href = None
    for issn in q.issns:
        rows = _search(page, "ISSN", issn)
        # Crossref adı ile Scopus adı farklı olabilir (çeviri, alt başlık): tek ISSN sonucu alınır, ISSN aşağıda doğrulanır
        href = _pick(rows, q.title) or (rows[0][1] if len({h for _, h in rows}) == 1 else None)
        res.strategy.append(f"Scopus Sources ISSN araması ({issn}): {'bulundu' if href else 'sonuç yok'}")
        if href:
            break
    if not href and q.title:
        href = _pick(_search(page, "Title", q.title), q.title)
        res.strategy.append(f"Scopus Sources başlık araması: {'bulundu' if href else 'sonuç yok'}")
    if not href:
        res.detail = "Dergi Scopus kaynak listesinde bulunamadı."
        return res

    sid = re.search(r"/sourceid/(\d+)", href).group(1)
    page.goto(SOURCE_URL.format(sid=sid), wait_until="domcontentloaded", timeout=60_000)
    settle(page, extra_s=4)
    data = parse_source(page.inner_text("body"))
    listed = {issn_key(data["issn"]), issn_key(data["eissn"])} - {""}
    if q.issns and listed and not listed & {issn_key(i) for i in q.issns} \
            and fold(data["title"] or "") != fold(q.title or ""):
        res.detail = f"Scopus araması başka bir dergi döndürdü ({data['title']}): eşleşme kabul edilmedi."
        return res
    res.fields = {k: v for k, v in data.items() if v not in (None, False) and k != "coverage_ranges"} | {"source_id": sid}
    res.status = "found"
    res.detail = f"Scopus kapsamı: {data['coverage'] or 'bilinmiyor'}"
    covered, reason = coverage_verdict(q.data_year, data["coverage_from"], data["coverage_to"],
                                       data["discontinued"], data["coverage_ranges"])
    res.fields["coverage_verdict"] = reason
    # Yıl kapsam dışındaysa dergi bu başvuru için Scopus'ta sayılmaz (görüntü yine de gerekçe olarak saklanır)
    res.indexes = [] if covered is False else ["SCOPUS"]
    if covered is not None or q.data_year:
        res.notes.append(reason)

    terms = [data["title"] or q.title or "", "Years currently covered by Scopus", data["coverage"] or "",
             *(v for v in (data["issn"], data["eissn"]) if v)]
    label = (f"Scopus: {q.data_year} yılı derginin kapsamı dışında" if covered is False
             else "derginin Scopus'ta tarandığını gösteren belge")
    shot = snap(page, out_dir / "scopus_kaynak.png", data_dir, label,
                "index_screenshot", terms)
    res.shots.append(ShotOut(**shot.__dict__))
    if shot.missing:
        res.notes.append(f"İşaretlenemeyen terimler: {', '.join(shot.missing)}")
    return res
