"""Uçtan uca tarayıcı testi: yazar -> işlem -> yıl -> giriş -> belge (mock mod, çalışan servisler gerekir).

Varsayılan test çalıştırmasında atlanır. Çalıştırma:
  docker compose exec -e E2E_BASE_URL=http://frontend:5173 backend pytest tests/test_api_e2e.py -q
"""
import os
import re
import zipfile

import pytest
from playwright.sync_api import Page, expect, sync_playwright

from app.pipeline.mock_evidence import draw_article
from app.services.scholar.mock_provider import MockProvider

BASE = os.environ.get("E2E_BASE_URL")
pytestmark = pytest.mark.skipif(not BASE, reason="E2E_BASE_URL tanımlı değil")
TIMEOUT = 60_000


@pytest.fixture(params=[1280, 375], ids=["masaustu", "telefon"])
def page(request):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport={"width": request.param, "height": 850}, accept_downloads=True).new_page()
        page.set_default_timeout(TIMEOUT)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        yield page
        assert not errors
        browser.close()


def _to_results(page: Page, action: str) -> None:
    page.goto(BASE)
    page.get_by_label("Ad ve soyad").fill("Ahmet Yılmaz")
    page.get_by_role("button", name="Ara", exact=True).click()
    page.get_by_role("button", name=re.compile("Mehmet Akif Ersoy")).click()
    page.get_by_role("button", name=re.compile(action)).click()
    page.get_by_role("button", name=re.compile(r"^\D*2026")).click()
    page.get_by_role("button", name="Taramaya geç").click()
    expect(page.get_by_role("button", name="Belgeleri hazırla")).to_be_visible(timeout=TIMEOUT)


def _no_sideways_scroll(page: Page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "sayfa yana kayıyor"


def test_articles_from_author_to_zip(page, tmp_path):
    _to_results(page, "Makale belgelerini")
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Belgeleri hazırla").click()
    expect(page.get_by_role("heading", name="Belgeler hazırlandı")).to_be_visible(timeout=TIMEOUT)

    waiting = page.get_by_role("listitem").filter(has_text="Household acceptance").last
    expect(waiting.get_by_role("button", name="PDF yükle")).to_be_visible()
    _no_sideways_scroll(page)
    p8 = next(p for p in MockProvider().list_publications("MOCK_AY_MAKU") if p.id == "p8")
    page.get_by_label(re.compile("Dosya yükle: 1.sayfa")).set_input_files(draw_article(p8, None, tmp_path / "makale.pdf"))
    expect(page.get_by_role("button", name="PDF yükle")).to_have_count(0)

    page.get_by_role("button", name="Önizle").first.click()
    expect(page.get_by_title("PDF önizleme")).to_be_visible()
    page.get_by_role("button", name="Önizlemeyi kapat").click()
    with page.expect_download() as download:
        page.get_by_role("link", name="Tümünü indir (ZIP)").click()
    names = zipfile.ZipFile(download.value.path()).namelist()
    assert any("Household-acceptance" in n for n in names)

    page.get_by_role("button", name="Önceki işlerim").click()
    expect(page.get_by_role("button", name=re.compile("2026 makaleleri")).first).to_be_visible()
    _no_sideways_scroll(page)


def test_manual_fix_then_citation_documents(page):
    _to_results(page, "Atıf belgelerini")
    row = page.get_by_role("listitem").filter(has_text="Notes on small scale gasifiers")
    expect(row.get_by_role("checkbox")).to_be_disabled()
    row.get_by_role("button", name="Tür ve dizini düzelt").click()
    row.get_by_label("Çalışmanın türü").select_option("journal_article")
    row.get_by_label("Derginin dizini").select_option("SCIE")
    row.get_by_role("button", name="Kararı yeniden hesapla").click()
    expect(row.get_by_role("checkbox")).to_be_checked()
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Belgeleri hazırla").click()
    expect(page.get_by_role("heading", name="Belgeler hazırlandı")).to_be_visible(timeout=TIMEOUT)
    ready = page.get_by_role("region", name="Hazırlanan belgeler")
    expect(ready.get_by_text("Notes on small scale gasifiers")).to_be_visible()
