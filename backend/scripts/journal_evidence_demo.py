"""Uçtan uca deneme: ORCID ile giriş (DergiPark + WoS) -> örnek dergi için kanıt toplama.

Kullanım (container içinde):
  docker compose exec backend python scripts/journal_evidence_demo.py --eissn 2149-0120 \
      --title "Journal of the Turkish Chemical Society Section A: Chemistry" --year 2026 \
      --credentials-file /tmp/orcid.md [--authorize]

Kimlik bilgisi: --credentials-file (satırlar: 'mail: ...' ve 'password: ...') ya da ORCID_EMAIL / ORCID_PASSWORD
ortam değişkenleri. Dosya repoya KONMAZ (.gitignore: sifreler.md); --delete-credentials ile okunduktan sonra silinir.
--authorize: ORCID izin ekranını sizin adınıza onaylar (vermezseniz gömülü tarayıcıda siz onaylarsınız).
--skip-login: giriş adımını atlar (oturum zaten açıksa).
İzlemek için: http://localhost:6080/vnc.html (gömülü tarayıcı)
"""
import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.dbsession.orcid import login_all  # noqa: E402
from app.services.journal_evidence.collector import collect_journal_evidence, summary_lines  # noqa: E402
from app.services.journal_evidence.models import JournalQuery  # noqa: E402


def read_credentials(path: str | None, delete: bool) -> tuple[str, str]:
    if path:
        text = Path(path).read_text(encoding="utf-8")
        if delete:
            Path(path).unlink()
        email = re.search(r"(?im)^\s*(?:mail|e-?mail|orcid)\s*:\s*(\S+)", text)
        password = re.search(r"(?im)^\s*(?:password|şifre|sifre)\s*:\s*(.+?)\s*$", text)
        if not (email and password):
            sys.exit("Kimlik dosyasında 'mail:' ve 'password:' satırları bulunamadı.")
        return email.group(1), password.group(1)
    if os.environ.get("ORCID_EMAIL") and os.environ.get("ORCID_PASSWORD"):
        return os.environ["ORCID_EMAIL"], os.environ["ORCID_PASSWORD"]
    sys.exit("Kimlik bilgisi yok: --credentials-file ya da ORCID_EMAIL/ORCID_PASSWORD verin (veya --skip-login).")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--issn")
    ap.add_argument("--eissn")
    ap.add_argument("--title")
    ap.add_argument("--dergipark-url")
    ap.add_argument("--year", type=int, help="teşvik veri yılı (5 yıl kuralı için)")
    ap.add_argument("--homepage-url")
    ap.add_argument("--citing-title", help="YOL 1: atıf yapan çalışmanın başlığı (dergisi bulunup kanıtlanır)")
    ap.add_argument("--citing-doi", help="YOL 1: atıf yapan çalışmanın DOI'si")
    ap.add_argument("--sources", default="wos,scopus,dergipark,trdizin,site")
    ap.add_argument("--login", default="mjl,dergipark,wos", help="ORCID ile giriş yapılacak platformlar")
    ap.add_argument("--credentials-file")
    ap.add_argument("--delete-credentials", action="store_true")
    ap.add_argument("--authorize", action="store_true")
    ap.add_argument("--skip-login", action="store_true")
    args = ap.parse_args()

    if not args.skip_login:
        email, password = read_credentials(args.credentials_file, args.delete_credentials)
        print("== ORCID ile giriş")
        for r in login_all(email, password, args.login.split(","), authorize=args.authorize):
            access = (r.status or {}).get("access")
            print(f"  [{r.database}] {r.outcome.value} (erişim: {access}) - {r.detail}")
            for step in r.steps:
                print(f"      · {step}")
        del password

    if args.citing_title or args.citing_doi:
        from app.services.journal_evidence.citing import citing_work_evidence

        r = citing_work_evidence(args.citing_doi, args.citing_title, args.year)
        print("== Atıf yapan çalışma (YOL 1)")
        if r.work:
            w = r.work
            print(f"  {w.title}")
            print(f"  dergi: {w.journal} | ISSN {w.issn} / {w.eissn} | tür: {w.work_type} | yıl: {w.year}")
        print(f"  karar: {r.decision}")
        for reason in r.reasons:
            print(f"  · {reason}")
        if r.journal_report:
            for line in summary_lines(r.journal_report):
                print(line)
        return

    print("== Dergi kanıtları")
    q = JournalQuery(issn=args.issn, eissn=args.eissn, title=args.title, dergipark_url=args.dergipark_url,
                     homepage_url=args.homepage_url, data_year=args.year, sources=args.sources.split(","))
    for line in summary_lines(collect_journal_evidence(q)):
        print(line)


if __name__ == "__main__":
    main()
