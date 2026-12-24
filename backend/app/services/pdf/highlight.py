"""PDF üzerinde metin bulma, sarı işaretleme ve kırmızı açıklama yazma (Sorumlu: Öğrenci 3).

  * process_first_page(): makalenin ilk sayfası - yayın yılı ve hocanın adı işaretli (kılavuz s.4, s.6)
  * find_reference_entry(): kaynakçada atıf alan yayın -> references.py
  * Metin katmanı olmayan PDF'ler -> ocr.py
Kırmızı ana açıklama sayfanın üstüne eklenen boş şeride yazılır; makalenin metnini kapatmaz.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from app.core.names import normalize_name
from app.services.pdf.ocr import ensure_text_layer
from app.services.pdf.text import Line, Token, page_lines, text_key, union

YELLOW = (1.0, 0.83, 0.0)
RED = (0.86, 0.0, 0.0)
FONT_FILE = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
LABEL_SIZE = 12
NOTE_SIZE = 9

DATE_NOTE = "tarihin işaretlenmesi"
AUTHOR_NOTE = "ilgili yazarın işaretlenmesi"

# Yayıncının/arşivin makalenin önüne eklediği kapak sayfaları: "ilk sayfa" bunların arkasındadır
COVER_RE = re.compile(r"to cite this (article|version)|full terms & conditions of access|researchgate\.net/publication|"
                      r"jstor is a not-for-profit|see discussions, stats, and author profiles|"
                      r"elsevier has created a covid-19 resource cent", re.I)
ABSTRACT_RE = re.compile(r"^\W*(a\s*b\s*s\s*t\s*r\s*a\s*c\s*t|summary|ö\s*z(\s*e\s*t)?|özet)\b", re.I)
HISTORY_RE = re.compile(r"received|revised|accepted|geliş|kabul|düzeltme|başvuru|submitted", re.I)
PUBLISHED_RE = re.compile(r"publi(shed|cation)|yayım|yayın tarihi|available online|basım", re.I)
CITE_AS_RE = re.compile(r"\b(cite|citation|citing|atıf|alıntı)\b", re.I)


# --------------------------------------------------------------------------- temel çizim
def highlight_rects(page: pymupdf.Page, rects: list[pymupdf.Rect]) -> int:
    for rect in rects:
        annot = page.add_highlight_annot(rect)
        annot.set_colors(stroke=YELLOW)
        annot.update()
    return len(rects)


def highlight_on_page(page: pymupdf.Page, terms: list[str]) -> int:
    """Sayfada terimleri bulur ve highlight annotation ekler. Bulunan alan sayısını döndürür."""
    found = 0
    for term in terms:
        if not term:
            continue
        for quad in page.search_for(term, quads=True):
            annot = page.add_highlight_annot(quad)
            annot.set_colors(stroke=YELLOW)
            annot.update()
            found += 1
    return found


def add_label(page: pymupdf.Page, text: str, y: float = 18) -> None:
    """Sayfanın üstüne kılavuzdaki gibi kırmızı açıklama yazar (Türkçe karakter destekli)."""
    rect = pymupdf.Rect(36, y - 14, page.rect.width - 36, y + 20)
    page.insert_textbox(
        rect,
        text,
        fontsize=12,
        fontname="dejavu",
        fontfile=FONT_FILE,
        color=RED,
        align=pymupdf.TEXT_ALIGN_CENTER,
    )


def _wrap(text: str, font: pymupdf.Font, size: float, width: float) -> list[str]:
    lines = [""]
    for word in text.split():
        trial = f"{lines[-1]} {word}".strip()
        if lines[-1] and font.text_length(trial, size) > width:
            lines.append(word)
        else:
            lines[-1] = trial
    return lines


def add_top_band(page: pymupdf.Page, label: str) -> None:
    """Sayfayı yukarı doğru uzatıp boş şeride kırmızı açıklamayı yazar.

    Koordinatlar kaydığı için metin aramadan ve işaretlemeden ÖNCE çağrılmalıdır.
    """
    page.remove_rotation()
    font = pymupdf.Font(fontfile=FONT_FILE)
    lines = _wrap(label, font, LABEL_SIZE, page.rect.width - 48)
    height = 14 + len(lines) * (LABEL_SIZE + 4)
    crop = page.cropbox  # kırpılmış sayfada görünen alan esas alınır
    media = page.mediabox
    # PDF koordinatında y yukarı doğrudur; cropbox ise sayfanın üstünden ölçülür
    visible = pymupdf.Rect(crop.x0, media.y1 - crop.y1, crop.x1, media.y1 - crop.y0)
    page.set_mediabox(pymupdf.Rect(visible.x0, visible.y0, visible.x1, visible.y1 + height))
    page.wrap_contents()  # sayfanın kendi dönüşümleri eklenen yazıyı kaydırmasın
    _paint_band(page, height)
    for i, line in enumerate(lines):
        x = (page.rect.width - font.text_length(line, LABEL_SIZE)) / 2
        page.insert_text((x, 8 + (i + 1) * (LABEL_SIZE + 3)), line, fontsize=LABEL_SIZE, fontname="dejavu",
                         fontfile=FONT_FILE, color=RED)


def _paint_band(page: pymupdf.Page, height: float) -> None:
    """Kırpma dışında kalan baskı işaretleri şeritte görünmesin."""
    page.draw_rect(pymupdf.Rect(0, 0, page.rect.width, height), color=None, fill=(1, 1, 1))


def add_note_near(page: pymupdf.Page, target: pymupdf.Rect, text: str) -> pymupdf.Rect:
    """İşaretin yanına küçük kırmızı açıklama yazar; metnin üstüne binmeyen ilk konumu seçer (sağ, üst, alt, sol)."""
    font = pymupdf.Font(fontfile=FONT_FILE)
    w, h = font.text_length(text, NOTE_SIZE) + 2, NOTE_SIZE + 3
    page_w, page_h = page.rect.width, page.rect.height
    busy = [pymupdf.Rect(word[:4]) for word in page.get_text("words")]
    busy += [pymupdf.Rect(i["bbox"]) for i in page.get_image_info() if pymupdf.Rect(i["bbox"]).get_area() <
             0.5 * page.rect.get_area()]
    cy = (target.y0 + target.y1) / 2

    def at(x: float, y: float) -> pymupdf.Rect:
        x = min(max(x, 4), page_w - w - 4)
        return pymupdf.Rect(x, y, x + w, y + h)

    rows = [cy - h / 2] + [y for step in range(1, 25) for y in (target.y0 - h - 3 * step, target.y1 + 3 * step)]
    columns = [target.x1 + gap for gap in (6, 40, 90, 160, 240)] + [target.x0, target.x0 - w - 6, page_w - w - 4]
    spots = [at(x, y) for y in rows for x in columns]
    spots = [s for s in spots if s.y0 >= 0 and s.y1 <= page_h and not s.intersects(target)] or [at(target.x1 + 6, cy)]

    def distance(spot: pymupdf.Rect) -> float:
        dx = max(spot.x0 - target.x1, target.x0 - spot.x1, 0)
        dy = max(spot.y0 - target.y1, target.y0 - spot.y1, 0)
        return dx + 2 * dy  # aynı satırda kalmak, üst/alt satıra geçmekten iyidir

    spots.sort(key=distance)

    def overlap(spot: pymupdf.Rect) -> float:
        return sum((spot & b).get_area() for b in busy if spot.intersects(b))

    best = next((s for s in spots if overlap(s) == 0), None) or min(spots, key=overlap)
    page.insert_text((best.x0 + 1, best.y1 - 3), text, fontsize=NOTE_SIZE, fontname="dejavu", fontfile=FONT_FILE,
                     color=RED)
    page.draw_line((best.x0 + 1, best.y1 - 1), (best.x1 - 1, best.y1 - 1), color=RED, width=0.7)
    return best


def extract_pages(src: Path, page_numbers: list[int], dst: Path) -> Path:
    """Sadece ilgili sayfaları yeni PDF'e kopyalar (kılavuz: 'belgelerin sadece ilgili bölümleri')."""
    with pymupdf.open(src) as doc, pymupdf.open() as out:
        for n in page_numbers:
            out.insert_pdf(doc, from_page=n, to_page=n)
        out.save(dst, garbage=4, deflate=True)
    return dst


