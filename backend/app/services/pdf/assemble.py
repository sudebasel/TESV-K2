"""Kanıt parçalarını tek PDF'te birleştirme (Sorumlu: Öğrenci 3).

Her makale / her atıf için TEK dosya üretilir. Sıra rules.py'deki evidence_plan 'order' alanıdır.
Dosya adı şablonu (record_path):
  /data/output/<scholar_id>/<yıl>/makaleler/01_<ilk-yazar>_<kısa-başlık>.pdf
  /data/output/<scholar_id>/<yıl>/atiflar/<atıf-alan-yayın-kısa>/01_<atıf-yapan-kısa>.pdf
Sonunda tümü bir ZIP'e konur (build_zip) ve arayüzden indirilir.
"""
import io
import re
import zipfile
from pathlib import Path

import img2pdf
import pymupdf
from PIL import Image
from unidecode import unidecode

from app.models.schemas import CitingWork, EvidenceItem, Publication

A4_WIDTH_PT = 595.28
MAX_PAGE_HEIGHT_PT = 14_000  # PDF sayfa sınırı 14.400 pt


class MissingEvidenceError(RuntimeError):
    """Kayıt için gereken belgelerden bazıları henüz üretilmedi."""

    def __init__(self, items: list[EvidenceItem]):
        super().__init__("Eksik belge: " + "; ".join(i.label for i in items))
        self.items = items


def png_to_pdf(png: Path, dst: Path) -> Path:
    """Görüntüyü kayıpsız olarak A4 genişliğinde bir sayfaya koyar (yükseklik görüntüye göre)."""
    with Image.open(png) as img:
        width, height = img.size
        if img.mode in ("RGBA", "LA", "P"):  # img2pdf saydam görüntü kabul etmez
            rgba = img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, "white")
            flat.paste(rgba, mask=rgba.getchannel("A"))
            buffer = io.BytesIO()
            flat.save(buffer, "PNG")
            data = buffer.getvalue()
        else:
            data = png.read_bytes()
    page_w, page_h = A4_WIDTH_PT, A4_WIDTH_PT * height / width
    if page_h > MAX_PAGE_HEIGHT_PT:
        page_w, page_h = page_w * MAX_PAGE_HEIGHT_PT / page_h, MAX_PAGE_HEIGHT_PT
    dst.write_bytes(img2pdf.convert(data, layout_fun=img2pdf.get_layout_fun((page_w, page_h))))
    return dst


def merge_pdfs(parts: list[Path], dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as out:
        for part in parts:
            with pymupdf.open(part) as doc:
                out.insert_pdf(doc)
        out.save(dst, garbage=4, deflate=True)
    return dst


# --------------------------------------------------------------------------- kayıt başına tek PDF
def build_record_pdf(items: list[EvidenceItem], dst: Path, *, allow_missing: bool = False) -> Path:
    """Bir makalenin / atıfın kanıtlarını ``order`` sırasıyla tek PDF yapar; PNG'ler sayfaya çevrilir.

    Dosyası olmayan belge varsa ``MissingEvidenceError``: kılavuza göre eksik dosya iade edilir. Kullanıcı eksikle
    devam etmek isterse ``allow_missing=True``.
    """
    ordered = sorted(items, key=lambda i: i.order)
    missing = [i for i in ordered if not i.file_path or not Path(i.file_path).is_file()]
    ready = [i for i in ordered if i not in missing]
    if (missing and not allow_missing) or not ready:
        raise MissingEvidenceError(missing)
    dst.parent.mkdir(parents=True, exist_ok=True)
    temporary, parts = [], []
    try:
        for n, item in enumerate(ready):
            path = Path(item.file_path)
            if path.suffix.lower() != ".pdf":
                temporary.append(dst.with_name(f".{dst.stem}_{n}.pdf"))
                path = png_to_pdf(path, temporary[-1])
            parts.append(path)
        return merge_pdfs(parts, dst)
    finally:
        for t in temporary:
            t.unlink(missing_ok=True)


# --------------------------------------------------------------------------- dosya adları
def slug(text: str | None, limit: int = 40) -> str:
    """'Rüzgâr Enerjisi: bir inceleme' -> 'Ruzgar-Enerjisi-bir-inceleme' (kelime ortasından kesilmez)"""
    clean = re.sub(r"[^A-Za-z0-9]+", "-", unidecode(text or "")).strip("-")
    if len(clean) > limit:
        clean = clean[:limit + 1].rsplit("-", 1)[0][:limit]
    return clean or "adsiz"


def _first_author(work: Publication) -> str:
    if not work.authors:
        return "yazar"
    author = work.authors[0].strip() or "yazar"
    parts = author.split()
    if "," in author:
        surname = author.split(",")[0]
    else:  # 'Rajaraman S' -> Rajaraman ; 'S Rajaraman' / 'Işıl Güngör' -> son kelime
        surname = parts[0] if len(parts) > 1 and len(parts[-1].strip(".")) <= 2 < len(parts[0]) else parts[-1]
    return slug(surname, 20)


def record_path(data_dir: Path, scholar_id: str, year: int, number: int, work: Publication,
                cited: Publication | None = None) -> Path:
    """Kayıt PDF'inin yolu. ``cited`` verilirse atıf klasörüne, verilmezse makaleler klasörüne."""
    base = output_dir(data_dir, scholar_id, year)
    if cited is None and isinstance(work, CitingWork):
        raise ValueError("Atıf kaydı için atıf alan yayın (cited) gerekli.")
    folder = base / "atiflar" / slug(cited.title) if cited else base / "makaleler"
    return folder / f"{number:02d}_{_first_author(work)}_{slug(work.title)}.pdf"


def output_dir(data_dir: Path, scholar_id: str, year: int) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", scholar_id) or "yazar"
    return data_dir / "output" / safe / str(year)


def build_zip(out_dir: Path) -> Path:
    """Klasördeki tüm kayıt PDF'lerini klasör yapısıyla ZIP'ler: ``<out_dir>/<klasör-adı>.zip``."""
    files = sorted(p for p in out_dir.rglob("*.pdf") if not p.name.startswith("."))
    if not files:
        raise FileNotFoundError(f"ZIP'lenecek PDF yok: {out_dir}")
    dst = out_dir / f"{out_dir.name}.zip"
    tmp = dst.with_name(dst.name + ".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(out_dir))
    tmp.replace(dst)
    return dst
