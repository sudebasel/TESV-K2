"""OpenAlex / Crossref / Unpaywall istemcileri (Sorumlu: Öğrenci 1). Tüm istekler services.cache üzerinden gider."""
import re
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import quote

from app.config import get_settings
from app.services.cache import cached_json

OPENALEX = "https://api.openalex.org"
CROSSREF = "https://api.crossref.org"
UNPAYWALL = "https://api.unpaywall.org/v2"
PAGE_SIZE = 100
MAX_CITING_PAGES = 20


@dataclass
class Record:
    """Bir kaynağın aynı çalışma hakkında söyledikleri (ortak biçim)."""

    title: str
    authors: list[str] = field(default_factory=list)
    doi: str | None = None
    kind: str | None = None  # kaynağın kendi tür adı: journal-article, article, book-chapter ...
    print_year: int | None = None
    online_year: int | None = None
    any_year: int | None = None  # tarihin türü bilinmiyorsa
    venues: list[str] = field(default_factory=list)
    issn: str | None = None
    eissn: str | None = None
    publisher: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    pdf_url: str | None = None
    landing_url: str | None = None
    # yalnızca OpenAlex
    openalex_id: str | None = None
    source_id: str | None = None
    source_type: str | None = None

    @property
    def year(self) -> int | None:
        return self.print_year or self.online_year or self.any_year


def clean_doi(value: str | None) -> str | None:
    """'https://doi.org/10.1/ABC' -> '10.1/abc'"""
    m = re.search(r"10\.\d{4,9}/\S+", value or "")
    return m.group(0).rstrip(".,;)").lower() if m else None


def _pages(first: str | None, last: str | None) -> str | None:
    return f"{first}-{last}" if first and last and first != last else first or last


# --------------------------------------------------------------------------- Crossref
def _crossref_params(**params) -> dict:
    mail = get_settings().contact_email
    return {**params, **({"mailto": mail} if mail else {})}


def _date_year(value: dict | None) -> int | None:
    parts = (value or {}).get("date-parts") or [[None]]
    return parts[0][0] if parts[0] else None


def parse_crossref(item: dict) -> Record:
    issue = item.get("journal-issue") or {}
    issns = {t.get("type"): t.get("value") for t in item.get("issn-type") or []}
    plain = item.get("ISSN") or []
    event = (item.get("event") or {}).get("name")
    title = (item.get("title") or [""])[0]
    if item.get("subtitle"):
        title = f"{title}: {item['subtitle'][0]}"
    return Record(
        title=unescape(title),  # Crossref'te "&amp;" gibi HTML kalıntıları bulunur
        authors=[n for a in item.get("author") or []
                 if (n := " ".join(filter(None, [a.get("given"), a.get("family")])) or a.get("name"))],
        doi=clean_doi(item.get("DOI")),
        kind=item.get("type"),
        print_year=_date_year(item.get("published-print")) or _date_year(issue.get("published-print")),
        online_year=_date_year(item.get("published-online")) or _date_year(issue.get("published-online")),
        any_year=_date_year(item.get("published")) or _date_year(item.get("issued")),
        venues=[unescape(v) for v in [*(item.get("container-title") or []), event] if v],
        issn=issns.get("print") or (None if issns else next(iter(plain), None)),
        eissn=issns.get("electronic"),
        publisher=item.get("publisher"),
        volume=item.get("volume"),
        issue=item.get("issue") or issue.get("issue"),
        pages=item.get("page") or item.get("article-number"),
        landing_url=((item.get("resource") or {}).get("primary") or {}).get("URL"),
    )


def crossref_by_doi(doi: str) -> Record | None:
    data = cached_json(f"{CROSSREF}/works/{quote(doi, safe='/')}", _crossref_params())
    return parse_crossref(data["message"]) if data else None


def crossref_search(title: str) -> list[Record]:
    data = cached_json(f"{CROSSREF}/works", _crossref_params(**{"query.bibliographic": title, "rows": 5}))
    return [parse_crossref(i) for i in (data or {}).get("message", {}).get("items", []) if i.get("title")]


# --------------------------------------------------------------------------- OpenAlex
def _openalex_params(**params) -> dict:
    key = get_settings().openalex_api_key
    return {**params, **({"api_key": key} if key else {})}


def short_id(openalex_url: str | None) -> str | None:
    """'https://openalex.org/W123' -> 'W123'"""
    return openalex_url.rstrip("/").rsplit("/", 1)[-1] if openalex_url else None


def parse_openalex(work: dict) -> Record:
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    biblio = work.get("biblio") or {}
    issn_l, all_issns = source.get("issn_l"), source.get("issn") or []
    return Record(
        title=work.get("title") or work.get("display_name") or "",
        authors=[n for a in work.get("authorships") or []
                 if (n := a.get("raw_author_name") or (a.get("author") or {}).get("display_name"))],
        doi=clean_doi(work.get("doi")),
        kind=work.get("type"),
        any_year=work.get("publication_year"),
        venues=[v for v in (source.get("display_name"), location.get("raw_source_name")) if v],
        issn=issn_l,
        eissn=next((i for i in all_issns if i != issn_l), None),
        publisher=source.get("host_organization_name"),
        volume=biblio.get("volume"),
        issue=biblio.get("issue"),
        pages=_pages(biblio.get("first_page"), biblio.get("last_page")),
        pdf_url=(work.get("best_oa_location") or {}).get("pdf_url") or location.get("pdf_url"),
        landing_url=location.get("landing_page_url"),
        openalex_id=short_id(work.get("id")),
        source_id=short_id(source.get("id")),
        source_type=source.get("type"),
    )


def openalex_by_doi(doi: str) -> Record | None:
    data = cached_json(f"{OPENALEX}/works/doi:{quote(doi, safe='/')}", _openalex_params())
    return parse_openalex(data) if data else None


def openalex_search(title: str) -> list[Record]:
    # Virgül, | ve : OpenAlex sorgu sözdiziminde özel anlam taşır
    query = re.sub(r"[^\w\s\-]", " ", title)
    data = cached_json(f"{OPENALEX}/works", _openalex_params(search=re.sub(r"\s+", " ", query).strip(),
                                                              **{"per-page": 5}))
    return [parse_openalex(w) for w in (data or {}).get("results", [])]


def openalex_citing(work_id: str, year: int) -> list[Record]:
    """work_id çalışmasına, verilen yılda atıf yapanlar (tüm sayfalar)."""
    records: list[Record] = []
    for page in range(1, MAX_CITING_PAGES + 1):
        data = cached_json(f"{OPENALEX}/works", _openalex_params(
            filter=f"cites:{work_id},publication_year:{year}", page=page, **{"per-page": PAGE_SIZE})) or {}
        results = data.get("results", [])
        records += [parse_openalex(w) for w in results]
        if len(results) < PAGE_SIZE or len(records) >= (data.get("meta") or {}).get("count", 0):
            break
    return records


def openalex_source_homepage(source_id: str) -> str | None:
    data = cached_json(f"{OPENALEX}/sources/{source_id}", _openalex_params())
    return (data or {}).get("homepage_url")


# --------------------------------------------------------------------------- Unpaywall
def unpaywall_pdf(doi: str) -> str | None:
    mail = get_settings().contact_email
    if not mail:  # Unpaywall e-postasız istek kabul etmez
        return None
    data = cached_json(f"{UNPAYWALL}/{quote(doi, safe='/')}", {"email": mail}) or {}
    locations = [data.get("best_oa_location") or {}, *(data.get("oa_locations") or [])]
    return next((loc["url_for_pdf"] for loc in locations if loc.get("url_for_pdf")), None)