# --------------------------------------------------------------------------- yayın yılı
YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
NOT_A_DATE_RE = re.compile(r"10\.\d{4,}|://|www\.|@")  # DOI / web adresi içindeki rakamlar
MIN_CONFLICT_SCORE = 5.0


@dataclass
class YearHit:
    year: int
    rect: pymupdf.Rect
    score: float
    only_history: bool  # yalnızca geliş/kabul tarihi


def _last_event(before: str) -> str | None:
    """'Received ..., accepted ..., date of publication <yıl>' satırında yıldan önceki EN SON olay."""
    published = max((m.start() for m in PUBLISHED_RE.finditer(before)), default=-1)
    history = max((m.start() for m in HISTORY_RE.finditer(before)), default=-1)
    return None if published == history else "published" if published > history else "history"


def _year_score(line: Line, event: str | None, height: float, abstract_y: float) -> float:
    """Yılın geçtiği satır, yayın yılını ne kadar iyi gösteriyor? (künye satırı en iyisi)"""
    text, y = line.text, line.rect.y0
    top, bottom = y < min(abstract_y, height * 0.45), y > height * 0.88
    score = 3.0 if y < height * 0.18 else 1.5 if top else 1.0 if bottom else -2.0
    score += {"published": 3.0, "history": -3.0, None: 0.0}[event]
    # Künye: "Cilt(Sayı): sayfa", "Vol. 8, No. 1", "778 (2022) 146362"
    if re.search(r"\b(vol(ume)?|cilt|issue|sayı|no)\b\.?|\d+\s*\(\d+\)|\d+\s*[:,]\s*\d+|\(\d{4}\)\s*\d+", text, re.I):
        score += 2
    if re.search(r"©|\(c\)|copyright", text, re.I):
        score += 0.5
    if len(text) > 130 and event is None:
        score -= 1.5  # paragraf
    return score


