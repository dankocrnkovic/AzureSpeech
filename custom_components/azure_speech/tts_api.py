"""Client for the Azure text to speech REST API.

Docs: https://learn.microsoft.com/azure/ai-services/speech-service/rest-text-to-speech
The key is only sent as a header; it is never logged.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
import logging
from typing import Any

import aiohttp

from .api import (
    AzureSttError,
    BadRequestError,
    NetworkError,
    ResponseTimeoutError,
    classify_http_error,
)
from .const import CONNECT_TIMEOUT_SECONDS

_LOGGER = logging.getLogger(__name__)

OUTPUT_FORMAT = "audio-24khz-48kbitrate-mono-mp3"
OUTPUT_EXTENSION = "mp3"
# Time allowed between two pieces of audio from Azure.
READ_TIMEOUT_SECONDS = 15.0
CHUNK_SIZE = 4096


def build_tts_url(region: str) -> str:
    """Return the synthesis URL of a region."""
    return f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"


def build_voices_url(region: str) -> str:
    """Return the voice list URL of a region."""
    return f"https://{region}.tts.speech.microsoft.com/cognitiveservices/voices/list"


class AzureTtsClient:
    """Synthesize SSML with Azure."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        region: str,
        *,
        tts_url_builder: Callable[[str], str] = build_tts_url,
        voices_url_builder: Callable[[str], str] = build_voices_url,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self.__api_key = api_key
        self.region = region
        self._tts_url = tts_url_builder
        self._voices_url = voices_url_builder

    def __repr__(self) -> str:
        """Never show the key."""
        return f"AzureTtsClient(region={self.region!r})"

    def _timeout(self) -> aiohttp.ClientTimeout:
        return aiohttp.ClientTimeout(
            total=None,
            sock_connect=CONNECT_TIMEOUT_SECONDS,
            sock_read=READ_TIMEOUT_SECONDS,
        )

    async def open_stream(self, ssml: str) -> AsyncIterator[bytes]:
        """Send SSML; return the audio as it arrives.

        Errors (HTTP status, connection) are raised here, before the first
        audio byte, so the caller can still retry or report them.
        """
        try:
            response = await self._session.post(
                self._tts_url(self.region),
                data=ssml.encode("utf-8"),
                headers={
                    "Ocp-Apim-Subscription-Key": self.__api_key,
                    "Content-Type": "application/ssml+xml",
                    "X-Microsoft-OutputFormat": OUTPUT_FORMAT,
                    "User-Agent": "HomeAssistant-azure_speech",
                },
                timeout=self._timeout(),
            )
        except aiohttp.ClientError as err:
            raise NetworkError(
                f"Connection to Azure failed: {type(err).__name__}"
            ) from err
        except TimeoutError as err:
            raise ResponseTimeoutError("Azure did not answer in time") from err

        if response.status != 200:
            try:
                body = await response.text()
            except aiohttp.ClientError, TimeoutError:
                body = ""
            finally:
                response.release()
            error = classify_http_error(response.status, body, response.headers)
            if isinstance(error, BadRequestError) and not body.strip():
                error = BadRequestError(
                    "HTTP 400 without details: check the voice name and that"
                    " the voice is available for this resource and region",
                    status=400,
                )
            raise error

        async def audio() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                    yield chunk
            except aiohttp.ClientError as err:
                raise NetworkError(
                    f"Audio from Azure interrupted: {type(err).__name__}"
                ) from err
            except TimeoutError as err:
                raise ResponseTimeoutError("Audio from Azure stalled") from err
            finally:
                response.release()

        return audio()

    async def synthesize(self, ssml: str) -> bytes:
        """Return the whole audio of a short SSML (used to check settings)."""
        stream = await self.open_stream(ssml)
        return b"".join([chunk async for chunk in stream])

    async def voices(self) -> list[dict[str, Any]]:
        """Return the voice list of the region (not billed per character)."""
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT_SECONDS + READ_TIMEOUT_SECONDS):
                async with self._session.get(
                    self._voices_url(self.region),
                    headers={"Ocp-Apim-Subscription-Key": self.__api_key},
                ) as response:
                    if response.status != 200:
                        raise classify_http_error(
                            response.status, await response.text(), response.headers
                        )
                    data = await response.json(content_type=None)
        except AzureSttError:
            raise
        except aiohttp.ClientError as err:
            raise NetworkError(
                f"Connection to Azure failed: {type(err).__name__}"
            ) from err
        except TimeoutError as err:
            raise ResponseTimeoutError("Azure did not answer in time") from err
        if not isinstance(data, list):
            return []
        return [voice for voice in data if isinstance(voice, dict)]


def voice_styles(voices: list[dict[str, Any]], voice: str) -> list[str] | None:
    """Return the speaking styles of a voice from the Azure voice list.

    None if the voice is not in the list (typed by hand, or list missing).
    """
    for entry in voices:
        if entry.get("ShortName") == voice:
            return [str(style) for style in entry.get("StyleList") or []]
    return None


def voices_for_language(
    voices: list[dict[str, Any]], language: str
) -> list[tuple[str, str]]:
    """Return (ShortName, label) of voices that can speak ``language``.

    Native voices of the language first, then multilingual voices.
    """
    wanted = language.lower()
    base = wanted.split("-")[0]
    native: list[tuple[str, str]] = []
    multilingual: list[tuple[str, str]] = []
    for voice in voices:
        short = voice.get("ShortName")
        if not isinstance(short, str):
            continue
        locale = str(voice.get("Locale", "")).lower()
        secondary = [str(loc).lower() for loc in voice.get("SecondaryLocaleList") or []]
        label = f"{voice.get('LocalName') or voice.get('DisplayName') or short} ({short})"
        if locale == wanted or locale.split("-")[0] == base:
            native.append((short, label))
        elif wanted in secondary or "Multilingual" in short or ":Dragon" in short:
            multilingual.append((short, label))
    return sorted(native, key=lambda v: v[1]) + sorted(multilingual, key=lambda v: v[1])
