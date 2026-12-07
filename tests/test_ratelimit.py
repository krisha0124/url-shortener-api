from redis.asyncio import Redis

from app.ratelimit import TokenBucketLimiter


class Clock:
    def __init__(self):
        self.t = 1_700_000_000.0

    def __call__(self):
        return self.t


async def test_bucket_allows_burst_then_blocks(redis_client):
    clock = Clock()
    rl = TokenBucketLimiter(redis_client, clock=clock)
    results = [await rl.hit("b", "1.2.3.4", capacity=3, rate=1.0) for _ in range(4)]
    assert [r.allowed for r in results] == [True, True, True, False]
    assert results[2].remaining == 0
    assert 0.9 <= results[3].retry_after <= 1.0


async def test_bucket_refills_over_time(redis_client):
    clock = Clock()
    rl = TokenBucketLimiter(redis_client, clock=clock)
    for _ in range(3):
        await rl.hit("b", "c", capacity=3, rate=2.0)
    assert not (await rl.hit("b", "c", capacity=3, rate=2.0)).allowed
    clock.t += 0.5  # 2 tokens/s * 0.5 s = 1 token
    assert (await rl.hit("b", "c", capacity=3, rate=2.0)).allowed
    assert not (await rl.hit("b", "c", capacity=3, rate=2.0)).allowed
    clock.t += 100  # refill is capped at capacity
    results = [await rl.hit("b", "c", capacity=3, rate=2.0) for _ in range(4)]
    assert [r.allowed for r in results] == [True, True, True, False]


async def test_clients_and_buckets_are_independent(redis_client):
    rl = TokenBucketLimiter(redis_client, clock=Clock())
    assert (await rl.hit("create", "a", capacity=1, rate=0.1)).allowed
    assert not (await rl.hit("create", "a", capacity=1, rate=0.1)).allowed
    assert (await rl.hit("create", "b", capacity=1, rate=0.1)).allowed
    assert (await rl.hit("redirect", "a", capacity=1, rate=0.1)).allowed


async def test_fails_open_when_redis_is_down():
    dead = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2)
    rl = TokenBucketLimiter(dead)
    assert (await rl.hit("b", "c", capacity=1, rate=1)).allowed