def find_years(lines: list[Line], height: float) -> list[YearHit]:
    """İlk sayfadaki yıllar, yayın yılı olma olasılığına göre sıralı."""
    abstract_y = next((ln.rect.y0 for ln in lines if ABSTRACT_RE.match(ln.text)), height)
    hits = []
    for line in lines:
        for i, token in enumerate(line.tokens):
            if NOT_A_DATE_RE.search(token.text):
                continue
            for m in YEAR_RE.finditer(token.text):
                event = _last_event(" ".join(t.text for t in line.tokens[:i]))
                hits.append(YearHit(int(m.group(1)), token.rect, _year_score(line, event, height, abstract_y),
                                    event == "history"))
    return sorted(hits, key=lambda h: -h.score)


# --------------------------------------------------------------------------- yazar adı
def _name_tokens(lines: list[Line]) -> list[tuple[str, Token, Line]]:
    """(sade kelime, ait olduğu Token, satır): 'A.C.' -> a, c ; 'Mehmet-Ali' -> mehmet, ali"""
    out = []
    for line in lines:
        for token in line.tokens:
            for part in re.split(r"[.\-‐‑–,;/()]+", token.text):
                if key := re.sub(r"[^a-z]", "", text_key(part)):
                    out.append((key, token, line))
    return out


def _part_matches(on_page: str, wanted: str) -> bool:
    return on_page == wanted or (len(on_page) == 1 and on_page == wanted[0])


def _match_at(words: list[tuple[str, Token, Line]], i: int, given: list[str], last: str) -> tuple[int, float] | None:
    """i. kelimeden başlayan ad eşleşmesi: (bitiş, puan). Hem 'Ad Soyad' hem 'Soyad, Ad' sırası denenir."""

    def same_group(a: int, b: int) -> bool:
        """a..b arasında kişi sınırı (virgül, üst simge) yok; satır atlaması en fazla bir satır."""
        return all(not words[k][1].ends_group or words[k][1] is words[k + 1][1] for k in range(a, b)) \
            and words[b][2].rect.y0 - words[a][2].rect.y0 < 2.5 * words[a][2].rect.height

    # Ad Soyad: ilk ad (ya da baş harfi) + en fazla 3 ara ad + soyad
    if _part_matches(words[i][0], given[0]):
        for j in range(i + 1, min(i + 5, len(words))):
            if words[j][0] == last and same_group(i, j):
                middle = [w[0] for w in words[i + 1:j]]
                expected = given[1:]
                known = sum(any(_part_matches(m, g) for g in expected) for m in middle)
                extra = len(middle) - known
                if extra > (0 if expected else 1):
                    break  # araya başka bir ad girmiş: başka bir kişi
                return j + 1, 10 + 4 * (words[i][0] == given[0]) + 2 * known - 2 * extra
    # Soyad Ad / Soyad, A.
    if words[i][0] == last and i + 1 < len(words) and _part_matches(words[i + 1][0], given[0]):
        j = i + 1
        while j + 1 < len(words) and j - i < len(given) and _part_matches(words[j + 1][0], given[j - i]) \
                and not words[j][1].ends_group:
            j += 1
        return j + 1, 7 + 4 * (words[i + 1][0] == given[0])
    return None


