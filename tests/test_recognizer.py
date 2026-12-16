"""Recognizer tests: F0 queue, S0 parallel, limits, retries, states."""

import asyncio
import io
import wave

import aiohttp
import pytest

from azure_speech.api import AzureSttClient
from azure_speech.limiter import RequestLimiter
from azure_speech.recognizer import Recognizer, resolve_language
from azure_speech.state import StateTracker

from fake_azure import FakeAzure

CHUNK = b"\x10\x00" * 1600  # 100 ms at 16 kHz/16-bit/mono


async def speech(chunks: int, delay: float = 0.02, fill: bytes | None = None):
    """Emulate the pipeline: 100 ms chunks arriving over time, then VAD end."""
    for i in range(chunks):
        await asyncio.sleep(delay)
        yield (fill or bytes([i % 256, 0])) * 1600


def pcm_for(chunks: int, fill: bytes | None = None) -> bytes:
    return b"".join((fill or bytes([i % 256, 0])) * 1600 for i in range(chunks))


@pytest.fixture
async def fake() -> FakeAzure:
    server = FakeAzure()
    await server.start()
    yield server
    await server.close()


@pytest.fixture
async def session() -> aiohttp.ClientSession:
    async with aiohttp.ClientSession() as client_session:
        yield client_session


def build(
    session,
    fake,
    *,
    tier_limit: int | None = 1,
    max_wait: float = 5,
    max_waiting: int = 2,
    **kwargs,
) -> tuple[Recognizer, StateTracker, RequestLimiter]:
    client = AzureSttClient(session, "k", "westeurope", url_builder=fake.url_builder)
    limiter = RequestLimiter(tier_limit, max_waiting=max_waiting, max_wait=max_wait)
    tracker = StateTracker()
    kwargs.setdefault("retry_delay", 0.01)
    return Recognizer(client, limiter, tracker, **kwargs), tracker, limiter


async def test_single_request_states_and_audio(fake, session) -> None:
    recognizer, tracker, _ = build(session, fake)
    states: list[str] = []
    tracker.add_listener(lambda: states.append(tracker.state))

    outcome = await recognizer.recognize(speech(5), "hr-HR")

    assert outcome.result == "success"
    assert outcome.text == "Upali svjetlo u kuhinji."
    assert outcome.confidence == 0.9
    assert outcome.audio_seconds == pytest.approx(0.5)
    assert outcome.queue_wait_ms == 0
    assert states == ["listening", "processing", "idle"]
    assert FakeAzure.pcm_of(fake.received[0]) == pcm_for(5)
    assert tracker.last.status == "Success"


async def test_f0_second_request_is_queued_buffered_and_sent_later(fake, session) -> None:
    """Two panels at once on F0: B listens normally, waits, then is sent whole."""
    fake.max_concurrent = 1  # a real F0 resource answers 429 to a 2nd parallel request
    fake.response_delay = 0.1
    recognizer, tracker, _ = build(session, fake, tier_limit=1)
    states: list[str] = []
    tracker.add_listener(lambda: states.append(tracker.state))

    async def b_after_delay():
        await asyncio.sleep(0.05)
        return await recognizer.recognize(speech(4, 0.01, b"\x22\x00"), "hr-HR")

    a, b = await asyncio.gather(
        recognizer.recognize(speech(15, 0.02, b"\x11\x00"), "hr-HR"), b_after_delay()
    )

    assert a.result == "success" and b.result == "success"
    assert fake.peak_active == 1  # never two requests at Azure
    assert len(fake.received) == 2
    first, second = fake.received
    assert FakeAzure.pcm_of(first) == pcm_for(15, b"\x11\x00")
    assert FakeAzure.pcm_of(second) == pcm_for(4, b"\x22\x00")  # nothing lost
    assert second.started >= first.finished
    assert b.queue_wait_ms > 100
    assert "queued" in states
    assert states[-1] == "idle"
    # B's whole utterance was already buffered, so it went out in one go.
    assert b.attempts == 1


async def test_s0_requests_run_in_parallel(fake, session) -> None:
    fake.response_delay = 0.1
    recognizer, tracker, _ = build(session, fake, tier_limit=None)
    states: list[str] = []
    tracker.add_listener(lambda: states.append(tracker.state))

    results = await asyncio.gather(
        recognizer.recognize(speech(10), "hr-HR"),
        recognizer.recognize(speech(10), "hr-HR"),
        recognizer.recognize(speech(10), "hr-HR"),
    )
    assert all(r.result == "success" for r in results)
    assert fake.peak_active == 3
    assert "queued" not in states


