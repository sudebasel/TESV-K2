"""Kaynakçada atıf alan yayını bulma ve atıf PDF'i (Sorumlu: Öğrenci 3; kılavuz s.15-16, 18-19, 21-22).

Yöntem:
  1. Kaynakça başlığından sonraki satırlar okunur (iki sütun, sayfa geçişi, sayfa üst/alt bilgisi ayıklanır)
  2. Satırlar girdilere ayrılır: numaralı ([12], 12.), asılı girintili (APA) ya da boşluk/nokta ile ayrılmış
  3. Eşleştirme sırası: DOI -> başlık (bulanık) -> soyad + yıl + dergi/cilt-sayfa (başlık yazmayan stiller)
     Başlık boşluksuz/tiresiz anahtarla karşılaştırılır; satır sonu tireleri ve ligatürler sorun olmaz
  4. Bulunamazsa ve GROBID servisi açıksa girdi koordinatları ondan alınır
Emin olunamayan durumda (birden fazla aday) girdi işaretlenmez: yanlış satırı işaretlemek belgeyi geçersiz kılar.
"""
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pymupdf
from rapidfuzz import fuzz

from app.config import get_settings
from app.core.names import normalize_name
from app.models.schemas import Publication
from app.services.pdf.highlight import add_top_band, highlight_rects, mark_first_page
from app.services.pdf.ocr import ensure_text_layer
from app.services.pdf.text import Line, page_lines, text_key

log = logging.getLogger(__name__)

REFERENCE_LABEL = "atıf veren makalenin kaynakça kısmında atıf verilen makalenin işaretlenmesi"
FIRST_PAGE_LABEL = "atıf veren makalenin ilk sayfası"

HEADINGS = {text_key(h) for h in (
    "References", "Reference", "References and Notes", "Reference List", "List of References", "Literature Cited",
    "Literature", "Works Cited", "Bibliography", "Cited References", "Kaynakça", "Kaynaklar", "Kaynaklar References",
    "Kaynakça References", "References Kaynaklar", "References Kaynakça", "Kaynaklar Listesi", "Yararlanılan Kaynaklar",
    "Atıf Yapılan Kaynaklar")}
MIN_TITLE_SCORE = 90
SHORT_TITLE = 25  # anahtarı bundan kısa başlıkta ek kanıt (yıl ya da soyad) aranır
MAX_ENTRY_LINES = 14
NUMBERED_RE = re.compile(r"^[\[(]?(\d{1,3})[\]).]?$")


class ReferenceNotFoundError(RuntimeError):
    """Kaynakçada atıf alan yayın güvenle bulunamadı -> arayüzde 'Kontrol gerekli'."""


@dataclass
class Entry:
    lines: list[Line]
    number: int | None = None

    @property
    def text(self) -> str:
        return " ".join(ln.text for ln in self.lines)

    @property
    def key(self) -> str:
        return text_key(self.text)


@dataclass
class ReferenceMatch:
    rects: dict[int, list[pymupdf.Rect]]  # sayfa -> girdinin satırları (girdi iki sayfaya bölünmüş olabilir)
    text: str
    method: str  # doi | title | author_year | grobid
    score: float
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- kaynakça satırları
def _without_running_heads(pages: list[list[Line]], heights: list[float]) -> list[Line]:
    """Her sayfada tekrarlanan üst/alt bilgiyi ve sayfa numaralarını atar."""
    seen: dict[str, int] = {}
    for lines, h in zip(pages, heights, strict=True):
        for key in {re.sub(r"\d", "", text_key(ln.text)) for ln in lines if _at_edge(ln, h)}:
            seen[key] = seen.get(key, 0) + 1
    kept = []
    for lines, h in zip(pages, heights, strict=True):
        for ln in lines:
            key = re.sub(r"\d", "", text_key(ln.text))
            # "2 (2019) 1608-1616" gibi yalnız rakamlı satır girdinin devamıdır; sayfa numarası tek sayıdır
            page_number = re.fullmatch(r"\W*\d{1,6}\W*", ln.text)
            if _at_edge(ln, h) and (page_number or key and seen.get(key, 0) > 1):
                continue
            kept.append(ln)
    return kept


def _at_edge(line: Line, height: float) -> bool:
    return line.rect.y1 < height * 0.1 or line.rect.y0 > height * 0.91


def _is_heading(line: Line) -> bool:
    key = re.sub(r"^\d+|^[ivx]+(?=ref|kay)", "", text_key(line.text))
    return key in HEADINGS


