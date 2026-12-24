"""Dergi kanıtı ayrıştırıcıları - örnek metinler 2026-10'da gerçek sayfalardan alınmıştır.

Site tasarımı değişirse önce bu testler kırılır: yeni sayfa metnini buraya ekleyip ayrıştırıcıyı güncelleyin.
"""
from datetime import date

from app.services.dbsession.orcid import ORCID_PLATFORMS, Outcome
from app.services.journal_evidence.adaptive import fold, labeled_value, year_ranges
from app.services.journal_evidence.collector import merge_indexes
from app.services.journal_evidence.dergipark import (
    classify_indexes,
    is_turkish_affiliation,
    parse_archive,
    parse_board,
    parse_indexes,
    slug_from_url,
)
from app.services.journal_evidence.journal_site import foreign_countries, founded_year
from app.services.journal_evidence.models import SourceResult
from app.services.journal_evidence.scopus_source import _pick, coverage_verdict, parse_source
from app.services.journal_evidence.trdizin import coverage_verdict as trdizin_verdict
from app.services.journal_evidence.trdizin import Row, _pick_detail, parse_detail, parse_search_count
from app.services.journal_evidence.wos_mjl import parse_mjl

MJL_FOUND = """Search Results
Found 1 results (Page 1)
share
Share These Results


Exact Match Found
TURKISH JOURNAL OF CHEMISTRY
Publisher:
TUBITAK SCIENTIFIC & TECHNOLOGICAL RESEARCH COUNCIL TURKEY , ATATURK BULVARI NO 221, ANKARA, Turkiye, TR-06100
ISSN / eISSN:
1300-0527
Web of Science Core Collection:
Science Citation Index Expanded
Additional Web of Science Indexes:
Current Contents Physical, Chemical & Earth Sciences | Essential Science Indicators
share
Share This Journal
View profile page
"""

MJL_NONE = """Search Results
Found 0 results (Page 1)


No search results found.
"""

SCOPUS_SOURCE = """Source details
Feedback
Compare sources
Journal of the Turkish Chemical Society, Section A: Chemistry
Open Access
Years currently covered by Scopus:
from 2018 to 2026
Publisher:
Turkish Chemical Society
E-ISSN:
2149-0120
Subject area:
Chemistry: General Chemistry
Source type:Journal
"""

SCOPUS_TWO_ISSN = """Turkish Journal of Chemistry
Years currently covered by Scopus:
from 1996 to 2026
Publisher:
TUBITAK
ISSN:1300-0527E-ISSN:1303-6130
"""

DP_INDEXES = """Follow
137
Indexes
The index status of the journals should be checked from each database. DergiPark does not take any responsibility.
Citation Indexes
\tScopus
\tDOAJ
\tTR Dizin
Other Indexes
\tOpen Policy Finder (Formerly Sherpa Romeo)
\tChemical Abstract Service Source Index
 Last Update Time: April 16, 2026
EXPLORE
About
"""

DP_BOARD = """Journal Boards
Editor-in-Chief
Prof. Dr. Hasan Küçükbay
İNÖNÜ UNIVERSITY
Organic Chemistry
Section Editor: Analytical Chemistry
Prof. Dr. F. Zehra Küçükbay
INONU UNIVERSITY
Section Editor: Computational Chemistry
Prof. Dr. Houssem Boulebd
UNIVERSITY OF CONSTANTINE 1
Prof. Dr. Missing Affiliation
Section Editor: Electrochemistry
Assoc. Prof. Dr. Ali Veli
ISTANBUL UNIVERSITY-CERRAHPASA
"""

DP_ARCHIVE = """Archive
LOCKSS
2026
Volume: 2026 Issue: 2
2015
Volume: 2 Issue: 1
1/28/15
2014
Volume: 1 Issue: 1 SPECIAL ISSUE
10/8/14
EXPLORE
About
"""

