"""Reply routing: which run's TTS to play on the room speaker, and when to mute."""

from datetime import UTC, datetime, timedelta

from azure_speech.reply_route import (
    Decision,
    ReplyRouter,
    Room,
    RunEvent,
    asks_for_command,
    reply_token,
    rooms_from_data,
)

SAT = "assist_satellite.bedroom_panel"
OTHER = "assist_satellite.livingroom_panel"
ROOM = Room(SAT, "media_player.bedroom_speaker", mute_panel=True)
T0 = datetime(2026, 12, 16, 20, 0, 0, tzinfo=UTC)


def run(satellite: str, token: str | None, start: datetime, *, tts: bool = True):
    data = {"satellite_id": satellite, "conversation_id": "c"}
    if token is not None:
        data["tts_output"] = {"token": token, "url": f"/api/tts_proxy/{token}"}
    events = [RunEvent("run-start", data, start), RunEvent("stt-start", {}, start)]
    if tts:
        events.append(RunEvent("tts-start", {"tts_input": "U redu."}, start + timedelta(seconds=3)))
        events.append(RunEvent("tts-end", {}, start + timedelta(seconds=3)))
        events.append(RunEvent("run-end", None, start + timedelta(seconds=3)))
    return events


def streaming_run(satellite: str, token: str, start: datetime):
    """A run whose long reply has started while the agent still writes it."""
    return [
        *run(satellite, token, start, tts=False),
        RunEvent("intent-start", {"intent_input": "Kakvo je vrijeme?"}, start),
        RunEvent("intent-progress", {"chat_log_delta": {"role": "assistant"}}, start),
        RunEvent(
            "intent-progress", {"tts_start_streaming": True}, start + timedelta(seconds=3)
        ),
    ]


def prompt_run(satellite: str, token: str, start: datetime, *, tts: bool):
    """A run that asks for the command: nobody spoke after the wake word."""
    events = run(satellite, token, start, tts=tts)
    events.insert(2, RunEvent("intent-start", {"intent_input": ""}, start))
    return events


def test_rooms_from_data_skips_incomplete():
    rooms = rooms_from_data(
        [
            {"satellite": SAT, "speaker": "media_player.bedroom_speaker", "mute_panel": False},
            {"satellite": OTHER},
            {"speaker": "media_player.x"},
        ]
    )
    assert rooms == {SAT: Room(SAT, "media_player.bedroom_speaker", mute_panel=False)}


def test_rooms_default_to_muting_the_panel():
    assert rooms_from_data([{"satellite": SAT, "speaker": "media_player.s"}])[SAT].mute_panel


def test_reply_token_newest_run_of_the_satellite():
    runs = [
        run(SAT, "old", T0 - timedelta(seconds=20)),
        run(OTHER, "other", T0 + timedelta(seconds=1)),
        run(SAT, "new", T0),
    ]
    assert reply_token(runs, SAT, T0 + timedelta(seconds=4)) == "new"
    assert reply_token(runs, OTHER, T0 + timedelta(seconds=5)) == "other"


def test_reply_token_needs_tts_started():
    runs = [run(SAT, "done", T0 - timedelta(seconds=10)), run(SAT, "now", T0, tts=False)]
    # The newest run has not spoken: an older run must not be played instead.
    assert reply_token(runs, SAT, T0 + timedelta(seconds=1)) is None


def test_reply_token_ignores_an_old_tts_start():
    runs = [run(SAT, "t", T0)]
    assert reply_token(runs, SAT, T0 + timedelta(seconds=3, milliseconds=10)) == "t"
    assert reply_token(runs, SAT, T0 + timedelta(seconds=60)) is None


def test_reply_token_when_the_reply_streams_before_the_tts_stage():
    runs = [streaming_run(SAT, "t", T0)]
    assert reply_token(runs, SAT, T0 + timedelta(seconds=3)) == "t"
    assert reply_token(runs, SAT, T0 + timedelta(seconds=60)) is None


