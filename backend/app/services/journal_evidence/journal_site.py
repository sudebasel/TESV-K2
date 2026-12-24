"""Dergi web sitesi kanıtları - DergiPark'ta OLMAYAN dergiler için (kılavuz s.5-7, s.27, s.31).

Kılavuz WoS dizinli dergide "Editorial board", diğer uluslararası dergide ayrıca "editör/yayın kurulunun
yabancı olduğunu gösteren kısım" ve "5 senedir yayınlandığını gösteren kanıt" ister.

Her yayıncının sitesi farklı olduğu için tamamen uyarlanabilir çalışır:
  1. Site: kullanıcı verdiyse homepage_url; yoksa Crossref'teki son makalenin yayıncı sayfası (DOI yönlendirmesi)
  2. Kurul sayfası: makale sayfasında ve dergi ana sayfası adaylarında (alan adı + ilk yol parçası, alan adı)
     menü metni puanlanarak bulunur ("Editorial Board", "Editorial Team", "Yayın Kurulu" ...)
  3. Yabancı üyeler: sayfada geçen Türkiye dışı ülke adları işaretlenir (yayıncıdan bağımsız, sağlam ipucu)
  4. Kuruluş yılı: "Founded / Established / Since / Başlangıç" ifadesinin yanındaki yıl
"""
import re
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page

from app.services.journal_evidence.adaptive import detect_challenge, dismiss_overlays, find_link, settle, snap
from app.services.journal_evidence.crossref import publisher_links
from app.services.journal_evidence.models import JournalQuery, ShotOut, SourceResult

BOARD_KEYWORDS = ["Editorial Board", "Editorial Team", "Editors", "Editorial Staff", "Yayın Kurulu", "Editörler",
                  "Kurullar", "Board"]
FOUNDED_RE = re.compile(
    r"(Founded|Established|Since|First published|Year of first publication|Başlangıç|Kuruluş|Yayın hayatına)"
    r"\D{0,25}((?:19|20)\d{2})", re.I)
COUNTRIES = (
    "United States", "USA", "U.S.A.", "United Kingdom", "U.K.", "England", "Scotland", "Germany", "France", "Italy", "Spain",
    "Portugal", "Netherlands", "Belgium", "Switzerland", "Austria", "Sweden", "Norway", "Denmark", "Finland",
    "Ireland", "Poland", "Czech Republic", "Hungary", "Romania", "Bulgaria", "Greece", "Serbia", "Croatia",
    "Slovenia", "Slovakia", "Bosnia", "North Macedonia", "Albania", "Kosovo", "Ukraine", "Russia", "Georgia",
    "Azerbaijan", "Kazakhstan", "Uzbekistan", "Kyrgyzstan", "Turkmenistan", "Iran", "Iraq", "Syria", "Jordan",
    "Lebanon", "Israel", "Saudi Arabia", "Qatar", "United Arab Emirates", "Kuwait", "Oman", "Egypt", "Libya",
    "Tunisia", "Algeria", "Morocco", "Nigeria", "Ghana", "Kenya", "Ethiopia", "South Africa", "Pakistan",
    "India", "Bangladesh", "Sri Lanka", "China", "Japan", "Korea", "Taiwan", "Hong Kong", "Singapore",
    "Malaysia", "Indonesia", "Thailand", "Vietnam", "Philippines", "Australia", "New Zealand", "Canada",
    "Mexico", "Brazil", "Argentina", "Chile", "Colombia", "Peru", "Cyprus", "Mauritius", "Lithuania", "Latvia",
    "Estonia", "Belarus", "Moldova", "Montenegro", "Tajikistan", "Afghanistan", "Nepal", "Palestine", "Yemen",
    "Sudan", "Cameroon", "Tanzania", "Uganda", "Zimbabwe", "Ecuador", "Venezuela", "Cuba", "Luxembourg",
    "Iceland", "Malta",
)


