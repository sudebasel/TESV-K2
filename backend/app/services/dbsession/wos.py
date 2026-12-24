"""Web of Science: oturumlu atıf raporu (kılavuz s.10-11).

Kılavuzdaki adımlar sırasıyla otomatik uygulanır:
  1. Early Access atıflar hariç   -> Document Types: Early Access -> Exclude
  2. (Early Access ibareli ama yayımlanmış atıflar kalır)
     + Bildiri içindeki atıflar hariç -> Document Types: Proceedings Paper -> Exclude (proje kuralı)
  3. Kendine atıflar hariç        -> Researcher Profiles: <Soyad, Ad> -> Exclude
  4. Dizin sınırlaması           -> Web of Science Index: <ör. Science Citation Index Expanded> -> Refine
  5. Yıl sınırlaması             -> Publication Years: <yıl> -> Refine
  6. URL belge üzerinde görünür   -> ekran görüntüsüne URL damgası
Sayfa başındaki "Refined By: ... NOT Document Types: Early Access ... NOT Researcher Profiles: ..." satırı
filtrelerin kanıtıdır ve sarı işaretlenir.

Bir adım otomatik yapılamazsa GuidedStepRequired fırlatılır; kullanıcı aynı tarayıcıda adımı elle
tamamlar ve ekranı kanıt olarak kaydeder. Seçiciler gerçek kurum hesabıyla doğrulanmalıdır (Öğrenci 2).
"""
import re
from pathlib import Path

from playwright.sync_api import BrowserContext, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.services.dbsession.browser import DATABASES, find_page
from app.services.dbsession.common import CitationReport, GuidedStepRequired
from app.services.evidence.screenshot import highlight_terms, stamp_header
from app.services.journal_evidence.adaptive import settle

ADVANCED_SEARCH_URL = "https://www.webofscience.com/wos/woscc/advanced-search"
SEARCH_BUTTON = re.compile(r"^\s*(Search|Ara)\s*$", re.I)
RECORD_TITLE = "a[data-ta='summary-record-title-link']"
CITING_LINK = "a[href*='citing-summary']"
RESULT_COUNT_RE = re.compile(r"([\d,.]+)\s+results?\s+(?:cited|from)", re.I)
ANY_COUNT_RE = re.compile(r"([\d,.]+)\s+results?\b", re.I)
NO_CITATION_RE = re.compile(r"(?m)^\s*0\s*$\s*^\s*(?:Times Cited|Citations?|Atıf)|\b0\s+(?:Times Cited|Citations?)\b", re.I)
PAGE_RE = re.compile(r"/(\d+)(?=$|[?#])")  # .../summary/<sorgu>/relevance/<sayfa>
PAGE_SIZE = 50
MAX_PAGES = 10
OPTION_WAIT_MS = 6_000  # açılan bölümde seçeneğin çizilmesi için süre; sonra "seçenek yok" sayılır
WOS_INDEX_NAMES = {
    "SCIE": "Science Citation Index Expanded",
    "SSCI": "Social Sciences Citation Index",
    "AHCI": "Arts & Humanities Citation Index",
    "ESCI": "Emerging Sources Citation Index",
}


def _wait(page: Page) -> None:
    settle(page, idle_ms=30_000, extra_s=1.5)  # WoS arka planda sürekli istek atabilir: networkidle zorunlu değil


def parse_result_count(text: str) -> int | None:
    m = RESULT_COUNT_RE.search(text) or ANY_COUNT_RE.search(text)
    return int(re.sub(r"\D", "", m.group(1))) if m else None


_FILTER_PATTERNS = {
    "early_access": re.compile(r"NOT Document Types:\s*Early Access", re.I),
    "proceedings": re.compile(r"NOT Document Types:\s*Proceedings Paper", re.I),
    "researcher": re.compile(
        r"NOT Researcher Profiles:\s*(.+?)(?=\s+Web of Science Index:|\s+Publication Years:|\n|$)", re.I),
    "index": re.compile(r"Web of Science Index:\s*(.+?)(?=\s+Publication Years:|\n|$)", re.I),
    "year": re.compile(r"Publication Years:\s*(\d{4})", re.I),
}


