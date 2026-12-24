from app.services.dbsession.scopus import citing_query, query_url


def test_scopus_citing_query_applies_guide_filters():
    q = citing_query("2-s2.0-84962630852", 2026, "55931223000")
    assert "REFEID(2-s2.0-84962630852)" in q
    assert "PUBYEAR IS 2026" in q  # yıl sınırlaması (s.13 m.3)
    assert "PUBSTAGE(final)" in q  # Article in Press hariç (s.13 m.1)
    assert "NOT AU-ID(55931223000)" in q  # kendine atıf hariç (s.13 m.2)
    assert "DOCTYPE(ar OR re)" in q  # bildiri içindeki atıflar hariç


def test_scopus_query_url_is_encoded():
    assert query_url("DOI(10.1/x)").startswith("https://www.scopus.com/results/results.uri?")


def test_limited_session_does_not_open_citation_gate(monkeypatch):
    """ORCID ile girişli ama kurum aboneliği olmayan WoS (free session) atıf taramasına izin vermez."""
    from app.services.dbsession import browser

    statuses = {
        "wos": {"logged_in": True, "access": "limited"},
        "scopus": {"logged_in": False, "access": None},
        "dergipark": {"logged_in": True, "access": "full"},  # atıf kaynağı değil
    }
    monkeypatch.setattr(browser, "get_status", lambda k: statuses[k])
    assert browser.logged_in_databases() == []
    statuses["scopus"] = {"logged_in": True, "access": "full"}
    assert browser.logged_in_databases() == ["scopus"]


def test_ensure_fresh_session_accepts_valid_full_access(monkeypatch):
    from app.services.dbsession import browser

    monkeypatch.setattr(browser, "probe_session", lambda k: {
        "database": k, "logged_in": True, "access": "full", "detail": "Erişim doğrulandı."})
    status = browser.ensure_fresh_session("scopus")
    assert status["logged_in"] is True
    assert status["access"] == "full"


def test_ensure_fresh_session_raises_when_session_expired(monkeypatch):
    import pytest

    from app.services.dbsession import browser

    monkeypatch.setattr(browser, "probe_session", lambda k: {
        "database": k, "logged_in": False, "access": None, "detail": "Giriş sayfası açık değil."})
    with pytest.raises(browser.DbLoginRequired, match="tekrar giriş"):
        browser.ensure_fresh_session("wos")


def test_ensure_fresh_session_raises_when_citation_access_is_limited(monkeypatch):
    import pytest

    from app.services.dbsession import browser

    monkeypatch.setattr(browser, "probe_session", lambda k: {
        "database": k, "logged_in": True, "access": "limited", "detail": "free session"})
    with pytest.raises(browser.DbLoginRequired, match="aboneli"):
        browser.ensure_fresh_session("wos")


def _probe(monkeypatch, verdict, previous):
    """probe_session'ı sahte sekmeyle çalıştırır; (sonuç, sekme) döndürür."""
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    from app.services.dbsession import browser

    page = MagicMock(url="https://www.scopus.com/x")
    ctx = MagicMock()
    ctx.new_page.return_value = page

    @contextmanager
    def fake_context():
        yield ctx

    monkeypatch.setattr(browser, "shared_context", fake_context)
    monkeypatch.setattr(browser.time, "sleep", lambda s: None)
    monkeypatch.setattr(browser, "evaluate_access", lambda p, db: verdict)
    monkeypatch.setattr(browser, "get_status", lambda k: previous)
    monkeypatch.setattr(browser, "save_status", lambda k, ok, method, detail, url, access=None: {
        "logged_in": ok, "access": access, "method": method, "detail": detail})
    return browser.probe_session("scopus"), page


def test_probe_reloads_site_in_its_own_tab_and_closes_it(monkeypatch):
    stale = {"logged_in": True, "access": "full", "method": "institution"}
    status, page = _probe(monkeypatch, (False, None, "Erişim görünmüyor ('Scopus Preview'). Giriş yapın."), stale)
    assert status["logged_in"] is False  # Redis'teki eski "giriş yapıldı" bilgisine güvenilmez
    page.goto.assert_called_once()
    page.close.assert_called_once()


def test_probe_keeps_manual_confirmation_only_when_nothing_denies_it(monkeypatch):
    from app.services.dbsession.browser import UNVERIFIED

    manual = {"logged_in": True, "access": "full", "method": "manual"}
    assert _probe(monkeypatch, (False, None, UNVERIFIED), manual)[0] == manual
    assert _probe(monkeypatch, (False, None, "Erişim görünmüyor."), manual)[0]["logged_in"] is False


def test_institution_password_only_goes_to_the_users_own_university():
    from app.services.dbsession.institution import _same_org

    assert _same_org("a@mehmetakif.edu.tr", "kimlik.mehmetakif.edu.tr")
    assert _same_org("a@ogr.mehmetakif.edu.tr", "kimlik.mehmetakif.edu.tr")
    assert not _same_org("a@mehmetakif.edu.tr", "kimlik.baska.edu.tr")
    assert not _same_org("a@mehmetakif.edu.tr", "mehmetakif.edu.tr.kotu.com")
