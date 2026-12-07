"""Redis read-through cache for code -> target lookups.

Redirects are read-heavy and links rarely change, so each redirect first checks
Redis and only falls back to Postgres on a miss. Missing codes are cached
briefly too (negative caching) so that scanners hammering random codes don't
reach the database. Redis being unavailable degrades to DB-only, never to errors.
"""
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger("shortener.cache")
_MISSING = "__missing__"


@dataclass
class CachedLink:
    id: int
    target_url: str
    expires_at: datetime | None

    def is_expired(self, now: datetime | None = None) -> bool:
        return self.expires_at is not None and self.expires_at <= (now or datetime.now(timezone.utc))


class LinkCache:
    def __init__(self, redis: Redis | None, ttl: int, negative_ttl: int, enabled: bool = True):
        self.redis = redis
        self.ttl = ttl
        self.negative_ttl = negative_ttl
        self.enabled = enabled and redis is not None

    @staticmethod
    def _key(code: str) -> str:
        return f"link:{code}"

    async def get(self, code: str) -> CachedLink | None | bool:
        """Returns a CachedLink on hit, False for a cached 'does not exist', None on miss."""
        if not self.enabled:
            return None
        try:
            raw = await self.redis.get(self._key(code))
        except RedisError as e:
            log.warning("cache get failed: %s", e)
            return None
        if raw is None:
            return None
        if raw == _MISSING:
            return False
        data = json.loads(raw)
        exp = datetime.fromtimestamp(data["exp"], tz=timezone.utc) if data["exp"] is not None else None
        return CachedLink(id=data["id"], target_url=data["url"], expires_at=exp)

    async def set(self, code: str, link: CachedLink) -> None:
        if not self.enabled:
            return
        ttl = self.ttl
        if link.expires_at is not None:
            remaining = int((link.expires_at - datetime.now(timezone.utc)).total_seconds())
            ttl = max(1, min(ttl, remaining))
        payload = json.dumps({"id": link.id, "url": link.target_url,
                              "exp": link.expires_at.timestamp() if link.expires_at else None})
        try:
            await self.redis.set(self._key(code), payload, ex=ttl)
        except RedisError as e:
            log.warning("cache set failed: %s", e)

    async def set_missing(self, code: str) -> None:
        if not self.enabled:
            return
        try:
            await self.redis.set(self._key(code), _MISSING, ex=self.negative_ttl)
        except RedisError as e:
            log.warning("cache set_missing failed: %s", e)

    async def delete(self, code: str) -> None:
        if not self.enabled:
            return
        try:
            await self.redis.delete(self._key(code))
        except RedisError as e:
            log.warning("cache delete failed: %s", e)