def foreign_countries(text: str) -> list[str]:
    """Metinde (kelime sınırıyla) geçen Türkiye dışı ülke adları, geçiş sırasıyla."""
    # \b yerine harf/rakam sınırı: "U.S.A." gibi noktayla biten adlar da eşleşsin, "DEMİRKIRAN" eşleşmesin
    hits = [(m.start(), c) for c in COUNTRIES if (m := re.search(rf"(?<!\w){re.escape(c)}(?!\w)", text))]
    return [c for _, c in sorted(hits)]


def founded_year(text: str) -> int | None:
    m = FOUNDED_RE.search(text)
    return int(m.group(2)) if m else None


def _home_candidates(url: str) -> list[str]:
    p = urlparse(url)
    first = p.path.strip("/").split("/")[0] if p.path.strip("/") else ""
    roots = [f"{p.scheme}://{p.netloc}/{first}/"] if first else []
    return roots + [f"{p.scheme}://{p.netloc}/"]


def collect(page: Page, q: JournalQuery, out_dir: Path, data_dir: Path) -> SourceResult:
    res = SourceResult(source="site", name="Dergi web sitesi", status="not_found")
    links = [] if q.homepage_url else publisher_links(q.issns)
    if links and all("dergipark.org.tr" in u for u in links):
        res.status, res.detail = "skipped", "Dergi DergiPark'ta yayımlanıyor: kurul/arşiv kanıtları DergiPark'tan alınır."
        return res
    start = q.homepage_url or next((u for u in links if "dergipark.org.tr" not in u), None)
    res.strategy.append(f"site başlangıcı: {'verilen adres' if q.homepage_url else 'Crossref yayıncı bağlantısı'}"
                        if start else "site adresi bulunamadı")
    if not start:
        res.detail = "Dergi web sitesi bulunamadı (Crossref kaydı yok): homepage_url verin."
        return res

    page.goto(start, wait_until="domcontentloaded", timeout=60_000)
    settle(page, extra_s=2)
    if detect_challenge(page):
        res.status, res.detail = "guided", "Yayıncı sitesi insan doğrulaması istedi (otomatik geçilmez)."
        res.guided_instructions = ["Gömülü tarayıcıda doğrulamayı tamamlayın", "Ardından işlemi yeniden başlatın"]
        return res
    dismiss_overlays(page)
    site = page.url
    res.fields["site"] = site
    year = founded_year(page.inner_text("body"))

    board = find_link(page, BOARD_KEYWORDS)
    for home in ([] if board else _home_candidates(site)):
        page.goto(home, wait_until="domcontentloaded", timeout=60_000)
        settle(page, extra_s=2)
        dismiss_overlays(page)
        year = year or founded_year(page.inner_text("body"))
        if board := find_link(page, BOARD_KEYWORDS):
            res.strategy.append(f"kurul bağlantısı ana sayfa adayında bulundu: {home}")
            break
    res.fields["founded_year"] = year
    if not board:
        res.detail = "Sitede yayın kurulu (Editorial Board) bağlantısı bulunamadı."
        res.guided_instructions = ["Gömülü tarayıcıda derginin 'Editorial Board' sayfasını açın",
                                   "Ardından 'Bu ekranı kanıt olarak kaydet'e basın"]
        return res

    page.goto(board, wait_until="domcontentloaded", timeout=60_000)
    settle(page, extra_s=2)
    text = page.inner_text("body")
    countries = foreign_countries(text)
    res.status = "found"
    res.fields |= {"editorial_board_url": page.url, "foreign_countries": countries}
    res.detail = f"Yayın kurulu: {page.url}" + (f" (yabancı ülkeler: {', '.join(countries[:8])})" if countries else "")
    shot = snap(page, out_dir / "site_yayin_kurulu.png", data_dir,
                "Editorial board - editör/yayın kurulunun yabancı olduğunu gösteren kısım",
                "editorial_board_screenshot", ["Editorial Board", "Editorial Team", *countries[:10]], full_page=True)
    res.shots.append(ShotOut(**shot.__dict__))
    if not countries:
        res.notes.append("Kurul sayfasında Türkiye dışı ülke adı bulunamadı: yabancı üye olup olmadığını kontrol edin.")
    return res
