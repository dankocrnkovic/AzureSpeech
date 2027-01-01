"""Play a satellite's spoken reply on another speaker (no HA imports).

A wall panel listens; its reply is played on a speaker in the same room
instead. The reply is not synthesized again: the speaker plays the very TTS
stream of the panel's pipeline run, so it holds the same audio, served from
Home Assistant's TTS cache when the answer repeats. While the reply plays,
the panel's own media player can be muted, so the panel still plays the
reply to its end (and knows when to listen again) without being heard.

A satellite with no room configured, or whose speaker is unavailable, is left
alone: it answers on the panel as before.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .const import CONF_MUTE_PANEL, CONF_SATELLITE, CONF_SPEAKER

# Satellite states (AssistSatelliteState values).
SATELLITE_LISTENING = "listening"
SATELLITE_PROCESSING = "processing"
SATELLITE_RESPONDING = "responding"
SATELLITE_ACTIVE = frozenset(
    {SATELLITE_LISTENING, SATELLITE_PROCESSING, SATELLITE_RESPONDING}
)

# Pipeline event types (PipelineEventType values).
EVENT_RUN_START = "run-start"
EVENT_INTENT_START = "intent-start"
EVENT_INTENT_PROGRESS = "intent-progress"
EVENT_TTS_START = "tts-start"

# The satellite starts responding when the speech of its run starts, and this
# router hears of it a moment later. A start older than this belongs to an
# earlier turn (the satellite is responding to an announcement).
MAX_TTS_AGE = timedelta(seconds=30)


@dataclass(frozen=True, slots=True)
class Room:
    """Where the replies of one satellite are played."""

    satellite: str
    speaker: str
    mute_panel: bool = True


def rooms_from_data(items: Iterable[Mapping[str, Any]]) -> dict[str, Room]:
    """Build the rooms from subentry data, keyed by satellite entity id."""
    rooms: dict[str, Room] = {}
    for data in items:
        satellite = str(data.get(CONF_SATELLITE) or "")
        speaker = str(data.get(CONF_SPEAKER) or "")
        if satellite and speaker:
            rooms[satellite] = Room(
                satellite, speaker, bool(data.get(CONF_MUTE_PANEL, True))
            )
    return rooms


@dataclass(frozen=True, slots=True)
class RunEvent:
    """One pipeline event: its type, data and time."""

    type: str
    data: Mapping[str, Any] | None
    at: datetime


def _newest_run(
    runs: Iterable[Sequence[RunEvent]], satellite: str
) -> tuple[RunEvent, Sequence[RunEvent]] | None:
    """Return the start event and all events of the satellite's newest run."""
    newest: tuple[RunEvent, Sequence[RunEvent]] | None = None
    for events in runs:
        start = next((e for e in events if e.type == EVENT_RUN_START), None)
        if start is None or (start.data or {}).get("satellite_id") != satellite:
            continue
        if newest is None or start.at > newest[0].at:
            newest = (start, events)
    return newest


def _starts_speech(event: RunEvent) -> bool:
    """Return whether the satellite starts responding at this event.

    From Home Assistant 2027.1 a long reply starts while the agent is still
    writing it, before the TTS stage: ``tts-start`` comes later then, with no
    state change of the satellite.
    """
    if event.type == EVENT_TTS_START:
        return True
    return event.type == EVENT_INTENT_PROGRESS and bool(
        (event.data or {}).get("tts_start_streaming")
    )


def asks_for_command(runs: Iterable[Sequence[RunEvent]], satellite: str) -> bool:
    """Return whether the satellite's newest run only asks for the command.

    From Home Assistant 2027.1 the run answers with a short sound when nobody
    speaks after the wake word, and the satellite then listens again. Such a
    run has an empty intent input.
    """
    if (newest := _newest_run(runs, satellite)) is None:
        return False
    return any(
        event.type == EVENT_INTENT_START
        and (event.data or {}).get("intent_input") == ""
        for event in newest[1]
    )


