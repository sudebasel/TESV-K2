"""Dergi kanıtı toplama: WoS (MJL) + Scopus + DergiPark -> işaretli ekran görüntüleri + tek PDF + rapor.

Paylaşımlı (oturumlu) tarayıcıda TEK sekme kullanılır; kullanıcı gömülü tarayıcıdan süreci izleyebilir.
Bir kaynak hata verirse diğerleri devam eder (hata rapora yazılır). CAPTCHA çıkarsa GuidedStepRequired
yukarı iletilir: kullanıcı doğrulamayı gömülü tarayıcıda yapıp işlemi tekrar başlatır.

Çıktı klasörü: <data_dir>/journal_evidence/<issn-veya-ad>_<zaman>/
  01_wos_mjl_indeks.png ... , dergi_kanitlari.pdf (kılavuz sırasıyla), rapor.json
"""
import json
import re
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from app.config import get_settings
from app.core.rules import MIN_JOURNAL_AGE_YEARS, WOS_INDEXES, primary_index
from app.models.schemas import IndexType
from app.services.dbsession.browser import shared_context
from app.services.dbsession.common import GuidedStepRequired
from app.services.journal_evidence import dergipark, journal_site, scopus_source, trdizin, wos_mjl
from app.services.journal_evidence.models import JournalEvidenceReport, JournalQuery, SourceResult
from app.services.pdf.assemble import merge_pdfs, png_to_pdf

COLLECTORS = {"wos": wos_mjl.collect, "scopus": scopus_source.collect, "dergipark": dergipark.collect,
              "trdizin": trdizin.collect, "site": journal_site.collect}
NAMES = {"wos": "Web of Science (Master Journal List)", "scopus": "Scopus (Source details)", "dergipark": "DergiPark",
         "trdizin": "TR Dizin (ULAKBİM)", "site": "Dergi web sitesi"}


def _folder(q: JournalQuery, data_dir: Path) -> Path:
    key = re.sub(r"[^A-Za-z0-9-]+", "_", q.issns[0] if q.issns else (q.title or "dergi"))[:40]
    return data_dir / "journal_evidence" / f"{key}_{datetime.now():%Y%m%d_%H%M%S}"


def guide_requirements(report: JournalEvidenceReport) -> list[str]:
    """Kılavuzun bu dizin grubu için istediği dergi belgeleri ve toplanma durumu (✔ / ✘ / •)."""
    by = {s.source: s for s in report.sources}
    have = lambda src, ev: any(sh.evidence == ev for sh in by[src].shots) if src in by else False  # noqa: E731
    board = have("dergipark", "editorial_board_screenshot") or have("site", "editorial_board_screenshot")
    idx = report.primary_index
    if idx in {i.value for i in WOS_INDEXES}:
        return [
            f"{'✔' if have('wos', 'index_screenshot') else '✘'} {idx} indeksi gösteren belge (Master Journal List)",
            f"{'✔' if board else '•'} Editorial board (DergiPark kurullar sayfası ya da dergi sitesi)",
        ]
    if idx == IndexType.TR_DIZIN.value:
        return [
            f"{'✔' if have('trdizin', 'index_screenshot') else '✘'} TR Dizin'de tarandığını gösteren belge "
            "(taranan yıl rozetleri / 'Dizinlendiği Yıllar')",
            f"{'✔' if have('dergipark', 'index_screenshot') else '•'} DergiPark dizin listesi (destekleyici)",
        ]
    if idx in (IndexType.SCOPUS.value, IndexType.OTHER_INTERNATIONAL.value):
        age = ("✔" if report.age_ok else "✘" if report.age_ok is False else "•")
        foreign = (by["dergipark"].fields.get("foreign_board_members") if "dergipark" in by else None) or \
            (by["site"].fields.get("foreign_countries") if "site" in by else None)
        return [
            f"{age} 5 senedir yayınlandığını gösteren kanıt (ilk sayı: {report.founded_year or '?'})",
            f"{'✔' if any(have(src, 'index_screenshot') for src in ('scopus', 'dergipark', 'site')) else '✘'} "
            "tarandığı dizinler (Scopus kaynak sayfası / DergiPark dizinler / dergi sitesi)",
            f"{'✔' if foreign else '•'} editör/yayın kurulunun yabancı olduğunu gösteren kısım",
        ]
    return ["✘ Derginin dizini tespit edilemedi: kılavuz kapsamında puanlanacak bir dizin bulunamadı."]


AUTHORITY = {"SCOPUS": "scopus", "TR_DIZIN": "trdizin"}  # dizin -> o dizini kesin gösteren kaynak


