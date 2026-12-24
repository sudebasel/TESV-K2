"""Crossref: derginin son makalelerinin yayıncı (landing page) bağlantıları.

Dergi web sitesini ve DergiPark adresini ARAMA YAPMADAN bulmanın en güvenilir yolu: Crossref'e kayıtlı
DOI'lerin 'resource.primary.URL' alanı doğrudan yayıncının makale sayfasını gösterir.
Ücretsizdir; 'mailto' parametresiyle "polite pool"a girilir (CONTACT_EMAIL).
"""
from functools import lru_cache

import httpx

from app.config import get_settings


@lru_cache(maxsize=256)
def _links(issn: str) -> tuple[str, ...]:
    mailto = get_settings().contact_email or None
    try:
        r = httpx.get(f"https://api.crossref.org/journals/{issn}/works",
                      params={"rows": 10, "sort": "published", "order": "desc", **({"mailto": mailto} if mailto else {})},
                      timeout=20)
        r.raise_for_status()
    except httpx.HTTPError:
        return ()
    urls: list[str] = []
    for item in r.json().get("message", {}).get("items", []):
        for u in [item.get("resource", {}).get("primary", {}).get("URL", "")] + [
                link.get("URL", "") for link in item.get("link", [])]:
            if u.startswith("http") and u not in urls:
                urls.append(u)
    return tuple(urls)


def publisher_links(issns: list[str]) -> list[str]:
    """İlk sonuç veren ISSN'in yayıncı bağlantıları (boş liste: Crossref'te kayıt yok)."""
    for issn in issns:
        if links := _links(issn):
            return list(links)
    return []
