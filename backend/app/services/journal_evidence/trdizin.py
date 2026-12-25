"""TR Dizin (TÜBİTAK ULAKBİM) dergi kanıtı - kılavuz s.20.

Kılavuz, TR Dizin'de taranan dergiler için "TR Dizin'de tarandığını gösteren belge" ister.
Kanıt, dergi arama sonucundaki **yeşil yıl rozetleri** ve dergi detay sayfasındaki
"Dizinlendiği Yıllar" satırıdır; ikisi de işaretlenip URL + tarih damgasıyla kaydedilir.

Akış:
  1. https://search.trdizin.gov.tr/tr/dergi/ara?q=<ISSN veya dergi adı>
  2. Sonuç kartlarından ISSN/e-ISSN'si BİREBİR uyan dergi seçilir (ISSN araması ilgisiz dergi de döndürür;
     Crossref başlığı İngilizce, TR Dizin başlığı Türkçe olabildiği için yalnızca ada güvenilmez).
  3. Detay sayfasından ad, ISSN/e-ISSN, ilk yayın yılı, dizinlendiği yıllar ve "Ret Yıllar" okunur.
  4. Karar veri yılının rozetine göre verilir: yeşil ("Kabul") -> TR Dizin; gri ("Gri Durum") -> kontrol gerekli;
     diğer -> kabul edilmez. Rozet listede yoksa detaydaki "Dizinlendiği Yıllar" / "Ret Yıllar" kullanılır.

Site Angular tabanlıdır; sayfa yapısı değişirse yalnızca bu dosyadaki sabitler güncellenir.
"""
import re
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.services.dbsession.common import GuidedStepRequired
from app.services.journal_evidence.adaptive import (
    detect_challenge,
    dismiss_overlays,
    fold,
    full_url,
    in_ranges,
    issn_key,
    labeled_value,
    settle,
    snap,
    year_ranges,
)
from app.services.journal_evidence.models import JournalQuery, ShotOut, SourceResult

BASE = "https://search.trdizin.gov.tr"
SEARCH_URL = BASE + "/tr/dergi/ara?q={q}"
RESULT_COUNT_RE = re.compile(r"Bulunan Toplam Sonuç\s*:\s*([\d.]+)", re.I)
FOUNDED_RE = re.compile(r"İlk Yayın Yılı\s*:?\s*(\d{4})", re.I)
REJECTED_RE = re.compile(r"Ret Yıllar\s*:?\s*(.+)", re.I)
GREEN, GREY = "kabul", "gri durum"  # yıl rozetinin title değeri (fold edilmiş)
LATEST_RE = re.compile(r"Kabul edilen son yıl bilgisidir\.?\s*\((\d{4})\)", re.I)
ISSN_RE = re.compile(r"(?<!E-)(?<![A-Za-z])ISSN\s*:?\s*(\d{4}-\d{3}[\dXx])")
EISSN_RE = re.compile(r"E-?ISSN\s*:?\s*(\d{4}-\d{3}[\dXx])")


def parse_search_count(text: str) -> int | None:
    m = RESULT_COUNT_RE.search(text)
    return int(re.sub(r"\D", "", m.group(1))) if m else None


class Row(NamedTuple):
    """Arama sonucundaki bir dergi kartı."""

    title: str
    href: str
    issns: tuple[str, ...] = ()
    badges: dict[int, str] = {}  # yıl -> rozet durumu ("kabul" | "gri durum" | ...)