def merge_indexes(sources: list[SourceResult]) -> list[str]:
    """Kaynakların dizinlerini birleştirir; derginin kendi beyanı asıl kaynağın sonucunu ezmez.

    DergiPark'taki "Dizinler" listesi derginin beyanıdır. Scopus / TR Dizin kendisi "yok" ya da "yıl kapsam dışı"
    dediyse beyan sayılmaz; asıl kaynağa ulaşılamadıysa beyan kullanılır ama rapora not düşülür.
    """
    by = {s.source: s for s in sources}
    merged: list[str] = []
    for s in sources:
        for index in s.indexes:
            authority = by.get(AUTHORITY.get(index, ""))
            if authority is not None and authority is not s and index not in authority.indexes:
                if authority.status in ("found", "not_found"):
                    s.notes.append(f"{index} yalnızca derginin beyanı; {authority.name} doğrulamadı: sayılmadı.")
                    continue
                s.notes.append(f"{index} derginin beyanına dayanıyor ({authority.name} kontrol edilemedi): doğrulayın.")
            if index not in merged:
                merged.append(index)
    return merged


def collect_journal_evidence(q: JournalQuery,
                             on_source: Callable[[int, int, str], None] | None = None) -> JournalEvidenceReport:
    """``on_source(sıra, toplam, kaynak adı)``: her kaynaktan önce çağrılır (arayüzdeki ilerleme çubuğu)."""
    data_dir = Path(get_settings().data_dir)
    out = _folder(q, data_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = JournalEvidenceReport(query=q, folder=str(out.relative_to(data_dir)))

    with shared_context() as ctx:
        page = ctx.new_page()  # tek sekme; iş bitince kapatılır (sekme birikmesi CDP'yi yavaşlatır)
        page.bring_to_front()
        for n, key in enumerate(q.sources):
            if key not in COLLECTORS:
                continue
            if on_source:
                on_source(n, len(q.sources), NAMES[key])
            if key == "site" and any(s.source == "dergipark" and s.status == "found" for s in report.sources):
                continue  # DergiPark dergisinin kurul/arşiv kanıtları zaten DergiPark'tan alındı
            try:
                result = COLLECTORS[key](page, q, out, data_dir)
            except GuidedStepRequired as e:
                result = SourceResult(source=key, name=NAMES[key], status="guided", detail=str(e),
                                      guided_instructions=e.instructions)
            except Exception as e:  # noqa: BLE001  bir kaynağın hatası diğerlerini durdurmaz
                result = SourceResult(source=key, name=NAMES[key], status="error",
                                      detail=f"{type(e).__name__}: {str(e).splitlines()[0][:200]}")
            report.sources.append(result)
        page.close()

    # Sonuçları birleştir
    report.indexes = merge_indexes(report.sources)
    for s in report.sources:
        report.title = report.title or (s.fields.get("title") if s.status == "found" else None)
    found = [IndexType(i) for i in report.indexes]
    report.primary_index = primary_index(found).value if found else None
    report.founded_year = next((s.fields["founded_year"] for s in report.sources
                                if s.source in ("dergipark", "site", "trdizin")
                                and s.fields.get("founded_year")), None)
    if report.founded_year:
        ref_year = q.data_year or date.today().year
        report.age_ok = ref_year - int(report.founded_year) >= MIN_JOURNAL_AGE_YEARS
    report.guide_requirements = guide_requirements(report)

    # Tek PDF: dizin belgeleri önce (WoS > Scopus > DergiPark), sonra kurul ve arşiv (kılavuz sırası)
    order = {"index_screenshot": 0, "editorial_board_screenshot": 1, "founded_year_screenshot": 2}
    shots = sorted((sh for s in report.sources for sh in s.shots), key=lambda sh: order.get(sh.evidence, 9))
    if shots:
        parts = [png_to_pdf(data_dir / sh.file, (data_dir / sh.file).with_suffix(".pdf")) for sh in shots]
        report.pdf = str(merge_pdfs(parts, out / "dergi_kanitlari.pdf").relative_to(data_dir))
        for p in parts:
            p.unlink(missing_ok=True)
    report_path = out / "rapor.json"
    report.report_json = str(report_path.relative_to(data_dir))
    report_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report


def summary_lines(report: JournalEvidenceReport) -> list[str]:
    """Komut satırı / log için okunur özet."""
    lines = [f"Dergi: {report.title}", f"Dizinler: {', '.join(report.indexes) or '-'} (birincil: {report.primary_index})",
             f"İlk sayı yılı: {report.founded_year} (5 yıl kuralı: {report.age_ok})"]
    for s in report.sources:
        lines.append(f"[{s.source}] {s.status}: {s.detail}")
        lines += [f"    strateji: {st}" for st in s.strategy]
        lines += [f"    görüntü: {sh.file}  işaret: {json.dumps(sh.highlighted, ensure_ascii=False)}" for sh in s.shots]
        lines += [f"    not: {n}" for n in s.notes]
    lines += ["Kılavuz gereksinimleri:"] + [f"    {r}" for r in report.guide_requirements]
    lines.append(f"PDF: {report.pdf}")
    return lines