TRDIZIN_SEARCH = """Giriş Yap
TR
EN
Yayın
Dergi
Bulunan Toplam Sonuç : 3
Journal of the Turkish Chemical Society, Section A: Chemistry
EISSN: 2149-0120
Editör Barbaros Akkurt
2026
2025
2024
2023
Tüm Yıllar
Web Adresi
Turkish Journal of Chemistry
ISSN: 1300-0527
EISSN: 1303-6130
Editör Ahmet GÜL
2026
2025
2024
2023
Tüm Yıllar
Web Adresi
Toplam Kayıt: 3
"""

TRDIZIN_DETAIL = """Giriş Yap
TR
EN
Journal of the Turkish Chemical Society, Section A: Chemistry
Makale Sayısı
978
Atıf Sayısı
446
Kabul edilen son yıl bilgisidir.(2026):
Fen > Temel Bilimler
EISSN:
2149-0120
İlk Yayın Yılı:
2014
Dizinlendiği Yıllar:
2015-2026 (Fen)
Ret Yıllar:
2014
Yayın Periyodu:
Kabul edilen son yıl bilgisidir.(2026)
Yayın Dili:
İngilizce
Editör:
Barbaros Akkurt
Yayıncı:
Barbaros Akkurt
Web Adresi:
http://dergipark.org.tr/jotcsa
"""


def test_mjl_found_extracts_core_collection_index():
    data = parse_mjl(MJL_FOUND, "Turkish Journal of Chemistry")
    assert data["title"] == "TURKISH JOURNAL OF CHEMISTRY"
    assert data["core_collection"] == "Science Citation Index Expanded"
    assert data["indexes"] == ["SCIE"]
    assert data["issn_eissn"] == "1300-0527"


def test_mjl_zero_results_is_not_found():
    assert parse_mjl(MJL_NONE, "X") is None


def test_scopus_source_fields_and_coverage():
    d = parse_source(SCOPUS_SOURCE)
    assert d["title"] == "Journal of the Turkish Chemical Society, Section A: Chemistry"
    assert (d["coverage_from"], d["coverage_to"]) == (2018, "2026")
    assert d["eissn"] == "2149-0120" and d["issn"] is None
    assert d["publisher"] == "Turkish Chemical Society"


def test_scopus_issn_and_eissn_on_same_line_are_split():
    d = parse_source(SCOPUS_TWO_ISSN)
    assert (d["issn"], d["eissn"]) == ("1300-0527", "1303-6130")


def test_scopus_coverage_verdict_rejects_year_outside_range():
    ok, reason = coverage_verdict(2027, 2018, "2026")
    assert ok is False and "dışında" in reason
    ok, reason = coverage_verdict(2017, 2018, "2026")
    assert ok is False and "önce" in reason
    ok, reason = coverage_verdict(2024, 2018, "2026")
    assert ok is True and "kapsamında" in reason


def test_scopus_discontinued_journal_is_rejected():
    ok, reason = coverage_verdict(2024, 2018, "Present", discontinued=True)
    assert ok is False and "discontinued" in reason


def test_scopus_pick_matches_ampersand_against_and():
    """Scopus '&' yerine 'and' yazar; ISSN araması sonucu yine de seçilebilmeli."""
    rows = [("Information Processing and Management", "https://www.scopus.com/sourceid/12689")]
    assert _pick(rows, "Information Processing & Management") == "https://www.scopus.com/sourceid/12689"
    assert fold("Information Processing & Management") == "information processing and management"


def test_trdizin_search_count_and_detail_fields():
    assert parse_search_count(TRDIZIN_SEARCH) == 3
    d = parse_detail(TRDIZIN_DETAIL)
    assert d["title"] == "Journal of the Turkish Chemical Society, Section A: Chemistry"
    assert d["eissn"] == "2149-0120" and d["issn"] is None
    assert (d["coverage_from"], d["coverage_to"]) == (2015, 2026)
    assert d["founded_year"] == 2014
    assert d["rejected_years"] == [2014]
    assert d["homepage_url"] == "http://dergipark.org.tr/jotcsa"
    assert d["editor"] == "Barbaros Akkurt"