def parse_detail(text: str) -> dict:
    """TR Dizin dergi detay sayfası metnini alanlara ayırır."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    title = None
    for i, line in enumerate(lines):
        if line.startswith("Makale Sayısı") and i:
            title = lines[i - 1]
            break
    if not title:
        title = next((ln for ln in lines if len(ln) > 3 and ln not in ("Giriş Yap", "TR", "EN")), None)

    coverage = labeled_value(text, ["Dizinlendiği Yıllar"])
    ranges = year_ranges(coverage)
    coverage_from = ranges[0][0] if ranges else None
    coverage_to = ranges[-1][1] if ranges else None
    founded = FOUNDED_RE.search(text)
    rejected_text = REJECTED_RE.search(text)
    rejected = [y for start, end in year_ranges(rejected_text.group(1) if rejected_text else None)
                for y in range(start, (end or start) + 1)]
    latest = LATEST_RE.search(text)
    issn = ISSN_RE.search(text)
    eissn = EISSN_RE.search(text)
    return {
        "title": title,
        "coverage": coverage,
        "coverage_from": coverage_from,
        "coverage_to": coverage_to,
        "coverage_ranges": ranges,
        "founded_year": int(founded.group(1)) if founded else None,
        "latest_accepted_year": int(latest.group(1)) if latest else None,
        "rejected_years": rejected,
        "issn": issn.group(1) if issn else None,
        "eissn": eissn.group(1) if eissn else None,
        "editor": labeled_value(text, ["Editör", "Editor"]),
        "publisher": labeled_value(text, ["Yayıncı", "Publisher"]),
        "homepage_url": full_url(labeled_value(text, ["Web Adresi", "Web Address"])),
    }


def coverage_verdict(
    data_year: int | None, coverage_from: int | None, coverage_to: int | None,
    rejected_years: list[int] | None = None, badge: str | None = None,
    ranges: list[tuple[int, int | None]] | None = None,
) -> tuple[bool | None, str]:
    """Makalenin yılı TR Dizin kapsamında mı? (True/False/None, gerekçe). ``badge``: o yılın rozet durumu."""
    if not ranges and coverage_from:
        ranges = [(coverage_from, coverage_to)]
    if data_year and data_year in (rejected_years or []):
        return False, f"{data_year} yılı TR Dizin 'Ret Yıllar' listesinde: kabul edilmez."
    if data_year and badge == GREY:
        return None, f"{data_year} yılı TR Dizin'de 'Gri Durum' (yeşil değil): kontrol gerekli, dizin sayılmadı."
    if data_year and badge == GREEN:
        return True, f"{data_year} yılı TR Dizin'de yeşil ('Kabul')."
    if data_year and badge:
        return False, f"{data_year} yılı TR Dizin'de '{badge}' durumunda: kabul edilmez."
    if not data_year or not ranges:
        return None, "TR Dizin kapsam yılı bilinmiyor; dergi sayfasından elle kontrol edin."
    span = ", ".join(f"{start}-{end or 'günümüz'}" for start, end in ranges)
    if in_ranges(data_year, ranges):
        return True, f"{data_year} yılı TR Dizin kapsamında ({span})."
    if data_year < min(start for start, _ in ranges):
        return False, f"{data_year} yılı TR Dizin kapsamından ({span}) önce: kabul edilmez."
    return False, f"{data_year} yılı TR Dizin kapsamı ({span}) dışında: kabul edilmez."


def _pick_detail(rows: list[Row], title: str | None, issns: list[str] | None = None) -> Row | None:
    """Önce birebir ISSN, sonra birebir ad. Farklı ISSN'li tek sonuç asla 'herhalde budur' diye seçilmez."""
    wanted = {k for i in issns or [] if (k := issn_key(i))}
    for row in rows:
        if wanted & {issn_key(i) for i in row.issns}:
            return row
    want = fold(title or "")
    if want:
        if exact := next((r for r in rows if fold(r.title) == want), None):
            return exact
        # Kısa/genel adlar ("Nature") başka derginin adının parçası olabilir; ISSN varken de ad parçasına güvenilmez
        if not wanted and len(want) >= 12:
            return next((r for r in rows if want in fold(r.title)), None)
        return None
    return rows[0] if len(rows) == 1 and not wanted else None


# Her derginin kartı: detay bağlantısından yukarı çıkılır, başka derginin bağlantısını içermeyen en büyük kutu alınır
_ROWS_JS = r"""
() => {
  const sel = "a[href*='dergi/detay/']", cards = new Map();
  for (const a of document.querySelectorAll(sel)) {
    let c = a;
    while (c.parentElement && c.parentElement !== document.body &&
           new Set([...c.parentElement.querySelectorAll(sel)].map(x => x.href)).size < 2) c = c.parentElement;
    if (!cards.has(a.href)) cards.set(a.href, {title: a.innerText.trim(), href: a.href, text: c.innerText,
      badges: [...c.querySelectorAll("a[title]")].map(b => [b.innerText.trim(), b.title])
        .filter(b => /^(19|20)\d\d$/.test(b[0]))});
  }
  return [...cards.values()];
}
"""
# Yıl rozetleri <label> içindedir ve genel işaretleyici form etiketlerini atlar -> seçilen kartta ayrıca işaretlenir
_MARK_BADGE_JS = r"""
({href, years}) => {
  const sel = "a[href*='dergi/detay/']", a = [...document.querySelectorAll(sel)].find(x => x.href === href);
  if (!a) return 0;
  let c = a, n = 0;
  while (c.parentElement && c.parentElement !== document.body &&
         new Set([...c.parentElement.querySelectorAll(sel)].map(x => x.href)).size < 2) c = c.parentElement;
  const style = ";background:#ffeb3b;outline:2px solid #e53935;outline-offset:1px;border-radius:2px";
  a.style.cssText += style; a.dataset.ev = "1";
  for (const b of c.querySelectorAll("a[title]"))
    if (years.includes(b.innerText.trim())) { b.style.cssText += style; b.dataset.ev = "1"; n++; }
  return n;
}
"""


def parse_rows(raw: list[dict]) -> list[Row]:
    return [Row(r["title"], r["href"], tuple(re.findall(r"ISSN\s*:?\s*(\d{4}-?\d{3}[\dXx])", r["text"])),
                {int(year): fold(status) for year, status in r["badges"]}) for r in raw]


