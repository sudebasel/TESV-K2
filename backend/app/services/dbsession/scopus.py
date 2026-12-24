"""Scopus: oturumlu atıf raporu ve dergi kapsam kanıtı (kılavuz s.12-13).

Filtreler arayüz tıklamaları yerine Scopus gelişmiş arama sorgusuyla uygulanır; sorgu metni sonuç
sayfasında ve URL'de görünür, böylece ekran görüntüsü filtreleri kendiliğinden belgeler:

    REFEID(2-s2.0-XXXX)        -> bu yayına atıf yapan belgeler
    AND PUBYEAR IS 2026        -> kılavuz madde 3: atıf yılı sınırlaması
    AND PUBSTAGE(final)        -> kılavuz madde 1: "Article in Press" hariç
    AND NOT AU-ID(123456)      -> kılavuz madde 2: başvuru sahibinin kendi atıfları hariç
    AND DOCTYPE(ar OR re)      -> yalnızca makale/derleme (bildiri 'cp' atıfları hariç)

Not (Öğrenci 2): seçiciler gerçek kurum hesabıyla doğrulanmalıdır; sayfa yapısı değişirse yalnızca
bu dosyadaki sabitler güncellenir.
"""
import re
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import BrowserContext, Page

from app.core.names import same_person
from app.services.dbsession.browser import DATABASES, find_page
from app.services.dbsession.common import CitationReport, GuidedStepRequired
from app.services.evidence.screenshot import highlight_terms, stamp_header
from app.services.journal_evidence.adaptive import mark, settle

RESULTS_URL = "https://www.scopus.com/results/results.uri"
RECORD_URL = "https://www.scopus.com/record/display.uri"
SOURCE_URL = "https://www.scopus.com/sourceid/{source_id}"
NO_RESULT_RE = re.compile(r"No documents were found|sonuç bulunamadı", re.I)
NEXT_PAGE = re.compile(r"^\s*(Next|Next page|Sonraki|Sonraki sayfa)\s*$", re.I)
MAX_PAGES = 20  # 10'arlı listede 200 atıf; üstü nota yazılır
EID_RE = re.compile(r"2-s2\.0-\d{6,}")
AUTHOR_LINK = "a[href*='authorId=']"
RESULT_COUNT_RE = re.compile(r"([\d.,]+)\s+(?:documents? (?:found|have cited)|belge)", re.I)


def parse_result_count(text: str) -> int | None:
    if NO_RESULT_RE.search(text):
        return 0
    m = RESULT_COUNT_RE.search(text)
    return int(re.sub(r"\D", "", m.group(1))) if m else None


def applied_query_filters(text: str) -> list[str]:
    """Scopus sonuç sayfasındaki gelişmiş arama sorgusundan uygulanan filtreleri çıkarır."""
    found = []
    if m := re.search(r"PUBYEAR\s+IS\s+(\d{4})", text, re.I):
        found.append(f"PUBYEAR IS {m.group(1)}")
    if re.search(r"PUBSTAGE\s*\(\s*final\s*\)", text, re.I):
        found.append("PUBSTAGE(final)")
    if re.search(r"DOCTYPE\s*\(\s*ar\s+OR\s+re\s*\)", text, re.I):
        found.append("DOCTYPE(ar OR re)")
    if re.search(r"NOT\s+AU\s*-\s*ID", text, re.I):
        found.append("NOT AU-ID")
    return found


def query_url(query: str) -> str:
    return f"{RESULTS_URL}?" + urlencode(
        {"sort": "plf-f", "src": "s", "sot": "a", "sdt": "a", "s": query, "origin": "searchadvanced"}
    )


def citing_query(eid: str, year: int, author_id: str | None) -> str:
    q = f"REFEID({eid}) AND PUBYEAR IS {year} AND PUBSTAGE(final) AND DOCTYPE(ar OR re)"
    return q + (f" AND NOT AU-ID({author_id})" if author_id else "")


