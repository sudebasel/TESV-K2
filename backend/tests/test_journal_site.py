"""Dergi sitesi ve kitap kanıtları (Öğrenci 3, madde 7). Ağa ve tarayıcıya çıkılmaz."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from app.models.schemas import EvidenceItem, EvidenceKind, JournalInfo, Publication
from app.pipeline import evidence as pipeline_evidence
from app.services.dbsession.common import GuidedStepRequired
from app.services.evidence.screenshot import stamp_header
from app.services.journal import site
from app.services.journal_evidence import book, collector, dergipark, journal_site
from app.services.journal_evidence.adaptive import full_url
from app.services.journal_evidence.countries import country_line, foreign_countries
from app.services.journal_evidence.models import JournalEvidenceReport, JournalQuery, ShotOut, SourceResult

BOARD = """Editorial Board
Prof. Dr. Ali Örnek
GAZİ ÜNİVERSİTESİ
Türkiye
Mechanical Engineering
Prof. Dr. Jane Doe
SAKARYA UNIVERSITESI
Iran
Dr. Boş Kurum
Technical Assistants
AK
Res. Assist. Ayşe Deneme
AMASYA ÜNİVERSİTESİ
Türkiye
Dr. Avatar Harfi
JK
Prof. Dr. Ülkesiz Üye
UNIVERSITY OF WOLVERHAMPTON
John Untitled
KYRGYZ-TURKISH MANAS UNIVERSITY
Kyrgyzstan
Prof. Dr. Kıbrıs Üyesi
NEAR EAST UNIVERSITY
Kuzey Kıbrıs Türk Cumhuriyeti
Prof. Dr. Kurumsuz Üye
Güney Kore
Prof. Örnek studied physics at the University of Tirana between 1974 and 1979.
He worked at the Polytechnic University of Tirana.
Last Update Time:"""


# ------------------------------------------------------------------ yabancı üye
def test_country_line_decides_foreign_members():
    foreign = {m["name"] for m in dergipark.parse_board(BOARD) if m["foreign"]}
    assert foreign == {"Prof. Dr. Jane Doe", "Prof. Dr. Ülkesiz Üye", "John Untitled", "Prof. Dr. Kurumsuz Üye"}


@pytest.mark.parametrize("line, expected", [
    ("Türkiye", False), ("TURKEY", False), ("Kuzey Kıbrıs Türk Cumhuriyeti", False), ("Germany", True),
    ("Güney Kore", True), ("İran", True), ("Gazi Üniversitesi", None), ("University of Tabriz, Iran", None)])
def test_country_line(line, expected):
    assert country_line(line) is expected


def test_foreign_countries_uses_word_boundaries():
    assert foreign_countries("New Mexico State University, New-Mexico") == []
    assert foreign_countries("MIT, USA; DEMİRKIRAN; Oxford, UK; Northern Cyprus; Türkiye") == ["USA", "UK"]


def test_foreign_lines_joins_country_with_member():
    assert site.foreign_lines("Jane Doe, MIT\nUnited States\nAli Veli\nTurkey\nA. Rossi, Rome, Italy") == \
        ["Jane Doe, MIT, United States", "A. Rossi, Rome, Italy"]


# ------------------------------------------------------------------ yanlış dergi koruması
def test_search_result_must_be_the_same_journal():
    q = JournalQuery(title="International Journal of Electrical and Electronic Engineering & Telecommunications")
    assert not dergipark.same_journal(q, "Balkan Journal of Electrical and Computer Engineering", ["2147-284X"])
    assert dergipark.same_journal(q, "International Journal of Electrical and Electronic Engineering and "
                                     "Telecommunications", [None])
    assert not dergipark.same_journal(JournalQuery(issn="1234-5679", title="Aynı Ad"), "Aynı Ad", ["2147-284X"])
    assert dergipark.same_journal(JournalQuery(issn="2147-284x"), None, ["2147-284X"])


def test_dergipark_is_not_searched_when_site_is_given(tmp_path, monkeypatch):
    monkeypatch.setattr(dergipark, "slug_from_search", lambda *a: pytest.fail("arama yapılmamalı"))
    q = JournalQuery(title="X", homepage_url="https://example.org")
    assert dergipark.collect(None, q, tmp_path, tmp_path).status == "not_found"


# ------------------------------------------------------------------ dergi sitesi ayrıştırıcıları
def test_index_names_and_types():
    names, types, wos = journal_site.listed_indexes(
        "Abstracted in: Scopus, DOAJ, Emerging Sources Citation Index, Google Scholar, Crossref. Because cases differ.")
    assert names == ["Scopus", "Emerging Sources Citation Index", "DOAJ"]
    assert types == ["SCOPUS", "OTHER_INTERNATIONAL"] and wos == ["Emerging Sources Citation Index"]
    assert journal_site.listed_indexes("Google Scholar, Crossref, ResearchGate") == ([], [], [])


@pytest.mark.parametrize("text, year", [
    ("Volume 3 (2016)\nVolume 1, No. 1, October 2012", 2012), ("2014 - Cilt: 1", 2014),
    ("Volume 10 (2020)\nVolume 11 (2021)", None), ("Vol. 1 (2999)", None)])
def test_first_volume_year(text, year):
    assert journal_site.first_volume_year(text) == year


@pytest.mark.parametrize("text, year", [
    ("Online ISSN 1309-0127 · Open access since 2011", 2011), ("Since 1998", 1998), ("Founded in 1976", 1976),
    ("Published continuously since 2001", 2001), ("Başlangıç: 2009", 2009), ("Başlangıç\n2009", 2009),
    ("Trends in sea ice cover since 1978", None), ("Temperature change since the 1978 survey", None)])
def test_founding_year_is_not_read_from_article_titles(text, year):
    assert journal_site.founded_year(text) == year


@pytest.mark.parametrize("url, domain", [
    ("https://www.journals.elsevier.com/x", "elsevier.com"), ("https://fbe.ornek.edu.tr/a", "ornek.edu.tr"),
    ("https://example.org", "example.org"), ("http://journal.ornek.com.tr", "ornek.com.tr")])
def test_site_domain(url, domain):
    assert journal_site.site_domain(url) == domain


def test_home_candidates_know_open_journal_systems():
    assert journal_site.home_candidates("https://o.org/index.php/abc/article/view/12")[0] == "https://o.org/index.php/abc"


@pytest.mark.parametrize("text, expected", [("Verify you are human", True), ("Makale metni " * 200, False)])
def test_invisible_recaptcha_is_not_a_block(monkeypatch, text, expected):
    monkeypatch.setattr(journal_site, "detect_challenge", lambda page: True)
    assert journal_site.blocked(type("P", (), {"inner_text": lambda self, sel: text})()) is expected


def test_error_pages_are_not_evidence(monkeypatch):
    class FakePage:
        def goto(self, *a, **k):
            return type("R", (), {"status": 503})()
    monkeypatch.setattr(journal_site, "settle", lambda *a, **k: None)
    monkeypatch.setattr(journal_site, "blocked", lambda page: False)
    with pytest.raises(RuntimeError, match="503"):
        journal_site.open_url(FakePage(), "https://example.org")


# ------------------------------------------------------------------ kanıt kalemleri
@pytest.fixture
def journal_env(monkeypatch, isolated, tmp_path):
    """Redis yerine sözlük, tarayıcı yerine hazır görüntüler. calls: dergi sitesi kaç kez tarandı."""
    class FakeRedis(dict):
        def set(self, key, value, ex=None):
            self[key] = value.encode()

    store, calls = FakeRedis(), []
    shots = {"founded_year_screenshot": 1, "editorial_board_screenshot": 1}

    def fake_collect(q):
        calls.append(q)
        out = []
        for kind, marked in shots.items():
            if kind == "n":
                continue
            Image.new("RGB", (800, 400), "white").save(tmp_path / f"{kind}.png")
            stamp_header(tmp_path / f"{kind}.png", "https://d.org", "eski etiket")
            out.append(ShotOut(file=f"{kind}.png", label="x", url="https://d.org", evidence=kind, highlighted={"t": marked}))
        return JournalEvidenceReport(query=q, founded_year=2012,
                                     sources=[SourceResult(source="site", name="s", status="found", shots=out,
                                                           fields={"foreign_countries": ["Italy"][:shots.get("n", 1)]})])

    monkeypatch.setattr(site, "_redis", lambda: store)
    monkeypatch.setattr(collector, "collect_journal_evidence", fake_collect)
    return shots, calls


JOURNAL = JournalInfo(title="Örnek Dergi", issn="1234-5679", homepage_url="https://d.org")


def evidence(kind: EvidenceKind, label: str = "etiket") -> EvidenceItem:
    return EvidenceItem(order=3, kind=kind, label=label)


def test_items_are_filled_and_site_is_visited_once(journal_env, tmp_path):
    _, calls = journal_env
    for kind in (EvidenceKind.FOUNDED_YEAR_SCREENSHOT, EvidenceKind.EDITORIAL_BOARD_SCREENSHOT):
        item = evidence(kind)
        path = site.capture_journal_evidence(item, tmp_path / "o", journal=JOURNAL, data_year=2025)
        assert item.done and item.file_path == str(path) and path.is_file() and item.note is None
    assert len(calls) == 1 and calls[0].homepage_url == "https://d.org"


def test_combined_label_gives_two_page_pdf(journal_env, tmp_path):
    import pymupdf

    item = evidence(EvidenceKind.FOUNDED_YEAR_SCREENSHOT, "5 senedir yayınlandığı, editör kurulunun yabancı olduğu")
    path = site.capture_journal_evidence(item, tmp_path / "o", journal=JOURNAL, data_year=2025)
    with pymupdf.open(path) as doc:
        assert doc.page_count == 2
    assert [p.name for p in (tmp_path / "o").iterdir()] == [path.name]


def test_young_journal_is_noted(journal_env, tmp_path):
    item = evidence(EvidenceKind.FOUNDED_YEAR_SCREENSHOT)
    site.capture_journal_evidence(item, tmp_path, journal=JOURNAL, data_year=2015)
    assert "5 yıl koşulu sağlanmıyor" in item.note


def test_board_without_foreign_member_is_noted(journal_env, tmp_path):
    journal_env[0]["n"] = 0
    item = evidence(EvidenceKind.EDITORIAL_BOARD_SCREENSHOT, "editör/yayın kurulunun yabancı olduğunu gösteren kısım")
    site.capture_journal_evidence(item, tmp_path, journal=JOURNAL)
    assert "yabancı üye tespit edilemedi" in item.note


def test_unmarked_screenshot_is_not_accepted(journal_env, tmp_path):
    journal_env[0]["editorial_board_screenshot"] = 0
    item = evidence(EvidenceKind.EDITORIAL_BOARD_SCREENSHOT)
    with pytest.raises(GuidedStepRequired):
        site.capture_journal_evidence(item, tmp_path, journal=JOURNAL)
    assert not item.done and item.file_path is None


def test_other_kinds_are_refused(tmp_path):
    with pytest.raises(ValueError):
        site.capture_journal_evidence(evidence(EvidenceKind.INDEX_SCREENSHOT), tmp_path, journal=JOURNAL)
    with pytest.raises(ValueError):
        site.capture_journal_evidence(evidence(EvidenceKind.BOOK_PROOF_SCREENSHOT), tmp_path)


# ------------------------------------------------------------------ kitap
WORK = Publication(id="b", title="Bölüm", doi="10.9999/kitap")
INFO = book.BookInfo("Kurgusal Kitap", "Örnek Press", "London", ["9783161484100"])


def fake_book_site(monkeypatch, pages: dict[str, str], info: book.BookInfo = INFO):
    def open_url(page, url):
        page.url = url
        if url not in pages:
            raise RuntimeError("site HTTP 503 döndürdü")
        return pages[url]
    monkeypatch.setattr(book, "book_info", lambda work: info)
    monkeypatch.setattr(book, "open_url", open_url)
    monkeypatch.setattr(book, "blocked", lambda page: False)
    marked = []
    monkeypatch.setattr(book, "snap", lambda page, png, d, label, ev, terms, **k: (
        marked.extend(terms), Path(png).write_bytes(b"x"), ShotOut(file="b", label=label, url=page.url, evidence=ev))[-1])
    return marked


def test_book_isbn_is_marked(monkeypatch, tmp_path):
    marked = fake_book_site(monkeypatch, {"https://doi.org/10.9999/kitap": "Kurgusal Kitap ISBN 978-3-16-148410-0"})
    proof = book.collect_book_proof(type("P", (), {})(), WORK, tmp_path / "b.png")
    assert "978-3-16-148410-0" in marked and "Örnek Press (London)" in proof.notes[0]


def test_book_page_without_isbn_is_noted(monkeypatch, tmp_path):
    fake_book_site(monkeypatch, {"https://doi.org/10.9999/kitap": "KURGUSAL KİTAP, open access"})
    proof = book.collect_book_proof(type("P", (), {})(), WORK, tmp_path / "b.png")
    assert "ISBN yazmıyor" in proof.notes[0] and "9783161484100" in proof.notes[0]


def test_other_books_isbn_is_not_accepted(monkeypatch, tmp_path):
    fake_book_site(monkeypatch, {"https://doi.org/10.9999/kitap": "Başka kitap ISBN 978-0-306-40615-7"})
    monkeypatch.setattr(site, "_open_page", lambda: nullcontext(type("P", (), {})()))
    item = evidence(EvidenceKind.BOOK_PROOF_SCREENSHOT)
    with pytest.raises(GuidedStepRequired):
        site.capture_journal_evidence(item, tmp_path, work=WORK)
    assert not item.done


def test_turkish_isbn_is_flagged():
    assert "Türkiye" in book.book_notes(book.BookInfo("K", "Y", None, ["9786050000000"]))[0]


# ------------------------------------------------------------------ gerçek veriyle bulunan hatalar
def test_shortened_address_is_not_an_address():
    """TR Dizin uzun adresi 'https://dergipark.org.tr/tr/pub/oku...' diye kısaltır: 'oku' dergisi aranmamalı."""
    assert full_url("https://dergipark.org.tr/tr/pub/oku...") is None
    assert full_url(" https://dergipark.org.tr/tr/pub/okufbed ") == "https://dergipark.org.tr/tr/pub/okufbed"
    assert dergipark.slug_from_url("https://dergipark.org.tr/tr/pub/oku...") is None


def test_last_archive_page():
    base = "https://ornek.org/index.php/X/issue/archive"
    page = SimpleNamespace(evaluate=lambda _js: [f"{base}?issuesPage=2#issues", f"{base}?issuesPage=17#issues", base])
    assert journal_site.last_archive_page(page) == f"{base}?issuesPage=17#issues"
    assert journal_site.last_archive_page(SimpleNamespace(evaluate=lambda _js: [base])) is None


def test_pdf_falls_back_to_doi_page(monkeypatch, tmp_path):
    tried = []

    def download(url, dst):
        tried.append(url)
        if url != "https://doi.org/10.1/x":
            raise pipeline_evidence.PdfUnavailableError(url, ["yok"])
        return dst

    monkeypatch.setattr(pipeline_evidence, "download_pdf", download)
    sources = pipeline_evidence.Sources(tmp_path)
    work = Publication(id="1", title="Örnek", doi="10.1/x")
    assert sources._fetch(work, None, tmp_path / "a.pdf") == tmp_path / "a.pdf"
    assert tried == [None, "https://doi.org/10.1/x"]
    with pytest.raises(pipeline_evidence.PdfUnavailableError):
        sources._fetch(work.model_copy(update={"doi": None}), None, tmp_path / "b.pdf")


def test_oldest_issue_when_first_volume_is_not_online():
    text = "2013\nVol 11, No 2: February 2013\nVol 11, No 1: January 2013\n2014\nVol 12, No 1: January 2014"
    assert journal_site.first_volume_year(text) is None
    assert journal_site.oldest_issue(text) == (2013, "Vol 11, No 2: February 2013")
    assert journal_site.oldest_issue("arşiv boş") is None