def refined_filters(text: str) -> dict[str, str]:
    """Sayfa başındaki 'Refined By: ...' satırından uygulanan filtreleri çıkarır (kılavuz s.11)."""
    found: dict[str, str] = {}
    for key, pattern in _FILTER_PATTERNS.items():
        if m := pattern.search(text):
            found[key] = (m.group(1) if m.groups() else m.group(0)).strip()
    return found


def _facet(page: Page, facet_title: str, option: str | re.Pattern, action: str) -> str:
    """Sol paneldeki bölümde seçeneği işaretleyip Refine/Exclude uygular: "applied" | "absent" | "failed".

    "absent": bölüm açık ama seçenek yok (ör. listede hiç Early Access atıf yok) - hata değildir.
    """
    try:
        box = page.get_by_role("checkbox", name=option)
        if not (box.count() and box.first.is_visible()):  # kapalı bölüm açılır; açık bölüme tıklamak onu kapatırdı
            # Tam eşleşme şart: ilk filtreden sonra "Refined By: NOT Document Types: ..." satırı da bu metni içerir
            section = page.get_by_text(re.compile(rf"^\s*{re.escape(facet_title)}\s*(\([\d,]+\))?\s*$", re.I)).first
            section.scroll_into_view_if_needed(timeout=8_000)
            section.click(timeout=8_000)
            try:
                box.first.wait_for(state="visible", timeout=OPTION_WAIT_MS)
            except PlaywrightTimeoutError:
                return "absent"
        box.first.check(timeout=8_000)
        page.get_by_role("button", name=re.compile(rf"^\s*{action}\s*$", re.I)).first.click(timeout=8_000)
        _wait(page)
        return "applied"
    except Exception:  # noqa: BLE001
        return "failed"


def _open_citing_summary(page: Page, doi: str | None, title: str) -> bool:
    """Yayının atıf listesini açar; yayına hiç atıf yoksa False."""
    page.goto(ADVANCED_SEARCH_URL, wait_until="domcontentloaded", timeout=60_000)
    _wait(page)
    page.locator("textarea").first.fill(f'DO=("{doi}")' if doi else 'TI=("{}")'.format(title.replace('"', " ")))
    page.get_by_role("button", name=SEARCH_BUTTON).first.click()
    _wait(page)
    page.locator(RECORD_TITLE).first.click(timeout=15_000)
    _wait(page)
    link = page.locator(CITING_LINK)
    if not link.count() and NO_CITATION_RE.search(page.inner_text("body")):
        return False
    link.first.click(timeout=15_000)
    _wait(page)
    return True