async def test_f0_queue_timeout(fake, session) -> None:
    recognizer, tracker, limiter = build(session, fake, tier_limit=1, max_wait=0.1)

    async def b_after_delay():
        await asyncio.sleep(0.02)
        return await recognizer.recognize(speech(2, 0.01), "hr-HR")

    a, b = await asyncio.gather(recognizer.recognize(speech(20, 0.02), "hr-HR"), b_after_delay())
    assert a.result == "success"
    assert b.result == "error" and b.error == "queue_timeout"
    assert b.queue_wait_ms >= 100
    assert len(fake.received) == 1
    assert limiter.active == 0 and tracker.state == "idle"
    assert tracker.failed_requests == 1


async def test_f0_buffer_limit(fake, session) -> None:
    recognizer, tracker, limiter = build(
        session, fake, tier_limit=1, max_buffer_bytes=len(CHUNK) * 3
    )

    async def b_after_delay():
        await asyncio.sleep(0.02)
        return await recognizer.recognize(speech(10, 0.005), "hr-HR")

    a_task = asyncio.create_task(recognizer.recognize(speech(30, 0.02), "hr-HR"))
    b = await b_after_delay()
    assert b.result == "error" and b.error == "buffer_full"
    assert not a_task.done()  # B gave up long before A finished
    a = await a_task
    assert a.result == "success"
    assert len(fake.received) == 1
    assert limiter.active == 0 and tracker.state == "idle"


async def test_f0_queue_full(fake, session) -> None:
    recognizer, _, limiter = build(session, fake, tier_limit=1, max_waiting=1)

    async def later(delay, chunks):
        await asyncio.sleep(delay)
        return await recognizer.recognize(speech(chunks, 0.01), "hr-HR")

    a, b, c = await asyncio.gather(
        recognizer.recognize(speech(15, 0.02), "hr-HR"), later(0.02, 2), later(0.04, 2)
    )
    assert a.result == "success" and b.result == "success"
    assert c.result == "error" and c.error == "queue_full"
    assert limiter.active == 0


async def test_audio_cut_at_limit(fake, session) -> None:
    limit = len(CHUNK) * 3 + 10
    recognizer, _, _ = build(session, fake, max_audio_bytes=limit)
    outcome = await recognizer.recognize(speech(10, 0.001, b"\x10\x00"), "hr-HR")
    assert outcome.result == "success"
    assert outcome.truncated
    sent = FakeAzure.pcm_of(fake.received[0])
    assert len(sent) == limit
    assert sent == pcm_for(10, b"\x10\x00")[:limit]


async def test_no_match(fake, session) -> None:
    fake.responses.append((200, {"RecognitionStatus": "NoMatch", "Offset": 0, "Duration": 0}))
    recognizer, tracker, _ = build(session, fake)
    outcome = await recognizer.recognize(speech(3), "hr-HR")
    assert outcome.result == "no_speech"
    assert outcome.text == ""
    assert outcome.error is None
    assert tracker.last.status == "NoMatch"


async def test_retry_after_429_replays_all_audio(fake, session) -> None:
    fake.responses.append((429, "Too many requests"))
    recognizer, _, _ = build(session, fake)
    outcome = await recognizer.recognize(speech(5), "hr-HR")
    assert outcome.result == "success"
    assert outcome.attempts == 2
    assert len(fake.received) == 2
    assert FakeAzure.pcm_of(fake.received[1]) == pcm_for(5)


async def test_retry_gives_up(fake, session) -> None:
    fake.responses += [(503, "busy"), (503, "busy"), (503, "busy")]
    recognizer, tracker, _ = build(session, fake)
    outcome = await recognizer.recognize(speech(2), "hr-HR")
    assert outcome.result == "error" and outcome.error == "service_error"
    assert len(fake.received) == 2
    assert tracker.last.error == "service_error"


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [(401, "", "auth"), (403, "Out of call volume quota", "quota"), (400, "lang", "bad_request")],
)
async def test_errors_without_retry(fake, session, status, body, code) -> None:
    fake.responses.append((status, body))
    recognizer, _, _ = build(session, fake)
    outcome = await recognizer.recognize(speech(2), "hr-HR")
    assert outcome.result == "error" and outcome.error == code
    assert len(fake.received) == 1


async def test_wav_input_header_is_replaced(fake, session) -> None:
    """/api/stt callers send a WAV file; it must not get two headers."""
    pcm = pcm_for(8)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm)
    data = buf.getvalue()

    async def chunks():
        for i in range(0, len(data), 4096):
            yield data[i : i + 4096]

    recognizer, _, _ = build(session, fake)
    outcome = await recognizer.recognize(chunks(), "hr-HR")
    assert outcome.result == "success"
    assert FakeAzure.pcm_of(fake.received[0]) == pcm
    assert fake.received[0].body.count(b"RIFF") == 1