def test_trdizin_coverage_verdict():
    ok, reason = trdizin_verdict(2026, 2015, 2026, [2014])
    assert ok is True and "kapsamında" in reason
    ok, reason = trdizin_verdict(2014, 2015, 2026, [2014])
    assert ok is False and "Ret Yıllar" in reason
    ok, reason = trdizin_verdict(2027, 2015, 2026, [])
    assert ok is False and "dışında" in reason


def test_trdizin_pick_detail_does_not_match_short_substring():
    rows = [Row("Nature Communications", "https://x/1"), Row("Nature", "https://x/2")]
    assert _pick_detail(rows, "Nature").href == "https://x/2"
    assert _pick_detail(rows[:1], "Nature") is None


def test_trdizin_picks_exact_issn_not_the_only_or_first_result():
    """ISSN araması ilgisiz dergi de döndürür; Crossref adı İngilizce, TR Dizin adı Türkçe olabilir (canlı örnek)."""
    rows = [Row("Anadolu ve Balkan Araştırmaları Dergisi", "https://x/2079", ("2618-6004", "2636-8188")),
            Row("Iğdır Üniversitesi Fen Bilimleri Enstitüsü Dergisi", "https://x/863", ("2536-4618",))]
    title = "Journal of the Institute of Science and Technology"
    assert _pick_detail(rows, title, ["2536-4618"]).href == "https://x/863"
    assert _pick_detail(rows[:1], title, ["2536-4618"]) is None


def test_trdizin_badge_decides_the_year():
    assert trdizin_verdict(2024, 2013, 2026, [], "kabul")[0] is True
    ok, reason = trdizin_verdict(2025, 2013, 2026, [], "gri durum")
    assert ok is None and "kontrol gerekli" in reason
    assert trdizin_verdict(2025, 2013, 2026, [], "ret")[0] is False


def test_coverage_with_gaps_and_open_end():
    assert year_ranges("from 1996 to 2004, from 2018 to Present") == [(1996, 2004), (2018, None)]
    assert year_ranges("2010, 2013-2015 (Fen)") == [(2010, 2010), (2013, 2015)]
    ranges = year_ranges("from 1996 to 2004, from 2018 to 2026")
    assert coverage_verdict(2010, 1996, "2026", ranges=ranges)[0] is False
    assert coverage_verdict(2019, 1996, "2026", ranges=ranges)[0] is True


def test_scopus_discontinued_is_read_from_coverage_line_and_year_decides():
    d = parse_source("Some Journal\nYears currently covered by Scopus:\nfrom 2015 to 2019\n"
                     "(coverage discontinued in Scopus)\nPublisher:\nX\n")
    assert d["discontinued"] is True and d["coverage_ranges"] == [(2015, 2019)]
    assert coverage_verdict(2018, 2015, "2019", True, d["coverage_ranges"])[0] is True
    assert coverage_verdict(2020, 2015, "2019", True, d["coverage_ranges"])[0] is False
    help_text = "Other Journal\nYears currently covered by Scopus:\nfrom 2015 to Present\nPublisher:\nX\n" \
                "E-ISSN:\n1234-5678\nLearn about discontinued titles"
    assert parse_source(help_text)["discontinued"] is False


def _source(key: str, status: str, indexes: list[str]) -> SourceResult:
    return SourceResult(source=key, name=key, status=status, indexes=indexes)


def test_journal_own_claim_does_not_override_authoritative_source():
    claim = _source("dergipark", "found", ["SCOPUS", "TR_DIZIN", "OTHER_INTERNATIONAL"])
    sources = [_source("scopus", "not_found", []), claim, _source("trdizin", "error", [])]
    assert merge_indexes(sources) == ["TR_DIZIN", "OTHER_INTERNATIONAL"]
    assert any("sayılmadı" in n for n in claim.notes) and any("doğrulayın" in n for n in claim.notes)


def test_dergipark_index_list_and_classification():
    names = parse_indexes(DP_INDEXES)
    assert names == ["Scopus", "DOAJ", "TR Dizin", "Open Policy Finder (Formerly Sherpa Romeo)",
                     "Chemical Abstract Service Source Index"]
    indexes, wos = classify_indexes(names)
    assert indexes == ["SCOPUS", "TR_DIZIN", "OTHER_INTERNATIONAL"] and wos == []


