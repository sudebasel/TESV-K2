"""Ortak test ayarları: testler ağa, Postgres'e ve /data klasörüne dokunmaz."""
from pathlib import Path

import pytest

from app.config import get_settings

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def html():
    return lambda name: (FIXTURES / "html" / name).read_text("utf-8")


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """Geçici SQLite önbelleği, geçici veri klasörü, beklemesiz hız sınırlayıcı."""
    s = get_settings()
    for name, value in {
        "database_url": f"sqlite:///{tmp_path / 'cache.db'}", "data_dir": tmp_path,
        "scrape_min_delay_sec": 0, "scrape_max_delay_sec": 0, "cache_ttl_hours": 72,
        "contact_email": "test@example.org", "openalex_api_key": "", "serpapi_key": "",
    }.items():
        monkeypatch.setattr(s, name, value)
    return s
