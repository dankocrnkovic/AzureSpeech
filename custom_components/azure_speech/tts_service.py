"""Synthesis with one retry and character counting (no HA imports)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
import logging
from typing import Protocol

from .api import AzureSttError, RateLimitError
from .const import MAX_ATTEMPTS, RETRY_DELAY_SECONDS
from .ssml import build_ssml
from .state import StateTracker

_LOGGER = logging.getLogger(__name__)


class TtsClient(Protocol):
    """What the synthesizer needs from the Azure client."""

    async def open_stream(self, ssml: str) -> AsyncIterator[bytes]:
        """Return the audio of an SSML request."""


@dataclass(frozen=True, slots=True)
class VoiceSettings:
    """Voice and style of one synthesis."""

    voice: str
    language: str
    style: str | None = None
    style_degree: float | None = None
    temperature: float | None = None
    # Relative change in percent, or a value Azure accepts ("+2st", "slow").
    rate: float | str | None = None
    pitch: float | str | None = None
    volume: float | str | None = None


class Synthesizer:
    """Turn text into an audio stream."""

    def __init__(
        self,
        client: TtsClient,
        tracker: StateTracker,
        *,
        max_attempts: int = MAX_ATTEMPTS,
        retry_delay: float = RETRY_DELAY_SECONDS,
    ) -> None:
        """Initialize the synthesizer."""
        self._client = client
        self._tracker = tracker
        self._max_attempts = max_attempts
        self._retry_delay = retry_delay

    async def stream(self, text: str, settings: VoiceSettings) -> AsyncIterator[bytes]:
        """Return the audio as it arrives from Azure.

        Errors before the first audio byte are retried once if transient.
        Characters are counted once Azure accepted the request.
        Raises ValueError for a rate, pitch or volume Azure would not accept.
        """
        request = build_ssml(
            text,
            settings.voice,
            settings.language,
            style=settings.style,
            style_degree=settings.style_degree,
            temperature=settings.temperature,
            rate=settings.rate,
            pitch=settings.pitch,
            volume=settings.volume,
        )
        attempt = 0
        while True:
            attempt += 1
            try:
                audio = await self._client.open_stream(request.ssml)
            except AzureSttError as err:
                if err.retryable and attempt < self._max_attempts:
                    delay = self._retry_delay
                    if isinstance(err, RateLimitError) and err.retry_after:
                        delay = max(delay, min(err.retry_after, 2.0))
                    _LOGGER.warning(
                        "Azure TTS failed (%s: %s), retrying in %.1f s",
                        err.code,
                        err,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                _LOGGER.error(
                    "Azure TTS failed for voice %s (%s): %s",
                    settings.voice,
                    err.code,
                    err,
                )
                raise
            self._tracker.add_tts_characters(request.billable_characters)
            _LOGGER.debug(
                "Azure TTS voice %s, language %s, %s billable characters",
                settings.voice,
                settings.language,
                request.billable_characters,
            )
            return audio
