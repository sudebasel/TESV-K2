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

from app.services.journal_evidence.adaptive import dismiss_overlays, fold, labeled_value, settle, snap
from app.services.journal_evidence.models import JournalQuery, ShotOut, SourceResult

SOURCES_URL = "https://www.scopus.com/sources.uri"
SOURCE_URL = "https://www.scopus.com/sourceid/{sid}"
FIELD_MENU_BUTTON = "#srcResultComboDrp-button"
FIELD_MENU_ITEMS = "#srcResultComboDrp-menu li"
SEARCH_INPUT = "#search-term"
ISSN_RE = re.compile(r"(?<!E-)ISSN:?\s*(\d{4}-\d{3}[\dXx])")
EISSN_RE = re.compile(r"E-ISSN:?\s*(\d{4}-\d{3}[\dXx])")
COVERAGE_RE = re.compile(r"from\s+(\d{4})\s+to\s+(\d{4}|Present)", re.I)
DISCONTINUED = ("discontinued", "no longer covered", "coverage discontinued")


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
            if fold(text) == want or want in fold(text) or fold(text) in want:
                return href
    return rows[0][1]


def parse_source(text: str) -> dict:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # Başlık: "Years currently covered by Scopus" satırının üstündeki ilk anlamlı satır ("Open Access" atlanır)
    cov_i = next((i for i, ln in enumerate(lines) if ln.startswith("Years currently covered")), None)
    title = next((ln for ln in reversed(lines[:cov_i]) if len(ln) > 3 and ln not in ("Open Access",)), None)         if cov_i else None
    coverage = labeled_value(text, ["Years currently covered by Scopus"])
    m = COVERAGE_RE.search(coverage or "")
    return {
        "title": title,
        "coverage": coverage,
        "coverage_from": int(m.group(1)) if m else None,
        "coverage_to": m.group(2) if m else None,
        "publisher": labeled_value(text, ["Publisher"]),
        "issn": (m1.group(1) if (m1 := ISSN_RE.search(text)) else None),
        "eissn": (m2.group(1) if (m2 := EISSN_RE.search(text)) else None),
        "subject_area": labeled_value(text, ["Subject area"]),
        "source_type": labeled_value(text, ["Source type"]),
        "discontinued": any(k in text.lower() for k in DISCONTINUED),
    }


def collect(page: Page, q: JournalQuery, out_dir: Path, data_dir: Path) -> SourceResult:
    res = SourceResult(source="scopus", name="Scopus (Source details)", status="not_found")
    href = None
    for issn in q.issns:
        href = _pick(_search(page, "ISSN", issn), q.title)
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
    res.fields = {k: v for k, v in data.items() if v not in (None, False)} | {"source_id": sid}
    res.status = "found"
    res.indexes = [] if data["discontinued"] else ["SCOPUS"]
    res.detail = f"Scopus kapsamı: {data['coverage'] or 'bilinmiyor'}"
    if data["discontinued"]:
        res.notes.append("Dergi Scopus'ta 'discontinued' görünüyor: kapsam yıllarını kontrol edin.")
    if q.data_year and data["coverage_from"] and q.data_year < data["coverage_from"]:
        res.notes.append(f"{q.data_year} yılı Scopus kapsamından ({data['coverage_from']}) önce: kabul edilmez.")

    terms = [data["title"] or q.title or "", "Years currently covered by Scopus", data["coverage"] or "",
             *(v for v in (data["issn"], data["eissn"]) if v)]
    shot = snap(page, out_dir / "scopus_kaynak.png", data_dir, "derginin Scopus'ta tarandığını gösteren belge",
                "index_screenshot", terms)
    res.shots.append(ShotOut(**shot.__dict__))
    if shot.missing:
        res.notes.append(f"İşaretlenemeyen terimler: {', '.join(shot.missing)}")
    return res
