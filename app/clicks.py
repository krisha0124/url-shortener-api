"""Asynchronous click logging.

The redirect handler never waits on a database write: it drops a click event
into an in-memory queue and returns immediately. A background task drains the
queue in batches (every ``flush_interval`` or ``batch_size`` events), inserts
the click rows and bumps each link's counter with one UPDATE per link.
"""
import asyncio
import contextlib
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db import Click, Link

log = logging.getLogger("shortener.clicks")


@dataclass
class ClickEvent:
    link_id: int
    clicked_at: datetime
    referrer: str | None
    user_agent: str | None
    ip_hash: str | None


class ClickLogger:
    def __init__(self, sessionmaker: async_sessionmaker, batch_size: int = 500,
                 flush_interval: float = 0.2, max_queue: int = 100_000):
        self._sessionmaker = sessionmaker
        self._batch_size = batch_size
        self._interval = flush_interval
        self._queue: asyncio.Queue[ClickEvent] = asyncio.Queue(maxsize=max_queue)
        self._task: asyncio.Task | None = None
        self.dropped = 0
        self.written = 0

    def log(self, event: ClickEvent) -> None:
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self.dropped += 1  # shed load rather than slow redirects down

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="click-logger")

    async def stop(self) -> None:
        """Write everything queued or in flight, then stop the worker."""
        await self.flush()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def flush(self) -> int:
        """Write everything queued and wait for any batch the worker is writing.

        Returns the number of events this call wrote itself.
        """
        total = 0
        while not self._queue.empty():
            batch = [self._queue.get_nowait() for _ in range(min(self._batch_size, self._queue.qsize()))]
            try:
                await self._write(batch)
            finally:
                for _ in batch:
                    self._queue.task_done()
            total += len(batch)
        await self._queue.join()
        return total

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            batch = [await self._queue.get()]
            try:
                deadline = loop.time() + self._interval
                while len(batch) < self._batch_size:
                    timeout = deadline - loop.time()
                    if timeout <= 0:
                        break
                    try:
                        batch.append(await asyncio.wait_for(self._queue.get(), timeout))
                    except asyncio.TimeoutError:
                        break
                await self._write(batch)
            except asyncio.CancelledError:
                raise
            except Exception:  # keep the worker alive; a failed batch is logged and dropped
                log.exception("failed to write click batch of %d", len(batch))
            finally:
                for _ in batch:
                    self._queue.task_done()

    async def _write(self, batch: list[ClickEvent]) -> None:
        if not batch:
            return
        try:
            await self._insert(batch)
        except IntegrityError:
            # A link was deleted between the redirect and the flush: keep the clicks for live links.
            async with self._sessionmaker() as session:
                ids = {e.link_id for e in batch}
                live = set((await session.execute(select(Link.id).where(Link.id.in_(ids)))).scalars())
            batch = [e for e in batch if e.link_id in live]
            if batch:
                await self._insert(batch)
        self.written += len(batch)

    async def _insert(self, batch: list[ClickEvent]) -> None:
        counts = Counter(e.link_id for e in batch)
        async with self._sessionmaker() as session, session.begin():
            await session.execute(insert(Click), [e.__dict__ for e in batch])
            for link_id, n in counts.items():
                await session.execute(
                    update(Link).where(Link.id == link_id).values(click_count=Link.click_count + n)
                )
