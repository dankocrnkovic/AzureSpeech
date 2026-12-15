"""Client for the Azure Speech REST API for short audio.

Docs: https://learn.microsoft.com/azure/ai-services/speech-service/rest-speech-to-text-short
The subscription key is only ever put in a request header; it is never
logged, never part of a URL and never part of an exception message.
"""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Callable
from dataclasses import dataclass
import json
import logging
import re
from typing import Any
from urllib.parse import urlencode

import aiohttp

from .const import (
    CONNECT_TIMEOUT_SECONDS,
    MAX_AUDIO_SECONDS,
    RESPONSE_TIMEOUT_SECONDS,
    SAMPLE_RATE,
    USE_EXPECT_100,
)
from .wav import build_wav_header

_LOGGER = logging.getLogger(__name__)

REGION_PATTERN = re.compile(r"^[a-z0-9]{2,40}$")

CONTENT_TYPE = f"audio/wav; codecs=audio/pcm; samplerate={SAMPLE_RATE}"

STATUS_SUCCESS = "Success"
STATUS_NO_MATCH = "NoMatch"
STATUS_INITIAL_SILENCE = "InitialSilenceTimeout"
STATUS_BABBLE = "BabbleTimeout"
STATUS_ERROR = "Error"
NO_SPEECH_STATUSES = {STATUS_NO_MATCH, STATUS_INITIAL_SILENCE, STATUS_BABBLE}

_MAX_LOGGED_BODY = 300


class AzureSttError(Exception):
    """Base error. ``code`` is a short machine-readable reason."""

    code = "unknown"
    retryable = False

    def __init__(self, message: str, *, status: int | None = None) -> None:
        """Initialize the error."""
        super().__init__(message)
        self.status = status


class AuthError(AzureSttError):
    """Key rejected (401, or 403 not caused by quota)."""

    code = "auth"


class QuotaError(AzureSttError):
    """Quota of the resource used up."""

    code = "quota"


class RateLimitError(AzureSttError):
    """HTTP 429: too many requests (e.g. F0 concurrency)."""

    code = "rate_limited"
    retryable = True

    def __init__(
        self, message: str, *, status: int | None = None, retry_after: float | None
    ) -> None:
        """Initialize the error."""
        super().__init__(message, status=status)
        self.retry_after = retry_after


class BadRequestError(AzureSttError):
    """HTTP 400: language missing/unsupported or audio invalid."""

    code = "bad_request"


class ServiceError(AzureSttError):
    """Unexpected status, 5xx or RecognitionStatus=Error."""

    code = "service_error"
    retryable = True


class NetworkError(AzureSttError):
    """Connection failed or was interrupted."""

    code = "network"
    retryable = True


class ResponseTimeoutError(AzureSttError):
    """Azure did not answer in time."""

    code = "timeout"
    retryable = True


@dataclass(frozen=True, slots=True)
class RecognitionResult:
    """Parsed answer of the short-audio API."""

    status: str
    text: str
    confidence: float | None = None
    offset: int | None = None
    duration: int | None = None

    @property
    def has_text(self) -> bool:
        """Return True if speech was recognized."""
        return self.status == STATUS_SUCCESS and bool(self.text)


def normalize_region(region: str) -> str:
    """Return the region in the form Azure uses in host names."""
    return region.strip().lower().replace(" ", "")


def is_valid_region(region: str) -> bool:
    """Return True if the region can be used in a host name."""
    return bool(REGION_PATTERN.match(region))


def build_url(region: str, language: str) -> str:
    """Return the recognition URL for a region and language."""
    query = urlencode({"language": language, "format": "detailed"})
    return (
        f"https://{region}.stt.speech.microsoft.com/speech/recognition/"
        f"conversation/cognitiveservices/v1?{query}"
    )


def build_headers(api_key: str) -> dict[str, str]:
    """Return request headers (contains the key: never log this)."""
    return {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": CONTENT_TYPE,
        "Accept": "application/json",
    }


def _to_int(value: Any) -> int | None:
    try:
        return int(value)
    except TypeError, ValueError:
        return None


def parse_response(data: Any) -> RecognitionResult:
    """Parse a 200 response body (simple or detailed format)."""
    if not isinstance(data, dict):
        raise ServiceError("Response is not a JSON object")
    status = data.get("RecognitionStatus")
    if not isinstance(status, str):
        raise ServiceError("Response has no RecognitionStatus")

    offset = _to_int(data.get("Offset"))
    duration = _to_int(data.get("Duration"))

    if status == STATUS_SUCCESS:
        text = ""
        confidence: float | None = None
        nbest = data.get("NBest")
        if isinstance(nbest, list) and nbest and isinstance(nbest[0], dict):
            best = nbest[0]
            text = best.get("Display") or best.get("ITN") or best.get("Lexical") or ""
            raw_confidence = best.get("Confidence")
            if isinstance(raw_confidence, (int, float)):
                confidence = float(raw_confidence)
        if not text:
            text = data.get("DisplayText") or ""
        return RecognitionResult(
            status=status,
            text=str(text).strip(),
            confidence=confidence,
            offset=offset,
            duration=duration,
        )

    if status in NO_SPEECH_STATUSES:
        return RecognitionResult(
            status=status, text="", offset=offset, duration=duration
        )

    if status == STATUS_ERROR:
        raise ServiceError("Azure reported RecognitionStatus=Error")

    raise ServiceError(f"Unknown RecognitionStatus: {status}")


