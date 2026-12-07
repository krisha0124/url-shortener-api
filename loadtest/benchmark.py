"""Run the Locust scenario against the Docker stack with the cache on and off.

    python loadtest/benchmark.py --users 100 --duration 45

For each mode it restarts the API with CACHE_ENABLED set accordingly (rate
limiting disabled, since all load comes from one IP), runs Locust headless,
and records throughput, latency percentiles, the cache hit ratio (from the
X-Cache header) and how many short-code lookups reached Postgres (index scans
on the unique `links.code` index, from pg_stat_user_indexes; click writes and
FK checks use the primary key and are not counted). Writes
loadtest/results/summary.md and the raw Locust CSVs.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "loadtest" / "results"


def sh(cmd: list[str], env: dict | None = None, check: bool = True) -> str:
    out = subprocess.run(cmd, cwd=ROOT, env={**os.environ, **(env or {})}, capture_output=True, text=True)
    if check and out.returncode != 0:
        raise SystemExit(f"command failed: {' '.join(cmd)}\n{out.stdout}\n{out.stderr}")
    return out.stdout


def wait_healthy(url: str, timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=2) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(1)
    raise SystemExit("API did not become healthy")


def code_lookups() -> int:
    q = "SELECT COALESCE(SUM(idx_scan), 0) FROM pg_stat_user_indexes WHERE indexrelname = 'links_code_key'"
    out = sh(["docker", "compose", "exec", "-T", "db", "psql", "-U", "shortener", "-d", "shortener", "-tAc", q])
    return int(out.strip() or 0)


def seed_links(url: str, n: int) -> list[str]:
    codes = []
    for i in range(n):
        req = urllib.request.Request(f"{url}/api/links", method="POST",
                                     data=json.dumps({"url": f"https://example.com/articles/{i}"}).encode(),
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req) as r:
            codes.append(json.load(r)["code"])
    return codes


def read_stats(prefix: Path) -> dict:
    rows = {}
    with open(f"{prefix}_stats.csv", newline="") as f:
        for row in csv.DictReader(f):
            rows[row["Name"]] = row
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=100)
    ap.add_argument("--spawn-rate", type=int, default=50)
    ap.add_argument("--duration", type=int, default=45)
    ap.add_argument("--port", default=os.environ.get("API_PORT", "8000"))
    args = ap.parse_args()
    url = f"http://localhost:{args.port}"
    RESULTS.mkdir(parents=True, exist_ok=True)

    summary = []
    for mode, cache in (("cache_on", "true"), ("cache_off", "false")):
        env = {"CACHE_ENABLED": cache, "RATE_LIMIT_ENABLED": "false", "API_PORT": args.port}
        sh(["docker", "compose", "up", "-d", "--build", "--force-recreate", "api"], env)
        wait_healthy(url)
        codes_file = RESULTS / f"{mode}_codes.json"
        codes_file.write_text(json.dumps(seed_links(url, 500)))
        # Cold cache: links exist in Postgres only, so the cache has to warm up through misses.
        sh(["docker", "compose", "exec", "-T", "redis", "redis-cli", "FLUSHALL"])
        before = code_lookups()
        prefix = RESULTS / mode
        print(f"running {mode} ...")
        sh([sys.executable, "-m", "locust", "-f", "loadtest/locustfile.py", "--headless",
            "-u", str(args.users), "-r", str(args.spawn_rate), "-t", f"{args.duration}s",
            "--host", url, "--csv", str(prefix), "--only-summary"],
           env={"CACHE_STATS_FILE": str(prefix) + "_cache.json", "CODES_FILE": str(codes_file)}, check=False)
        cache_stats = json.loads(Path(str(prefix) + "_cache.json").read_text())
        lookups = code_lookups() - before
        stats = read_stats(prefix)
        redirect, create, total = stats["GET /{code}"], stats["POST /api/links"], stats["Aggregated"]
        redirects = int(redirect["Request Count"])
        summary.append({
            "mode": mode,
            "total_rps": round(float(total["Requests/s"]), 1),
            "redirects": redirects,
            "redirect_rps": round(float(redirect["Requests/s"]), 1),
            "redirect_p50_ms": float(redirect["50%"]),
            "redirect_p95_ms": float(redirect["95%"]),
            "redirect_p99_ms": float(redirect["99%"]),
            "create_p95_ms": float(create["95%"]),
            "failures": int(total["Failure Count"]),
            "cache_hit_ratio": cache_stats["hit_ratio"],
            "db_code_lookups": lookups,
            "db_lookups_per_1k_redirects": round(1000 * lookups / max(redirects, 1), 1),
        })
        print(json.dumps(summary[-1]))

    sh(["docker", "compose", "up", "-d", "--force-recreate", "api"], {"API_PORT": args.port})
    write_summary(summary, args)


def write_summary(rows: list[dict], args) -> None:
    on, off = rows
    lines = [
        "# Load test results",
        "",
        f"Locust, {args.users} concurrent users ({args.spawn_rate}/s spawn), {args.duration}s per run, "
        "90% redirects with a Zipf-skewed choice over 500 links / 10% link creation.",
        "Links are created before the run and Redis is flushed, so each run starts with a cold cache.",
        "API: 2 uvicorn workers in Docker, Postgres 16, Redis 7, all on one machine. Rate limiting off.",
        "",
        "| Metric | Cache on | Cache off |",
        "|---|---|---|",
    ]
    for key, label in [("total_rps", "Total throughput (req/s)"), ("redirect_rps", "Redirect throughput (req/s)"),
                       ("redirect_p50_ms", "Redirect p50 (ms)"), ("redirect_p95_ms", "Redirect p95 (ms)"),
                       ("redirect_p99_ms", "Redirect p99 (ms)"), ("create_p95_ms", "Create p95 (ms)"),
                       ("cache_hit_ratio", "Cache hit ratio (redirects)"),
                       ("db_code_lookups", "Short-code lookups reaching Postgres"),
                       ("db_lookups_per_1k_redirects", "Postgres lookups per 1k redirects"),
                       ("failures", "Failed requests")]:
        lines.append(f"| {label} | {on[key]} | {off[key]} |")
    (RESULTS / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (RESULTS / "summary.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