async def test_wrong_wav_format_rejected(fake, session) -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b"\x00\x00" * 800)

    async def chunks():
        yield buf.getvalue()

    recognizer, _, limiter = build(session, fake)
    outcome = await recognizer.recognize(chunks(), "hr-HR")
    assert outcome.result == "error" and outcome.error == "bad_audio"
    assert fake.received == []
    assert limiter.active == 0


async def test_latency_is_measured_from_end_of_audio(fake, session) -> None:
    fake.response_delay = 0.2
    recognizer, tracker, _ = build(session, fake)
    outcome = await recognizer.recognize(speech(3), "hr-HR")
    assert 200 <= outcome.latency_ms < 1000
    assert tracker.attributes()["last_latency_ms"] == outcome.latency_ms


async def test_cancel_releases_slot(fake, session) -> None:
    recognizer, tracker, limiter = build(session, fake, tier_limit=1)
    task = asyncio.create_task(recognizer.recognize(speech(50, 0.02), "hr-HR"))
    await asyncio.sleep(0.1)
    assert tracker.state == "listening"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert tracker.state == "idle"
    assert limiter.active == 0
    outcome = await asyncio.wait_for(recognizer.recognize(speech(2), "hr-HR"), 3)
    assert outcome.result == "success"


@pytest.mark.parametrize("ticks", range(6))
async def test_cancel_right_at_start_releases_slot(fake, session, ticks) -> None:
    """A pipeline cancelled while the request is just getting its slot.

    Seen with a wall panel that dropped its connection 14 ms after it started
    listening: the slot stayed taken and every later request timed out.
    """
    recognizer, tracker, limiter = build(session, fake, tier_limit=1, max_wait=0.5)
    task = asyncio.create_task(recognizer.recognize(speech(50, 0.02), "hr-HR"))
    for _ in range(ticks):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert limiter.active == 0
    assert tracker.state == "idle"
    outcome = await asyncio.wait_for(recognizer.recognize(speech(2), "hr-HR"), 3)
    assert outcome.result == "success"


async def test_stream_failure(fake, session) -> None:
    async def broken():
        yield CHUNK
        await asyncio.sleep(0.02)
        raise ConnectionResetError("panel went away")

    recognizer, tracker, limiter = build(session, fake)
    outcome = await recognizer.recognize(broken(), "hr-HR")
    assert outcome.result == "error" and outcome.error == "stream_failed"
    assert limiter.active == 0 and tracker.state == "idle"


def test_resolve_language() -> None:
    supported = ["de-DE", "en-US", "hr-HR", "sr-RS"]
    assert resolve_language("hr-HR", "hr-HR", supported) == "hr-HR"
    assert resolve_language("hr", "hr-HR", supported) == "hr-HR"
    assert resolve_language("hr_hr", "hr-HR", supported) == "hr-HR"
    assert resolve_language("de", "hr-HR", supported) == "de-DE"
    assert resolve_language("xx", "hr-HR", supported) == "hr-HR"


# --- usage (billed audio) ------------------------------------------------


async def test_usage_rounds_each_request_up(fake, session) -> None:
    recognizer, tracker, _ = build(session, fake)
    calls: list[int] = []
    tracker.add_usage_listener(lambda: calls.append(tracker.billed_seconds))
    await recognizer.recognize(speech(5, 0.001), "hr-HR")  # 0.5 s
    await recognizer.recognize(speech(12, 0.001), "hr-HR")  # 1.2 s
    assert tracker.billed_seconds == 1 + 2
    assert tracker.sent_seconds == pytest.approx(1.7)
    assert calls == [1, 3]


async def test_usage_counts_every_attempt(fake, session) -> None:
    fake.responses.append((429, "Too many requests"))
    recognizer, tracker, _ = build(session, fake)
    await recognizer.recognize(speech(15, 0.001), "hr-HR")  # 1.5 s, sent twice
    assert tracker.billed_seconds == 4
    assert tracker.sent_seconds == pytest.approx(3.0)


async def test_no_usage_when_nothing_was_sent(fake, session) -> None:
    recognizer, tracker, _ = build(session, fake, tier_limit=1, max_wait=0.05)

    async def later():
        await asyncio.sleep(0.02)
        return await recognizer.recognize(speech(2, 0.01), "hr-HR")

    _, b = await asyncio.gather(recognizer.recognize(speech(10, 0.02), "hr-HR"), later())
    assert b.error == "queue_timeout"
    assert tracker.billed_seconds == 1  # only request A (1.0 s)


async def test_usage_of_cut_audio(fake, session) -> None:
    limit = 32000 * 2 + 3200  # 2.1 s
    recognizer, tracker, _ = build(session, fake, max_audio_bytes=limit)
    await recognizer.recognize(speech(40, 0.001), "hr-HR")
    assert tracker.billed_seconds == 3
    assert tracker.sent_seconds == pytest.approx(2.1)
