"""State sensor: idle / listening / queued / processing.

The STT entity cannot show this itself: in Home Assistant Core 2026.12
``SpeechToTextEntity.state`` is ``@final`` and always holds the time of the
last processed request.
"""

from typing import Any, override

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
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
    async_add_entities([AzureSttStateSensor(entry)])


class AzureSttStateSensor(SensorEntity):
    """Show what the Azure STT entity is doing."""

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
