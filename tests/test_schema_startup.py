"""Concurrent startup: several workers creating the schema at once must not fail."""
import asyncio
import os

import pytest

from app.db import create_schema, make_engine

PG_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.skipif(not PG_URL or not PG_URL.startswith("postgresql"), reason="needs PostgreSQL")
async def test_concurrent_create_schema_on_fresh_database():
    admin = make_engine(PG_URL)
    async with admin.begin() as conn:
        await conn.exec_driver_sql("DROP TABLE IF EXISTS clicks, links CASCADE")
    await admin.dispose()

    engines = [make_engine(PG_URL) for _ in range(4)]
    try:
        await asyncio.gather(*(create_schema(e) for e in engines))
    finally:
        for e in engines:
            await e.dispose()
