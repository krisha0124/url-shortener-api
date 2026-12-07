"""Locust load test: redirect-heavy traffic with a skewed (hot-link) distribution.

    locust -f loadtest/locustfile.py --host http://localhost:8000

Before the test starts, a pool of links is created. Redirect users pick codes
with a Zipf-like skew (a few links get most of the traffic, as in real life);
a smaller share of users create new links.
"""
import json
import os
import random
from collections import Counter

import requests
from locust import HttpUser, between, events, task

POOL_SIZE = 500
CODES: list[str] = []
WEIGHTS: list[float] = []
CACHE_STATUS: Counter = Counter()


@events.test_start.add_listener
def seed_links(environment, **_):
    # The benchmark script can pre-seed links and flush Redis, so the run starts with a cold cache.
    if path := os.environ.get("CODES_FILE"):
        with open(path) as f:
            CODES.extend(json.load(f))
        WEIGHTS.extend(1.0 / (rank + 1) for rank in range(len(CODES)))
        print(f"loaded {len(CODES)} pre-seeded links")
        return
    host = environment.host.rstrip("/")
    session = requests.Session()
    for i in range(POOL_SIZE):
        r = session.post(f"{host}/api/links", json={"url": f"https://example.com/articles/{i}?utm=loadtest"})
        r.raise_for_status()
        CODES.append(r.json()["code"])
    WEIGHTS.extend(1.0 / (rank + 1) for rank in range(len(CODES)))
    print(f"seeded {len(CODES)} links")


@events.test_stop.add_listener
def report_cache(environment, **_):
    hits, misses = CACHE_STATUS["HIT"], CACHE_STATUS["MISS"]
    ratio = hits / max(hits + misses, 1)
    print(f"cache hits={hits} misses={misses} hit_ratio={ratio:.3f}")
    if path := os.environ.get("CACHE_STATS_FILE"):
        with open(path, "w") as f:
            json.dump({"hits": hits, "misses": misses, "hit_ratio": round(ratio, 4)}, f)


class Redirector(HttpUser):
    weight = 9
    wait_time = between(0.0, 0.05)

    @task
    def follow(self):
        code = random.choices(CODES, weights=WEIGHTS, k=1)[0]
        with self.client.get(f"/{code}", allow_redirects=False, name="GET /{code}", catch_response=True) as r:
            if r.status_code == 302:
                CACHE_STATUS[r.headers.get("X-Cache", "NONE")] += 1
                r.success()
            else:
                r.failure(f"unexpected status {r.status_code}")


class Creator(HttpUser):
    weight = 1
    wait_time = between(0.0, 0.2)

    @task
    def create(self):
        self.client.post("/api/links", name="POST /api/links",
                         json={"url": f"https://example.com/new/{random.getrandbits(48)}"})
