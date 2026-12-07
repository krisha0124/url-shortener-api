# URL Shortener API with Caching and Rate Limiting

This is a backend service for creating short links, redirecting them and tracking clicks. It is built with FastAPI, PostgreSQL and Redis.

Redirects are the hot path, so they are served from a Redis cache and never wait on a database write. Clicks are logged asynchronously in batches, and every client goes through a Redis token-bucket rate limiter.

```
             ┌──────── token bucket (Redis Lua) ───────┐
GET /{code} ─┤                                          ├─► Redis cache ──hit──► 302
             └──────────────────────────────────────────┘        │ miss
                                                                 ▼
                                                            PostgreSQL ──► cache fill ──► 302
                     click event ─► in-memory queue ─► background batch insert (clicks + counters)
```

## Dashboard

`docker compose up --build`, then open `http://localhost:8000/`.

![Short Links dashboard: creating a link, the links list and per-link analytics](docs/screenshots/dashboard.png)

- **Shorten a link:** optional custom alias and expiry (1 hour to 30 days, or a specific date). Validation errors, taken aliases (409) and rate limiting (429 with the retry time) all show friendly messages. The remaining create allowance is read from the `X-RateLimit-*` headers.
- **Your links:** every link created in the browser, with click counts that refresh every 5 seconds and the expiry status. Each link can be copied or deleted; the delete token is kept in the browser's local storage.
- **Analytics:** total clicks, the last 7 days and the busiest day, a 30-day clicks-per-day chart, and top referrers. Any code can be looked up, not only your own.
- **Service status:** whether Redis is connected. If it isn't, redirects are served from Postgres.

In the screenshot, the earlier days of clicks were backfilled into the local database. Today's clicks are real redirects with different `Referer` headers.

The UI is plain HTML, CSS and JavaScript in `app/static/` with no build step. `static` is a reserved alias, so it can't shadow the dashboard's files.

## Features

- **Short codes:** random 7-character base62 codes (62⁷ ≈ 3.5 trillion), generated with `secrets`. Unlike sequential IDs, they can't be enumerated. A unique constraint on `code` detects collisions, and creation retries with a new code up to 5 times. Tests cover both a forced collision and running out of attempts.
- **Custom aliases:** 3–32 characters from `[A-Za-z0-9_-]`. Reserved words (`api`, `docs`, `health`, …) are blocked. An alias that is already taken returns 409.
- **Link expiry:** set with `expires_in_seconds` or `expires_at`. Expired links return **410 Gone**, and cache entries never outlive the link.
- **Redis read-through cache:** write-through on create, invalidated on delete. Unknown codes are cached for 60 s (negative caching), so scanners probing random codes don't reach Postgres. When Redis is down, the service keeps working from the database alone.
- **Token-bucket rate limiting:** one bucket per client IP for creates (burst 20, then 0.5/s) and another for redirects (burst 200, then 50/s). The limiter is a single atomic Lua script, so it stays correct across any number of API replicas. Limited requests get `429` with `Retry-After` and `X-RateLimit-*` headers. If Redis is down, the limiter fails open.
- **Asynchronous click logging:** a redirect only pushes an event onto an in-memory queue. A background task writes events in batches (every 200 ms or 500 events), with one `INSERT` for the clicks plus one counter `UPDATE` per link. Shutdown waits for queued and in-flight batches. If the queue fills up, events are dropped instead of slowing redirects down.
- **Stats:** total clicks, clicks per day for the last 30 days, and top referrers. IP addresses are stored only as salted hashes.
- **Deletion:** requires the `delete_token` returned once at creation. Only a hash of it is stored.

## API

| Method | Path | |
|---|---|---|
| `GET` | `/` | The dashboard |
| `POST` | `/api/links` | Create a link: `{"url", "custom_alias"?, "expires_in_seconds"? \| "expires_at"?}` → 201 |
| `GET` | `/{code}` | 302 redirect, or 404 / 410 / 429. The `X-Cache: HIT\|MISS` header shows the cache result. |
| `GET` | `/api/links/{code}` | Link metadata and click count |
| `GET` | `/api/links/{code}/stats` | Daily clicks and top referrers |
| `DELETE` | `/api/links/{code}` | Delete the link; needs the `X-Delete-Token` header |
| `GET` | `/health` | Redis status, clicks written and clicks dropped |

