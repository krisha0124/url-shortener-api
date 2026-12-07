"""Distributed token-bucket rate limiter backed by a Redis Lua script.

Each client has a bucket holding up to ``capacity`` tokens that refills at
``rate`` tokens per second; every request spends one token. The read-refill-
spend-write cycle runs inside one Lua script, so it is atomic across any number
of API replicas. If Redis is unreachable the limiter fails open.
"""
import logging
import math
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger("shortener.ratelimit")

TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local now_ms = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local state = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(state[1])
local ts = tonumber(state[2])
if tokens == nil then
  tokens = capacity
  ts = now_ms
end

local elapsed = math.max(0, now_ms - ts) / 1000.0
tokens = math.min(capacity, tokens + elapsed * rate)

local allowed = 0
local retry_after = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry_after = (cost - tokens) / rate
end

redis.call('HSET', key, 'tokens', tokens, 'ts', now_ms)
redis.call('PEXPIRE', key, math.ceil((capacity / rate) * 1000) + 1000)
return {allowed, tostring(tokens), tostring(retry_after)}
"""


@dataclass
class Decision:
    allowed: bool
    remaining: int
    retry_after: float
    limit: int


class TokenBucketLimiter:
    def __init__(self, redis: Redis | None, enabled: bool = True, clock=time.time):
        self.redis = redis
        self.enabled = enabled and redis is not None
        self._clock = clock
        self._script = redis.register_script(TOKEN_BUCKET_LUA) if redis is not None else None

    async def hit(self, bucket: str, client: str, capacity: int, rate: float, cost: int = 1) -> Decision:
        if not self.enabled:
            return Decision(True, capacity, 0.0, capacity)
        now_ms = int(self._clock() * 1000)
        try:
            allowed, tokens, retry = await self._script(
                keys=[f"rl:{bucket}:{client}"], args=[capacity, rate, now_ms, cost],
            )
        except RedisError as e:
            log.warning("rate limiter unavailable, failing open: %s", e)
            return Decision(True, capacity, 0.0, capacity)
        return Decision(bool(int(allowed)), int(math.floor(float(tokens))),
                        math.ceil(float(retry) * 1000) / 1000, capacity)
