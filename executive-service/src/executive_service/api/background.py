"""Tracked background tasks, the durable event log, and NDJSON streaming.

Sessions run as background tasks decoupled from the HTTP response. Every event
gets a monotonically increasing `seq` and is (a) pushed to the live stream and
(b) appended to ExecutiveEvent by a dedicated writer task. A client that
disconnects can resume from the last `seq` it saw — from any worker — via
GET /v1/sessions/{id}/events?after=N.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from executive_service.db.models import ExecutiveEvent, ExecutiveSession
from executive_service.db.session import session_scope
from executive_service.domain.schemas import BoardEvent
from executive_service.ids import new_id, utcnow
from executive_service.logging_setup import get_logger

log = get_logger(__name__)
_TASKS: set[asyncio.Task[Any]] = set()
_DONE = object()
HEARTBEAT_S = 15.0
TERMINAL = {"session_completed", "session_failed"}
HEARTBEAT = b'{"type":"heartbeat"}\n'


def spawn(coro: Coroutine[Any, Any, Any], *, name: str) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro, name=name)
    _TASKS.add(task)

    def _finish(t: asyncio.Task[Any]) -> None:
        _TASKS.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.error(
                "background task crashed",
                extra={"evt": "executive.task_crashed", "task": name, "error": str(t.exception())},
            )

    task.add_done_callback(_finish)
    return task


async def drain(timeout_s: float) -> None:
    if not _TASKS:
        return
    log.info("draining sessions", extra={"evt": "executive.drain", "running": len(_TASKS)})
    _done, pending = await asyncio.wait(set(_TASKS), timeout=timeout_s)
    for t in pending:
        t.cancel()


def running_count() -> int:
    return len(_TASKS)


def _line(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, default=str) + "\n").encode()


class EventSink:
    """Sequences events, fans them out live, and persists them durably (batched)."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.live: asyncio.Queue[Any] = asyncio.Queue()
        self._pending: asyncio.Queue[Any] = asyncio.Queue()
        self._seq = 0

    def emit(self, e: BoardEvent) -> None:
        self._seq += 1
        payload = {"seq": self._seq, **e.wire()}
        self.live.put_nowait(payload)
        self._pending.put_nowait(payload)

    def close(self) -> None:
        self.live.put_nowait(_DONE)
        self._pending.put_nowait(_DONE)

    async def writer(self) -> None:
        done = False
        while not done:
            batch = [await self._pending.get()]
            while not self._pending.empty():
                batch.append(self._pending.get_nowait())
            if batch[-1] is _DONE:
                done = True
            rows = [
                {
                    "id": new_id(),
                    "session_id": self.session_id,
                    "seq": p["seq"],
                    "type": p["type"],
                    "payload": p,
                    "created_at": utcnow(),
                }
                for p in batch
                if p is not _DONE
            ]
            if not rows:
                continue
            for attempt in range(3):
                try:
                    async with session_scope() as db:
                        await db.execute(
                            insert(ExecutiveEvent)
                            .values(rows)
                            .on_conflict_do_nothing(index_elements=["sessionId", "seq"])
                        )
                    break
                except Exception as exc:
                    log.error(
                        "event persist failed",
                        extra={"evt": "executive.event_persist_failed", "attempt": attempt, "error": str(exc)},
                    )
                    await asyncio.sleep(0.2 * (attempt + 1))


def stream_session(
    session_id: str, run: Callable[[Callable[[BoardEvent], None]], Coroutine[Any, Any, Any]], *, name: str
) -> AsyncIterator[bytes]:
    """Starts `run(emit)` in the background and returns its live NDJSON stream."""
    sink = EventSink(session_id)

    async def runner() -> None:
        writer = asyncio.create_task(sink.writer())
        try:
            await run(sink.emit)
        finally:
            sink.close()
            await writer  # make the log durable before the task ends

    spawn(runner(), name=name)

    async def gen() -> AsyncIterator[bytes]:
        while True:
            try:
                item = await asyncio.wait_for(sink.live.get(), timeout=HEARTBEAT_S)
            except TimeoutError:
                yield HEARTBEAT  # keeps Nginx/Cloudflare from idling out long LLM rounds
                continue
            if item is _DONE:
                return
            yield _line(item)

    return gen()


async def replay_events(
    session_id: str, after: int, *, poll_s: float = 0.4, max_s: float = 600.0
) -> AsyncIterator[bytes]:
    """Replays persisted events with seq > after, then tails until the session ends."""
    started = time.monotonic()
    last_beat = time.monotonic()
    cursor = after
    while time.monotonic() - started < max_s:
        async with session_scope() as db:
            events = (
                await db.scalars(
                    select(ExecutiveEvent)
                    .where(ExecutiveEvent.session_id == session_id, ExecutiveEvent.seq > cursor)
                    .order_by(ExecutiveEvent.seq)
                    .limit(500)
                )
            ).all()
            status = await db.scalar(select(ExecutiveSession.status).where(ExecutiveSession.id == session_id))
        terminal_seen = False
        for ev in events:
            cursor = ev.seq
            terminal_seen |= ev.type in TERMINAL
            yield _line(ev.payload)
            last_beat = time.monotonic()
        if terminal_seen:
            return
        if status is None:
            return
        if status != "running" and not events:
            # Session ended; allow a brief grace period for the writer to flush the terminal event.
            await asyncio.sleep(poll_s)
            async with session_scope() as db:
                tail = (
                    await db.scalars(
                        select(ExecutiveEvent)
                        .where(ExecutiveEvent.session_id == session_id, ExecutiveEvent.seq > cursor)
                        .order_by(ExecutiveEvent.seq)
                    )
                ).all()
            for ev in tail:
                yield _line(ev.payload)
            return
        if time.monotonic() - last_beat >= HEARTBEAT_S:
            yield HEARTBEAT
            last_beat = time.monotonic()
        await asyncio.sleep(poll_s)