def reference_lines(doc: pymupdf.Document) -> tuple[list[Line], bool]:
    """(kaynakça satırları, başlık bulundu mu). Başlık yoksa belgenin son %40'ı döndürülür."""
    pages = [page_lines(page) for page in doc]
    lines = _without_running_heads(pages, [page.rect.height for page in doc])
    headings = [i for i, ln in enumerate(lines) if _is_heading(ln)]
    # İçindekiler listesindeki "References" satırı değil, belgenin ikinci yarısındaki ilk gerçek başlık
    late = [i for i in headings if lines[i].page >= doc.page_count * 0.25 or doc.page_count < 3]
    if late:
        return lines[late[0] + 1:], True
    if headings:
        return lines[headings[-1] + 1:], True
    first = int(doc.page_count * 0.6)
    return [ln for ln in lines if ln.page >= first], False


# --------------------------------------------------------------------------- girdilere ayırma
def _leading_number(line: Line) -> int | None:
    if len(line.tokens) < 2:
        return None
    first = line.tokens[0].text
    if m := NUMBERED_RE.match(first):
        return int(m.group(1))
    m = re.match(r"^\[(\d{1,3})\]\S|^(\d{1,3})\.[A-ZÇĞİÖŞÜ]", first)  # "[12]Yang", "12.Yang"
    return int(m.group(1) or m.group(2)) if m else None


def _numbered_starts(lines: list[Line]) -> dict[int, int]:
    """Satır -> girdi numarası. Yalnızca artan sıra kabul edilir; cilt/sayfa numarasıyla başlayan satır elenir."""
    starts, expected = {}, None
    for i, line in enumerate(lines):
        n = _leading_number(line)
        if n is None:
            continue
        if expected is None:
            if n > 3:
                continue
        elif not expected <= n <= expected + 2:
            continue
        starts[i], expected = n, n + 1
    return starts if len(starts) >= 3 else {}


def _column_groups(lines: list[Line]) -> dict[tuple[int, int], list[int]]:
    groups: dict[tuple[int, int], list[int]] = {}
    for i, ln in enumerate(lines):
        groups.setdefault((ln.page, ln.column), []).append(i)
    return groups


def _hanging_starts(lines: list[Line]) -> set[int]:
    """Asılı girinti: girdinin ilk satırı solda, devamı içeride."""
    starts: set[int] = set()
    indented = 0
    for idx in _column_groups(lines).values():
        left = min(lines[i].rect.x0 for i in idx)
        at_left = {i for i in idx if lines[i].rect.x0 < left + 3}
        starts |= at_left
        indented += len(idx) - len(at_left)
    return starts if indented >= 0.25 * len(lines) and starts else set()


def _ends_entry(prev: Line, line: Line) -> bool:
    """Girintisiz, numarasız kaynakça: önceki satır kısa bitmiş ya da boşluk bırakılmış, yeni satır soyadla başlıyor."""
    new_name = bool(re.match(r"^[A-ZÇĞİÖŞÜÁÉÓÖÄÜØŠŽČ][\w'’\-]+,?\s+[A-ZÇĞİÖŞÜ]", line.text))
    if prev.page != line.page or prev.column != line.column:
        return new_name and prev.text.rstrip().endswith((".", ")")) or bool(re.search(r"\d$", prev.text))
    gap = line.rect.y0 - prev.rect.y1
    if gap > 0.45 * line.rect.height:
        return True
    return new_name and bool(re.search(r"[.\d)]$", prev.text.rstrip()))


def split_entries(lines: list[Line]) -> list[Entry]:
    if numbered := _numbered_starts(lines):
        starts: set[int] = set(numbered)
    else:
        starts = _hanging_starts(lines) or {
            i for i in range(1, len(lines)) if _ends_entry(lines[i - 1], lines[i])}
    entries: list[Entry] = []
    for i, line in enumerate(lines):
        if i in starts or not entries:
            entries.append(Entry([], numbered.get(i)))
        entries[-1].lines.append(line)
    return entries


# --------------------------------------------------------------------------- eşleştirme
def _surname_key(author: str) -> str:
    name = author.split(",")[0] if "," in author else author
    parts = normalize_name(name).split()
    if not parts:
        return ""
    if "," not in author and len(parts) > 1 and len(parts[-1]) <= 2:
        return text_key(parts[0])  # 'Gürsoy O'
    return text_key(parts[-1] if "," not in author else " ".join(parts))


def _title_score(title: str, entry_key: str) -> float:
    if len(entry_key) < 0.8 * len(title):
        return 0.0  # kısa parça uzun başlığın içinde her zaman "bulunur"
    if title in entry_key:
        return 100.0
    return fuzz.partial_ratio(title, entry_key, score_cutoff=MIN_TITLE_SCORE)