def _retry_after(headers: Any) -> float | None:
    try:
        return float(headers.get("Retry-After"))
    except TypeError, ValueError:
        return None


def classify_http_error(
    status: int, body: str, headers: Any | None = None
) -> AzureSttError:
    """Map a non-200 answer to an error."""
    short = " ".join(body.split())[:_MAX_LOGGED_BODY]
    lower = short.lower()
    quota = "quota" in lower or "out of call volume" in lower
    if status == 401:
        return AuthError(f"HTTP 401: {short}", status=status)
    if status == 403:
        if quota:
            return QuotaError(f"HTTP 403 (quota): {short}", status=status)
        return AuthError(f"HTTP 403: {short}", status=status)
    if status == 429:
        if quota:
            return QuotaError(f"HTTP 429 (quota): {short}", status=status)
        return RateLimitError(
            f"HTTP 429: {short}",
            status=status,
            retry_after=_retry_after(headers or {}),
        )
    if status == 400:
        return BadRequestError(f"HTTP 400: {short}", status=status)
    if status == 408:
        return ResponseTimeoutError(f"HTTP 408: {short}", status=status)
    return ServiceError(f"HTTP {status}: {short}", status=status)


class AzureSttClient:
    """Send audio to Azure and return the recognition result."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        region: str,
        *,
        url_builder: Callable[[str, str], str] = build_url,
        connect_timeout: float = CONNECT_TIMEOUT_SECONDS,
        response_timeout: float = RESPONSE_TIMEOUT_SECONDS,
        expect_100: bool = USE_EXPECT_100,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self.__api_key = api_key
        self.region = region
        self._url_builder = url_builder
        self._connect_timeout = connect_timeout
        self._response_timeout = response_timeout
        self._expect_100 = expect_100

    def __repr__(self) -> str:
        """Never show the key."""
        return f"AzureSttClient(region={self.region!r})"

    async def recognize(
        self,
        language: str,
        audio: AsyncIterable[bytes],
        *,
        on_audio_sent: Callable[[], None] | None = None,
    ) -> RecognitionResult:
        """Stream PCM audio (no header) to Azure as one chunked request.

        The WAV header goes out first, then each PCM chunk as soon as the
        caller yields it. ``on_audio_sent`` is called after the last chunk.
        """
        loop = asyncio.get_running_loop()
        url = self._url_builder(self.region, language)
        response_timeout = self._response_timeout

        try:
            # Upper bound while uploading, tightened once all audio is sent.
            async with asyncio.timeout(
                MAX_AUDIO_SECONDS + response_timeout + 30
            ) as deadline:

                async def body() -> AsyncIterator[bytes]:
                    yield build_wav_header()
                    async for chunk in audio:
                        yield chunk
                    deadline.reschedule(loop.time() + response_timeout)
                    if on_audio_sent is not None:
                        on_audio_sent()

                data = await self._post(url, body(), expect_100=self._expect_100)
        except AzureSttError:
            raise
        except aiohttp.ClientError as err:
            raise NetworkError(
                f"Connection to Azure failed: {type(err).__name__}"
            ) from err
        except TimeoutError as err:
            raise ResponseTimeoutError("Azure did not answer in time") from err

        return parse_response(data)

    async def _post(self, url: str, data: Any, *, expect_100: bool) -> Any:
        """POST and return the decoded JSON of a 200 answer."""
        async with self._session.post(
            url,
            data=data,
            headers=build_headers(self.__api_key),
            expect100=expect_100,
            timeout=aiohttp.ClientTimeout(
                total=None, sock_connect=self._connect_timeout
            ),
        ) as response:
            text = await response.text()
            if response.status != 200:
                raise classify_http_error(response.status, text, response.headers)
            try:
                return json.loads(text)
            except ValueError as err:
                raise ServiceError("Response is not valid JSON") from err

    async def validate(self, language: str) -> RecognitionResult:
        """Check key and region with 0.25 s of silence (not chunked)."""
        silence = b"\x00\x00" * (SAMPLE_RATE // 4)
        url = self._url_builder(self.region, language)
        try:
            async with asyncio.timeout(self._connect_timeout + self._response_timeout):
                data = await self._post(
                    url,
                    build_wav_header(data_size=len(silence)) + silence,
                    expect_100=False,
                )
        except AzureSttError:
            raise
        except aiohttp.ClientError as err:
            raise NetworkError(
                f"Connection to Azure failed: {type(err).__name__}"
            ) from err
        except TimeoutError as err:
            raise ResponseTimeoutError("Azure did not answer in time") from err
        return parse_response(data)
