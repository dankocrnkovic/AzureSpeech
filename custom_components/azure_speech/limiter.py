"""Concurrency limit for Azure requests (F0: one at a time)."""

import asyncio
from collections.abc import Callable


class QueueFullError(Exception):
    """Too many requests are already waiting."""


class QueueTimeoutError(Exception):
    """A request waited too long for its turn."""


class RequestLimiter:
    """Limit concurrent Azure requests.

    ``max_concurrent=None`` means no limit (S0). Waiting requests are served
    in arrival order.
    """

    def __init__(
        self,
        max_concurrent: int | None,
        *,
        max_waiting: int,
        max_wait: float,
    ) -> None:
        """Initialize the limiter."""
        self._semaphore = (
            asyncio.Semaphore(max_concurrent) if max_concurrent is not None else None
        )
        self._max_waiting = max_waiting
        self._max_wait = max_wait
        self._active = 0
        self._waiting = 0

    @property
    def limited(self) -> bool:
        """Return True if requests can be queued."""
        return self._semaphore is not None

    @property
    def active(self) -> int:
        """Return the number of requests holding a slot."""
        return self._active

    @property
    def waiting(self) -> int:
        """Return the number of requests waiting for a slot."""
        return self._waiting

    def would_wait(self) -> bool:
        """Return True if a new request would have to wait now."""
        return self._semaphore is not None and self._semaphore.locked()

    async def acquire(self, on_queued: Callable[[], None] | None = None) -> None:
        """Wait for a slot. Call ``on_queued`` if the request has to wait."""
        if self._semaphore is None:
            self._active += 1
            return
        if self._semaphore.locked():
            if self._waiting >= self._max_waiting:
                raise QueueFullError
            self._waiting += 1
            try:
                if on_queued is not None:
                    on_queued()
                async with asyncio.timeout(self._max_wait):
                    await self._semaphore.acquire()
            except TimeoutError as err:
                raise QueueTimeoutError from err
            finally:
                self._waiting -= 1
        else:
            await self._semaphore.acquire()
        self._active += 1

    def release(self) -> None:
        """Give the slot back."""
        self._active -= 1
        if self._semaphore is not None:
            self._semaphore.release()