def find_author(lines: list[Line], author_name: str, height: float) -> list[pymupdf.Rect]:
    """Yazar bloğunda hocanın adı (iki satıra bölünmüşse iki dikdörtgen). Aynı soyadlı başka kişi eşleşmez."""
    parts = [p for p in re.split(r"[\s\-]+", normalize_name(author_name)) if p]
    if len(parts) < 2:
        return []
    given, last = parts[:-1], parts[-1]
    words = _name_tokens(lines)
    abstract_y = next((ln.rect.y0 for ln in lines if ABSTRACT_RE.match(ln.text)), height * 0.6)
    best, best_score = None, 0.0
    for i in range(len(words)):
        if not (hit := _match_at(words, i, given, last)):
            continue
        end, score = hit
        line = words[i][2]
        score += 6 if line.rect.y0 < abstract_y else 0
        if CITE_AS_RE.search(line.text) or "@" in line.text:
            score -= 5  # "To cite: Gürsoy O, ..." satırı yazar bloğu değildir
        score += min(line.rect.height, 20) / 20  # eşitlikte büyük yazılan ad (sayfa üstü kısa künye değil)
        if score > best_score:
            best, best_score = words[i:end], score
    if not best:
        return []
    by_line: dict[int, list[pymupdf.Rect]] = {}
    for _, token, line in best:
        by_line.setdefault(id(line), []).append(token.rect)
    return [union(rects) for rects in by_line.values()]


# --------------------------------------------------------------------------- ilk sayfa
@dataclass
class FirstPageResult:
    path: Path
    page_number: int  # kaynak PDF'teki sayfa (0 tabanlı); kapak sayfası atlanmışsa > 0
    year_found: bool = False
    author_found: bool = False
    notes: list[str] = field(default_factory=list)  # kullanıcıya gösterilecek "kontrol edin" notları


def article_first_page(doc: pymupdf.Document) -> int:
    """Yayıncının eklediği kapak sayfalarından sonraki gerçek ilk sayfa."""
    for n in range(min(3, doc.page_count - 1)):
        text = doc[n].get_text()
        if not (COVER_RE.search(text) and not re.search(r"^\W*(abstract|öz|özet|introduction)\W*$", text, re.I | re.M)):
            return n
    return min(3, doc.page_count - 1)


def mark_first_page(pdf: Path, year: int | None = None, author_name: str | None = None, *,
                    label: str | None = None, out: Path | None = None) -> FirstPageResult:
    """İlk sayfayı ayırır; verildiyse yayın yılını ve hocanın adını işaretler, yanlarına kılavuz notunu yazar.

    ``label`` sayfanın üstündeki açıklamadır (``EvidenceItem.label``). Bulunamayan bilgi hata değildir: ``notes``
    içinde bildirilir, çünkü bazı dergiler ilk sayfaya yıl basmaz.
    """
    src = ensure_text_layer(pdf)
    out = out or pdf.with_name(f"{pdf.stem}_ilk_sayfa.pdf")
    out.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(src) as doc, pymupdf.open() as single:
        number = article_first_page(doc)
        single.insert_pdf(doc, from_page=number, to_page=number)
        page = single[0]
        result = FirstPageResult(out, number)
        if label:
            add_top_band(page, label)
        lines = page_lines(page)
        if year:
            years = find_years(lines, page.rect.height)
            if hit := next((h for h in years if h.year == year), None):
                highlight_rects(page, [hit.rect])
                add_note_near(page, hit.rect, DATE_NOTE)
                result.year_found = True
                if hit.only_history:
                    result.notes.append(f"{year} yalnızca geliş/kabul tarihinde görünüyor: yayın yılını kontrol edin.")
                if years[0].year != year and years[0].score >= max(MIN_CONFLICT_SCORE, hit.score + 1.5):
                    result.notes.append(f"Künyede {years[0].year} yazıyor, beklenen yıl {year}: basım yılını kontrol edin.")
            else:
                result.notes.append(f"İlk sayfada {year} yılı bulunamadı: tarihi elle işaretleyin.")
        if author_name:
            if rects := find_author(lines, author_name, page.rect.height):
                highlight_rects(page, rects)
                add_note_near(page, rects[0], AUTHOR_NOTE)
                result.author_found = True
            else:
                result.notes.append(f"İlk sayfada '{author_name}' adı bulunamadı: yazarı elle işaretleyin.")
        single.save(out, garbage=4, deflate=True)
    return result


def process_first_page(pdf: Path, year: int | None, author_name: str | None, *, label: str | None = None,
                       out: Path | None = None) -> Path:
    """Makalenin ilk sayfası: yıl + yazar işaretli tek sayfalık PDF (ayrıntılı sonuç: ``mark_first_page``)."""
    return mark_first_page(pdf, year, author_name, label=label, out=out).path


def find_reference_entry(doc: pymupdf.Document, cited_title: str) -> tuple[int, list] | None:
    """Kaynakçada atıf alan yayının geçtiği (sayfa_no, [Rect...]) bilgisini döndürür (ayrıntı: references.py)."""
    from app.services.pdf import references

    return references.find_reference_entry(doc, cited_title)
