import asyncio
from datetime import datetime, timezone

from sqlalchemy import func, select

from app.clicks import ClickEvent, ClickLogger
from app.db import Click, Link, create_schema, make_engine, make_sessionmaker


async def _setup(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'c.db'}")
    await create_schema(engine)
    sm = make_sessionmaker(engine)
    async with sm() as s:
        s.add(Link(code="abc", target_url="https://e.com", click_count=0, delete_token_hash="x"))
        await s.commit()
    return engine, sm


def _event(link_id=1):
    return ClickEvent(link_id, datetime.now(timezone.utc), None, None, None)


async def _counts(sm):
    async with sm() as s:
        clicks = (await s.execute(select(func.count()).select_from(Click))).scalar_one()
        counter = (await s.execute(select(Link.click_count))).scalar_one()
    return clicks, counter


async def test_background_worker_batches_and_stop_flushes(tmp_path):
    engine, sm = await _setup(tmp_path)
    logger = ClickLogger(sm, batch_size=50, flush_interval=0.05)
    logger.start()
    for _ in range(120):
        logger.log(_event())
    await asyncio.sleep(0)  # let the worker grab a batch so stop() races an in-flight write
    await logger.stop()
    assert await _counts(sm) == (120, 120)
    assert logger.written == 120
    await engine.dispose()


async def test_flush_waits_for_in_flight_batch(tmp_path):
    engine, sm = await _setup(tmp_path)
    logger = ClickLogger(sm, batch_size=1000, flush_interval=0.5)
    logger.start()
    for _ in range(10):
        logger.log(_event())
    await asyncio.sleep(0.01)  # worker now holds the events and is waiting to fill its batch
    await logger.flush()
    assert await _counts(sm) == (10, 10)
    await logger.stop()
    await engine.dispose()


async def test_full_queue_drops_instead_of_blocking(tmp_path):
    engine, sm = await _setup(tmp_path)
    logger = ClickLogger(sm, max_queue=5)
    for _ in range(8):
        logger.log(_event())
    assert logger.dropped == 3
    await logger.flush()
    assert await _counts(sm) == (5, 5)
    await engine.dispose()
