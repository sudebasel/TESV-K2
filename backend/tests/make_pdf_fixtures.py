"""Kurgusal test PDF'lerini üretir (kişiler, dergi ve yayınlar gerçek değildir).

Çalıştırma: docker compose exec backend python tests/make_pdf_fixtures.py
  dergipark_kurgusal.pdf : Türkçe dergi düzeni - tek sütun, "Kaynaklar", APA, asılı girinti, 2 sayfa
  taranmis_kurgusal.pdf  : aynı belgenin taranmış (metin katmanı olmayan) hâli
"""
from pathlib import Path

import pymupdf

OUT = Path(__file__).parent / "fixtures" / "pdf"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

REFERENCES = [
    ["Aydın, S., & Çelik, B. (2018). Kırsal konutlarda ısı yalıtımının enerji tüketimine",
     "etkisi. Kurgusal Mühendislik Dergisi, 4(1), 11-25."],
    ["Yılmaz, A., Şahin, İ., & Öztürk, G. (2020). Güneş enerjisi destekli ısı pompala-",
     "rında çevre koşullarının sistem performansına etkisinin deneysel olarak ince-",
     "lenmesi. Örnek Enerji Dergisi, 12(3), 145-160."],
    ["Yılmaz, A. (2019). Güneş enerjisi destekli kurutma sistemleri. Örnek Enerji",
     "Dergisi, 11(2), 77-90."],
    ["Zengin, U. (2021). Toprak kaynaklı sistemlerde kış işletmesi. Kurgusal Mühendislik",
     "Dergisi, 7(2), 201-214."],
]


def build(dst: Path) -> None:
    doc = pymupdf.open()

    def write(page, x, y, text, size=10.0, font=SANS):
        name = "b" if font == BOLD else "r"
        page.insert_text((x, y), text, fontsize=size, fontname=name, fontfile=font)
        return x + pymupdf.Font(fontfile=font).text_length(text, size)

    page = doc.new_page()
    write(page, 60, 50, "Örnek Fen Bilimleri Dergisi, 11(2): 998-1013, 2026", 9)
    write(page, 60, 64, "Geliş tarihi / Received: 03-01-2025     Kabul tarihi / Accepted: 22-02-2025", 8)
    write(page, 60, 78, "DOI: 10.99999/ornek.2026.852919", 8)
    write(page, 60, 110, "Rüzgâr ve Güneş Kaynaklı Isıtma Sistemlerinin Karşılaştırılması", 14, BOLD)
    x = 60.0
    for name, mark in (("Ayşe YILMAZ", "1"), ("Ahmet Can YILMAZ", "2,*"), ("Işıl GÜNGÖR", "1")):
        x = write(page, x, 140, name, 11, BOLD)
        x = write(page, x, 135, mark, 6, BOLD)
        x = write(page, x, 140, ",  ", 11, BOLD)
    write(page, 60, 160, "1 Hayali Üniversitesi, Mühendislik Fakültesi    2 Örnek Üniversitesi, Fen Fakültesi", 8)
    write(page, 60, 190, "ÖZET", 10, BOLD)
    body = "Bu metin yalnızca test içindir; 2026 yılına ait hiçbir gerçek çalışmayı anlatmaz."
    for i in range(30):
        write(page, 60, 206 + i * 14, body, 9)

    page = doc.new_page()
    write(page, 60, 40, "Ayşe YILMAZ ve ark.                         11(2): 998-1013, 2026", 8)
    for i in range(8):
        write(page, 60, 70 + i * 14, body, 9)
    write(page, 60, 210, "KAYNAKLAR", 11, BOLD)
    y = 230
    for entry in REFERENCES:
        for i, line in enumerate(entry):
            write(page, 60 if i == 0 else 85, y, line, 9)
            y += 13
    write(page, 290, 815, "1013", 8)
    doc.subset_fonts()
    doc.save(dst, garbage=4, deflate=True)


def scan(src: Path, dst: Path) -> None:
    with pymupdf.open(src) as doc, pymupdf.open() as out:
        for page in doc:
            image = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY).tobytes("jpeg", jpg_quality=60)
            out.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, stream=image)
        out.save(dst, garbage=4, deflate=True)


if __name__ == "__main__":
    build(OUT / "dergipark_kurgusal.pdf")
    scan(OUT / "dergipark_kurgusal.pdf", OUT / "taranmis_kurgusal.pdf")
