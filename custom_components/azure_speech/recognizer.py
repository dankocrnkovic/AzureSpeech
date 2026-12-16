"""Orchestrate one recognition: receive audio, wait for a slot, stream it.

No Home Assistant imports: the entity calls :meth:`Recognizer.recognize`.

Flow of one request::

    pump task:  stream from HA ──► AudioBuffer      (always, from the start)
    main task:  wait for a limiter slot (F0: one at a time)
                POST to Azure, body = WAV header + AudioBuffer.read()

The panel keeps talking to Home Assistant while the request waits; the
audio is kept in the buffer and sent as soon as the slot is free.
"""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Callable
import contextlib
from dataclasses import dataclass
import logging
import math
import time
from typing import Protocol

from .api import AzureSttError, RecognitionResult, RateLimitError
from .audio_buffer import AudioBuffer, AudioStreamAborted
from .const import (
    BYTES_PER_SECOND,
    CHANNELS,
    MAX_ATTEMPTS,
    MAX_AUDIO_BYTES,
    QUEUE_MAX_BUFFER_BYTES,
    RETRY_DELAY_SECONDS,
    SAMPLE_RATE,
    SAMPLE_WIDTH,
    STATE_LISTENING,
    STATE_PROCESSING,
    STATE_QUEUED,
)
from .limiter import QueueFullError, QueueTimeoutError, RequestLimiter
from .state import LastRequest, StateTracker
from .wav import MAX_HEADER_SEARCH, WavFormatError, is_riff, parse_wav_header

_LOGGER = logging.getLogger(__name__)

RESULT_SUCCESS = "success"
RESULT_NO_SPEECH = "no_speech"
RESULT_ERROR = "error"

# Error codes that are not Azure errors.
ERROR_QUEUE_FULL = "queue_full"
ERROR_QUEUE_TIMEOUT = "queue_timeout"
ERROR_BUFFER_FULL = "buffer_full"
ERROR_BAD_AUDIO = "bad_audio"
ERROR_STREAM = "stream_failed"
ERROR_UNKNOWN = "unknown"

ERROR_MESSAGES = {
    "auth": "Azure rejected the key (401/403); re-authentication started",
    "quota": "Azure quota of the resource is used up",
    "rate_limited": "Azure answered 429 Too Many Requests",
    "bad_request": "Azure rejected the request (400): language or audio",
    "service_error": "Azure service error",
    "network": "Network error while talking to Azure",
    "timeout": "Azure did not answer in time",
    ERROR_QUEUE_FULL: "Too many requests waiting for the single F0 slot",
    ERROR_QUEUE_TIMEOUT: "Waited too long for the single F0 slot",
    ERROR_BUFFER_FULL: "Audio buffer full while waiting for the F0 slot",
    ERROR_BAD_AUDIO: "Audio is not 16 kHz 16-bit mono PCM",
    ERROR_STREAM: "The incoming audio stream failed",
    ERROR_UNKNOWN: "Unexpected error",
}


class SttClient(Protocol):
    """What the recognizer needs from the Azure client."""

    async def recognize(
        self,
        language: str,
        audio: AsyncIterable[bytes],
        *,
        on_audio_sent: Callable[[], None] | None = None,
    ) -> RecognitionResult:
        """Recognize streamed PCM audio."""


@dataclass(frozen=True, slots=True)
class Outcome:
    """Result of one recognition."""

    result: str
    text: str = ""
    error: str | None = None
    recognition_status: str | None = None
    confidence: float | None = None
    latency_ms: int | None = None
    queue_wait_ms: int | None = None
    audio_seconds: float = 0.0
    truncated: bool = False
    attempts: int = 0


class _BufferFull(Exception):
    """Raised by the pump when the waiting buffer is full."""


class _BadAudio(Exception):
    """Raised by the pump for an unusable WAV header."""


def resolve_language(requested: str, default: str, supported: list[str]) -> str:
    """Map the pipeline's language to an Azure locale."""
    normalized = requested.replace("_", "-")
    for locale in supported:
        if locale.lower() == normalized.lower():
            return locale
    base = normalized.split("-")[0].lower()
    if default.split("-")[0].lower() == base:
        return default
    for locale in supported:
        if locale.split("-")[0].lower() == base:
            return locale
    return default


