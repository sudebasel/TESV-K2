"""Başlık eşleştirme ve yayın türü sınıflandırma (Sorumlu: Öğrenci 1). Ağ erişimi yoktur."""
import re

from rapidfuzz import fuzz
from unidecode import unidecode

from app.models.schemas import WorkType

MIN_TITLE_SCORE = 92  # rapidfuzz.token_set_ratio (GOREV_DAGILIMI bölüm 8, madde 5)
MIN_LENGTH_RATIO = 0.6  # token_set_ratio alt kümeye 100 verir: "Solar energy" == "Solar energy in Burdur ..." olmasın
MAX_YEAR_DIFF = 1


def normalize_title(title: str) -> str:
    text = re.sub(r"<[^>]+>", " ", title)  # Crossref başlıklarında <i>, <sub> olabilir
    return re.sub(r"[^a-z0-9]+", " ", unidecode(text).lower()).strip()


def title_score(a: str, b: str) -> float:
    """0-100. Biri diğerinin kısa bir parçasıysa 0."""
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb or min(len(na), len(nb)) / max(len(na), len(nb)) < MIN_LENGTH_RATIO:
        return 0.0
    return fuzz.token_set_ratio(na, nb)


def _surnames(authors: list[str]) -> set[str]:
    """Ad biçimi kaynağa göre değişir ('O Gürsoy', 'Gürsoy, Oğuz'); baş harf dışındaki tüm parçalar alınır."""
    return {p for a in authors for p in normalize_title(a).split() if len(p) > 2}


def is_same_work(title_a: str, year_a: int | None, authors_a: list[str],
                 title_b: str, year_b: int | None, authors_b: list[str]) -> bool:
    if title_score(title_a, title_b) < MIN_TITLE_SCORE:
        return False
    if year_a and year_b and abs(year_a - year_b) > MAX_YEAR_DIFF:
        return False
    sa, sb = _surnames(authors_a), _surnames(authors_b)
    return not sa or not sb or bool(sa & sb)


# --------------------------------------------------------------------------- Makale / bildiri ayrımı
# unidecode + küçük harf uygulanmış kaynak adında aranır
PROCEEDINGS_WORDS = re.compile(
    r"\b(proceedings?|conferences?|symposi(?:um|a)|congress(?:es)?|workshops?"
    r"|kongre\w*|sempozyum\w*|konferans\w*|calistay\w*|bildiri\w*)\b"
)
# Adında "Proceedings" geçen ama hakemli DERGİ olan yayınlar. Yalnızca Crossref türü journal-article ise uygulanır.
PROCEEDINGS_NAMED_JOURNALS = re.compile(
    r"^(?:the )?proceedings of the (?:"
    r"national academy of sciences|royal society|ieee$|institution of (?:mechanical|civil) engineers"
    r"|american mathematical society|london mathematical society|edinburgh mathematical society"
    r"|nutrition society|geologists association|combustion institute|estonian academy|romanian academy"
    r"|indian academy of sciences|japan academy|yorkshire geological society|zoological society"
    r"|american philosophical society|biological society|entomological society)"
)
# Çoğunlukla bildiri basan ama tek tek ayırt edilemeyen seriler -> kullanıcı kontrol etsin
AMBIGUOUS_SERIES = re.compile(r"^procedia\b")
PREPRINT_VENUES = re.compile(r"\b(arxiv|biorxiv|medrxiv|ssrn|preprints?|research square|techrxiv|chemrxiv)\b")

_CROSSREF_TYPES = {
    "proceedings-article": WorkType.PROCEEDINGS, "proceedings": WorkType.PROCEEDINGS,
    "proceedings-series": WorkType.PROCEEDINGS,
    "book-chapter": WorkType.BOOK_CHAPTER, "book-section": WorkType.BOOK_CHAPTER,
    "book-part": WorkType.BOOK_CHAPTER, "reference-entry": WorkType.BOOK_CHAPTER,
    "book": WorkType.BOOK, "monograph": WorkType.BOOK, "edited-book": WorkType.BOOK,
    "reference-book": WorkType.BOOK,
    "dissertation": WorkType.THESIS, "posted-content": WorkType.PREPRINT,
    "report": WorkType.OTHER, "dataset": WorkType.OTHER, "peer-review": WorkType.OTHER,
    "component": WorkType.OTHER, "standard": WorkType.OTHER,
}
_OPENALEX_TYPES = {
    "book-chapter": WorkType.BOOK_CHAPTER, "book": WorkType.BOOK, "dissertation": WorkType.THESIS,
    "preprint": WorkType.PREPRINT, "report": WorkType.OTHER, "dataset": WorkType.OTHER,
    "peer-review": WorkType.OTHER, "conference-paper": WorkType.PROCEEDINGS,
}


def is_preprint_venue(venue: str | None) -> bool:
    return bool(venue and PREPRINT_VENUES.search(normalize_title(venue)))


def classify(crossref_type: str | None = None, openalex_type: str | None = None,
             source_type: str | None = None, venues: list[str] | None = None) -> WorkType:
    """Çalışmanın türü. Emin olunamıyorsa UNKNOWN (arayüzde 'Kontrol gerekli').

    venues: bilinen tüm kaynak adları (Crossref container-title + event, OpenAlex source, Scholar'daki ad).
    """
    names = [normalize_title(v) for v in venues or [] if v]
    from_crossref = _CROSSREF_TYPES.get(crossref_type or "")

    if from_crossref == WorkType.PROCEEDINGS or source_type == "conference":
        return WorkType.PROCEEDINGS
    known_journal = crossref_type == "journal-article" and any(PROCEEDINGS_NAMED_JOURNALS.search(n) for n in names)
    if not known_journal and any(PROCEEDINGS_WORDS.search(n) for n in names):
        return WorkType.PROCEEDINGS
    if any(AMBIGUOUS_SERIES.search(n) for n in names):
        return WorkType.UNKNOWN
    if from_crossref:
        return from_crossref
    if crossref_type == "journal-article":
        return WorkType.REVIEW if openalex_type == "review" else WorkType.JOURNAL_ARTICLE
    if openalex_type in _OPENALEX_TYPES:
        return _OPENALEX_TYPES[openalex_type]
    if source_type == "journal" and openalex_type in ("article", "review"):
        return WorkType.REVIEW if openalex_type == "review" else WorkType.JOURNAL_ARTICLE
    if not crossref_type and not openalex_type and names and all(is_preprint_venue(n) for n in names):
        return WorkType.PREPRINT
    return WorkType.UNKNOWN
