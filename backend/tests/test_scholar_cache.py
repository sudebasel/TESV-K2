import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session
from tenacity import wait_none

from app.services import cache

URL = "https://api.example.org/works"


@pytest.fixture
def server(isolated, monkeypatch):
    """httpx.get yerine sıradaki yanıtı veren sahte sunucu; çağrıları sayar."""
    calls, replies = [], []

    def fake_get(url, params=None, **_):
        calls.append((url, params))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(reply[0], text=reply[1], request=httpx.Request("GET", url))

    monkeypatch.setattr(cache.httpx, "get", fake_get)
    monkeypatch.setattr(cache, "RETRY_WAIT", wait_none())
    return calls, replies


def test_second_request_comes_from_database(server):
    calls, replies = server
    replies.append((200, '{"a": 1}'))
    assert cache.cached_json(URL, {"q": "x"}) == {"a": 1}
    assert cache.cached_json(URL, {"q": "x"}) == {"a": 1}
    assert len(calls) == 1


def test_expired_entry_is_fetched_again(server, isolated):
    calls, replies = server
    replies += [(200, "eski"), (200, "yeni")]
    assert cache.cached_get(URL) == "eski"
    with Session(cache._engine(isolated.database_url)) as s:
        s.execute(update(cache.HttpCache).values(fetched_at=datetime.now(timezone.utc) - timedelta(hours=73)))
        s.commit()
    assert cache.cached_get(URL) == "yeni"
    assert len(calls) == 2


def test_retries_then_succeeds(server):
    calls, replies = server
    replies += [(503, ""), httpx.ConnectError("x"), (200, "ok")]
    assert cache.cached_get(URL) == "ok"
    assert len(calls) == 3


def test_errors_are_not_cached_and_hide_secrets(server):
    calls, replies = server
    replies += [(429, "")] * 3 + [(200, "ok")]
    params = {"q": "x", "api_key": "GIZLI", "mailto": "kisi@example.org"}
    with pytest.raises(cache.FetchError) as e:
        cache.cached_get(URL, params)
    assert e.value.status == 429
    assert "GIZLI" not in str(e.value) and "kisi" not in str(e.value) and "q=x" in str(e.value)
    assert cache.cached_get(URL, params) == "ok"
    assert calls[-1][1]["api_key"] == "GIZLI"  # istekte gerçekten gönderilir


def test_not_found_is_none_and_cached(server):
    calls, replies = server
    replies.append((404, "yok"))
    assert cache.cached_get(URL) is None
    assert cache.cached_get(URL) is None
    assert len(calls) == 1


def test_works_without_database(server, isolated, monkeypatch):
    monkeypatch.setattr(isolated, "database_url", "sqlite:////olmayan/klasor/x.db")
    server[1].append((200, "ok"))
    assert cache.cached_get(URL) == "ok"


def test_polite_delay_waits_between_requests(isolated, monkeypatch):
    monkeypatch.setattr(isolated, "scrape_min_delay_sec", 0.2)
    monkeypatch.setattr(isolated, "scrape_max_delay_sec", 0.25)
    cache.polite_delay("a.example")  # ilk istek beklemez
    start = time.monotonic()
    cache.polite_delay("b.example")  # başka site beklemez
    assert time.monotonic() - start < 0.15
    cache.polite_delay("a.example")
    assert time.monotonic() - start >= 0.15
