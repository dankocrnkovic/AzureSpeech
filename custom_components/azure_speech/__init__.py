"""Azure Speech for Home Assistant: streamed speech to text and text to speech."""

from dataclasses import dataclass, field
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AzureSttClient, AzureSttError
from .const import (
    CONF_API_KEY,
    CONF_LANGUAGE,
    CONF_REGION,
    CONF_TIER,
    CONF_TTS_PITCH,
    CONF_TTS_RATE,
    CONF_TTS_STYLE,
    CONF_TTS_STYLE_DEGREE,
    CONF_TTS_TEMPERATURE,
    CONF_TTS_VOICE,
    CONF_TTS_VOLUME,
    DEFAULT_LANGUAGE,
    DEFAULT_TIER,
    DEFAULT_TTS_VOICE,
    F0_MAX_CONCURRENT,
    QUEUE_MAX_WAIT_SECONDS,
    QUEUE_MAX_WAITING,
    TIER_FREE,
)
from .limiter import RequestLimiter
from .recognizer import Recognizer
from .reply_relay import ReplyRelay
from .state import StateTracker
from .tts_api import AzureTtsClient
from .tts_service import Synthesizer

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.STT, Platform.SENSOR, Platform.TTS]


@dataclass
class TtsSettings:
    """Default voice and style of the TTS entity."""

    voice: str
    style: str | None
    style_degree: float | None
    temperature: float | None
    # Relative change in percent; None or 0 means no change.
    rate: float | None = None
    pitch: float | None = None
    volume: float | None = None


@dataclass
class AzureSttRuntimeData:
    """Objects shared by the platforms of one entry."""

    client: AzureSttClient
    recognizer: Recognizer
    tracker: StateTracker
    region: str
    language: str
    tier: str
    synthesizer: Synthesizer
    tts: TtsSettings
    voices: list[dict[str, Any]] = field(default_factory=list)


type AzureSttConfigEntry = ConfigEntry[AzureSttRuntimeData]


def entry_setting(entry: ConfigEntry, key: str, default: Any = None) -> Any:
    """Return a setting; options override the data of the first setup."""
    return entry.options.get(key, entry.data.get(key, default))


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None


async def async_setup_entry(hass: HomeAssistant, entry: AzureSttConfigEntry) -> bool:
    """Set up Azure Speech from a config entry."""
    region = str(entry_setting(entry, CONF_REGION))
    language = str(entry_setting(entry, CONF_LANGUAGE, DEFAULT_LANGUAGE))
    tier = str(entry_setting(entry, CONF_TIER, DEFAULT_TIER))
    session = async_get_clientsession(hass)
    api_key = entry.data[CONF_API_KEY]

    client = AzureSttClient(session, api_key, region)
    limiter = RequestLimiter(
        F0_MAX_CONCURRENT if tier == TIER_FREE else None,
        max_waiting=QUEUE_MAX_WAITING,
        max_wait=QUEUE_MAX_WAIT_SECONDS,
    )
    tracker = StateTracker()
    tts_client = AzureTtsClient(session, api_key, region)

    voices: list[dict[str, Any]] = []
    try:
        voices = await tts_client.voices()
    except AzureSttError as err:
        # Only the voice picker of the assistant needs this list.
        _LOGGER.warning("Could not load the Azure voice list: %s", err.code)

    entry.runtime_data = AzureSttRuntimeData(
        client=client,
        recognizer=Recognizer(client, limiter, tracker),
        tracker=tracker,
        region=region,
        language=language,
        tier=tier,
        synthesizer=Synthesizer(tts_client, tracker),
        tts=TtsSettings(
            voice=str(entry_setting(entry, CONF_TTS_VOICE, DEFAULT_TTS_VOICE)),
            style=entry_setting(entry, CONF_TTS_STYLE) or None,
            style_degree=_optional_float(entry_setting(entry, CONF_TTS_STYLE_DEGREE)),
            temperature=_optional_float(entry_setting(entry, CONF_TTS_TEMPERATURE)),
            rate=_optional_float(entry_setting(entry, CONF_TTS_RATE)),
            pitch=_optional_float(entry_setting(entry, CONF_TTS_PITCH)),
            volume=_optional_float(entry_setting(entry, CONF_TTS_VOLUME)),
        ),
        voices=voices,
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Replies of satellites with a room are played on the room's speaker.
    entry.async_on_unload(ReplyRelay(hass, entry, tracker).async_start())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AzureSttConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
