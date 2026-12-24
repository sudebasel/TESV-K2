"""Yönlendirmeli (elle tamamlanan) WoS / Scopus kanıt görüntüsünün OCR ile doğrulanması.

Kullanıcı otomatik adımı gömülü tarayıcıda elle tamamlayıp ``POST /api/db-session/{db}/capture``
ile ekran görüntüsünü kaydettiğinde, görüntüde kılavuzun zorunlu filtre ifadelerinin gerçekten
görünüp görünmediği bu modülle kontrol edilir (kılavuz s.10-13).

Doğrulama ``app.core.rules.database_citation_checklist`` listesini kullanır; böylece kılavuz kuralı
tek yerde kalır. OCR metni küçük/büyük harf, Türkçe karakter, satır sonu ve noktalama farklarından
bağımsız karşılaştırılır: OCR çoğu zaman "NOT AU-ID" ifadesini "NOT AU - ID" ya da satırlara bölerek
okuyabilir. Bu yüzden karşılaştırma "yalnızca harf/rakam" biçimine indirgenmiş metin üzerinden yapılır.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pytesseract
from PIL import Image

from app.core.rules import database_citation_checklist

OCR_LANG = "tur+eng"
OCR_TOP_PX = 3_000  # URL damgası, filtre satırı ve sorgu sayfanın başındadır; uzun listenin tamamını okumak gereksiz
OCR_SCALE = 2  # tesseract küçük arayüz yazılarını büyütülmüş görüntüde belirgin biçimde daha iyi okur


@dataclass
class ValidationResult:
    database: str
    data_year: int
    author_surname: str
    ok: bool
    found: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    text: str = ""

    def summary(self) -> str:
        if self.ok:
            return f"{self.database.upper()} kanıt görüntüsü doğrulandı ({len(self.found)} ifade)."
        return (f"{self.database.upper()} kanıt görüntüsünde {len(self.missing)} ifade bulunamadı: "
                + ", ".join(self.missing))


def _fold(text: str) -> str:
    """Türkçe karakter ve büyük/küçük harf farkını kaldırır."""
    text = text.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _compact(text: str) -> str:
    """Yalnızca harf ve rakamları bırakır (OCR boşluk/noktalama farklarını yok sayar)."""
    return re.sub(r"[^a-z0-9]", "", _fold(text))


def _contains(text: str, compact: str, phrase: str) -> bool:
    if _compact(phrase) == "exclude":
        # Scopus'un "Exclude" DÜĞMESİ filtre uygulanmadan da ekrandadır; yalnızca sorgudaki EXCLUDE ( ... ) kanıttır
        return re.search(r"exclude\s*[(\[{]", _fold(text)) is not None
    return _compact(phrase) in compact


def ocr_text(png_path: Path, lang: str = OCR_LANG) -> str:
    """Görüntüdeki metni OCR ile okur; Türkçe dil paketi yoksa İngilizceye düşer."""
    with Image.open(png_path) as original:
        img = original.convert("L").crop((0, 0, original.width, min(original.height, OCR_TOP_PX)))
        img = img.resize((img.width * OCR_SCALE, img.height * OCR_SCALE), Image.Resampling.LANCZOS)
        try:
            return pytesseract.image_to_string(img, lang=lang)
        except pytesseract.TesseractError:
            return pytesseract.image_to_string(img, lang="eng")


def validate_checklist(
    text: str, database: str, data_year: int, author_surname: str
) -> ValidationResult:
    """OCR metninde kılavuzun zorunlu ifadelerini arar.

    ``database_citation_checklist`` öğeleri ``|`` ile ayrılmış alternatifler içerebilir
    (ör. otomatik sorgu ya da elle uygulanan filtre). Her öğe için alternatiflerden biri
    yeterlidir.
    """
    checklist = database_citation_checklist(database, data_year, author_surname)
    compact = _compact(text)
    found, missing = [], []
    for item in checklist:
        alternatives = [a for a in item.split("|") if a.strip()]
        if any(_contains(text, compact, alt) for alt in alternatives):
            found.append(item)
        else:
            missing.append(item)
    return ValidationResult(
        database=database,
        data_year=data_year,
        author_surname=author_surname,
        ok=not missing,
        found=found,
        missing=missing,
        text=text,
    )


def validate_citation_report(
    png_path: Path, database: str, data_year: int, author_surname: str
) -> ValidationResult:
    """Kaydedilmiş atıf listesi ekran görüntüsünü OCR ile okuyup kılavuz ifadelerini doğrular."""
    return validate_checklist(ocr_text(png_path), database, data_year, author_surname)
