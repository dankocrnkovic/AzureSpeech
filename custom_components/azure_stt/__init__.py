"""Azure Speech speech-to-text, streamed while the audio arrives."""

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AzureSttClient
from .const import (
    CONF_API_KEY,
    CONF_LANGUAGE,
    CONF_REGION,
    CONF_TIER,
    DEFAULT_LANGUAGE,
    DEFAULT_TIER,
    F0_MAX_CONCURRENT,
    QUEUE_MAX_WAIT_SECONDS,
    QUEUE_MAX_WAITING,
    TIER_FREE,
)
from .limiter import RequestLimiter
from .recognizer import Recognizer
from .state import StateTracker

PLATFORMS: list[Platform] = [Platform.STT, Platform.SENSOR]


@dataclass
class AzureSttRuntimeData:
    """Objects shared by the platforms of one entry."""

    client: AzureSttClient
    recognizer: Recognizer
    tracker: StateTracker
    region: str
    language: str
    tier: str


type AzureSttConfigEntry = ConfigEntry[AzureSttRuntimeData]


def entry_setting(entry: ConfigEntry, key: str, default: str | None = None) -> str:
    """Return a setting; options override the data of the first setup."""
    value = entry.options.get(key, entry.data.get(key, default))
    return str(value)


async def async_setup_entry(hass: HomeAssistant, entry: AzureSttConfigEntry) -> bool:
    """Set up Azure STT from a config entry."""
    region = entry_setting(entry, CONF_REGION)
    language = entry_setting(entry, CONF_LANGUAGE, DEFAULT_LANGUAGE)
    tier = entry_setting(entry, CONF_TIER, DEFAULT_TIER)

    client = AzureSttClient(
        async_get_clientsession(hass), entry.data[CONF_API_KEY], region
    )
    limiter = RequestLimiter(
        F0_MAX_CONCURRENT if tier == TIER_FREE else None,
        max_waiting=QUEUE_MAX_WAITING,
        max_wait=QUEUE_MAX_WAIT_SECONDS,
    )
    tracker = StateTracker()
    entry.runtime_data = AzureSttRuntimeData(
        client=client,
        recognizer=Recognizer(client, limiter, tracker),
        tracker=tracker,
        region=region,
        language=language,
        tier=tier,
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AzureSttConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