```bash
curl -s localhost:8000/api/links -H 'content-type: application/json' \
  -d '{"url": "https://example.com/a/very/long/path", "custom_alias": "launch", "expires_in_seconds": 86400}'
# {"code":"launch","short_url":"http://localhost:8000/launch", ..., "delete_token":"..."}

curl -si localhost:8000/launch | head -3
# HTTP/1.1 302 Found
# location: https://example.com/a/very/long/path
# x-cache: HIT
```

## Running it

```bash
docker compose up --build        # Postgres + Redis + API on :8000
```

Ports can be changed with `API_PORT`, `DB_PORT` and `REDIS_PORT`. `BASE_URL`, which is used to build short links, follows `API_PORT` unless you set it. Other settings are in `app/config.py` and can be set as environment variables (see `.env.example`).

## Tests

```bash
pip install -r requirements-dev.txt
pytest                           # 57 tests on SQLite + fakeredis, no services needed

docker compose up -d db redis    # the same suite against real PostgreSQL and Redis:
TEST_DATABASE_URL=postgresql+asyncpg://shortener:shortener@localhost:5432/shortener \
TEST_REDIS_URL=redis://localhost:6379/15 pytest
```

The tests cover:

- base62 round-trips and alias rules
- token-bucket burst, refill, cap and per-client isolation, using an injected clock
- cache TTL capped by expiry, negative caching, and failing open when Redis is down
- collision retries
- expiry (410) and expiry validation
- URL validation, which rejects `javascript:`, `ftp:` and links back to the service itself
- batched click logging, including a race between flush and an in-flight batch
- delete authorization and cache invalidation
- 429 responses on both buckets

GitHub Actions runs the suite twice: once on SQLite/fakeredis and once against Postgres and Redis service containers. It also builds the Docker image.

## Load testing

`loadtest/locustfile.py` simulates realistic traffic: 90% redirects spread over 500 links with a Zipf-skewed popularity curve (a few links get most of the hits), plus 10% link creation. `loadtest/benchmark.py` runs the scenario twice against the Docker stack, with the cache on and with it off. Before each run it seeds links and flushes Redis, so both runs start cold. It reads Postgres's own index statistics to count how many short-code lookups actually reached the database.

```bash
docker compose up -d
python loadtest/benchmark.py --users 100 --duration 60
```

Results from one run (100 users, 60 s per mode, all containers and the Locust client on one Windows laptop). The full output is in [`loadtest/results/summary.md`](loadtest/results/summary.md).

| Metric | Cache on | Cache off |
|---|---|---|
| Redirect throughput | **833 req/s** | 722 req/s |
| Redirect p50 / p95 / p99 | **42 / 83 / 110 ms** | 60 / 130 / 190 ms |
| Create p95 | 140 ms | 190 ms |
| Cache hit ratio | 98.9% | n/a |
| Short-code lookups reaching Postgres | **522** | 42,889 |
| Failed requests | 0 | 0 |

With the cache on:
- Postgres handles about **1% of redirect lookups**: one miss per link while the cache warms up, and nothing after that.
- Redirect p95 latency is about **36% lower**.

Absolute throughput is limited by running a single Locust process on the same machine as the stack, so treat the numbers as a comparison between the two modes, not as a capacity figure.

## Design notes and limitations

- The schema is created with `create_all` at startup. A production deployment would use migrations (Alembic).
- Click events waiting in memory are lost if the process crashes (a clean shutdown flushes them). If clicks needed to be durable, the queue could become a Redis Stream consumed by a separate worker.
- Behind a load balancer, set `TRUST_FORWARDED_FOR=true` so rate limiting keys on the real client IP. Only do this when the proxy overwrites `X-Forwarded-For`.
- Redirects use `302` with `Cache-Control: private, max-age=0`, so browsers come back each time and every click is counted. Use `301` only if click tracking doesn't matter.
