"""The neo4j driver with a deadline on every call.

The synchronous driver has no option for how long it waits for an answer: it takes the server's word for it (gDown says
300 s), so a gDown that stalls would hold the calling thread. The asynchronous one can be cancelled at any point, which
closes the connection. ``BoundedDriver`` runs it on an event loop of its own and gives the store a plain blocking call.
The loop starts at the first call: a server that forks (``gunicorn --preload``) must not call gDown before it does.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Coroutine
from typing import Any, LiteralString, cast

import neo4j
from neo4j.exceptions import ServiceUnavailable


class BoundedDriver:
    def __init__(self, driver: neo4j.AsyncDriver) -> None:
        self._driver = driver
        self._lock = threading.Lock()  # guards the three fields below
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._closed = False

    def execute_query(
        self, query: str, parameters: dict[str, Any] | None = None, /, *, database_: str, timeout_: float
    ) -> neo4j.EagerResult:
        """``neo4j.Driver.execute_query``, which ends within ``timeout_`` seconds, connection and retries included."""
        return self._wait(self._execute(query, parameters, database_, timeout_))

    async def _execute(self, query: str, parameters: dict[str, Any] | None, database: str, limit: float) -> neo4j.EagerResult:
        # the same limit goes to gDown, which then stops a query that is only slow
        bounded = neo4j.Query(cast(LiteralString, query), timeout=limit)
        async with asyncio.timeout(limit):
            return await self._driver.execute_query(bounded, parameters, database_=database)

    def close(self) -> None:
        """Ends the calls in flight, which fail as when gDown is unreachable, then the driver and its thread."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            loop, thread = self._started()
        try:
            asyncio.run_coroutine_threadsafe(self._shut_down(), loop).result()
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join()
            loop.close()

    async def _shut_down(self) -> None:
        calls = asyncio.all_tasks() - {asyncio.current_task()}
        for call in calls:
            call.cancel()
        await asyncio.gather(*calls, return_exceptions=True)  # their threads wait for an outcome: the loop must not stop before
        await self._driver.close()
        # what a call cancelled while it was connecting leaves: generators, each closed by a task of its own
        await asyncio.sleep(0)
        await asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()}), return_exceptions=True)
        await asyncio.get_running_loop().shutdown_asyncgens()

    def _wait[T](self, call: Coroutine[Any, Any, T]) -> T:
        with self._lock:
            if self._closed:
                call.close()
                raise ServiceUnavailable("the driver is closed")
            loop, _ = self._started()
            outcome = asyncio.run_coroutine_threadsafe(call, loop)
        try:
            return outcome.result()
        except concurrent.futures.CancelledError as e:
            raise ServiceUnavailable("the driver was closed during the call") from e

    def _started(self) -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
        if self._loop is None or self._thread is None:
            self._loop = asyncio.new_event_loop()
            self._thread = threading.Thread(target=self._loop.run_forever, name="gdown", daemon=True)
            self._thread.start()
        return self._loop, self._thread