def _search(page: Page, term: str) -> list[Row]:
    page.goto(SEARCH_URL.format(q=quote(term)), wait_until="domcontentloaded", timeout=60_000)
    try:  # sonuçlar Angular tarafından sonradan çizilir; sabit bekleme yerine sayaç satırı beklenir
        page.wait_for_function("() => /Bulunan Toplam Sonuç|No search results/i.test(document.body.innerText)",
                               timeout=25_000)
    except PlaywrightTimeoutError:
        pass
    settle(page, extra_s=1.5)
    if detect_challenge(page):
        raise GuidedStepRequired(
            "trdizin",
            ["Gömülü tarayıcıda TR Dizin'in insan doğrulamasını tamamlayın",
             "Ardından dergi kanıtlarını yeniden toplayın"],
            page.url,
        )
    dismiss_overlays(page)
    if parse_search_count(page.inner_text("body")) is None:
        raise RuntimeError("TR Dizin arama sonucu yüklenmedi (site yanıt vermedi)")  # 'dergi yok' sanılmamalı
    return parse_rows(page.evaluate(_ROWS_JS))


def collect(page: Page, q: JournalQuery, out_dir: Path, data_dir: Path) -> SourceResult:
    res = SourceResult(source="trdizin", name="TR Dizin (ULAKBİM)", status="not_found")
    row = None
    for term in [*q.issns, q.title]:
        if not term:
            continue
        rows = _search(page, term)
        row = _pick_detail(rows, q.title, q.issns)
        res.strategy.append(f"TR Dizin araması ({term}): {len(rows)} sonuç" + ("; dergi seçildi" if row else ""))
        if row:
            break
    if not row:
        res.detail = "Dergi TR Dizin'de bulunamadı."
        if q.issns:
            _search(page, q.issns[0])
            shot = snap(page, out_dir / "trdizin_sonuc_yok.png", data_dir,
                        "TR Dizin: derginin bulunmadığını gösteren arama", "index_screenshot",
                        ["Bulunan Toplam Sonuç : 0", "No search results found"], full_page=False)
            res.shots.append(ShotOut(**shot.__dict__))
        return res

    # 1) Arama sonucu: yıl rozetleri (kılavuz s.20'deki görünüm) - sayfa zaten açık
    badge = row.badges.get(q.data_year) if q.data_year else None
    years = [str(q.data_year)] if badge else [str(y) for y, state in row.badges.items() if state == GREEN]
    page.evaluate(_MARK_BADGE_JS, {"href": row.href, "years": years})
    shot = snap(page, out_dir / "trdizin_1_yil_rozetleri.png", data_dir,
                "TR Dizin'de tarandığını gösteren belge (taranan yıllar)" if badge in (None, GREEN)
                else f"TR Dizin: {q.data_year} yılı yeşil değil - kontrol gerekli", "index_screenshot",
                [i for i in row.issns if issn_key(i) in {issn_key(x) for x in q.issns}], full_page=True)
    res.shots.append(ShotOut(**shot.__dict__))

    # 2) Dergi detayı: "Dizinlendiği Yıllar"
    page.goto(row.href, wait_until="domcontentloaded", timeout=60_000)
    try:
        page.wait_for_function("() => /Dizinlendiği Yıllar|Sayfa Bulunamadı/.test(document.body.innerText)",
                               timeout=20_000)
    except PlaywrightTimeoutError:
        pass
    settle(page, extra_s=1)
    dismiss_overlays(page)
    data = parse_detail(page.inner_text("body"))
    res.status = "found"
    res.fields = {k: ([str(y) for y in v] if k == "rejected_years" else v)
                  for k, v in data.items() if v not in (None, [], "") and k != "coverage_ranges"}
    res.fields |= {"title": row.title or data["title"], "url": page.url}
    if row.badges:
        res.fields["year_badges"] = [f"{y}: {state}" for y, state in sorted(row.badges.items(), reverse=True)]
    res.detail = f"TR Dizin kapsamı: {data['coverage'] or 'bilinmiyor'}; ilk yayın: {data['founded_year'] or '?'}"
    if q.issns and not {issn_key(i) for i in q.issns} & {issn_key(i) for i in row.issns}:
        res.notes.append("Dergi yalnızca adıyla eşleşti (ISSN farklı ya da eksik): doğru dergi olduğunu kontrol edin.")

    covered, reason = coverage_verdict(q.data_year, data["coverage_from"], data["coverage_to"],
                                       data["rejected_years"], badge, data["coverage_ranges"])
    res.fields["coverage_verdict"] = reason
    # Yıl verildiyse yalnızca doğrulanmış kapsam dizin sayılır; yıl verilmediyse derginin taranıyor olması yeterli
    res.indexes = ["TR_DIZIN"] if covered or not q.data_year else []
    if q.data_year:
        res.notes.append(reason)

    shot = snap(page, out_dir / "trdizin_2_detay.png", data_dir,
                "TR Dizin dergi sayfası (dizinlendiği yıllar)", "index_screenshot",
                [row.title, "Dizinlendiği Yıllar", data["coverage"] or "",
                 *(v for v in (data["issn"], data["eissn"]) if v)], full_page=False)
    res.shots.append(ShotOut(**shot.__dict__))
    if shot.missing:
        res.notes.append(f"İşaretlenemeyen terimler: {', '.join(shot.missing)}")
    return res
