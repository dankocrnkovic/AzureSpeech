"""Speech-to-text entity backed by the Azure short-audio REST API."""

from collections.abc import AsyncIterable
import logging
from typing import override

from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
    SpeechResult,
    SpeechResultState,
    SpeechToTextEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AzureSttConfigEntry
from .const import SUPPORTED_LANGUAGES
from .entity import device_info
from .recognizer import RESULT_ERROR, RESULT_SUCCESS, resolve_language

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AzureSttConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the STT entity."""
    async_add_entities([AzureSpeechToTextEntity(entry)])


class AzureSpeechToTextEntity(SpeechToTextEntity):
    """Stream audio to Azure while it arrives."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: AzureSttConfigEntry) -> None:
        """Initialize the entity."""
        self._entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = device_info(entry)

    @property
    @override
    def supported_languages(self) -> list[str]:
        """Return the Azure locales; the configured default first."""
        default = self._entry.runtime_data.language
        return [default, *(lang for lang in SUPPORTED_LANGUAGES if lang != default)]

    @property
    @override
    def supported_formats(self) -> list[AudioFormats]:
        """Return supported formats."""
        return [AudioFormats.WAV]

    @property
    @override
    def supported_codecs(self) -> list[AudioCodecs]:
        """Return supported codecs."""
        return [AudioCodecs.PCM]

    @property
    @override
    def supported_bit_rates(self) -> list[AudioBitRates]:
        """Return supported bit rates."""
        return [AudioBitRates.BITRATE_16]

    @property
    @override
    def supported_sample_rates(self) -> list[AudioSampleRates]:
        """Return supported sample rates."""
        return [AudioSampleRates.SAMPLERATE_16000]

    @property
    @override
    def supported_channels(self) -> list[AudioChannels]:
        """Return supported channels."""
        return [AudioChannels.CHANNEL_MONO]

    @override
    async def async_process_audio_stream(
        self, metadata: SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> SpeechResult:
        """Send the audio to Azure while it is still arriving."""
        runtime = self._entry.runtime_data
        language = resolve_language(
            metadata.language, runtime.language, SUPPORTED_LANGUAGES
        )
        outcome = await runtime.recognizer.recognize(stream, language)

        if outcome.error == "auth":
            self._entry.async_start_reauth(self.hass)

        if outcome.result == RESULT_ERROR:
            return SpeechResult(None, SpeechResultState.ERROR)
        if outcome.result == RESULT_SUCCESS:
            return SpeechResult(outcome.text, SpeechResultState.SUCCESS)
        # NoMatch / silence: the pipeline reports "No text recognized".
        return SpeechResult("", SpeechResultState.SUCCESS)
