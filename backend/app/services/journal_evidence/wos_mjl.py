"""Web of Science dizin kanıtı: Clarivate Master Journal List (MJL) - kılavuz s.5, s.17.

MJL, derginin WoS Core Collection'daki dizinini (SCIE / SSCI / AHCI / ESCI) gösteren resmi kaynaktır.
Arama sonuçları girişsiz görünür; Clarivate hesabıyla (ORCID girişi) profil sayfası da açılır.

Stratejiler (sırayla):
  1. ?issn=<ISSN> ve ?issn=<eISSN> sonuç sayfası (yapısal, en güvenilir)
  2. Arama kutusuna dergi adı (anlamsal; "Exact Match Found" bloğu ya da başlığı birebir tutan kayıt)
Bulunamazsa "WoS Core Collection'da taranmıyor" sonucu da bir bilgidir (status=not_found).
"""
import re
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import Page

from app.core.rules import WOS_INDEX_LABELS
from app.models.schemas import IndexType
from app.services.journal_evidence.adaptive import dismiss_overlays, fold, labeled_value, settle, snap
from app.services.journal_evidence.models import JournalQuery, ShotOut, SourceResult

MJL_SEARCH = "https://mjl.clarivate.com/search-results?issn={issn}"
MJL_HOME = "https://mjl.clarivate.com/home"
NAME_TO_INDEX = {fold(v): k for k, v in WOS_INDEX_LABELS.items()}
RESULT_COUNT = re.compile(r"Found\s+([\d,]+)\s+results?", re.I)


def _result_block(text: str, title: str | None) -> str | None:
    """Sonuç listesinden doğru derginin metin bloğunu ayırır."""
    if "Exact Match Found" in text:
        return text.split("Exact Match Found", 1)[1].split("View profile page", 1)[0]
    blocks = text.split("View profile page")
    if title:
        want = fold(title)
        for b in blocks:
            if any(fold(line) == want for line in b.splitlines()):
                return b
    return blocks[0] if len(blocks) == 2 else None  # tek sonuç varsa o


def parse_mjl(text: str, title: str | None) -> dict | None:
    m = RESULT_COUNT.search(text)
    if m and m.group(1) == "0":
        return None
    block = _result_block(text, title)
    if not block or "Web of Science Core Collection" not in block:
        return None
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
    pub_i = next((i for i, ln in enumerate(lines) if ln.startswith("Publisher")), None)
    core = labeled_value(block, ["Web of Science Core Collection"]) or ""
    return {
        "title": lines[pub_i - 1] if pub_i else None,
        "publisher": labeled_value(block, ["Publisher"]),
        "issn_eissn": labeled_value(block, ["ISSN / eISSN"]),
        "core_collection": core,
        "additional_indexes": labeled_value(block, ["Additional Web of Science Indexes"]),
        "indexes": [NAME_TO_INDEX[fold(n)].value for n in re.split(r"\s*\|\s*|,\s*", core) if fold(n) in NAME_TO_INDEX],
    }


def collect(page: Page, q: JournalQuery, out_dir: Path, data_dir: Path) -> SourceResult:
    res = SourceResult(source="wos", name="Web of Science (Master Journal List)", status="not_found")
    data = None
    opened = None  # MJL yüklenince ?issn= kısmını adresten siler; belgeye dergiye özel, yeniden açılabilir adres yazılır
    for issn in q.issns:
        opened = MJL_SEARCH.format(issn=quote(issn))
        page.goto(opened, wait_until="domcontentloaded", timeout=60_000)
        settle(page, extra_s=4)
        dismiss_overlays(page)
        data = parse_mjl(page.inner_text("body"), q.title)
        res.strategy.append(f"MJL ISSN araması ({issn}): {'bulundu' if data else 'sonuç yok'}")
        if data:
            break
    if not data and q.title:
        page.goto(MJL_HOME, wait_until="domcontentloaded", timeout=60_000)
        settle(page, extra_s=3)
        dismiss_overlays(page)
        box = page.locator("input:visible").first
        box.fill(q.title)
        box.press("Enter")
        settle(page, extra_s=5)
        data = parse_mjl(page.inner_text("body"), q.title)
        res.strategy.append(f"MJL başlık araması: {'bulundu' if data else 'sonuç yok'}")
        opened = None
        if data and (m := re.search(r"\d{4}-\d{3}[\dXx]", data["issn_eissn"] or "")):
            opened = MJL_SEARCH.format(issn=m.group(0))  # görüntü dergiye özel sayfadan alınır
            page.goto(opened, wait_until="domcontentloaded", timeout=60_000)
            settle(page, extra_s=4)
            data = parse_mjl(page.inner_text("body"), data["title"]) or data

    if not data:
        res.detail = "Dergi WoS Core Collection'da (SCIE/SSCI/AHCI/ESCI) bulunamadı."
        if q.issns:  # kanıt olarak bulanık başlık araması değil, kesin ISSN araması ("Found 0 results") gösterilir
            opened = MJL_SEARCH.format(issn=quote(q.issns[0]))
            page.goto(opened, wait_until="domcontentloaded", timeout=60_000)
            settle(page, extra_s=4)
        shot = snap(page, out_dir / "wos_mjl_sonuc_yok.png", data_dir,
                    "Master Journal List: derginin WoS Core Collection'da bulunmadığını gösteren arama",
                    "index_screenshot", ["Found 0 results", "No search results found"], url=opened)
        res.shots.append(ShotOut(**shot.__dict__))
        return res

    res.status, res.fields, res.indexes = "found", {k: v for k, v in data.items() if k != "indexes"}, data["indexes"]
    index_label = data["core_collection"] or "Web of Science"
    idx = res.indexes[0] if res.indexes else "WoS"
    shot = snap(page, out_dir / "wos_mjl_indeks.png", data_dir,
                f"{idx} indeksi gösteren belge - indeksin işaretlenmesi",
                "index_screenshot",
                [data["title"] or q.title or "", "Web of Science Core Collection", *[
                    WOS_INDEX_LABELS[IndexType(i)] for i in res.indexes],
                 *(i for i in q.issns if i in (data["issn_eissn"] or ""))], url=opened)
    res.shots.append(ShotOut(**shot.__dict__))
    if shot.missing:
        res.notes.append(f"İşaretlenemeyen terimler: {', '.join(shot.missing)}")
    res.detail = f"WoS Core Collection: {index_label}"
    return res