def _support(entry: Entry, pub: Publication) -> int:
    """Başlık dışındaki bilgiler: aynı başlıklı bildiri/makale ayrımı ve kısa başlıklar için."""
    text, key = entry.text, entry.key
    years = [str(y) for y in (pub.year, pub.online_year) if y]
    score = 2 * any(re.search(rf"(?<!\d){y}(?!\d)", text) for y in years)
    score += 2 * any(s and s in key for s in [_surname_key(a) for a in pub.authors[:1]])
    score += 1 * bool(pub.volume and re.search(rf"(?<!\d){re.escape(pub.volume)}(?!\d)", text))
    first_page = re.split(r"[-–]", pub.pages)[0].strip() if pub.pages else ""
    score += 2 * bool(len(first_page) > 1 and re.search(rf"(?<!\w){re.escape(first_page)}(?!\w)", text))
    score += _venue_matches(pub.venue, text)
    return score


def _venue_matches(venue: str | None, text: str) -> bool:
    """Dergi adı tam ya da kısaltılmış: 'Journal of Applied Polymer Science' ~ 'J. Appl. Polym. Sci.'"""
    words = [w for w in re.findall(r"[a-z]+", text_key_words(venue or "")) if w not in ("of", "the", "and", "for", "in")]
    if not words:
        return False
    if text_key(venue or "") in text_key(text):
        return True
    found = re.findall(r"[a-z]+", text_key_words(text))
    pos = 0
    for w in words:  # kısaltmalar aynı sırada ve kelimenin başlangıcı olmalı
        pos = next((i + 1 for i in range(pos, len(found)) if found[i][0] == w[0] and w.startswith(found[i])
                    and (len(found[i]) > 1 or w == words[0])), 0)
        if not pos:
            return False
    return len(words) > 1


def text_key_words(text: str) -> str:
    return " ".join(text_key(w) for w in re.split(r"[\s.,;:()\[\]]+", text))


def _trim(entry: Entry, title: str) -> tuple[Entry, bool]:
    """Girdiler ayrılamamışsa (çok uzun blok) yalnızca başlığın geçtiği satırlar alınır."""
    if len(entry.lines) <= MAX_ENTRY_LINES or not title:
        return entry, len(entry.lines) <= MAX_ENTRY_LINES
    owner = [i for i, ln in enumerate(entry.lines) for _ in text_key(ln.text)]
    a = fuzz.partial_ratio_alignment(title, "".join(text_key(ln.text) for ln in entry.lines))
    first, last = owner[a.dest_start], owner[min(a.dest_end, len(owner)) - 1]
    return Entry(entry.lines[first:last + 1], entry.number), False


def _to_match(entry: Entry, method: str, score: float, title: str = "") -> ReferenceMatch:
    entry, whole = _trim(entry, title)
    rects: dict[int, list[pymupdf.Rect]] = {}
    for line in entry.lines:
        rects.setdefault(line.page, []).append(line.rect)
    notes = [] if whole else ["Girdinin sınırları ayrılamadı; yalnızca başlık satırları işaretlendi."]
    return ReferenceMatch(rects, entry.text, method, score, notes)


def _has_doi(entry: Entry, doi: str) -> bool:
    """DOI satır sonunda bölünmüş olabilir. Ardından rakam gelirse başka bir DOI'dir; ama '...09.023, 2007' geçerlidir."""
    compact = re.sub(r"\s", "", entry.text).lower()
    return bool(re.search(re.escape(doi) + r"(?!\w)", compact)
                or re.search(re.escape(text_key(doi)) + r"(?!\d)", entry.key))


def locate_reference(doc: pymupdf.Document, pub: Publication) -> ReferenceMatch | None:
    """Atıf alan yayının kaynakça girdisi; güvenle bulunamazsa None."""
    lines, has_heading = reference_lines(doc)
    if not lines:
        return None
    entries = [e for e in split_entries(lines) if len(e.key) > 15]
    title = text_key(pub.title)

    if doi := re.sub(r"^https?://(dx\.)?doi\.org/", "", (pub.doi or "").strip().lower()):
        hits = [e for e in entries if _has_doi(e, doi)]
        if len(hits) == 1:
            return _to_match(hits[0], "doi", 100.0, title)

    scored = [(s, _support(e, pub), e) for e in entries if title and (s := _title_score(title, e.key))]
    if len(title) < SHORT_TITLE:
        scored = [x for x in scored if x[0] == 100.0 and x[1] >= 2]
    if scored:
        # Önce destekleyici bilgiler (aynı başlıklı bildiri ile makale), sonra başlık benzerliği
        score, _, entry = max(scored, key=lambda x: (x[1], x[0]))
        match = _to_match(entry, "title", score, title)
        if not has_heading:
            match.notes.append("Kaynakça başlığı bulunamadı: işaretlenen yeri kontrol edin.")
        return match

    # Başlık yazmayan stiller (ör. 'A. Akyüz, J. Appl. Polym. Sci. 2006, 100, 3822')
    if has_heading and pub.year and pub.authors:
        surname = _surname_key(pub.authors[0])
        strong = [e for e in entries if len(surname) > 2 and surname in e.key and _support(e, pub) >= 6
                  and len(e.lines) <= MAX_ENTRY_LINES]
        if len(strong) == 1:
            match = _to_match(strong[0], "author_year", 80.0)
            match.notes.append("Girdi başlıkla değil yazar + yıl + dergi bilgisiyle bulundu: kontrol edin.")
            return match
    return None


