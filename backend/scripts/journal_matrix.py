"""WoS MJL / Scopus Sources / TR Dizin dergi matrisi (Öğrenci 2, adım 6).

Amaç: SCIE / SSCI / AHCI / ESCI / yalnız Scopus / TR Dizin / hiçbiri kategorilerinden dergilerle
kanıt toplayıcıyı denemek ve sonuçları tabloya dökmek. Hatalı çıkan dergiler için yeni örnek metin
``tests/test_journal_evidence.py`` veya ``tests/fixtures/html/`` altına eklenir.

Kullanım (container içinde):
  docker compose exec backend python scripts/journal_matrix.py --limit 5
  docker compose exec backend python scripts/journal_matrix.py --out /data/journal_matrix.md
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.journal_evidence.collector import collect_journal_evidence  # noqa: E402
from app.services.journal_evidence.models import JournalQuery  # noqa: E402

# (ISSN, dergi adı, beklenen): "A / B" = en az biri, "yalnız A" = başka dizin yok, "hiçbiri" = dizin yok
JOURNALS = [
    ("0196-8904", "Energy Conversion and Management", "SCIE"),
    ("1300-0527", "Turkish Journal of Chemistry", "SCIE"),
    ("2149-0120", "Journal of the Turkish Chemical Society, Section A: Chemistry", "SCOPUS / TR_DIZIN"),
    ("0148-2963", "Journal of Business Research", "SSCI"),
    ("0021-8529", "Journal of Aesthetics and Art Criticism", "AHCI"),
    ("0028-0836", "Nature", "SCIE"),
    ("0036-8075", "Science", "SCIE"),
    ("0092-8674", "Cell", "SCIE"),
    ("0140-6736", "The Lancet", "SCIE"),
    ("0022-2429", "Journal of Marketing", "SSCI"),
    ("0001-4273", "Academy of Management Journal", "SSCI"),
    ("0002-8762", "American Historical Review", "AHCI"),
    ("0026-7929", "Modern Language Quarterly", "AHCI"),
    ("2687-6698", "Turkish Journal of Analytical Chemistry", "TR_DIZIN"),
    ("0022-3514", "Journal of Personality and Social Psychology", "SSCI"),
    ("1467-9280", "Psychological Science", "SSCI"),
    ("1364-6826", "Journal of Atmospheric and Solar-Terrestrial Physics", "SCIE"),
    ("0306-4573", "Information Processing & Management", "SCIE / SSCI"),
    ("0028-4793", "New England Journal of Medicine", "SCIE"),
    ("0003-9519", "Archive for History of Exact Sciences", "AHCI / SCIE"),
    ("1304-530X", "Turkish Journal of Pharmaceutical Sciences", "ESCI"),
    ("1877-0509", "Procedia Computer Science", "yalnız SCOPUS"),
    ("2536-4618", "Journal of the Institute of Science and Technology", "TR_DIZIN"),  # TR Dizin'de adı Türkçe
    ("2277-3878", "International Journal of Recent Technology and Engineering", "hiçbiri"),  # Scopus: discontinued
    ("2277-128X", "International Journal of Advanced Research in Computer Science and Software Engineering",
     "hiçbiri"),
]


def matches(expected: str, found: list[str]) -> bool:
    if expected == "hiçbiri":
        return not found
    if expected.startswith("yalnız "):
        return found == [expected.removeprefix("yalnız ")]
    return any(name in found for name in expected.split(" / "))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=int, default=1, help="İlk dergi sırası (1 tabanlı); geçici ağ hatasından sonra kaldığı yerden devam için")
    ap.add_argument("--limit", type=int, default=len(JOURNALS), help="Çalıştırılacak dergi sayısı (--start ile birlikte)")
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--sources", default="wos,scopus,trdizin")
    ap.add_argument("--out", help="Markdown tablo dosyası (ör. /data/journal_matrix.md)")
    args = ap.parse_args()

    selected = JOURNALS[max(args.start - 1, 0): max(args.start - 1, 0) + args.limit]
    lines = ["| # | Dergi | ISSN | Beklenen | Bulunan dizinler | Kanıt | Durum |",
             "|---|---|---|---|---|---|---|"]
    for i, (issn, title, expected) in enumerate(selected, args.start):
        try:
            report = collect_journal_evidence(JournalQuery(
                issn=issn, title=title, data_year=args.year, sources=args.sources.split(",")))
            found = ", ".join(report.indexes) or "-"
            shots = sum(len(s.shots) for s in report.sources)
            errors = [f"{s.source} ({s.status})" for s in report.sources if s.status in ("error", "guided")]
            status = ("EKSİK: " + ", ".join(errors) if errors
                      else "OK" if matches(expected, report.indexes) else "FARKLI")
        except Exception as e:  # noqa: BLE001  tek dergi tüm matrisi durdurmasın
            found, shots, status = "-", 0, f"{type(e).__name__}: {str(e).splitlines()[0][:80]}"
        lines.append(f"| {i} | {title} | {issn} | {expected} | {found} | {shots} | {status} |")
        print(lines[-1], flush=True)

    if args.out:
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\nTablo: {args.out}")


if __name__ == "__main__":
    main()
