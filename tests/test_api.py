from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import update

import app.main as main
from app.db import Link
from tests.conftest import flush_clicks


def create(client, **body):
    return client.post("/api/links", json={"url": "https://example.com/a/long/path?q=1"} | body)


def test_create_and_redirect(client):
    r = create(client)
    assert r.status_code == 201
    link = r.json()
    assert len(link["code"]) == 7 and link["short_url"] == f"http://sho.rt/{link['code']}"
    assert link["delete_token"] and link["is_custom"] is False

    r = client.get(f"/{link['code']}", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "https://example.com/a/long/path?q=1"
    assert r.headers["x-cache"] == "HIT"  # write-through on create


def test_cache_miss_then_hit(client):
    code = create(client).json()["code"]
    client.portal.call(main.app.state.cache.delete, code)
    assert client.get(f"/{code}", follow_redirects=False).headers["x-cache"] == "MISS"
    assert client.get(f"/{code}", follow_redirects=False).headers["x-cache"] == "HIT"


def test_unknown_code_is_negatively_cached(client):
    r1 = client.get("/doesnotexist", follow_redirects=False)
    r2 = client.get("/doesnotexist", follow_redirects=False)
    assert r1.status_code == r2.status_code == 404
    assert r1.headers["x-cache"] == "MISS" and r2.headers["x-cache"] == "HIT"


def test_claiming_alias_overrides_negative_cache(client):
    assert client.get("/launch-day", follow_redirects=False).status_code == 404
    assert create(client, custom_alias="launch-day").status_code == 201
    assert client.get("/launch-day", follow_redirects=False).status_code == 302


def test_custom_alias(client):
    r = create(client, custom_alias="my-launch")
    assert r.status_code == 201 and r.json()["code"] == "my-launch" and r.json()["is_custom"]
    assert create(client, custom_alias="my-launch").status_code == 409


@pytest.mark.parametrize("alias", ["ab", "bad alias", "api", "docs", "x" * 40, "semi;colon"])
def test_invalid_alias(client, alias):
    assert create(client, custom_alias=alias).status_code == 422


@pytest.mark.parametrize("url", ["not a url", "ftp://example.com/file", "javascript:alert(1)", "http://sho.rt/abc"])
def test_invalid_urls(client, url):
    assert client.post("/api/links", json={"url": url}).status_code == 422


def test_unknown_fields_rejected(client):
    assert create(client, owner="me").status_code == 422


def test_collision_is_retried(client, monkeypatch):
    first = create(client, custom_alias="AAAAAAA").json()
    codes = iter(["AAAAAAA", "AAAAAAA", "BBBBBBB", "CCCCCCC", "DDDDDDD"])
    monkeypatch.setattr(main, "random_code", lambda length: next(codes))
    r = create(client)
    assert r.status_code == 201 and r.json()["code"] == "BBBBBBB"
    assert first["code"] == "AAAAAAA"


def test_gives_up_after_max_attempts(client, monkeypatch):
    create(client, custom_alias="SAMESAME")
    monkeypatch.setattr(main, "random_code", lambda length: "SAMESAME")
    assert create(client).status_code == 503


def test_expiry_returns_410(client):
    code = create(client, expires_in_seconds=3600).json()["code"]
    assert client.get(f"/{code}", follow_redirects=False).status_code == 302

    async def expire():
        async with main.app.state.sessionmaker() as s:
            await s.execute(update(Link).where(Link.code == code)
                            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await s.commit()
        await main.app.state.cache.delete(code)

    client.portal.call(expire)
    assert client.get(f"/{code}", follow_redirects=False).status_code == 410


def test_expiry_validation(client):
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    assert create(client, expires_at=past).status_code == 422
    assert create(client, expires_in_seconds=10).status_code == 422
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert create(client, expires_in_seconds=3600, expires_at=future).status_code == 422
    r = create(client, expires_at=future)
    assert r.status_code == 201 and r.json()["expires_at"] is not None


def test_clicks_are_logged_asynchronously(client):
    code = create(client).json()["code"]
    for ref in ["https://news.example", "https://news.example", "https://blog.example"]:
        client.get(f"/{code}", headers={"referer": ref}, follow_redirects=False)
    client.get(f"/{code}", follow_redirects=False)
    flush_clicks(client)

    stats = client.get(f"/api/links/{code}/stats").json()
    assert stats["total_clicks"] == 4
    assert stats["top_referrers"][0] == {"referrer": "https://news.example", "clicks": 2}
    assert sum(d["clicks"] for d in stats["last_30_days"]) == 4
    assert client.get(f"/api/links/{code}").json()["click_count"] == 4


def test_delete_requires_token_and_invalidates_cache(client):
    link = create(client).json()
    code = link["code"]
    assert client.get(f"/{code}", follow_redirects=False).status_code == 302
    assert client.delete(f"/api/links/{code}", headers={"X-Delete-Token": "wrong"}).status_code == 403
    assert client.delete(f"/api/links/{code}").status_code == 422
    assert client.delete(f"/api/links/{code}", headers={"X-Delete-Token": link["delete_token"]}).status_code == 204
    assert client.get(f"/{code}", follow_redirects=False).status_code == 404
    assert client.get(f"/api/links/{code}").status_code == 404


def test_create_rate_limit(make_client):
    client = make_client(create_bucket_capacity=3, create_bucket_rate=0.01)
    statuses = [create(client).status_code for _ in range(4)]
    assert statuses == [201, 201, 201, 429]
    r = create(client)
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
    assert r.headers["x-ratelimit-remaining"] == "0"


def test_redirect_rate_limit(make_client):
    client = make_client(redirect_bucket_capacity=2, redirect_bucket_rate=0.01)
    code = create(client).json()["code"]
    statuses = [client.get(f"/{code}", follow_redirects=False).status_code for _ in range(3)]
    assert statuses == [302, 302, 429]


def test_works_without_cache(make_client):
    client = make_client(cache_enabled=False)
    code = create(client).json()["code"]
    r = client.get(f"/{code}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["x-cache"] == "MISS"


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["redis"] is True


def test_dashboard_is_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert 'src="/static/app.js"' in page.text
    for asset in ("app.js", "ui.js", "base.css", "app.css"):
        assert client.get(f"/static/{asset}").status_code == 200
    # the catch-all redirect still owns single-segment paths, and "static" can't be claimed as an alias
    assert client.get("/static", follow_redirects=False).status_code == 404
    assert create(client, custom_alias="static").status_code == 422


def test_rate_limit_headers_exposed_to_dashboard(make_client):
    client = make_client(create_bucket_capacity=3, create_bucket_rate=0.001)
    r = create(client)
    assert r.headers["x-ratelimit-limit"] == "3" and r.headers["x-ratelimit-remaining"] == "2"