def test_dergipark_board_flags_only_foreign_members():
    members = parse_board(DP_BOARD)
    foreign = [m["affiliation"] for m in members if m["foreign"]]
    assert foreign == ["UNIVERSITY OF CONSTANTINE 1"]
    # rol satırı ("Section Editor: ...") kurum sanılmamalı
    assert all("Section Editor" not in m["affiliation"] for m in members)


def test_turkish_affiliation_detection():
    assert is_turkish_affiliation("İNÖNÜ UNIVERSITY")
    assert is_turkish_affiliation("INONU UNIVERSITY")
    assert is_turkish_affiliation("GAZIANTEP UNIVERSITY")
    assert not is_turkish_affiliation("UNIVERSITY OF FLORENCE")


def test_archive_first_issue_gives_founded_year():
    year, first = parse_archive(DP_ARCHIVE, today=date(2026, 10, 18))
    assert year == 2014 and first == "Volume: 1 Issue: 1 SPECIAL ISSUE"


def test_slug_from_dergipark_urls():
    assert slug_from_url("https://dergipark.org.tr/en/pub/jotcsa/article/1915518") == "jotcsa"
    assert slug_from_url("https://dergipark.org.tr/tr/pub/page/hakkinda") is None
    assert slug_from_url("https://dergipark.org.tr/en/doi/10.18596/jotcsa.1960619") is None  # tarayıcıda çözülür


def test_foreign_countries_whole_word_only():
    text = "Alireza KHATAEE, University of Tabriz, Iran\nÖzlem DEMİRKIRAN, Trakya University, Türkiye\n" \
           "Marianna TÖRÖK, University of Massachusetts Boston, U.S.A."
    assert foreign_countries(text) == ["Iran", "U.S.A."]


def test_founded_year_phrases():
    assert founded_year("The journal was founded in 1977 by TÜBİTAK") == 1977
    assert founded_year("Yayın hayatına 2014 yılında başladı") == 2014
    assert founded_year("no year here") is None


def test_text_helpers():
    assert fold("DİZİNLER") == fold("Dizinler") == "dizinler"
    assert labeled_value("Publisher:\nTurkish Chemical Society", ["Publisher"]) == "Turkish Chemical Society"
    assert labeled_value("Source type:Journal", ["Source type"]) == "Journal"


def test_orcid_platforms_exclude_scopus():
    """Scopus ORCID ile girişi desteklemez (kurum girişi kullanılır)."""
    assert set(ORCID_PLATFORMS) == {"mjl", "dergipark", "wos"}
    assert Outcome.NOT_SUPPORTED.value == "not_supported"


def test_mark_js_runs_in_browser_whole_words_and_skips_form_controls():
    """İşaretleme betiği gerçek Chromium'da çalışır: JS sözdizimi hatası tüm kaynakları düşürmesin diye."""
    from playwright.sync_api import sync_playwright

    from app.services.journal_evidence.adaptive import mark

    html = """<label><input type=checkbox> Science Citation Index Expanded</label>
              <p>Web of Science Core Collection: <b>Science Citation Index Expanded</b></p>
              <p>Özlem DEMİRKIRAN, Trakya University, Türkiye</p><p>Ali Reza, University of Tabriz, Iran</p>
              <p>İNÖNÜ ÜNİVERSİTESİ (a.b)</p>"""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(html)
        found = mark(page, ["Iran", "Science Citation Index Expanded", "inönü üniversitesi (a.b)"])
        marked = page.eval_on_selector_all("mark[data-ev]", "els => els.map(e => e.closest('label') ? 'LABEL' : e.innerText)")
        browser.close()
    assert found == {"Iran": 1, "Science Citation Index Expanded": 1, "inönü üniversitesi (a.b)": 1}
    assert "LABEL" not in marked  # filtre onay kutusu etiketi işaretlenmez
    assert "Iran" in marked  # DEMİRKIRAN içindeki 'IRAN' değil, ülke adı işaretlenir