def test_reply_token_ignores_progress_without_speech():
    # The same run, a moment before its speech starts.
    assert reply_token([streaming_run(SAT, "t", T0)[:-1]], SAT, T0) is None


def test_reply_token_counts_age_from_the_latest_start_of_speech():
    # Before 2027.1 the satellite responds at tts-start, which for a slow
    # agent comes long after the reply started streaming.
    events = streaming_run(SAT, "t", T0)
    events.append(RunEvent("tts-start", {}, T0 + timedelta(seconds=40)))
    assert reply_token([events], SAT, T0 + timedelta(seconds=40)) == "t"


def test_asks_for_command_looks_at_the_newest_run_only():
    prompt = prompt_run(SAT, "p", T0, tts=True)
    assert asks_for_command([prompt], SAT)
    assert not asks_for_command([prompt], OTHER)
    later = streaming_run(SAT, "t", T0 + timedelta(seconds=5))
    assert not asks_for_command([prompt, later], SAT)
    assert not asks_for_command([], SAT)


def test_reply_token_without_tts_output_or_runs():
    assert reply_token([run(SAT, None, T0)], SAT, T0 + timedelta(seconds=4)) is None
    assert reply_token([], SAT, T0) is None
    assert reply_token([[RunEvent("stt-start", {}, T0)]], SAT, T0) is None


def on(router, state, room=ROOM, *, available=True, muted=False, runs=(), now=None):
    return router.on_state(
        SAT,
        state,
        room,
        speaker_available=available,
        panel_muted=muted,
        runs=runs,
        now=now or T0 + timedelta(seconds=4),
    )


def test_full_turn_mutes_plays_and_unmutes():
    router = ReplyRouter()
    assert on(router, "listening") == Decision(warm_up=True)
    assert on(router, "processing") == Decision(mute=True)
    assert router.muted(SAT)
    # Already muted by the router: not muted again.
    assert on(router, "responding", muted=True, runs=[run(SAT, "t1", T0)]) == Decision(
        play_token="t1"
    )
    assert on(router, "idle", muted=True) == Decision(unmute=True)
    assert not router.muted(SAT)


def test_streamed_reply_plays_on_the_speaker_and_keeps_the_panel_muted():
    router = ReplyRouter()
    runs = [streaming_run(SAT, "t1", T0)]
    assert on(router, "processing", runs=[runs[0][:3]]) == Decision(mute=True)
    assert on(router, "responding", muted=True, runs=runs) == Decision(play_token="t1")
    assert on(router, "idle", muted=True) == Decision(unmute=True)


def test_prompt_for_the_command_stays_on_the_panel():
    router = ReplyRouter()
    on(router, "listening")
    prompt = [prompt_run(SAT, "p", T0, tts=False)]
    assert on(router, "processing", runs=prompt) == Decision()
    prompt = [prompt_run(SAT, "p", T0, tts=True)]
    assert on(router, "responding", runs=prompt) == Decision()
    # The command that follows is answered on the speaker as usual.
    later = T0 + timedelta(seconds=10)
    runs = [*prompt, streaming_run(SAT, "t", later)]
    assert on(router, "processing", runs=runs) == Decision(mute=True)
    assert on(
        router, "responding", muted=True, runs=runs, now=later + timedelta(seconds=3)
    ) == Decision(play_token="t")


def test_prompt_for_the_command_unmutes_a_panel_muted_in_a_follow_up():
    router = ReplyRouter()
    on(router, "processing")
    on(router, "responding", muted=True, runs=[run(SAT, "t1", T0)])
    on(router, "listening", muted=True)
    later = T0 + timedelta(seconds=10)
    runs = [run(SAT, "t1", T0), prompt_run(SAT, "p", later, tts=False)]
    assert on(router, "processing", muted=True, runs=runs) == Decision(unmute=True)


def test_start_conversation_turn_mutes_when_responding():
    # A turn started by Home Assistant goes from idle straight to responding.
    router = ReplyRouter()
    assert on(router, "responding", runs=[run(SAT, "t1", T0)]) == Decision(
        mute=True, play_token="t1"
    )


