"""Sensors: STT state, audio sent to Azure, TTS characters sent to Azure.

State sensor: idle / listening / queued / processing.

The STT entity cannot show this itself: in Home Assistant Core 2026.12
``SpeechToTextEntity.state`` is ``@final`` and always holds the time of the
last processed request.
"""

from typing import Any, override

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AzureSttConfigEntry
from .const import STATES
from .entity import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AzureSttConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the state sensor."""
    async_add_entities(
        [
            AzureSttStateSensor(entry),
            AzureSttAudioSentSensor(entry),
            AzureTtsCharactersSensor(entry),
        ]
    )


class AzureSttStateSensor(SensorEntity):
    """Show what the speech-to-text entity is doing."""

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES
    _attr_should_poll = False
    _unrecorded_attributes = frozenset(
        {"total_requests", "failed_requests", "active_requests", "queued_requests"}
    )

    def __init__(self, entry: AzureSttConfigEntry) -> None:
        """Initialize the sensor."""
        self._entry = entry
        self._tracker = entry.runtime_data.tracker
        self._attr_unique_id = f"{entry.entry_id}_status"
        self._attr_device_info = device_info(entry)

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the tracker."""
        self.async_on_remove(self._tracker.add_listener(self._handle_change))

    @callback
    def _handle_change(self) -> None:
        self.async_write_ha_state()

    @property
    @override
    def native_value(self) -> str:
        """Return the current state."""
        return self._tracker.state

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details of the running and last requests."""
        runtime = self._entry.runtime_data
        return {
            "tier": runtime.tier,
            "region": runtime.region,
            "language": runtime.language,
            **self._tracker.attributes(),
        }


class AzureSttAudioSentSensor(RestoreSensor):
    """Seconds of audio sent to Azure, as Azure bills it (whole seconds).

    Azure bills speech to text by "hours of audio sent to the service,
    billed in second increments". Every attempt (retries too) is rounded
    up to a whole second, so this errs on the high side. It only counts
    audio sent by this entity, not the key check of the setup form or other
    apps using the same Speech resource. A Utility Meter helper with a
    monthly cycle turns it into monthly usage.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "audio_sent"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_display_precision = 0
    _attr_should_poll = False

    def __init__(self, entry: AzureSttConfigEntry) -> None:
        """Initialize the sensor."""
        self._tracker = entry.runtime_data.tracker
        self._attr_unique_id = f"{entry.entry_id}_audio_sent"
        self._attr_device_info = device_info(entry)

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the total and follow the tracker."""
        await super().async_added_to_hass()
        billed = 0
        if (data := await self.async_get_last_sensor_data()) is not None:
            try:
                billed = int(float(data.native_value))  # type: ignore[arg-type]
            except TypeError, ValueError:
                billed = 0
        sent = 0.0
        if (state := await self.async_get_last_state()) is not None:
            try:
                sent = float(state.attributes.get("exact_seconds", 0.0))
            except TypeError, ValueError:
                sent = 0.0
        self._tracker.restore_usage(billed, sent)
        self.async_on_remove(self._tracker.add_usage_listener(self._handle_change))

    @callback
    def _handle_change(self) -> None:
        self.async_write_ha_state()

    @property
    @override
    def native_value(self) -> int:
        """Return billed seconds so far."""
        return self._tracker.billed_seconds

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the unrounded audio length too."""
        return {"exact_seconds": round(self._tracker.sent_seconds, 2)}


class AzureTtsCharactersSensor(RestoreSensor):
    """Characters sent to Azure text to speech, counted as Azure bills them.

    Azure bills every character of a successfully processed request,
    including SSML markup except the <speak> and <voice> tags (so a <lang>
    element counts), and counts Chinese characters twice. Answers that Home
    Assistant plays from its TTS cache are not sent and not counted. A
    Utility Meter helper with a monthly cycle turns this into monthly usage.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "tts_characters"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = "characters"
    _attr_suggested_display_precision = 0
    _attr_should_poll = False

    def __init__(self, entry: AzureSttConfigEntry) -> None:
        """Initialize the sensor."""
        self._tracker = entry.runtime_data.tracker
        self._attr_unique_id = f"{entry.entry_id}_tts_characters"
        self._attr_device_info = device_info(entry)

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the total and follow the tracker."""
        await super().async_added_to_hass()
        if (data := await self.async_get_last_sensor_data()) is not None:
            try:
                self._tracker.restore_tts_characters(int(float(data.native_value)))  # type: ignore[arg-type]
            except TypeError, ValueError:
                pass
        self.async_on_remove(self._tracker.add_usage_listener(self._handle_change))

    @callback
    def _handle_change(self) -> None:
        self.async_write_ha_state()

    @property
    @override
    def native_value(self) -> int:
        """Return billed characters so far."""
        return self._tracker.tts_characters
