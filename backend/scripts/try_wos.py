"""WoS atıf raporunu gerçek kurum oturumuyla dener (kılavuz s.10-11).

Kullanım (container içinde):
  docker compose exec backend python scripts/try_wos.py --doi 10.xxxx/yyyy --author "Ad Soyad" --year 2026 --index SCIE

Oturum yoksa önce gömülü tarayıcıdan (http://localhost:6080/vnc.html) kurum girişi yapın:
Web of Science -> Institutional Sign In -> "YETKİM - Turkish Federation" -> Burdur Mehmet Akif Ersoy Üniversitesi.
Çıktı: data/wos_test/wos_<zaman>.png (URL + tarih damgalı, filtreler işaretli).
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.services.dbsession.browser import DbLoginRequired, ensure_fresh_session, shared_context  # noqa: E402
from app.services.dbsession.common import GuidedStepRequired  # noqa: E402
from app.services.dbsession.wos import WOS_INDEX_NAMES, citing_report  # noqa: E402
from app.services.index.resolver import surname_first  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doi", help="Yayının DOI'si")
    ap.add_argument("--title", default="", help="Yayın başlığı (DOI yoksa)")
    ap.add_argument("--author", required=True, help="Başvuru sahibinin adı soyadı (kendine atıf hariç)")
    ap.add_argument("--year", type=int, required=True, help="Atıf yılı (veri yılı)")
    ap.add_argument("--index", default="SCIE", choices=list(WOS_INDEX_NAMES))
    args = ap.parse_args()
    if not (args.doi or args.title):
        ap.error("--doi ya da --title gerekli")

    try:
        print(f"WoS oturumu: {ensure_fresh_session('wos')['detail']}")
    except DbLoginRequired as e:
        sys.exit(f"OTURUM GEREKLİ: {e}")
    out = Path(get_settings().data_dir) / "wos_test" / f"wos_{datetime.now():%Y%m%d_%H%M%S}.png"
    try:
        with shared_context() as ctx:
            report = citing_report(ctx, args.doi, args.title, surname_first(args.author), args.year, args.index, out)
    except GuidedStepRequired as e:
        print("OTOMATİK ADIM TAMAMLANAMADI; gömülü tarayıcıda şu adımları yapın:")
        for i, step in enumerate(e.instructions, 1):
            print(f"  {i}. {step}")
        sys.exit(2)
    print(f"Sonuç sayısı    : {report.result_count}")
    print(f"Uygulanan filtre: {', '.join(report.applied_filters) or '-'}")
    print(f"Kanıt görüntüsü : {', '.join(map(str, [report.png_path, *report.extra_pages]))}")
    for note in report.notes:
        print(f"Not             : {note}")


if __name__ == "__main__":
    main()