def _capture_next_pages(page: Page, count: int, first_png: Path, label: str) -> list[Path]:
    """50'den fazla atıfta 2. ve sonraki sayfalar (sayfa numarası adresin son parçasıdır)."""
    shots: list[Path] = []
    first_url = page.url
    if not PAGE_RE.search(first_url):
        return shots
    for number in range(2, min(-(-count // PAGE_SIZE), MAX_PAGES) + 1):
        page.goto(PAGE_RE.sub(f"/{number}", first_url), wait_until="domcontentloaded", timeout=60_000)
        _wait(page)
        if not page.url.split("?")[0].endswith(f"/{number}"):
            break
        _load_all(page)
        shot = first_png.with_name(f"{first_png.stem}_s{number}.png")
        page.screenshot(path=str(shot), full_page=True)
        stamp_header(shot, page.url, f"{label} (sayfa {number})")
        shots.append(shot)
    return shots


def _load_all(page: Page) -> None:
    """Kayıtlar kaydırdıkça çizilir: tam sayfa görüntüden önce sona kadar inilip başa dönülür."""
    for _ in range(40):
        at_end = page.evaluate("() => { window.scrollBy(0, innerHeight);"
                               " return innerHeight + scrollY >= document.documentElement.scrollHeight - 4; }")
        page.wait_for_timeout(250)
        if at_end:
            break
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(300)


def citing_report(
    ctx: BrowserContext,
    doi: str | None,
    title: str,
    applicant_surname_first: str,  # WoS biçimi: "Gursoy, Oguz"
    year: int,
    index: str,
    out_png: Path,
) -> CitationReport:
    page = find_page(ctx, DATABASES["wos"]) or ctx.new_page()
    page.bring_to_front()
    index_name = WOS_INDEX_NAMES.get(index, WOS_INDEX_NAMES["SCIE"])
    guided = [
        f"Web of Science'ta yayınınızı açın: \"{title}\" ve 'Citations' sayısına tıklayın",
        "Document Types -> Early Access -> Exclude",
        "Document Types -> Proceedings Paper -> Exclude (bildiri içindeki atıflar kabul edilmez)",
        f"Researcher Profiles -> {applicant_surname_first} -> Exclude",
        f"Web of Science Index -> {index_name} -> Refine",
        f"Publication Years -> {year} -> Refine",
        "Ardından 'Bu ekranı kanıt olarak kaydet'e basın",
    ]
    try:
        cited = _open_citing_summary(page, doi, title)
    except Exception as e:  # noqa: BLE001
        raise GuidedStepRequired("wos", guided, page.url) from e

    out_png.parent.mkdir(parents=True, exist_ok=True)
    if not cited:
        page.screenshot(path=str(out_png))
        stamp_header(out_png, page.url, "Web of Science - yayının atıf sayısı: 0")
        return CitationReport("wos", out_png, page.url, 0, notes=["Yayına Web of Science'ta atıf yapılmamış."])

    surname = applicant_surname_first.split(",")[0].strip()
    steps = [  # (sol panel bölümü, seçenek, işlem) - `guided` listesindeki sırayla aynı
        ("Document Types", re.compile("Early Access", re.I), "Exclude"),
        ("Document Types", re.compile("Proceedings Paper", re.I), "Exclude"),
        ("Researcher Profiles", re.compile(re.escape(surname), re.I), "Exclude"),
        ("Web of Science Index", re.compile(re.escape(index_name), re.I), "Refine"),
        ("Publication Years", re.compile(rf"^\s*{year}\b"), "Refine"),
    ]
    results = [_facet(page, *step) for step in steps]

    _load_all(page)
    body = page.inner_text("body")
    # Tıklamanın başarılı görünmesi yetmez: uygulanan filtreler sayfa başındaki "Refined By" satırından okunur
    filters = refined_filters(body)
    shown = ["early_access" in filters, "proceedings" in filters, "researcher" in filters, "index" in filters,
             filters.get("year") == str(year)]
    # Dizin ve yıl zorunlu; diğerleri listede yoksa uygulanamaz. Eksik adımları kullanıcı tamamlar.
    todo = [guided[i + 1] for i, ok in enumerate(shown) if not ok and (i >= 3 or results[i] != "absent")]
    if todo:
        if not shown[4] and results[4] == "absent":
            todo.append(f"Listede {year} yılı hiç yoksa bu yayına {year} yılında WoS atıfı yapılmamıştır")
        raise GuidedStepRequired("wos", [*todo, guided[-1]], page.url)

    applied = [text for text, ok in zip([
        "NOT Document Types: Early Access", "NOT Document Types: Proceedings Paper",
        f"NOT Researcher Profiles: {filters.get('researcher', '')}", f"Web of Science Index: {filters.get('index', '')}",
        f"Publication Years: {year}"], shown, strict=True) if ok]
    notes = [note for i, note in enumerate([
        "Listede Early Access atıf görünmüyor: dışlanacak kayıt olmadığını kontrol edin.",
        "Listede bildiri (Proceedings Paper) atıfı görünmüyor: kontrol edin.",
        "Researcher Profiles'da adınız yok: listede kendine atıf olmadığını kontrol edin.",
    ]) if not shown[i]]

    highlight_terms(page, ["Refined By", f"Publication Years: {year}", "NOT Document Types: Early Access",
                           "NOT Document Types: Proceedings Paper", "NOT Researcher Profiles", index_name])
    label = f"Web of Science atıf listesi - {index_name}, {year}"
    page.screenshot(path=str(out_png), full_page=True)
    url, count = page.url, parse_result_count(body)
    stamp_header(out_png, url, label)
    extra = _capture_next_pages(page, count, out_png, label) if count and count > PAGE_SIZE else []
    if count and count > PAGE_SIZE * (len(extra) + 1):
        notes.append(f"{count} atıfın ilk {PAGE_SIZE * (len(extra) + 1)} kaydı görüntülendi: kalan sayfaları elle ekleyin.")
    return CitationReport(database="wos", png_path=out_png, url=url, result_count=count,
                          applied_filters=applied, notes=notes, extra_pages=extra)
