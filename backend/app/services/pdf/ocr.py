"""Taranmış (resim) PDF'lere metin katmanı ekleme (Sorumlu: Öğrenci 3).

Metni olan sayfalara dokunulmaz; yalnızca metinsiz sayfalar Tesseract (tur+eng) ile okunur. Harfleri anlamsız
kodlara eşlenmiş PDF'lerde (kopyalayınca bozuk çıkan metin) o sayfalar resme çevrilip yeniden okunur.
"""
import logging
import subprocess
from pathlib import Path

import pymupdf

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 40  # bundan az metni olan resimli sayfa taranmış sayılır (filigran / sayfa numarası metin değildir)
OCR_TIMEOUT_SECONDS = 600


class OcrError(RuntimeError):
    """OCR tamamlanamadı; PDF elle kontrol edilmeli."""


def _is_garbled(text: str) -> bool:
    """Metnin çoğu eşlenemeyen karakterse (U+FFFD, özel kullanım alanı, denetim karakteri) metin katmanı işe yaramaz."""
    chars = [c for c in text if not c.isspace()]
    bad = sum(1 for c in chars if c == "\ufffd" or "\ue000" <= c <= "\uf8ff" or ord(c) < 32)
    return len(chars) >= MIN_TEXT_CHARS and bad / len(chars) > 0.3


def pages_needing_ocr(pdf: Path) -> tuple[list[int], list[int]]:
    """(metinsiz sayfalar, bozuk metinli sayfalar) - 0 tabanlı. Tamamen boş sayfalar sayılmaz."""
    missing, garbled = [], []
    with pymupdf.open(pdf) as doc:
        for page in doc:
            text = page.get_text().strip()
            if _is_garbled(text):
                garbled.append(page.number)
            elif len(text) < MIN_TEXT_CHARS and (page.get_images() or len(page.get_drawings()) > 50):
                missing.append(page.number)
    return missing, garbled


def ensure_text_layer(pdf: Path) -> Path:
    """Metin katmanı eksikse ``<ad>_ocr.pdf`` üretip onu, eksik değilse ``pdf``'in kendisini döndürür."""
    missing, garbled = pages_needing_ocr(pdf)
    if not missing and not garbled:
        return pdf
    out = pdf.with_name(f"{pdf.stem}_ocr.pdf")
    if out.exists() and out.stat().st_mtime >= pdf.stat().st_mtime:
        return out  # aynı PDF birden fazla kanıtta kullanılır; OCR bir kez yapılır
    pages = sorted(missing + garbled)
    part, done = out.with_suffix(".in.pdf"), out.with_suffix(".part.pdf")
    try:
        with pymupdf.open(pdf) as doc:
            with pymupdf.open() as cut:
                for n in pages:
                    cut.insert_pdf(doc, from_page=n, to_page=n)
                cut.save(part)
            _run(part, done, pdf.name)
            with pymupdf.open(done) as ocr:
                for i, n in enumerate(pages):
                    doc.delete_page(n)
                    doc.insert_pdf(ocr, from_page=i, to_page=i, start_at=n)
            doc.save(out, garbage=4, deflate=True)
    finally:
        part.unlink(missing_ok=True)
        done.unlink(missing_ok=True)
    log.info("%s: %d sayfaya OCR uygulandı", pdf.name, len(pages))
    return out


def _run(src: Path, dst: Path, name: str) -> None:
    """Yalnızca OCR gereken sayfaları içeren PDF'i okur.

    ``--skip-text`` kullanılmaz: Debian'daki Ghostscript 10.0 metinli sayfaları bozduğu için ocrmypdf bu seçeneği
    reddeder. Metinli sayfalar zaten bu dosyada yer almaz.
    """
    cmd = ["ocrmypdf", "--language", "tur+eng", "--force-ocr", "--rotate-pages", "--output-type", "pdf",
           "--optimize", "0", "--quiet", str(src), str(dst)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=OCR_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise OcrError(f"{name}: OCR {OCR_TIMEOUT_SECONDS} saniyede bitmedi.") from None
    except FileNotFoundError:
        raise OcrError("ocrmypdf kurulu değil (backend imajını yeniden derleyin).") from None
    if r.returncode != 0 or not dst.exists():
        raise OcrError(f"{name}: OCR yapılamadı ({(r.stderr.strip().splitlines() or ['bilinmeyen hata'])[-1][:200]})")