def _page(ctx: BrowserContext) -> Page:
    page = find_page(ctx, DATABASES["scopus"]) or ctx.new_page()
    page.bring_to_front()
    return page


def _open(page: Page, url: str) -> str:
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    settle(page, idle_ms=45_000, extra_s=1)
    return page.content()


def find_eid(page: Page, doi: str | None, title: str) -> str | None:
    query = f'DOI("{doi}")' if doi else 'TITLE("{}")'.format(title.replace('"', " "))
    html = _open(page, query_url(query))
    if parse_result_count(page.inner_text("body")) == 0:
        return None  # sonuç yokken sayfadaki başka bir EID (öneri vb.) yayının kimliği sanılmasın
    match = EID_RE.search(html)
    return match.group(0) if match else None


def find_author_id(page: Page, eid: str, applicant_name: str) -> str | None:
    """Başvuru sahibinin Scopus yazar kimliği (kendine atıfları NOT AU-ID ile dışlamak için).

    Eski arayüz: yazar adları 'authorId=' bağlantısıdır. Yeni arayüz (/pages/publications/..., 2026-10):
    adlar düğmedir; tıklanınca açılan pencerede 'View full profile' -> /authid/detail.uri?authorId=...
    """
    _open(page, f"{RECORD_URL}?eid={eid}&origin=resultslist")
    for link in page.locator(AUTHOR_LINK).all():
        text = link.inner_text().strip()
        href = link.get_attribute("href") or ""
        m = re.search(r"authorId=(\d+)", href)
        if m and text and same_person(applicant_name, text):
            return m.group(1)
    for button in page.locator("li button").all():
        text = button.inner_text().strip()
        if not text or not same_person(applicant_name, text):
            continue
        button.click()
        try:
            page.wait_for_selector(AUTHOR_LINK, timeout=8_000)
        except Exception:  # noqa: BLE001
            continue
        for link in page.locator(AUTHOR_LINK).all():
            if m := re.search(r"authorId=(\d+)", link.get_attribute("href") or ""):
                page.keyboard.press("Escape")
                return m.group(1)
    return None


def _listed(page: Page) -> set[str]:
    return set(EID_RE.findall(page.content()))


def _capture_next_pages(page: Page, count: int, first_png: Path, label: str) -> tuple[list[Path], bool]:
    """Listenin 2. ve sonraki sayfalarını görüntüler. (görüntüler, listenin tamamı alındı mı?)

    Her adımda sayfadaki belgelerin GERÇEKTEN değiştiği doğrulanır; aynı sayfanın iki kez kaydedilmesi önlenir.
    """
    seen, shots = _listed(page), []
    if not seen:
        return shots, False
    while len(shots) + 1 < MAX_PAGES:
        button = page.get_by_role("button", name=NEXT_PAGE).or_(page.get_by_role("link", name=NEXT_PAGE))
        if not button.count() or not button.first.is_enabled():
            break
        button.first.click()
        settle(page, idle_ms=30_000, extra_s=2)
        new = _listed(page) - seen
        if not new:
            break
        seen |= new
        shot = first_png.with_name(f"{first_png.stem}_s{len(shots) + 2}.png")
        page.screenshot(path=str(shot), full_page=True)
        stamp_header(shot, page.url, f"{label} (sayfa {len(shots) + 2})")
        shots.append(shot)
    return shots, len(seen) >= count


