"""StateTracker tests."""

import pytest

from azure_stt.state import LastRequest, StateTracker


def test_single_request_transitions() -> None:
    tracker = StateTracker()
    seen: list[str] = []
    tracker.add_listener(lambda: seen.append(tracker.state))
    assert tracker.state == "idle"
    rid = tracker.begin()
    tracker.set_phase(rid, "queued")
    tracker.set_phase(rid, "listening")
    tracker.set_phase(rid, "listening")  # no duplicate notification
    tracker.set_phase(rid, "processing")
    tracker.finish(rid, LastRequest(status="Success", latency_ms=300))
    assert seen == ["listening", "queued", "listening", "processing", "idle"]
    assert tracker.attributes()["last_latency_ms"] == 300
    assert tracker.total_requests == 1 and tracker.failed_requests == 0


def test_aggregate_prefers_queued_then_listening() -> None:
    tracker = StateTracker()
    a = tracker.begin()
    b = tracker.begin()
    tracker.set_phase(a, "processing")
    assert tracker.state == "listening"
    tracker.set_phase(b, "queued")
    assert tracker.state == "queued"
    assert tracker.attributes()["queued_requests"] == 1
    tracker.finish(b, LastRequest(error="queue_timeout"))
    assert tracker.state == "processing"
    assert tracker.failed_requests == 1
    tracker.finish(a, LastRequest(status="Success"))
    assert tracker.state == "idle"


def test_listener_removal_and_invalid_phase() -> None:
    tracker = StateTracker()
    calls: list[int] = []
    remove = tracker.add_listener(lambda: calls.append(1))
    remove()
    tracker.begin()
    assert calls == []
    with pytest.raises(ValueError):
        tracker.set_phase(0, "idle")