def test_announcement_does_not_replay_the_last_reply():
    router = ReplyRouter()
    runs = [run(SAT, "t1", T0)]
    on(router, "processing")
    on(router, "responding", muted=True, runs=runs)
    on(router, "idle", muted=True)
    # An announcement: responding without a new run.
    assert on(router, "responding", runs=runs) == Decision()
    assert not router.muted(SAT)


def test_follow_up_turn_plays_its_own_reply():
    router = ReplyRouter()
    on(router, "listening")
    on(router, "processing")
    assert on(router, "responding", muted=True, runs=[run(SAT, "t1", T0)]).play_token == "t1"
    # continue_conversation: listening again, the panel stays muted and the
    # speaker, still warm, is not started again.
    assert on(router, "listening", muted=True) == Decision()
    assert on(router, "processing", muted=True) == Decision()
    later = T0 + timedelta(seconds=10)
    decision = on(
        router,
        "responding",
        muted=True,
        runs=[run(SAT, "t1", T0), run(SAT, "t2", later)],
        now=later + timedelta(seconds=4),
    )
    assert decision == Decision(play_token="t2")


def test_no_reply_to_play_unmutes_the_panel():
    router = ReplyRouter()
    on(router, "processing")
    # The run has no TTS output: let the panel answer.
    assert on(router, "responding", muted=True, runs=[run(SAT, None, T0)]) == Decision(
        unmute=True
    )


def test_unconfigured_satellite_is_left_alone():
    router = ReplyRouter()
    assert on(router, "processing", room=None) == Decision()
    assert on(router, "responding", room=None, runs=[run(SAT, "t", T0)]) == Decision()


def test_unavailable_speaker_leaves_the_panel_speaking():
    router = ReplyRouter()
    assert on(router, "processing", available=False) == Decision()
    assert on(router, "responding", available=False, runs=[run(SAT, "t", T0)]) == Decision()


def test_room_removed_mid_turn_unmutes():
    router = ReplyRouter()
    on(router, "processing")
    assert on(router, "responding", room=None, muted=True) == Decision(unmute=True)


def test_panel_muted_by_someone_else_is_not_touched():
    router = ReplyRouter()
    assert on(router, "processing", muted=True) == Decision()
    assert on(router, "responding", muted=True, runs=[run(SAT, "t", T0)]) == Decision(
        play_token="t"
    )
    assert on(router, "idle", muted=True) == Decision()


def test_mute_disabled_or_no_panel_player():
    router = ReplyRouter()
    room = Room(SAT, "media_player.s", mute_panel=False)
    assert on(router, "processing", room=room) == Decision()
    assert on(router, "processing", muted=None) == Decision()
    assert on(router, "responding", muted=None, runs=[run(SAT, "t", T0)]) == Decision(
        play_token="t"
    )


def test_play_failed_unmutes_only_a_panel_the_router_muted():
    router = ReplyRouter()
    assert router.play_failed(SAT) is False
    on(router, "processing")
    assert router.play_failed(SAT) is True
    assert not router.muted(SAT)


def test_unavailable_satellite_unmutes():
    router = ReplyRouter()
    on(router, "processing")
    assert on(router, "unavailable", muted=True) == Decision(unmute=True)


def test_release_all_returns_muted_panels():
    router = ReplyRouter()
    on(router, "processing")
    assert router.release_all() == [SAT]
    assert router.release_all() == []


def test_warm_up_once_per_turn():
    router = ReplyRouter()
    assert on(router, "listening") == Decision(warm_up=True)
    assert on(router, "listening") == Decision()
    on(router, "idle")
    assert on(router, "listening") == Decision(warm_up=True)


def test_no_warm_up_without_room_or_speaker():
    router = ReplyRouter()
    assert on(router, "listening", room=None) == Decision()
    assert on(router, "listening", available=False) == Decision()
