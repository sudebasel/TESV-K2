import pytest

from app.services.scholar import parsing


def test_author_search(html):
    first, second = parsing.parse_author_search(html("scholar_author_search.html"))
    assert (first.scholar_id, first.name, first.email_domain) == ("AAAAAAAAAAAJ", "Ahmet Yılmaz", "ornek.edu.tr")
    assert first.cited_by_total == 1412
    assert first.interests == ["Enerji", "Isı Pompaları"]
    assert first.photo_url == "https://scholar.google.com/citations/images/avatar_scholar_56.png"
    assert second.affiliation == "Deneme Tıp Fakültesi"
    assert second.email_domain is None and second.cited_by_total is None


def test_profile(html):
    a = parsing.parse_profile(html("scholar_profile.html"), "AAAAAAAAAAAJ")
    assert a.name == "Ahmet Yılmaz" and a.cited_by_total == 1412
    assert a.affiliation == "Örnek Üniversitesi, Makine Mühendisliği"
    assert a.email_domain == "ornek.edu.tr" and a.interests == ["Enerji"]


def test_publications(html):
    first, second = parsing.parse_publications(html("scholar_profile.html"))
    assert first.id == "AAAAAAAAAAAJ:pub1"
    assert first.authors == ["A Yılmaz", "M Kaya"]  # "..." yazar sayılmaz
    assert (first.venue, first.volume, first.issue, first.pages, first.year) == (
        "Örnek Enerji Dergisi", "12", "3", "100-110", 2026)
    assert first.cited_by_count == 15 and parsing.cites_id(first.cited_by_url) == "111222333,444555"
    assert second.year is None and second.cited_by_count == 0 and second.cited_by_url is None


def test_citing_works(html):
    a, b, c = parsing.parse_citing_works(html("scholar_cites.html"), "p1", 2026)
    assert a.title == "A review of unusual traffic in heat networks"
    assert (a.authors, a.venue, a.year) == (["A Yılmaz", "B Demir"], "Demo Journal of Energy", 2026)
    assert a.pdf_url == "https://example.org/a.pdf" and a.cited_by_count == 4
    assert (b.title, b.venue, b.year) == ("Demo book", None, 2026)
    assert (c.title, c.scholar_url) == ("Bağlantısız kayıt", None)
    assert c.venue == "Örnek Kongresi Bildiriler Kitabı" and c.cited_publication_id == "p1"


def test_block_detection(html):
    assert parsing.is_blocked(html("scholar_captcha.html"))
    assert parsing.is_blocked("<html></html>", "https://www.google.com/sorry/index?continue=x")
    assert parsing.is_blocked("<p>Our systems have detected unusual traffic</p>")
    assert not parsing.is_blocked(html("scholar_cites.html"))  # makale başlığındaki "unusual traffic" engel değildir


@pytest.mark.parametrize("query,candidate,expected", [
    ("Ahmet Yılmaz", "Ahmet YILMAZ", True),
    ("Ahmet Yılmaz", "Prof. Dr. Ahmet Yilmaz", True),
    ("Ahmet Can Yılmaz", "Ahmet Yılmaz", True),
    ("Ahmet Yılmaz", "A Yılmaz", True),
    ("Ahmet Yılmaz", "Ali Yılmaz", False),
    ("Can Yılmaz", "Cem Yılmaz", False),
    ("Ahmet Yılmaz", "M Yılmaz", False),
])
def test_name_matches(query, candidate, expected):
    assert parsing.name_matches(query, candidate) is expected


@pytest.mark.parametrize("text,expected", [
    ("Energy 250, 123456", {"venue": "Energy", "volume": "250", "issue": None, "pages": "123456"}),
    ("Demo Üniversitesi", {"venue": "Demo Üniversitesi"}),
    ("Kongre 2015", {"venue": "Kongre 2015"}),  # yıl cilt sanılmaz
    (None, {"venue": None}),
])
def test_venue(text, expected):
    assert parsing.parse_venue(text) == expected