def citing_report(
    ctx: BrowserContext, doi: str | None, title: str, applicant_name: str, year: int, out_png: Path
) -> CitationReport:
    page = _page(ctx)
    eid = find_eid(page, doi, title)
    if not eid:
        raise GuidedStepRequired(
            "scopus",
            [f"Scopus'ta yayınınızı bulun: \"{title}\"", "Yayının 'Cited by' bağlantısına tıklayın",
             f"Year bölümünden {year} -> Limit to", "Author name bölümünden adınız -> Exclude",
             "Article in Press olanlar listede kalmasın", "Ardından 'Bu ekranı kanıt olarak kaydet'e basın"],
            page.url,
        )
    author_id = find_author_id(page, eid, applicant_name)
    query = citing_query(eid, year, author_id)
    _open(page, query_url(query))
    body_text = page.inner_text("body")
    result_count = parse_result_count(body_text)
    if result_count is None:  # oturum düşmüş, sayfa yüklenmemiş ya da yapı değişmiş: boş görüntü kanıt sayılmaz
        raise GuidedStepRequired(
            "scopus",
            ["Scopus sonuç sayfası okunamadı: oturumun açık olduğunu kontrol edin",
             f"Gelişmiş aramada şu sorguyu çalıştırın: {query}", "Ardından 'Bu ekranı kanıt olarak kaydet'e basın"],
            page.url,
        )
    # Filtreler sayfadaki sorgudan doğrulanır; görünmüyorsa çalıştırılan sorgu esas alınır ve not düşülür
    applied, notes = applied_query_filters(body_text), []
    if f"PUBYEAR IS {year}" not in applied:
        applied = applied_query_filters(query)
        notes.append("Sorgu metni sayfada okunamadı: filtrelerin görüntüde göründüğünü kontrol edin.")
    # Scopus sorguyu "PUBSTAGE ( final )" biçiminde, parçalı öğelerle çizer -> sorgu kutusu ve sonuç sayısı işaretlenir
    mark(page, [f"PUBYEAR IS {year}", "PUBSTAGE ( final )", "DOCTYPE ( ar OR re )", "NOT AU-ID",
                f"{result_count} documents found" if result_count else "documents found"])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    label = f"Scopus atıf listesi - {year} yılı, kendine atıflar, bildiriler ve Article in Press hariç"
    page.screenshot(path=str(out_png), full_page=True)
    url = page.url
    stamp_header(out_png, url, label)

    if not author_id:
        notes.append("Scopus yazar kimliğiniz bulunamadı: kendine atıflar sorguyla hariç tutulamadı, listeyi kontrol edin.")
    extra: list[Path] = []
    if result_count == 0:
        notes.append(f"{year} yılında Scopus'ta atıf bulunamadı.")
    else:
        extra, complete = _capture_next_pages(page, result_count, out_png, label)
        if not complete:
            notes.append(f"{result_count} atıfın tamamının görüntülendiği doğrulanamadı: kalan sayfa varsa gömülü "
                         "tarayıcıda açıp 'Bu ekranı kanıt olarak kaydet' ile ekleyin.")
        notes.append(f"{result_count} atıf listelendi. Kılavuz s.13 m.5: bu atıfların dergilerinin WoS veya "
                     "başka bir dizinde tarandığı ayrıca belgelenmelidir.")
    return CitationReport(database="scopus", png_path=out_png, url=url, result_count=result_count,
                          applied_filters=applied, notes=notes, extra_pages=extra)


def journal_coverage(ctx: BrowserContext, issn: str, journal_title: str, out_png: Path) -> Path:
    """Derginin Scopus'ta tarandığını gösteren kaynak sayfası (işaretli + URL damgalı)."""
    page = _page(ctx)
    match = re.search(r"sourceid/(\d+)", _open(page, query_url(f"ISSN({issn})")))
    if not match:
        raise GuidedStepRequired(
            "scopus",
            [f"Scopus 'Sources' sayfasında ISSN {issn} ile dergiyi açın", "Ardından ekranı kanıt olarak kaydedin"],
            page.url,
        )
    _open(page, SOURCE_URL.format(source_id=match.group(1)))
    highlight_terms(page, [journal_title, "Scopus coverage years", "Years currently covered by Scopus"])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out_png), full_page=False)
    stamp_header(out_png, page.url, "derginin Scopus'ta tarandığını gösteren belge")
    return out_png
