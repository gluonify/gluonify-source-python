"""The neo4j driver with a deadline on every call.

The synchronous driver has no option for how long it waits for an answer: it takes the server's word for it (gDown says
300 s), so a gDown that stalls would hold the calling thread. The asynchronous one can be cancelled at any point, which
closes the connection. ``BoundedDriver`` runs it on an event loop of its own and gives the store a plain blocking call.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Coroutine
from typing import Any, LiteralString, cast

import neo4j


class BoundedDriver:
    def __init__(self, driver: neo4j.AsyncDriver) -> None:
        self._driver = driver
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="gdown", daemon=True)
        self._thread.start()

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
        self._wait(self._driver.close())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()
        self._loop.close()

    def _wait[T](self, call: Coroutine[Any, Any, T]) -> T:
        return asyncio.run_coroutine_threadsafe(call, self._loop).result()
