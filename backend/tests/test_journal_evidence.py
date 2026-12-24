"""Dergi kanıtı ayrıştırıcıları - örnek metinler 2026-10'da gerçek sayfalardan alınmıştır.

Site tasarımı değişirse önce bu testler kırılır: yeni sayfa metnini buraya ekleyip ayrıştırıcıyı güncelleyin.
"""
from datetime import date

from app.services.dbsession.orcid import ORCID_PLATFORMS, Outcome
from app.services.journal_evidence.adaptive import fold, labeled_value
from app.services.journal_evidence.dergipark import (
    classify_indexes,
    is_turkish_affiliation,
    parse_archive,
    parse_board,
    parse_indexes,
    slug_from_url,
)
from app.services.journal_evidence.journal_site import foreign_countries, founded_year
from app.services.journal_evidence.scopus_source import parse_source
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
