# Load test results

Locust, 100 concurrent users (50/s spawn), 60s per run, 90% redirects with a Zipf-skewed choice over 500 links / 10% link creation.
Links are created before the run and Redis is flushed, so each run starts with a cold cache.
API: 2 uvicorn workers in Docker, Postgres 16, Redis 7, all on one machine. Rate limiting off.

| Metric | Cache on | Cache off |
|---|---|---|
| Total throughput (req/s) | 875.2 | 764.1 |
| Redirect throughput (req/s) | 833.1 | 722.2 |
| Redirect p50 (ms) | 42.0 | 60.0 |
| Redirect p95 (ms) | 83.0 | 130.0 |
| Redirect p99 (ms) | 110.0 | 190.0 |
| Create p95 (ms) | 140.0 | 190.0 |
| Cache hit ratio (redirects) | 0.9895 | 0.0 |
| Short-code lookups reaching Postgres | 522 | 42889 |
| Postgres lookups per 1k redirects | 10.5 | 992.2 |
| Failed requests | 0 | 0 |
