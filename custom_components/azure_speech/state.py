"""Visible state of the integration: idle / listening / queued / processing."""

from collections.abc import Callable
from dataclasses import dataclass, field
import itertools
from typing import Any

from .const import (
    STATE_IDLE,
    STATE_LISTENING,
    STATE_PROCESSING,
    STATE_QUEUED,
)

# When several requests run at once, the state shows the most interesting one.
_PRIORITY = (STATE_QUEUED, STATE_LISTENING, STATE_PROCESSING)

_VALID_PHASES = {STATE_LISTENING, STATE_QUEUED, STATE_PROCESSING}


@dataclass
class LastRequest:
    """Summary of the last finished request (no recognized text kept)."""

    status: str | None = None
    error: str | None = None
    latency_ms: int | None = None
    queue_wait_ms: int | None = None
    audio_seconds: float | None = None
    confidence: float | None = None
    truncated: bool = False


@dataclass
class StateTracker:
    """Track the phase of every running request and notify listeners."""

    _phases: dict[int, str] = field(default_factory=dict)
    _listeners: list[Callable[[], None]] = field(default_factory=list)
    _ids: itertools.count = field(default_factory=itertools.count)
    last: LastRequest = field(default_factory=LastRequest)
    total_requests: int = 0
    failed_requests: int = 0
    # Audio sent to Azure since the integration was added (restored by the
    # usage sensor). Billed seconds: each attempt rounded up to a second.
    billed_seconds: int = 0
    sent_seconds: float = 0.0
    # Characters sent to Azure text to speech, counted as Azure bills them.
    tts_characters: int = 0
    tts_requests: int = 0
    # Satellite replies played on a room speaker.
    replies_played: int = 0
    last_reply_speaker: str | None = None
    last_reply_error: str | None = None
    _usage_listeners: list[Callable[[], None]] = field(default_factory=list)

    @property
    def state(self) -> str:
        """Return the aggregated state."""
        phases = set(self._phases.values())
        for phase in _PRIORITY:
            if phase in phases:
                return phase
        return STATE_IDLE

    def count(self, phase: str) -> int:
        """Return the number of requests in a phase."""
        return sum(1 for value in self._phases.values() if value == phase)

    @property
    def active(self) -> int:
        """Return the number of running requests."""
        return len(self._phases)

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Register a callback for state changes; return a remover."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def begin(self) -> int:
        """Start tracking a request in the listening phase."""
        request_id = next(self._ids)
        self._phases[request_id] = STATE_LISTENING
        self.total_requests += 1
        self._notify()
        return request_id

    def set_phase(self, request_id: int, phase: str) -> None:
        """Move a request to another phase."""
        if phase not in _VALID_PHASES:
            raise ValueError(f"Invalid phase: {phase}")
        if request_id not in self._phases or self._phases[request_id] == phase:
            return
        self._phases[request_id] = phase
        self._notify()

    def phase(self, request_id: int) -> str | None:
        """Return the phase of a request."""
        return self._phases.get(request_id)

    def finish(self, request_id: int, last: LastRequest) -> None:
        """Stop tracking a request and remember its summary."""
        self._phases.pop(request_id, None)
        self.last = last
        if last.error is not None:
            self.failed_requests += 1
        self._notify()

    def add_usage_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Register a callback for usage changes; return a remover."""
        self._usage_listeners.append(listener)

        def remove() -> None:
            if listener in self._usage_listeners:
                self._usage_listeners.remove(listener)

        return remove

    def add_usage(self, billed_seconds: int, sent_seconds: float) -> None:
        """Count audio sent to Azure."""
        self.billed_seconds += billed_seconds
        self.sent_seconds += sent_seconds
        for listener in list(self._usage_listeners):
            listener()

    def add_tts_characters(self, characters: int) -> None:
        """Count characters of one successful synthesis."""
        self.tts_characters += characters
        self.tts_requests += 1
        for listener in list(self._usage_listeners):
            listener()

    def record_reply(self, speaker: str, error: str | None = None) -> None:
        """Remember a reply sent to a room speaker, or why it failed."""
        self.last_reply_speaker = speaker
        self.last_reply_error = error
        if error is None:
            self.replies_played += 1
        self._notify()

    def restore_tts_characters(self, characters: int) -> None:
        """Continue counting from a value saved before a restart."""
        self.tts_characters = max(self.tts_characters, characters)

    def restore_usage(self, billed_seconds: int, sent_seconds: float) -> None:
        """Continue counting from a value saved before a restart."""
        self.billed_seconds = max(self.billed_seconds, billed_seconds)
        self.sent_seconds = max(self.sent_seconds, sent_seconds)

    def attributes(self) -> dict[str, Any]:
        """Return attributes for the state sensor."""
        return {
            "active_requests": self.active,
            "queued_requests": self.count(STATE_QUEUED),
            "total_requests": self.total_requests,
            "failed_requests": self.failed_requests,
            "last_status": self.last.status,
            "last_error": self.last.error,
            "last_latency_ms": self.last.latency_ms,
            "last_queue_wait_ms": self.last.queue_wait_ms,
            "last_audio_seconds": self.last.audio_seconds,
            "last_confidence": self.last.confidence,
            "last_truncated": self.last.truncated,
            "replies_played": self.replies_played,
            "last_reply_speaker": self.last_reply_speaker,
            "last_reply_error": self.last_reply_error,
        }
