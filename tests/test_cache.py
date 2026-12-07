from datetime import datetime, timedelta, timezone

from redis.asyncio import Redis

from app.cache import CachedLink, LinkCache


async def test_roundtrip_and_negative_cache(redis_client):
    cache = LinkCache(redis_client, ttl=3600, negative_ttl=60)
    assert await cache.get("abc") is None
    await cache.set("abc", CachedLink(1, "https://example.com", None))
    hit = await cache.get("abc")
    assert hit.target_url == "https://example.com" and hit.expires_at is None
    await cache.set_missing("nope")
    assert await cache.get("nope") is False
    await cache.delete("abc")
    assert await cache.get("abc") is None


async def test_ttl_never_outlives_link_expiry(redis_client):
    cache = LinkCache(redis_client, ttl=3600, negative_ttl=60)
    exp = datetime.now(timezone.utc) + timedelta(seconds=30)
    await cache.set("soon", CachedLink(2, "https://example.com", exp))
    assert 0 < await redis_client.ttl("link:soon") <= 30
    assert (await cache.get("soon")).expires_at.timestamp() == exp.timestamp()


async def test_disabled_cache_is_noop(redis_client):
    cache = LinkCache(redis_client, ttl=3600, negative_ttl=60, enabled=False)
    await cache.set("abc", CachedLink(1, "https://example.com", None))
    assert await cache.get("abc") is None


async def test_redis_down_degrades_to_miss():
    cache = LinkCache(Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2), ttl=10, negative_ttl=10)
    await cache.set("abc", CachedLink(1, "https://example.com", None))
    assert await cache.get("abc") is None
