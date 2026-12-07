"""Test fixtures.

By default the suite runs against SQLite + fakeredis so it needs no services.
Set TEST_DATABASE_URL / TEST_REDIS_URL (CI does) to run the same tests against
real PostgreSQL and Redis.
"""
import os

import fakeredis
import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from sqlalchemy import text

from app.config import Settings, get_settings
from app.db import make_engine
from app.main import app

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL")


def make_settings(**overrides) -> Settings:
    base = dict(base_url="http://sho.rt", create_bucket_capacity=1000, create_bucket_rate=1000,
                redirect_bucket_capacity=1000, redirect_bucket_rate=1000, click_flush_interval_ms=20)
    return Settings(**(base | overrides))


@pytest.fixture
def redis_client():
    if TEST_REDIS_URL:
        return Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    return fakeredis.FakeAsyncRedis(decode_responses=True)


@pytest.fixture
def make_client(tmp_path, redis_client):
    created = []

    def _make(**overrides) -> TestClient:
        settings = make_settings(**overrides)
        url = TEST_DATABASE_URL or f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
        for attr in ("engine", "redis"):
            if hasattr(app.state, attr):
                delattr(app.state, attr)
        app.state.engine = make_engine(url)
        app.state.redis = redis_client
        app.dependency_overrides[get_settings] = lambda: settings
        client = TestClient(app)
        client.__enter__()
        client.portal.call(_reset, app.state.engine, redis_client)
        created.append(client)
        return client

    yield _make
    for c in created:
        c.__exit__(None, None, None)
    app.dependency_overrides.clear()


async def _reset(engine, redis_client):
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM clicks"))
        await conn.execute(text("DELETE FROM links"))
    await redis_client.flushdb()


@pytest.fixture
def client(make_client):
    return make_client()


def flush_clicks(client: TestClient) -> int:
    return client.portal.call(app.state.clicks.flush)