def find_reference_entry(doc: pymupdf.Document, cited_title: str) -> tuple[int, list] | None:
    """Yalnızca başlıkla arama: (sayfa_no, [Rect...]). Yayın bilgisi varsa ``locate_reference`` daha güvenilirdir."""
    match = locate_reference(doc, Publication(id="-", title=cited_title))
    return next(iter(match.rects.items())) if match else None


# --------------------------------------------------------------------------- GROBID (opsiyonel servis)
def parse_grobid(tei: str, pub: Publication) -> ReferenceMatch | None:
    """GROBID TEI yanıtındaki biblStruct koordinatlarından (sayfa,x,y,w,h;...) girdiyi bulur."""
    from bs4 import BeautifulSoup

    title = text_key(pub.title)
    best, best_score = None, 0.0
    for item in BeautifulSoup(tei, "xml").find_all("biblStruct", attrs={"coords": True}):
        names = [text_key(t.get_text()) for t in item.find_all("title")]
        score = max((fuzz.ratio(title, n) for n in names if n), default=0.0)
        if score > best_score:
            best, best_score = item, score
    if best is None or best_score < MIN_TITLE_SCORE:
        return None
    rects: dict[int, list[pymupdf.Rect]] = {}
    for box in best["coords"].split(";"):
        page, x, y, w, h = (float(v) for v in box.split(",")[:5])
        rects.setdefault(int(page) - 1, []).append(pymupdf.Rect(x, y, x + w, y + h))
    return ReferenceMatch(rects, best.get_text(" ", strip=True), "grobid", best_score)


def _ask_grobid(pdf: Path, pub: Publication) -> ReferenceMatch | None:
    url = get_settings().grobid_url
    if not url:
        return None
    try:
        with pdf.open("rb") as f:
            r = httpx.post(f"{url}/api/processReferences", files={"input": f}, timeout=httpx.Timeout(120, connect=3),
                           data={"teiCoordinates": "biblStruct"})
        r.raise_for_status()
    except httpx.HTTPError as e:
        log.info("GROBID kullanılamıyor (%s)", type(e).__name__)  # opsiyonel servis kapalı olabilir
        return None
    return parse_grobid(r.text, pub)


# --------------------------------------------------------------------------- atıf PDF'i
@dataclass
class CitationPdf:
    reference_pdf: Path
    first_page_pdf: Path
    match: ReferenceMatch


def mark_reference_pages(pdf: Path, pub: Publication, out: Path, label: str = REFERENCE_LABEL) -> ReferenceMatch:
    """Atıf alan yayının geçtiği kaynakça sayfası(ları): girdinin tüm satırları sarı, üstte kırmızı açıklama."""
    src = ensure_text_layer(pdf)
    out.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(src) as doc:
        for page in doc:
            page.remove_rotation()  # bulunan koordinatlar kesilen sayfada da geçerli kalsın
        match = locate_reference(doc, pub) or _ask_grobid(src, pub)
        if match is None:
            raise ReferenceNotFoundError(
                f"Kaynakçada '{pub.title[:80]}' güvenle bulunamadı: sayfayı elle işaretleyin.")
        with pymupdf.open() as cut:
            for number, rects in sorted(match.rects.items()):
                cut.insert_pdf(doc, from_page=number, to_page=number)
                page = cut[-1]
                highlight_rects(page, rects)
                add_top_band(page, label)
            cut.save(out, garbage=4, deflate=True)
    return match


def process_citation(pdf: Path, pub: Publication, out_dir: Path, *, reference_label: str = REFERENCE_LABEL,
                     first_page_label: str = FIRST_PAGE_LABEL) -> CitationPdf:
    """Atıf yapan makalenin PDF'inden iki belge: işaretli kaynakça sayfası(ları) + ilk sayfa (yalnızca bu sayfalar)."""
    reference = out_dir / "01_kaynakca.pdf"
    match = mark_reference_pages(pdf, pub, reference, reference_label)
    first = mark_first_page(pdf, label=first_page_label, out=out_dir / "02_ilk_sayfa.pdf")
    return CitationPdf(reference, first.path, match)
