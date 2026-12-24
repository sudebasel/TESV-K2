"""Scopus atıf raporunu gerçek kurum oturumuyla dener (kılavuz s.12-13).

Kullanım (container içinde):
  docker compose exec backend python scripts/try_scopus.py \
      --doi 10.1016/j.compbiomed.2023.107000 --author "Furkan Atlan" --year 2026

Oturum yoksa önce gömülü tarayıcıdan (http://localhost:6080/vnc.html) Scopus kurum girişi yapın.
Çıktı: data/scopus_test/scopus_<zaman>.png (URL + tarih damgalı, filtreler işaretli).

Otomatik adım tamamlanamazsa GuidedStepRequired talimatları yazdırılır; kullanıcı aynı tarayıcıda
adımı elle tamamlayıp `POST /api/db-session/scopus/capture` ile ekranı kaydeder.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.services.dbsession.browser import DbLoginRequired, ensure_fresh_session, shared_context  # noqa: E402
from app.services.dbsession.common import GuidedStepRequired  # noqa: E402
from app.services.dbsession.scopus import citing_report  # noqa: E402

DEFAULT_TITLE = (
    "A methodology for nuclei segmentation in H&E images using EfficientNetB7 guided U-Net "
    "and multiple data augmentation strategies"
)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doi", help="Yayının DOI'si (varsa EID bulmak için kullanılır)")
    ap.add_argument("--title", default=DEFAULT_TITLE, help="Yayın başlığı (DOI yoksa)")
    ap.add_argument("--author", default="Furkan Atlan", help="Başvuru sahibinin adı soyadı (kendine atıf hariç)")
    ap.add_argument("--year", type=int, default=2026, help="Atıf yılı (kılavuz: veri yılı)")
    ap.add_argument("--out", help="PNG çıktı yolu (varsayılan: data/scopus_test/...)")
    args = ap.parse_args()

    try:
        status = ensure_fresh_session("scopus")
        print(f"Scopus oturumu: {status['detail']} (erişim: {status.get('access')})")
    except DbLoginRequired as e:
        sys.exit(f"OTURUM GEREKLİ: {e}")

    out = Path(args.out) if args.out else (
        Path(get_settings().data_dir) / "scopus_test" / f"scopus_{datetime.now():%Y%m%d_%H%M%S}.png"
    )
    try:
        with shared_context() as ctx:
            report = citing_report(ctx, args.doi, args.title, args.author, args.year, out)
    except GuidedStepRequired as e:
        print("OTOMATİK ADIM TAMAMLANAMADI; gömülü tarayıcıda şu adımları yapın:")
        for i, step in enumerate(e.instructions, 1):
            print(f"  {i}. {step}")
        sys.exit(2)

    print(f"Veri tabanı     : {report.database}")
    print(f"Sonuç sayısı    : {report.result_count}")
    print(f"Uygulanan filtre: {', '.join(report.applied_filters) or '-'}")
    print(f"URL             : {report.url}")
    print(f"Kanıt görüntüsü : {report.png_path}")
    for note in report.notes:
        print(f"Not             : {note}")


if __name__ == "__main__":
    main()
