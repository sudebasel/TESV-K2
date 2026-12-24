"""PDF metnini konumlarıyla okuma: kelimeler, satırlar ve sütunlar (Sorumlu: Öğrenci 3).

Neden ``page.search_for`` yetmiyor: PDF'lerde üst simgeler ada yapışır ("Yang" + "a,b" -> "Yanga,b"), aksanlar ayrı
karakterdir ("G¨ursoy"), ligatürler (ﬁ) ve satır sonu tireleri aramayı bozar. Burada harfler tek tek okunur,
üst simgeler ayıklanır ve karşılaştırma yalın bir anahtarla (küçük harf, aksansız, yalnızca harf/rakam) yapılır.
"""
import re
from dataclasses import dataclass, field

import pymupdf
from unidecode import unidecode

SUPERSCRIPT_RATIO = 0.8  # satırın en büyük yazısının bu oranından küçük ve yukarıda duran harf üst simgedir
SEPARATORS = {"·", "•", "|", "&", ",", ";", "and", "ve", "AND", "VE"}  # yazar listesinde kişileri ayıran parçalar
DIACRITICS = "¨´`ˆ˜¸˘˙ˇ˝"  # LaTeX PDF'lerinde harften ayrı duran aksanlar


def text_key(text: str) -> str:
    """'G¨ursoy, O.–' -> 'gursoyo': boşluk, tire, aksan ve noktalamadan bağımsız karşılaştırma anahtarı."""
    text = "".join(c for c in text if c not in DIACRITICS)
    return re.sub(r"[^a-z0-9]", "", unidecode(text).lower())


@dataclass
class Token:
    """Bir kelime. ``ends_group``: ardından virgül / üst simge vb. geliyor (yazar listesinde kişi sınırı)."""

    text: str
    rect: pymupdf.Rect
    ends_group: bool = False

    @property
    def key(self) -> str:
        return text_key(self.text)


@dataclass
class Line:
    page: int
    rect: pymupdf.Rect
    tokens: list[Token] = field(default_factory=list)
    column: int = 0

    @property
    def text(self) -> str:
        return " ".join(t.text for t in self.tokens)


def _line_tokens(raw_line: dict) -> list[Token]:
    chars = [(c["c"], pymupdf.Rect(c["bbox"]), span["size"], c["origin"][1])
             for span in raw_line["spans"] for c in span["chars"]]
    visible = [c for c in chars if c[0].strip()]
    if not visible:
        return []
    size = max(c[2] for c in visible)
    baseline = max((c[3] for c in visible if c[2] >= size * 0.95), default=visible[0][3])
    tokens: list[Token] = []
    text, rect = "", None

    def flush(ends_group: bool = False) -> None:
        nonlocal text, rect
        if text in SEPARATORS and tokens:  # 'A. Yılmaz · B. Kaya', 'A. Yılmaz ve B. Kaya'
            tokens[-1].ends_group = True
        if text.strip():
            tokens.append(Token(text, rect, ends_group or text[-1] in ",;&·"))
        elif ends_group and tokens:
            tokens[-1].ends_group = True
        text, rect = "", None

    for c, box, c_size, origin_y in chars:
        if not c.strip():
            if text and text[-1] in DIACRITICS:
                continue  # 'G¨ ursoy': aksandan sonraki yapay boşluk
            flush()
            continue
        if c_size < size * SUPERSCRIPT_RATIO and origin_y < baseline - size * 0.12:
            flush(ends_group=True)  # kurum işareti / dipnot numarası
            continue
        if rect is not None and box.x0 - rect.x1 > c_size * 0.25:
            flush()  # boşluk karakteri olmadan ayrılmış kelimeler
        text += c
        rect = box if rect is None else rect | box
    flush()
    return tokens


def page_lines(page: pymupdf.Page) -> list[Line]:
    """Sayfanın yatay metin satırları, okuma sırasında (iki sütunlu düzende önce sol sütun)."""
    lines = []
    for block in page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for raw in block.get("lines", []):
            if abs(raw["dir"][1]) > 0.1:
                continue  # dikey yazı (ör. kenar filigranı)
            if tokens := _line_tokens(raw):
                rect = pymupdf.Rect(tokens[0].rect)
                for t in tokens[1:]:
                    rect |= t.rect
                lines.append(Line(page.number, rect, tokens))
    return _reading_order(lines, page.rect)


def _reading_order(lines: list[Line], area: pymupdf.Rect) -> list[Line]:
    mid = (area.x0 + area.x1) / 2
    split = _column_split(lines, mid, area.width)
    if split is not None:
        for ln in lines:
            ln.column = 1 if ln.rect.x0 >= split else 0
    merged: list[Line] = []
    for ln in sorted(lines, key=lambda ln: (ln.column, round(ln.rect.y1, 0), ln.rect.x0)):
        prev = merged[-1] if merged else None
        # Aynı hizadaki parçalar tek satırdır: "[23]" ile girdinin metni, iki yana yaslı kelimeler
        if prev and prev.column == ln.column:
            overlap = min(prev.rect.y1, ln.rect.y1) - max(prev.rect.y0, ln.rect.y0)
            if overlap > 0.6 * min(prev.rect.height, ln.rect.height):
                prev.tokens = sorted(prev.tokens + ln.tokens, key=lambda t: t.rect.x0)
                prev.rect |= ln.rect
                continue
        merged.append(ln)
    return merged


def _column_split(lines: list[Line], mid: float, width: float) -> float | None:
    """İki sütunlu sayfada sütun sınırı (aradaki boşluğun ortası); tek sütunluysa None."""
    body = [ln for ln in lines if len(ln.text) > 15]
    right = [ln for ln in body if ln.rect.x0 > mid - width * 0.06]
    left = [ln for ln in body if ln.rect.x1 < mid + width * 0.04]
    if min(len(left), len(right)) < 4 or len(left) + len(right) < 0.6 * len(body):
        return None
    # Sağ sütunun kendisi değil boşluğun ortası: başlıklar gövdeden birkaç punto solda başlayabilir (IEEE)
    start, end = min(ln.rect.x0 for ln in right), max(ln.rect.x1 for ln in left)
    return (start + end) / 2 if end < start else start - 2


def union(rects: list[pymupdf.Rect]) -> pymupdf.Rect:
    out = pymupdf.Rect(rects[0])
    for r in rects[1:]:
        out |= r
    return out