class Recognizer:
    """Run recognitions against Azure with the tier's concurrency limit."""

    def __init__(
        self,
        client: SttClient,
        limiter: RequestLimiter,
        tracker: StateTracker,
        *,
        max_audio_bytes: int = MAX_AUDIO_BYTES,
        max_buffer_bytes: int = QUEUE_MAX_BUFFER_BYTES,
        max_attempts: int = MAX_ATTEMPTS,
        retry_delay: float = RETRY_DELAY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the recognizer."""
        self._client = client
        self._limiter = limiter
        self._tracker = tracker
        self._max_audio_bytes = max_audio_bytes
        self._max_buffer_bytes = max_buffer_bytes
        self._max_attempts = max_attempts
        self._retry_delay = retry_delay
        self._clock = clock

    async def recognize(self, stream: AsyncIterable[bytes], language: str) -> Outcome:
        """Recognize one utterance."""
        request_id = self._tracker.begin()
        buffer = AudioBuffer()
        state = _RequestState()
        pump = asyncio.create_task(
            self._pump(stream, buffer, state), name="azure_speech audio pump"
        )
        outcome: Outcome | None = None
        try:
            outcome = await self._run(request_id, buffer, state, pump, language)
        finally:
            if not pump.done():
                pump.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await pump
            if outcome is None:
                # Cancelled by the pipeline.
                outcome = Outcome(result=RESULT_ERROR, error="cancelled")
            self._tracker.finish(
                request_id,
                LastRequest(
                    status=outcome.recognition_status or outcome.result,
                    error=outcome.error,
                    latency_ms=outcome.latency_ms,
                    queue_wait_ms=outcome.queue_wait_ms,
                    audio_seconds=round(outcome.audio_seconds, 2),
                    confidence=outcome.confidence,
                    truncated=outcome.truncated,
                ),
            )
        return outcome

    async def _pump(
        self,
        stream: AsyncIterable[bytes],
        buffer: AudioBuffer,
        state: "_RequestState",
    ) -> None:
        """Copy incoming audio into the buffer (strip a WAV header if any)."""
        head = b""
        header_done = False
        try:
            async for chunk in stream:
                if not header_done:
                    head += chunk
                    if is_riff(head) or (len(head) < 4 and b"RIFF".startswith(head)):
                        try:
                            info = parse_wav_header(head)
                        except WavFormatError as err:
                            raise _BadAudio(str(err)) from err
                        if info is None:
                            if len(head) > MAX_HEADER_SEARCH:
                                raise _BadAudio("WAV header too long")
                            continue
                        if (
                            info.audio_format != 1
                            or info.sample_rate != SAMPLE_RATE
                            or info.sample_width != SAMPLE_WIDTH
                            or info.channels != CHANNELS
                        ):
                            raise _BadAudio(
                                f"WAV format {info.audio_format}, {info.sample_rate} Hz,"
                                f" {info.sample_width * 8} bit, {info.channels} ch"
                            )
                        chunk = head[info.data_offset :]
                    else:
                        chunk = head
                    header_done = True
                    head = b""

                room = self._max_audio_bytes - buffer.size
                if len(chunk) >= room:
                    # Azure takes at most 60 s; send what fits and stop.
                    buffer.append(chunk[: room - room % SAMPLE_WIDTH])
                    state.truncated = True
                    break
                buffer.append(chunk)
                if not state.sending and buffer.size > self._max_buffer_bytes:
                    raise _BufferFull
            # A stream that ends inside an incomplete WAV header has no audio.
        except Exception as err:
            buffer.close(err)
            raise
        finally:
            state.stream_ended_at = self._clock()
            buffer.close()
            if hasattr(stream, "aclose") and state.truncated:
                with contextlib.suppress(Exception):
                    await stream.aclose()  # type: ignore[attr-defined]

    async def _run(
        self,
        request_id: int,
        buffer: AudioBuffer,
        state: "_RequestState",
        pump: asyncio.Task[None],
        language: str,
    ) -> Outcome:
        queued_at: float | None = None

        def on_queued() -> None:
            nonlocal queued_at
            queued_at = self._clock()
            self._tracker.set_phase(request_id, STATE_QUEUED)

        acquire = asyncio.ensure_future(self._limiter.acquire(on_queued))
        # Set once the slot belongs to the send below, which releases it.
        handed_over = False
        try:
            await asyncio.wait({acquire, pump}, return_when=asyncio.FIRST_COMPLETED)
            if not acquire.done():
                # The pump finished first: either the utterance ended while
                # queued (keep waiting) or the buffer overflowed (give up).
                if (error := _pump_error(pump)) is not None:
                    return self._failure(error, buffer, state)
                await acquire
            else:
                acquire.result()
            handed_over = True
        except QueueFullError:
            return self._failure(ERROR_QUEUE_FULL, buffer, state)
        except QueueTimeoutError:
            return self._failure(ERROR_QUEUE_TIMEOUT, buffer, state, queued_at)
        finally:
            if not acquire.done():
                acquire.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await acquire
            # A slot that was granted but not handed over (the pipeline
            # cancelled the request, or the pump failed meanwhile) is given
            # back here, or it would stay taken for good.
            if (
                not handed_over
                and not acquire.cancelled()
                and acquire.exception() is None
            ):
                self._limiter.release()

        # No await between handing over and this try: nothing can cancel here.
        try:
            return await self._send(request_id, buffer, state, pump, language, queued_at)
        finally:
            self._limiter.release()

    async def _send(
        self,
        request_id: int,
        buffer: AudioBuffer,
        state: "_RequestState",
        pump: asyncio.Task[None],
        language: str,
        queued_at: float | None,
    ) -> Outcome:
        state.sending = True
        queue_wait_ms = (
            int((self._clock() - queued_at) * 1000) if queued_at is not None else 0
        )
        if pump.done() and (error := _pump_error(pump)) is not None:
            return self._failure(error, buffer, state, queued_at)

        self._tracker.set_phase(
            request_id, STATE_PROCESSING if buffer.closed else STATE_LISTENING
        )

        def on_audio_sent() -> None:
            self._tracker.set_phase(request_id, STATE_PROCESSING)

        attempt = 0
        while True:
            attempt += 1
            counter = _SentCounter()
            try:
                result = await self._client.recognize(
                    language, counter.wrap(buffer.read()), on_audio_sent=on_audio_sent
                )
            except AzureSttError as err:
                stream_error = _pump_error(pump) if pump.done() else None
                if stream_error is not None:
                    return self._failure(stream_error, buffer, state, queued_at)
                if err.retryable and attempt < self._max_attempts:
                    delay = self._retry_delay
                    if isinstance(err, RateLimitError) and err.retry_after:
                        delay = max(delay, min(err.retry_after, 2.0))
                    _LOGGER.warning(
                        "Azure request failed (%s: %s), retrying in %.1f s",
                        err.code,
                        err,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                _LOGGER.error("%s: %s", ERROR_MESSAGES.get(err.code, err.code), err)
                return self._failure(err.code, buffer, state, queued_at, attempt)
            except AudioStreamAborted:
                return self._failure(ERROR_STREAM, buffer, state, queued_at, attempt)
            finally:
                # Azure bills the audio sent, in one-second increments. Every
                # attempt that sent audio is counted, rounded up (conservative).
                if counter.sent:
                    self._tracker.add_usage(
                        math.ceil(counter.sent / BYTES_PER_SECOND),
                        counter.sent / BYTES_PER_SECOND,
                    )
            break

        now = self._clock()
        latency_ms = (
            int((now - state.stream_ended_at) * 1000)
            if state.stream_ended_at is not None
            else None
        )
        audio_seconds = buffer.size / BYTES_PER_SECOND
        if state.truncated:
            _LOGGER.warning(
                "Audio longer than %.0f s: only the first %.0f s were recognized",
                self._max_audio_bytes / BYTES_PER_SECOND,
                self._max_audio_bytes / BYTES_PER_SECOND,
            )
        _LOGGER.debug(
            "Azure %s, confidence %s, audio %.2f s, end-of-audio to result %s ms,"
            " queue wait %s ms, attempts %s",
            result.status,
            result.confidence,
            audio_seconds,
            latency_ms,
            queue_wait_ms,
            attempt,
        )
        return Outcome(
            result=RESULT_SUCCESS if result.has_text else RESULT_NO_SPEECH,
            text=result.text if result.has_text else "",
            recognition_status=result.status,
            confidence=result.confidence,
            latency_ms=latency_ms,
            queue_wait_ms=queue_wait_ms,
            audio_seconds=audio_seconds,
            truncated=state.truncated,
            attempts=attempt,
        )

    def _failure(
        self,
        error: str,
        buffer: AudioBuffer,
        state: "_RequestState",
        queued_at: float | None = None,
        attempts: int = 0,
    ) -> Outcome:
        if error not in {
            "auth",
            "quota",
            "rate_limited",
            "bad_request",
            "service_error",
            "network",
            "timeout",
        }:
            _LOGGER.error("%s", ERROR_MESSAGES.get(error, error))
        return Outcome(
            result=RESULT_ERROR,
            error=error,
            queue_wait_ms=(
                int((self._clock() - queued_at) * 1000)
                if queued_at is not None
                else None
            ),
            audio_seconds=buffer.size / BYTES_PER_SECOND,
            truncated=state.truncated,
            attempts=attempts,
        )


class _SentCounter:
    """Count the PCM bytes handed to the HTTP client in one attempt."""

    def __init__(self) -> None:
        self.sent = 0

    async def wrap(self, audio: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        async for chunk in audio:
            self.sent += len(chunk)
            yield chunk


@dataclass
class _RequestState:
    sending: bool = False
    truncated: bool = False
    stream_ended_at: float | None = None


def _pump_error(pump: asyncio.Task[None]) -> str | None:
    """Return an error code if the pump task failed."""
    if pump.cancelled():
        return ERROR_STREAM
    error = pump.exception()
    if error is None:
        return None
    if isinstance(error, _BufferFull):
        return ERROR_BUFFER_FULL
    if isinstance(error, _BadAudio):
        _LOGGER.error("Unusable WAV input: %s", error)
        return ERROR_BAD_AUDIO
    _LOGGER.error("Audio stream failed: %r", error)
    return ERROR_STREAM
