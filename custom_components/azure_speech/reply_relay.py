"""Play wall panel replies on the room speaker (Home Assistant side).

Follows the state of every assist satellite. For a satellite that has a room
(config subentry), the reply of its pipeline run is played on the room's
speaker by its TTS stream, and the panel's media player is muted for the
turn. Decisions are made by ``reply_route.ReplyRouter``; this module only
reads Home Assistant state and calls services.

The TTS stream token of a run is read from the run start event that the
assist pipeline keeps for its debug view. If that ever changes, no token is
found and the panel simply answers itself.
"""

from collections.abc import Sequence
from datetime import datetime
import json
import logging
from typing import Any

from homeassistant.components import tts
from homeassistant.components.assist_pipeline.pipeline import KEY_ASSIST_PIPELINE
from homeassistant.components.media_player import (
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    MediaType,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_STATE_CHANGED,
    SERVICE_VOLUME_MUTE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import SUBENTRY_ROOM
from .reply_route import (
    SATELLITE_PROCESSING,
    SATELLITE_RESPONDING,
    Decision,
    ReplyRouter,
    Room,
    RunEvent,
    rooms_from_data,
)
from .state import StateTracker

_LOGGER = logging.getLogger(__name__)

SATELLITE_PREFIX = "assist_satellite."
# The states in which the router reads the pipeline runs.
RUN_STATES = frozenset({SATELLITE_PROCESSING, SATELLITE_RESPONDING})

# Home Assistant 2027.1 deprecates its constants for these, and the oldest
# supported version does not have the replacements.
ATTR_MEDIA_CONTENT_ID = "media_content_id"
ATTR_MEDIA_CONTENT_TYPE = "media_content_type"
ATTR_MEDIA_VOLUME_MUTED = "is_volume_muted"
SERVICE_PLAY_MEDIA = "play_media"

# Cast's Default Media Receiver. Starting it while the user still speaks
# saves the second or two a Cast speaker needs to launch it for the reply.
CAST_PLATFORM = "cast"
CAST_DEFAULT_RECEIVER = "CC1AD845"
# A speaker in one of these states is busy: getting it ready would stop it.
BUSY_STATES = frozenset({"playing", "paused", "buffering"})


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except TypeError, ValueError:
        return None


def _describe_runs(runs: Sequence[Sequence[RunEvent]], satellite: str) -> list[str]:
    """Summarize the runs of a satellite for the debug log (no texts)."""
    out: list[str] = []
    for events in runs:
        start = next((e for e in events if e.type == "run-start"), None)
        if start is None or (start.data or {}).get("satellite_id") != satellite:
            continue
        has_token = bool(((start.data or {}).get("tts_output") or {}).get("token"))
        types = ",".join(e.type for e in events)
        out.append(f"{start.at.isoformat()} token={has_token} [{types}]")
    return out


class ReplyRelay:
    """Route satellite replies of configured rooms to their speakers."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, tracker: StateTracker
    ) -> None:
        """Initialize the relay."""
        self._hass = hass
        self._entry = entry
        self._tracker = tracker
        self._router = ReplyRouter()
        self._warned_no_runs = False
        self._stopped = False

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Follow satellite state changes; return the function that stops it."""
        remove = self._hass.bus.async_listen(
            EVENT_STATE_CHANGED, self._handle_state_change, self._is_satellite
        )

        @callback
        def stop() -> None:
            remove()
            self._stopped = True
            # A reload in the middle of a turn must not leave a panel muted.
            for satellite in self._router.release_all():
                self._hass.async_create_task(
                    self._mute(self._panel_player(satellite), False, Context()),
                    f"azure_speech unmute {satellite}",
                )

        return stop

    @staticmethod
    @callback
    def _is_satellite(data: EventStateChangedData) -> bool:
        return data["entity_id"].startswith(SATELLITE_PREFIX)

    def _rooms(self) -> dict[str, Room]:
        # Read on every change, so added or removed rooms apply at once.
        return rooms_from_data(
            subentry.data
            for subentry in self._entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_ROOM
        )

    def _panel_player(self, satellite: str) -> str | None:
        """Return the media player on the satellite's device, if there is one."""
        registry = er.async_get(self._hass)
        entry = registry.async_get(satellite)
        if entry is None or entry.device_id is None:
            return None
        for candidate in er.async_entries_for_device(registry, entry.device_id):
            if candidate.domain == MEDIA_PLAYER_DOMAIN:
                return candidate.entity_id
        return None

    def _panel_muted(self, player: str | None) -> bool | None:
        if player is None:
            return None
        state = self._hass.states.get(player)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        return bool(state.attributes.get(ATTR_MEDIA_VOLUME_MUTED, False))

    def _available(self, entity_id: str) -> bool:
        state = self._hass.states.get(entity_id)
        return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    def _runs(self) -> list[Sequence[RunEvent]]:
        """Return the recorded pipeline runs as plain events."""
        try:
            debug = self._hass.data[KEY_ASSIST_PIPELINE].pipeline_debug
            runs: list[Sequence[RunEvent]] = []
            for pipeline_runs in debug.values():
                for run in list(pipeline_runs.values()):
                    events: list[RunEvent] = []
                    for event in list(run.events):
                        if (at := _parse_time(event.timestamp)) is not None:
                            events.append(RunEvent(str(event.type), event.data, at))
                    runs.append(events)
        except Exception:
            if not self._warned_no_runs:
                self._warned_no_runs = True
                _LOGGER.warning(
                    "Cannot read the assist pipeline runs; panels answer themselves",
                    exc_info=True,
                )
            return []
        return runs

    @callback
    def _handle_state_change(self, event: Event[EventStateChangedData]) -> None:
        satellite = event.data["entity_id"]
        new_state = event.data["new_state"]
        state = new_state.state if new_state is not None else STATE_UNAVAILABLE
        if satellite not in self._rooms() and not self._router.muted(satellite):
            return
        # The satellite changes state while the pipeline is still handling
        # the event, which is recorded in the run only after this listener
        # returns. Decide once the pipeline has finished it.
        self._hass.loop.call_soon(self._decide, satellite, state, event.context)

    @callback
    def _decide(self, satellite: str, state: str, context: Context) -> None:
        if self._stopped:
            return
        room = self._rooms().get(satellite)
        player = self._panel_player(satellite)
        speaker_available = room is not None and self._available(room.speaker)
        panel_muted = self._panel_muted(player)
        runs = self._runs() if state in RUN_STATES else []
        decision = self._router.on_state(
            satellite,
            state,
            room,
            speaker_available=speaker_available,
            panel_muted=panel_muted,
            runs=runs,
            now=dt_util.utcnow(),
        )
        _LOGGER.debug(
            "%s is %s: speaker available %s, panel %s muted %s, %d runs -> %s",
            satellite,
            state,
            speaker_available,
            player,
            panel_muted,
            len(runs),
            decision,
        )
        if state == SATELLITE_RESPONDING and decision.play_token is None:
            _LOGGER.debug("Runs of %s: %s", satellite, _describe_runs(runs, satellite))
        if decision == Decision():
            return
        self._entry.async_create_background_task(
            self._hass,
            self._apply(satellite, room, player, decision, context),
            f"azure_speech reply {satellite}",
        )

    async def _mute(self, player: str | None, mute: bool, context: Context) -> None:
        if player is None:
            return
        try:
            await self._hass.services.async_call(
                MEDIA_PLAYER_DOMAIN,
                SERVICE_VOLUME_MUTE,
                {ATTR_ENTITY_ID: player, ATTR_MEDIA_VOLUME_MUTED: mute},
                blocking=True,
                context=context,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not %s %s: %s", "mute" if mute else "unmute", player, err)

    async def _apply(
        self,
        satellite: str,
        room: Room | None,
        player: str | None,
        decision: Decision,
        context: Context,
    ) -> None:
        try:
            await self._apply_decision(satellite, room, player, decision, context)
        except Exception:
            _LOGGER.exception("Could not route the reply of %s", satellite)

    async def _apply_decision(
        self,
        satellite: str,
        room: Room | None,
        player: str | None,
        decision: Decision,
        context: Context,
    ) -> None:
        if decision.warm_up and room is not None:
            await self._warm_up(room, context)
        if decision.unmute:
            await self._mute(player, False, context)
        if decision.mute:
            await self._mute(player, True, context)
        if decision.play_token is None or room is None:
            return
        await self._play(satellite, room, player, decision.play_token, context)

    async def _warm_up(self, room: Room, context: Context) -> None:
        """Start the Cast receiver on an idle Cast speaker."""
        entry = er.async_get(self._hass).async_get(room.speaker)
        state = self._hass.states.get(room.speaker)
        if entry is None or entry.platform != CAST_PLATFORM:
            return
        if state is None or state.state in BUSY_STATES:
            return
        try:
            await self._hass.services.async_call(
                MEDIA_PLAYER_DOMAIN,
                SERVICE_PLAY_MEDIA,
                {
                    ATTR_ENTITY_ID: room.speaker,
                    ATTR_MEDIA_CONTENT_ID: json.dumps({"app_id": CAST_DEFAULT_RECEIVER}),
                    ATTR_MEDIA_CONTENT_TYPE: CAST_PLATFORM,
                },
                blocking=True,
                context=context,
            )
        except (HomeAssistantError, TimeoutError) as err:
            # Only a head start; the reply is played anyway.
            _LOGGER.debug("Could not get %s ready: %s", room.speaker, err)
            return
        _LOGGER.debug("%s is ready for the reply", room.speaker)

    async def _play(
        self,
        satellite: str,
        room: Room,
        player: str | None,
        token: str,
        context: Context,
    ) -> None:
        stream = tts.async_get_stream(self._hass, token)
        error: str | None = None
        if stream is None:
            error = "stream_not_found"
        else:
            try:
                await self._hass.services.async_call(
                    MEDIA_PLAYER_DOMAIN,
                    SERVICE_PLAY_MEDIA,
                    {
                        ATTR_ENTITY_ID: room.speaker,
                        ATTR_MEDIA_CONTENT_ID: stream.media_source_id,
                        ATTR_MEDIA_CONTENT_TYPE: MediaType.MUSIC,
                    },
                    blocking=True,
                    context=context,
                )
            except (HomeAssistantError, TimeoutError) as err:
                _LOGGER.warning(
                    "%s could not play the reply of %s: %s", room.speaker, satellite, err
                )
                error = "speaker_failed"
        if error is None:
            _LOGGER.debug("Reply of %s played on %s", satellite, room.speaker)
            self._tracker.record_reply(room.speaker)
            return
        self._tracker.record_reply(room.speaker, error)
        if self._router.play_failed(satellite):
            # Nobody would hear the reply: let the panel speak it.
            await self._mute(player, False, context)