def reply_token(
    runs: Iterable[Sequence[RunEvent]],
    satellite: str,
    now: datetime,
    max_age: timedelta = MAX_TTS_AGE,
) -> str | None:
    """Return the TTS stream token of the satellite's newest run, if it speaks now.

    Only the newest run of the satellite counts, and only if its speech
    started within ``max_age``. The token is announced in the run's start
    event; its stream can be played before the reply is complete.
    """
    if (newest := _newest_run(runs, satellite)) is None:
        return None
    start, events = newest
    speech = [event.at for event in events if _starts_speech(event)]
    if not speech or now - max(speech) > max_age:
        return None
    token = ((start.data or {}).get("tts_output") or {}).get("token")
    return str(token) if token else None


@dataclass(slots=True)
class Decision:
    """What to do after a satellite changed state."""

    mute: bool = False
    unmute: bool = False
    play_token: str | None = None
    # Get the speaker ready (start its player app) before the reply exists.
    warm_up: bool = False


class ReplyRouter:
    """Decide, per satellite state change, what to mute and what to play."""

    def __init__(self, max_age: timedelta = MAX_TTS_AGE) -> None:
        """Initialize the router."""
        self._max_age = max_age
        # Panels this router muted; only these are unmuted again.
        self._muted: set[str] = set()
        # The last reply played per satellite, so none is played twice.
        self._played: dict[str, str] = {}
        # Satellites whose speaker was got ready in the current turn.
        self._warmed: set[str] = set()

    def muted(self, satellite: str) -> bool:
        """Return whether the router muted this satellite's panel."""
        return satellite in self._muted

    def _mute(self, room: Room, panel_muted: bool | None) -> bool:
        # A panel muted by someone else stays theirs to unmute.
        if not room.mute_panel or panel_muted is not False:
            return False
        if room.satellite in self._muted:
            return False
        self._muted.add(room.satellite)
        return True

    def _unmute(self, satellite: str) -> Decision:
        if satellite in self._muted:
            self._muted.discard(satellite)
            return Decision(unmute=True)
        return Decision()

    def on_state(
        self,
        satellite: str,
        state: str,
        room: Room | None,
        *,
        speaker_available: bool,
        panel_muted: bool | None,
        runs: Iterable[Sequence[RunEvent]] = (),
        now: datetime,
    ) -> Decision:
        """Handle a new satellite state.

        ``panel_muted`` is None when the panel has no usable media player.
        ``runs`` is only read when the satellite processes or responds.
        """
        if room is None or not speaker_available or state not in SATELLITE_ACTIVE:
            # Not ours (any more), or the turn is over: give the panel back.
            self._warmed.discard(satellite)
            return self._unmute(satellite)
        if state == SATELLITE_LISTENING:
            # While the user speaks, the speaker can get ready to answer;
            # once per turn (a follow-up question listens again).
            if satellite in self._warmed:
                return Decision()
            self._warmed.add(satellite)
            return Decision(warm_up=True)
        runs = list(runs)
        if asks_for_command(runs, satellite):
            # A speaker would play the sound late, into the open microphone:
            # the panel plays it itself.
            return self._unmute(satellite)
        if state == SATELLITE_PROCESSING:
            # Mute early: the panel plays the reply only once it is complete.
            return Decision(mute=self._mute(room, panel_muted))
        if state == SATELLITE_RESPONDING:
            token = reply_token(runs, satellite, now, self._max_age)
            if token is not None and token != self._played.get(satellite):
                self._played[satellite] = token
                return Decision(mute=self._mute(room, panel_muted), play_token=token)
            # Nothing of ours to play (an announcement): the panel speaks.
            return self._unmute(satellite)
        return Decision()

    def release_all(self) -> list[str]:
        """Forget every panel the router muted; return them to be unmuted."""
        muted = sorted(self._muted)
        self._muted.clear()
        return muted

    def play_failed(self, satellite: str) -> bool:
        """The speaker refused the reply; return whether to unmute the panel."""
        return self._unmute(satellite).unmute
