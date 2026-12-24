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
