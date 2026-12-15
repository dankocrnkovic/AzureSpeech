"""RequestLimiter tests (F0 queue)."""

import asyncio

import pytest

from azure_speech.limiter import QueueFullError, QueueTimeoutError, RequestLimiter


async def test_f0_serializes_in_arrival_order() -> None:
    limiter = RequestLimiter(1, max_waiting=5, max_wait=5)
    order: list[str] = []
    queued: list[str] = []

    async def job(name: str) -> None:
        await limiter.acquire(lambda: queued.append(name))
        try:
            order.append(f"start {name}")
            await asyncio.sleep(0.02)
            order.append(f"end {name}")
        finally:
            limiter.release()

    await asyncio.gather(job("a"), job("b"), job("c"))
    assert order == ["start a", "end a", "start b", "end b", "start c", "end c"]
    assert queued == ["b", "c"]
    assert limiter.active == 0 and limiter.waiting == 0


async def test_s0_runs_in_parallel() -> None:
    limiter = RequestLimiter(None, max_waiting=0, max_wait=0)
    running = 0
    peak = 0

    async def job() -> None:
        nonlocal running, peak
        await limiter.acquire(lambda: pytest.fail("S0 must not queue"))
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        limiter.release()

    await asyncio.gather(*(job() for _ in range(5)))
    assert peak == 5


async def test_queue_timeout() -> None:
    limiter = RequestLimiter(1, max_waiting=2, max_wait=0.05)
    await limiter.acquire()
    with pytest.raises(QueueTimeoutError):
        await limiter.acquire()
    assert limiter.waiting == 0
    limiter.release()
    await limiter.acquire()  # slot is usable again
    limiter.release()


async def test_queue_full() -> None:
    limiter = RequestLimiter(1, max_waiting=1, max_wait=5)
    await limiter.acquire()
    waiter = asyncio.create_task(limiter.acquire())
    await asyncio.sleep(0)
    assert limiter.waiting == 1
    with pytest.raises(QueueFullError):
        await limiter.acquire()
    limiter.release()
    await waiter
    limiter.release()


async def test_cancelled_waiter_does_not_leak_slot() -> None:
    limiter = RequestLimiter(1, max_waiting=2, max_wait=5)
    await limiter.acquire()
    waiter = asyncio.create_task(limiter.acquire())
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    limiter.release()
    assert not limiter.would_wait()
    await asyncio.wait_for(limiter.acquire(), 0.1)
    limiter.release()
