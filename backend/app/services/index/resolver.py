"""Derginin tarandığı dizinlerin tespiti ve kanıt üretimi (Sorumlu: Öğrenci 2).

Girdi: JournalInfo (ad, ISSN, eISSN). Çıktı: JournalInfo.indexes + index_evidence_urls (+ founded_year).
WoS / Scopus girişi yapıldıktan SONRA çalışır (kılavuz akışı: giriş -> dizin taraması -> kanıt).

Kaynaklar (journal_evidence.collector birleştirir):
  1. WoS Master Journal List (SCIE/SSCI/AHCI/ESCI) - kılavuz s.5, s.17
  2. Scopus "Source details" (kapsam yılları)      - kılavuz s.13
  3. TR Dizin (ULAKBİM)                            - kılavuz s.20
  4. DergiPark / dergi sitesi (diğer uluslararası)

Önbellek (Redis, 30 gün): dizin sonucu dergi + VERİ YILINA göre tutulur, çünkü Scopus / TR Dizin kararı yıla
bağlıdır. Bir kaynak hata verdiyse ya da insan doğrulaması istediyse sonuç eksiktir ve önbelleğe YAZILMAZ;
yoksa geçici bir ağ hatası dergiyi 30 gün "dizinsiz" gösterirdi.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import redis

from app.config import get_settings
from app.core.names import normalize_name
from app.models.schemas import (
    EvaluationResult,
    EvidenceItem,
    EvidenceKind,
    IndexType,
    JournalInfo,
    Publication,
)

log = logging.getLogger(__name__)

CACHE_PREFIX = "journal_indexes:"
SHOT_PREFIX = "evidence_shot:"  # kanıt sayfası URL'si -> data_dir altındaki işaretli görüntü
CACHE_TTL_SECONDS = 30 * 24 * 3600  # dizin durumu ayda bir değişebilir
# Dizini asıl gösteren kaynak (DergiPark'taki liste derginin kendi beyanıdır, yalnızca yedek)
PREFERRED_SOURCE = {"SCIE": "wos", "SSCI": "wos", "AHCI": "wos", "ESCI": "wos",
                    "SCOPUS": "scopus", "TR_DIZIN": "trdizin", "OTHER_INTERNATIONAL": "dergipark"}


# --------------------------------------------------------------------------- önbellek
def _redis() -> redis.Redis:
    return redis.from_url(get_settings().redis_url)


def _cache_key(journal: JournalInfo, data_year: int | None = None) -> str:
    raw = journal.issn or journal.eissn or normalize_name(journal.title) or "bilinmeyen"
    return f"{CACHE_PREFIX}{re.sub(r'[^a-z0-9]+', '-', raw.lower()).strip('-')}:{data_year or 'yil-yok'}"


def _cache_get(key: str) -> JournalInfo | None:
    try:
        raw = _redis().get(key)
        return JournalInfo.model_validate_json(raw) if raw else None
    except (redis.RedisError, ValueError) as e:  # önbellek yoksa/bozuksa tarama yapılır
        log.warning("Dizin önbelleği okunamadı: %s", e)
        return None


def _cache_set(key: str, journal: JournalInfo) -> None:
    try:
        _redis().set(key, journal.model_dump_json(), ex=CACHE_TTL_SECONDS)
    except redis.RedisError as e:
        log.warning("Dizin önbelleği yazılamadı: %s", e)


def _remember_shots(files: dict[str, str], data_year: int | None) -> None:
    """URL -> {veri yılı: dosya}. TR Dizin / Scopus görüntüsünde yıl işaretlidir: yıllar birbirine karışmamalı."""
    try:
        client = _redis()
        for url, file in files.items():
            if _is_generic(url):  # tüm dergilerde aynı adres: başka derginin görüntüsü kanıt diye kullanılırdı
                continue
            years = json.loads(client.get(SHOT_PREFIX + url) or "{}") | {str(data_year or ""): file}
            client.set(SHOT_PREFIX + url, json.dumps(years), ex=CACHE_TTL_SECONDS)
    except redis.RedisError as e:
        log.warning("Kanıt görüntüsü kaydı yazılamadı: %s", e)


def _known_shot(url: str | None, data_year: int | None) -> Path | None:
    """Bu sayfa ve yıl için taramada alınmış işaretli görüntü. Yıl verilmediyse yalnızca tek kayıt varsa kullanılır."""
    if not url or _is_generic(url):
        return None
    try:
        years = json.loads(_redis().get(SHOT_PREFIX + url) or "{}")
    except redis.RedisError:
        return None
    file = years.get(str(data_year)) if data_year else next(iter(years.values())) if len(years) == 1 else None
    path = Path(get_settings().data_dir) / file if file else None
    return path if path and path.is_file() else None


# --------------------------------------------------------------------------- dizin tespiti
def _index_shots(report) -> dict[str, object]:
    """Her dizin için onu gösteren kanıt görüntüsü: önce asıl kaynak, yoksa beyan (DergiPark)."""
    shots: dict[str, object] = {}
    for preferred_only in (True, False):
        for source in report.sources:
            for index in source.indexes:
                if index in shots or index not in report.indexes \
                        or (preferred_only and PREFERRED_SOURCE.get(index) != source.source):
                    continue
                pages = [s for s in source.shots if s.evidence == EvidenceKind.INDEX_SCREENSHOT.value]
                # DergiPark'ta ilk görüntü künyedir; dizin listesi ayrı görüntüdedir
                if best := next((s for s in pages if "dizinler" in s.label), pages[0] if pages else None):
                    shots[index] = best
    return shots


def _index_evidence_urls(report) -> dict[str, str]:
    return {index: shot.url for index, shot in _index_shots(report).items()}


def _incomplete(report) -> list[str]:
    return [s.name for s in report.sources if s.status in ("error", "guided")]


def resolve_indexes(journal: JournalInfo, data_year: int | None = None, refresh: bool = False) -> JournalInfo:
    """Derginin ``data_year`` yılında tarandığı dizinleri (SCIE/SSCI/AHCI/ESCI/Scopus/TR Dizin/diğer) tespit eder.

    ``refresh=True`` önbelleği atlar. ISSN de ad da yoksa tarama yapılmaz. Tek bir kaynağın hatası ya da
    CAPTCHA'sı diğerlerini durdurmaz; paylaşımlı tarayıcıya hiç ulaşılamazsa istisna yukarı iletilir.
    """
    if not (journal.issn or journal.eissn or (journal.title or "").strip()):
        return journal

    from app.services.journal_evidence.collector import collect_journal_evidence
    from app.services.journal_evidence.models import JournalQuery

    key = _cache_key(journal, data_year)
    if not refresh and (cached := _cache_get(key)):
        # Güncel künye alanlarını koru, dizin bilgisini önbellekten al
        fresh = {name: value for name in ("title", "issn", "eissn", "publisher", "homepage_url")
                 if (value := getattr(journal, name))}
        return cached.model_copy(update=fresh)

    report = collect_journal_evidence(JournalQuery(
        issn=journal.issn, eissn=journal.eissn, title=journal.title,
        homepage_url=journal.homepage_url, data_year=data_year,
    ))
    known = {i.value for i in IndexType}
    result = journal.model_copy(deep=True)
    result.title = report.title or journal.title
    result.founded_year = report.founded_year or journal.founded_year
    result.indexes = [IndexType(i) for i in dict.fromkeys(report.indexes) if i in known]
    result.index_evidence_urls = _index_evidence_urls(report)
    fields = [s.fields for s in report.sources]
    result.publisher = result.publisher or next(
        (f["publisher"] for f in fields if isinstance(f.get("publisher"), str)), None)
    result.homepage_url = result.homepage_url or next(
        (url for f in fields if (url := f.get("homepage_url") or f.get("site"))), None)

    _remember_shots({shot.url: shot.file for shot in _index_shots(report).values()}, data_year)
    if missing := _incomplete(report):
        log.warning("%s: %s tamamlanamadı, sonuç önbelleğe alınmadı", result.title, ", ".join(missing))
    else:
        _cache_set(key, result)
    return result


def link_evidence_urls(evaluation: EvaluationResult, journal: JournalInfo | None) -> EvaluationResult:
    """Kanıt planındaki genel dizin adresini (ör. boş MJL arama sayfası) bu derginin kanıt sayfasıyla değiştirir."""
    url = journal.index_evidence_urls.get(evaluation.index.value) if journal else None
    if url:
        for item in evaluation.evidence_plan:
            if item.kind == EvidenceKind.INDEX_SCREENSHOT:
                item.source_url = url
    return evaluation


def indexes_besides_scopus(journal: JournalInfo | None) -> list[IndexType]:
    """Kılavuz s.13 m.5: Scopus listesindeki atıfın WoS ya da başka bir dizinde de tarandığı belgelenmelidir."""
    ignore = {IndexType.SCOPUS, IndexType.NONE, IndexType.UNKNOWN}
    return [i for i in (journal.indexes if journal else []) if i not in ignore]


# --------------------------------------------------------------------------- kanıt dosyası
def _is_generic(url: str) -> bool:
    """Dergiye özel olmayan arama sayfası: görüntüsü hiçbir şeyi kanıtlamaz."""
    return bool(re.search(r"(mjl\.clarivate\.com/(search-results|home)|search\.trdizin\.gov\.tr/tr/dergi/ara)/?$",
                          url.split("#")[0]))


def surname_first(full_name: str) -> str:
    """'Oğuz Gürsoy' -> 'Gürsoy, Oğuz' (WoS Researcher Profiles biçimi)"""
    if "," in full_name or " " not in full_name.strip():
        return full_name.strip()
    first, last = full_name.strip().rsplit(" ", 1)
    return f"{last}, {first}"


def _citation_report(item: EvidenceItem, out_png: Path, cited: Publication | None,
                     applicant_name: str | None, data_year: int | None) -> Path:
    from app.services.dbsession import browser, scopus, wos

    url = (item.source_url or "").lower()
    db = "wos" if "webofscience" in url or "clarivate" in url else "scopus" if "scopus" in url else None
    if db is None:
        raise ValueError("DATABASE_CITATION_REPORT için WoS veya Scopus kaynak URL'si gerekli.")
    if not (cited and applicant_name and data_year):
        return browser.capture_current(db, out_png, item.label)  # kullanıcının elle hazırladığı liste

    browser.ensure_fresh_session(db)
    with browser.shared_context() as ctx:
        if db == "wos":
            text = " ".join([item.label, *item.highlight_terms])
            index = next((k for k, name in wos.WOS_INDEX_NAMES.items() if name in text), "SCIE")
            report = wos.citing_report(ctx, cited.doi, cited.title, surname_first(applicant_name), data_year,
                                       index, out_png)
        else:
            report = scopus.citing_report(ctx, cited.doi, cited.title, applicant_name, data_year, out_png)
    item.note = " ".join([*filter(None, [item.note]), *report.notes]) or None
    return report.png_path


def _index_screenshot(item: EvidenceItem, out_png: Path, journal: JournalInfo | None, data_year: int | None) -> Path:
    from app.services.evidence import screenshot

    shot = _known_shot(item.source_url, data_year)
    if not shot and journal:
        # Plan hangi dizini istiyorsa onun kanıtı; görüntü yoksa/silinmişse dergi yeniden taranır
        def best() -> Path | None:
            text = f"{item.label} {item.source_url or ''}".lower()
            wanted = [i for i in journal.index_evidence_urls
                      if i.lower() in text or (i == "TR_DIZIN" and "trdizin" in text.replace(" ", ""))]
            if not wanted and not re.search(r"mjl\.clarivate|trdizin", text):
                wanted = [i for i in ("SCOPUS", "OTHER_INTERNATIONAL") if i in journal.index_evidence_urls]
            return next((p for i in wanted if (p := _known_shot(journal.index_evidence_urls[i], data_year))), None)

        shot = best()
        if not shot:
            journal = resolve_indexes(journal, data_year, refresh=True)
            shot = best()
    if shot:
        return screenshot.relabel(shot, out_png, item.label)
    if not item.source_url or _is_generic(item.source_url):
        raise ValueError(f"'{item.label}' için dergiye özel kanıt sayfası yok: journal verin ya da dizini elle doğrulayın.")
    found = screenshot.capture(item.source_url, out_png, item.highlight_terms, item.label, full_page=True)
    if item.highlight_terms and not found:
        item.note = "Sayfada işaretlenecek ifade bulunamadı: görüntüyü elle kontrol edin."
    return out_png


def capture_evidence(
    item: EvidenceItem, out_dir: Path, *, journal: JournalInfo | None = None, data_year: int | None = None,
    cited: Publication | None = None, applicant_name: str | None = None,
) -> Path:
    """Bir ``EvidenceItem`` için kanıt görüntüsünü üretir; ``item.file_path`` ve ``item.done`` doldurulur.

      * ``INDEX_SCREENSHOT``: dizin taramasında alınmış işaretli görüntü, kılavuz etiketiyle yeniden damgalanır.
        ``journal`` verilirse görüntü eksikse dergi yeniden taranır.
      * ``DATABASE_CITATION_REPORT``: ``cited`` + ``applicant_name`` + ``data_year`` verilirse WoS/Scopus filtreli atıf
        listesi otomatik hazırlanır; verilmezse kullanıcının tarayıcıda hazırladığı ekran kaydedilir.

    Diğer türler (PDF, kitap kanıtı ...) Öğrenci 3'ündür -> ``ValueError``. Adım elle tamamlanacaksa
    ``GuidedStepRequired``, oturum düşmüşse ``DbLoginRequired`` yukarı iletilir.
    """
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", item.label)[:50].strip("_") or item.kind.value
    out_png = out_dir / f"{item.order:02d}_{item.kind.value}_{safe}.png"
    if item.kind == EvidenceKind.INDEX_SCREENSHOT:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = _index_screenshot(item, out_png, journal, data_year)
    elif item.kind == EvidenceKind.DATABASE_CITATION_REPORT:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = _citation_report(item, out_png, cited, applicant_name, data_year)
    else:
        raise ValueError(f"capture_evidence bu kanıt türünü üretmez: {item.kind.value}")
    item.file_path, item.done = str(path), True
    return path
