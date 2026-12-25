"""Mock modda belge üretimi (Sorumlu: Öğrenci 4): internet ve giriş gerekmeden tüm akış denenir.

Kurgusal bir makale PDF'i çizilir; işaretleme, etiketleme, birleştirme ve ZIP GERÇEK kodla yapılır. Ekran görüntüleri
üzerinde "ÖRNEK VERİ" yazan çizimlerdir; gerçek başvuruda kullanılamaz.
fixtures/mock_data.json "simulate" bölümü, kullanıcının tamamlayacağı durumları (PDF yok, yönlendirmeli adım) taklit eder.
"""
import json
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from app.models.schemas import EvidenceItem, Publication
from app.pipeline.evidence import Sources
from app.services.dbsession.common import GuidedStepRequired
from app.services.evidence.screenshot import FONT_PATH, stamp_header
from app.services.pdf.fetch import PdfUnavailableError

SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BANNER = "ÖRNEK VERİ - GERÇEK BELGE DEĞİLDİR"
SIMULATE: dict[str, str] = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "mock_data.json").read_text("utf-8")).get("simulate", {})


def draw_article(work: Publication, cited: Publication | None, dst: Path) -> Path:
    """İki sayfalık kurgusal makale: künye + yazarlar, kaynakça (varsa atıf alan yayınla)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    venue = (work.journal.title if work.journal else work.venue) or "Örnek Kaynak"
    imprint = f"{venue}, {work.volume or '1'}({work.issue or '1'}): {work.pages or '1-10'}, {work.year}"
    with pymupdf.open() as doc:
        def write(page, y, text, size, font="r"):
            page.insert_textbox(pymupdf.Rect(60, y, 535, y + size * 4), text, fontsize=size, fontname=font,
                                fontfile=FONT_PATH if font == "b" else SANS)

        page = doc.new_page()
        write(page, 40, imprint, 9)
        write(page, 90, work.title, 15, "b")
        write(page, 150, ", ".join(work.authors), 11)
        write(page, 200, "Özet", 10, "b")
        for i in range(8):
            write(page, 220 + 28 * i, f"{BANNER}. Bu metin yalnızca uygulamayı denemek için üretilmiştir.", 9)
        page = doc.new_page()
        write(page, 40, imprint, 8)
        write(page, 80, "Kaynaklar", 12, "b")
        entries = ["Kurgusal, A. (2018). Hayali sistemlerin incelenmesi. Örnek Dergi, 4(1), 11-25.",
                   "Uydurma, B. (2020). Var olmayan bir yöntem üzerine notlar. Örnek Dergi, 6(2), 40-52."]
        if cited:
            names = ", ".join(cited.authors)
            source = (cited.journal.title if cited.journal else cited.venue) or "Örnek Kongre Kitabı"
            entries.insert(1, f"{names} ({cited.year}). {cited.title}. {source}, {cited.volume or 1}, {cited.pages or '1-10'}.")
        for i, entry in enumerate(entries):
            write(page, 110 + 45 * i, f"[{i + 1}] {entry}", 9)
        doc.subset_fonts()
        doc.save(dst, garbage=4, deflate=True)
    return dst


def draw_screen(out: Path, label: str, lines: list[str], marked: str) -> Path:
    """Web sayfası yerine geçen, üzerinde ÖRNEK VERİ yazan görüntü; şerit gerçek damgalama koduyla eklenir."""
    out.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1200, 180 + 44 * (len(lines) + 1)), "white")
    draw = ImageDraw.Draw(img)
    bold, text = ImageFont.truetype(FONT_PATH, 26), ImageFont.truetype(SANS, 22)
    draw.text((40, 30), BANNER, fill=(150, 150, 150), font=bold)
    y = 100
    for line in [*lines, marked]:
        if line == marked:
            draw.rectangle((36, y - 4, 48 + text.getlength(line), y + 32), fill=(255, 212, 0))
        draw.text((42, y), line, fill=(30, 30, 30), font=text)
        y += 44
    img.save(out)
    stamp_header(out, "https://example.org/ornek-ekran", label)
    return out


class MockSources(Sources):
    def pdf(self, work: Publication, cited: Publication | None = None) -> Path:
        """Kurgusal PDF'in kaynakçasında tek atıf vardır: aynı makale başka yayına da atıf yapıyorsa ayrı çizilir."""
        name = f"{work.id}_{cited.id if cited else 'kendi'}.pdf"
        dst = self.work_dir / "pdf" / name
        if SIMULATE.get(work.id) == "pdf_unavailable":
            raise PdfUnavailableError(None, ["örnek senaryo: abonelik gerektiren makale"])
        return draw_article(work, None if SIMULATE.get(work.id) == "reference_missing" else cited, dst)

    def _screen(self, item: EvidenceItem, out_dir: Path, lines: list[str], marked: str) -> Path:
        path = draw_screen(out_dir / f"{item.order:02d}_{item.kind.value}.png", item.label, lines, marked)
        item.file_path, item.done = str(path), True
        return path

    def index(self, item: EvidenceItem, out_dir: Path, work: Publication, year: int) -> Path:
        journal = work.journal
        return self._screen(item, out_dir, [journal.title if journal else "-", f"ISSN: {journal.issn if journal else '-'}"],
                            (item.highlight_terms or ["Dizin"])[0])

    def report(self, item: EvidenceItem, out_dir: Path, cited: Publication, applicant: str, year: int) -> Path:
        return self._screen(item, out_dir, [cited.title], f"PUBYEAR IS {year}")

    def site(self, item: EvidenceItem, out_dir: Path, work: Publication, year: int) -> Path:
        if SIMULATE.get(work.id) == "guided":
            raise GuidedStepRequired("dergipark", [
                "Örnek senaryo: derginin yayın kurulu sayfası otomatik bulunamadı",
                "Gömülü tarayıcıda derginin 'Editorial Board' sayfasını açın",
                "Ardından 'Bu ekranı kanıt olarak kaydet'e basın"], "https://example.org/")
        journal = work.journal
        founded = f"Founded: {journal.founded_year}" if journal and journal.founded_year else "Editorial Board"
        return self._screen(item, out_dir, [journal.title if journal else work.title], founded)
