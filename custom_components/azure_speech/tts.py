"""Text-to-speech entity: any Azure voice, spoken in the configured language."""

from collections.abc import AsyncGenerator, AsyncIterator, Mapping
import logging
from typing import Any, override

from homeassistant.components.tts import (
    TextToSpeechEntity,
    TTSAudioRequest,
    TTSAudioResponse,
    TtsAudioType,
    Voice,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AzureSttConfigEntry
from .api import AuthError, AzureSttError
from .const import (
    SUPPORTED_LANGUAGES,
    TTS_OPTION_PITCH,
    TTS_OPTION_RATE,
    TTS_OPTION_STYLE,
    TTS_OPTION_STYLE_DEGREE,
    TTS_OPTION_TEMPERATURE,
    TTS_OPTION_VOICE,
    TTS_OPTION_VOLUME,
)
from .entity import device_info
from .recognizer import resolve_language
from .tts_api import OUTPUT_EXTENSION, voices_for_language
from .tts_service import VoiceSettings

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AzureSttConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the TTS entity."""
    async_add_entities([AzureTextToSpeechEntity(entry)])


def _float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None


class AzureTextToSpeechEntity(TextToSpeechEntity):
    """Speak with any Azure voice, forcing the spoken language via SSML."""

    _attr_supported_options = [
        TTS_OPTION_VOICE,
        TTS_OPTION_STYLE,
        TTS_OPTION_STYLE_DEGREE,
        TTS_OPTION_TEMPERATURE,
        TTS_OPTION_RATE,
        TTS_OPTION_PITCH,
        TTS_OPTION_VOLUME,
    ]

    def __init__(self, entry: AzureSttConfigEntry) -> None:
        """Initialize the entity."""
        self._entry = entry
        runtime = entry.runtime_data
        # HA's TTS manager refuses an engine whose name is None; the entry
        # title gives the entity id tts.<title>, e.g. tts.azure_speech.
        self._attr_has_entity_name = False
        self._attr_name = entry.title
        self._attr_unique_id = f"{entry.entry_id}_tts"
        self._attr_device_info = device_info(entry)
        self._attr_default_language = runtime.language
        self._attr_supported_languages = [
            runtime.language,
            *(lang for lang in SUPPORTED_LANGUAGES if lang != runtime.language),
        ]
        # Part of the TTS cache key: changing the voice or style in the
        # options must not replay audio of the old voice.
        defaults: dict[str, Any] = {TTS_OPTION_VOICE: runtime.tts.voice}
        if runtime.tts.style:
            defaults[TTS_OPTION_STYLE] = runtime.tts.style
        if runtime.tts.style_degree is not None:
            defaults[TTS_OPTION_STYLE_DEGREE] = runtime.tts.style_degree
        if runtime.tts.temperature is not None:
            defaults[TTS_OPTION_TEMPERATURE] = runtime.tts.temperature
        for key, value in (
            (TTS_OPTION_RATE, runtime.tts.rate),
            (TTS_OPTION_PITCH, runtime.tts.pitch),
            (TTS_OPTION_VOLUME, runtime.tts.volume),
        ):
            if value:
                defaults[key] = value
        self._attr_default_options = defaults

    @callback
    @override
    def async_get_supported_voices(self, language: str) -> list[Voice] | None:
        """Return voices that can speak the language (native first)."""
        voices = self._entry.runtime_data.voices
        if not voices:
            return None
        return [
            Voice(voice_id, name)
            for voice_id, name in voices_for_language(voices, language)
        ]

    def _settings(self, language: str, options: Mapping[str, Any]) -> VoiceSettings:
        runtime = self._entry.runtime_data
        return VoiceSettings(
            voice=str(options.get(TTS_OPTION_VOICE) or runtime.tts.voice),
            language=resolve_language(
                language or runtime.language, runtime.language, SUPPORTED_LANGUAGES
            ),
            style=options.get(TTS_OPTION_STYLE) or runtime.tts.style,
            style_degree=_float_or_none(
                options.get(TTS_OPTION_STYLE_DEGREE, runtime.tts.style_degree)
            ),
            temperature=_float_or_none(
                options.get(TTS_OPTION_TEMPERATURE, runtime.tts.temperature)
            ),
            # A number (percent) or a value such as "+2st" or "slow";
            # build_ssml checks it.
            rate=options.get(TTS_OPTION_RATE, runtime.tts.rate),
            pitch=options.get(TTS_OPTION_PITCH, runtime.tts.pitch),
            volume=options.get(TTS_OPTION_VOLUME, runtime.tts.volume),
        )

    async def _open(
        self, message: str, language: str, options: Mapping[str, Any]
    ) -> AsyncIterator[bytes]:
        if not message.strip():
            raise HomeAssistantError("Nothing to say")
        try:
            return await self._entry.runtime_data.synthesizer.stream(
                message, self._settings(language, options)
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        except AuthError as err:
            self._entry.async_start_reauth(self.hass)
            raise HomeAssistantError(f"Azure rejected the key: {err}") from err
        except AzureSttError as err:
            raise HomeAssistantError(f"Azure TTS failed ({err.code}): {err}") from err

    @override
    async def async_stream_tts_audio(
        self, request: TTSAudioRequest
    ) -> TTSAudioResponse:
        """Synthesize the whole message; hand out audio as it arrives."""
        message = "".join([chunk async for chunk in request.message_gen])
        audio = await self._open(message, request.language, request.options)

        async def data_gen() -> AsyncGenerator[bytes]:
            try:
                async for chunk in audio:
                    yield chunk
            except AzureSttError as err:
                raise HomeAssistantError(f"Azure TTS failed ({err.code}): {err}") from err

        return TTSAudioResponse(OUTPUT_EXTENSION, data_gen())

    @override
    async def async_get_tts_audio(
        self, message: str, language: str, options: dict[str, Any]
    ) -> TtsAudioType:
        """Synthesize and return the whole audio."""
        audio = await self._open(message, language, options)
        try:
            data = b"".join([chunk async for chunk in audio])
        except AzureSttError as err:
            raise HomeAssistantError(f"Azure TTS failed ({err.code}): {err}") from err
        return OUTPUT_EXTENSION, data
