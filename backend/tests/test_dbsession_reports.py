"""WoS / Scopus atıf raporu akışı: gerçek Chromium + taklit sayfalar (siteye istek atılmaz).

Taklit sayfalar kılavuz s.10-13'teki öğeleri (filtre bölümleri, 'Refined By' satırı, sorgu kutusu, sayfalama) içerir;
gerçek sitelerin birebir kopyası DEĞİLDİR. Amaç akış mantığını (doğrulama, elle adım, sayfalama) korumaktır.
"""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from app.services.dbsession import scopus, wos
from app.services.dbsession.common import GuidedStepRequired

EID = "2-s2.0-85000000001"
WOS = "https://www.webofscience.com/wos/woscc"


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def ctx(chromium, monkeypatch):
    context = chromium.new_context(viewport={"width": 1200, "height": 800})
    context.set_default_timeout(20_000)
    for module in (wos, scopus):
        monkeypatch.setattr(module, "find_page", lambda c, db: None)
        monkeypatch.setattr(module, "settle", lambda page, **kw: page.wait_for_timeout(150))
    monkeypatch.setattr(wos, "OPTION_WAIT_MS", 400)
    yield context
    context.close()


def serve(context, html_for) -> None:
    context.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8",
                                                      body=html_for(route.request.url)))


# --------------------------------------------------------------------------- Scopus
def scopus_site(total: int, per_page: int = 10):
    def html(url: str) -> str:
        if "record/display" in url:
            return "<a href='/authid/detail.uri?authorId=777'>Örnek, A.</a>"
        if "REFEID" not in url:
            return f"<p>1 document found</p><a href='/record?eid={EID}'>yayın</a>"
        if not total:
            return "<p>No documents were found</p>"
        return f"""<p>{total} documents found</p>
          <div>REFEID ( {EID} ) AND PUBYEAR IS 2026 AND PUBSTAGE ( final ) AND DOCTYPE ( ar OR re ) AND NOT AU-ID ( 777 )</div>
          <ul id=l></ul><button id=n>Next</button><script>
          let p = 0; const draw = () => {{ l.innerHTML = ''; n.disabled = (p + 1) * {per_page} >= {total};
            for (let i = p * {per_page}; i < Math.min({total}, (p + 1) * {per_page}); i++)
              l.innerHTML += '<li data-eid="2-s2.0-9' + String(i).padStart(9, '0') + '">atıf ' + i + '</li>'; }};
          n.onclick = () => {{ p++; draw(); }}; draw();</script>"""
    return html


def scopus_report(ctx, tmp_path: Path):
    return scopus.citing_report(ctx, "10.1/x", "Yayın", "Ayşe Örnek", 2026, tmp_path / "s.png")


def test_scopus_more_than_ten_citations_captures_every_page(ctx, tmp_path):
    serve(ctx, scopus_site(23))
    r = scopus_report(ctx, tmp_path)
    assert r.result_count == 23 and len(r.extra_pages) == 2
    assert all(p.is_file() for p in [r.png_path, *r.extra_pages])
    assert r.applied_filters == ["PUBYEAR IS 2026", "PUBSTAGE(final)", "DOCTYPE(ar OR re)", "NOT AU-ID"]
    assert not any("doğrulanamadı" in n for n in r.notes)


def test_scopus_zero_citations(ctx, tmp_path):
    serve(ctx, scopus_site(0))
    r = scopus_report(ctx, tmp_path)
    assert r.result_count == 0 and any("atıf bulunamadı" in n for n in r.notes)


def test_scopus_unreadable_result_page_becomes_guided_step(ctx, tmp_path):
    serve(ctx, lambda url: "<p>Sign in</p>" if "REFEID" in url else scopus_site(3)(url))
    with pytest.raises(GuidedStepRequired) as e:
        scopus_report(ctx, tmp_path)
    assert any("PUBYEAR IS 2026" in step for step in e.value.instructions)
    assert not (tmp_path / "s.png").exists()  # boş sayfa kanıt diye kaydedilmez


# --------------------------------------------------------------------------- WoS
FACETS = {"Document Types": ["Article", "Early Access", "Proceedings Paper"], "Researcher Profiles": ["Örnek, Ayşe"],
          "Web of Science Index": ["Science Citation Index Expanded (SCI-EXPANDED)"], "Publication Years": ["2026", "2025"]}


def wos_site(facets: dict, broken: str = "", citations: int = 7):
    def html(url: str) -> str:
        if "advanced-search" in url:
            return f"<textarea></textarea><button onclick=\"location='{WOS}/summary/q/relevance/1'\">Search</button>"
        if "/summary/q/" in url:
            return f"<a data-ta='summary-record-title-link' href='{WOS}/full-record/1'>Yayın</a>"
        if "full-record" in url:
            return (f"<a href='{WOS}/citing-summary/c/relevance/1'>{citations} Citations</a>" if citations
                    else "<div>0</div><div>Citations</div>")
        sections = "".join(
            f"<section><h3 onclick=\"this.nextElementSibling.hidden ^= 1\">{title}</h3><div hidden>" + "".join(
                f"<label><input type=checkbox data-f='{title}' value='{o}'>{o}</label>" for o in options) + "</div></section>"
            for title, options in facets.items())
        return f"""<h1>{citations} results cited: Yayın</h1><p id=r>Refined By:</p>{sections}
          <button onclick="go('NOT ')">Exclude</button><button onclick="go('')">Refine</button><script>
          const go = not => {{ for (const c of document.querySelectorAll(':checked')) {{
            if (c.dataset.f !== '{broken}') r.innerText += ' ' + not + c.dataset.f + ': ' + c.value; c.checked = false; }}
            document.querySelectorAll('section div').forEach(d => d.hidden = true); }};</script>"""
    return html


def wos_report(ctx, tmp_path: Path):
    return wos.citing_report(ctx, "10.1/x", "Yayın", "Örnek, Ayşe", 2026, "SCIE", tmp_path / "w.png")


def test_wos_applies_guide_filters_in_order(ctx, tmp_path):
    serve(ctx, wos_site(FACETS))
    r = wos_report(ctx, tmp_path)
    assert r.png_path.is_file() and r.result_count == 7 and r.notes == []
    assert [f.split(":")[0] for f in r.applied_filters] == [
        "NOT Document Types", "NOT Document Types", "NOT Researcher Profiles", "Web of Science Index",
        "Publication Years"]


def test_wos_missing_options_are_noted_not_failed(ctx, tmp_path):
    serve(ctx, wos_site(FACETS | {"Document Types": ["Article"]}))
    r = wos_report(ctx, tmp_path)
    assert len(r.applied_filters) == 3 and any("Early Access" in n for n in r.notes)


def test_wos_filter_that_did_not_apply_is_left_to_the_user(ctx, tmp_path):
    """Tıklama başarılı görünse de 'Refined By' satırında yoksa uygulanmış sayılmaz; yalnız eksik adım istenir."""
    serve(ctx, wos_site(FACETS, broken="Publication Years"))
    with pytest.raises(GuidedStepRequired) as e:
        wos_report(ctx, tmp_path)
    assert "Publication Years -> 2026 -> Refine" in e.value.instructions
    assert len(e.value.instructions) == 2


def test_wos_uncited_publication_reports_zero(ctx, tmp_path):
    serve(ctx, wos_site(FACETS, citations=0))
    assert wos_report(ctx, tmp_path).result_count == 0
