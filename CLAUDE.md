# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Home Assistant custom integration, domain `azure_speech`, in `custom_components/azure_speech/`. It provides an STT entity (Azure REST API for short audio, streamed with chunked transfer), a TTS entity (Azure TTS REST, streamed mp3), sensors for state and billable usage, and "rooms" that play a satellite's replies on another speaker. It is deployed by copying the folder to `/config/custom_components/azure_speech/` on the HA host (`\\192.168.3.10\config\...`), then restarting HA. The README (English) is the user guide: features, limits, installation, configuration options, usage/billing accounting and error codes. Keep it in step when behavior or options change.

## Commands

The venv is Python 3.14 (the code uses 3.14-only syntax such as `except TypeError, ValueError:`). Home Assistant is **not** installed in it.

```powershell
.venv/Scripts/python -m pytest                                  # all tests (no HA, no Azure)
.venv/Scripts/python -m pytest tests/test_recognizer.py -k name # one test
.venv/Scripts/ruff check .                                       # ruff.toml: HA import order, RUF012 off
.venv/Scripts/python tools/make_icon.py                          # regenerate brand/icon.png and icon@2x.png
```

`pytest.ini` sets `asyncio_mode = auto`, so async tests need no marker.

## Architecture

**HA / non-HA split.** Only `__init__.py`, `config_flow.py`, `entity.py`, `reply_relay.py`, `sensor.py`, `stt.py` and `tts.py` import Home Assistant. Everything else (`api.py`, `tts_api.py`, `recognizer.py`, `tts_service.py`, `limiter.py`, `audio_buffer.py`, `reply_route.py`, `state.py`, `ssml.py`, `wav.py`, `const.py`) must stay HA-free so it can be tested. `tests/conftest.py` makes this work by registering a stub package named `azure_speech` pointing at the component folder, so the package `__init__.py` (which imports HA) is never executed; tests import `azure_speech.<module>`. The HA platform files are thin adapters and have no tests.

**Runtime wiring.** `async_setup_entry` in `__init__.py` builds one `AzureSttRuntimeData` per entry (`entry.runtime_data`): the STT client, a `RequestLimiter`, a shared `StateTracker`, a `Recognizer`, a `Synthesizer` around the TTS client, default `TtsSettings`, and the Azure voice list. Settings are read with `entry_setting()`: `entry.options` override `entry.data`. The options flow is `OptionsFlowWithReload`, so changing options reloads the entry.

**STT request flow (`recognizer.py`).** A pump task reads the HA audio stream into an `AudioBuffer` from the start, while the main task waits for a limiter slot and then POSTs a WAV header followed by the buffered PCM. On the F0 tier the limiter allows one request at a time; others are queued (bounded wait, queue length and buffer size, all in `const.py`). Audio past 60 s is truncated. Transient errors (429 without quota, network, 5xx, Azure status `Error`) are retried once. A slot must be released on every path: the pipeline can cancel the request in the moment between the limiter granting the slot and `_send` taking it over (a panel dropping its connection right after it starts listening did this), so `_run` releases a granted slot it has not handed over; `test_cancel_right_at_start_releases_slot` covers it. `Recognizer.recognize` returns an `Outcome` with a short error code; the entity turns `auth` into a reauth flow, and NoMatch/silence into an empty successful result.

**Errors.** `api.py` defines `AzureSttError` subclasses, each with a `code` and `retryable` flag; `classify_http_error` maps HTTP responses to them (403/429 mentioning quota → `QuotaError`, other 401/403 → `AuthError`). `tts_api.py` reuses these. Error codes are what end up in sensor attributes and logs.

**TTS (`ssml.py`, `tts_service.py`).** `build_ssml` wraps text in `<lang xml:lang=...>` when the voice's locale differs from the requested language, omits prosody/style for Dragon HD voices (optionally adds `temperature`), and returns the billable character count by Azure's rules (all markup except `<speak>`/`<voice>`, CJK characters counted twice). `Synthesizer.stream` retries once before the first audio byte and counts characters only after Azure accepts the request.

**Rooms (`reply_route.py`, `reply_relay.py`).** A room is a config subentry (type `room`): satellite entity, speaker, mute flag. `ReplyRelay` listens to `state_changed` of all `assist_satellite.*` entities and reads the rooms from `entry.subentries` on every change, so adding a room needs no reload. The decision runs one loop step after the state change (`call_soon`): the satellite changes state inside the pipeline's event callback, before the run records that event. That event is `tts-start`, or from HA 2027.1, for a reply over about 60 characters, `intent-progress` with `tts_start_streaming` (the `tts-start` that follows changes no state), so `reply_token` accepts both; the stream can be played before its text is complete. A run with an empty `intent_input` is 2027.1's prompt for a missing command and stays on the panel. When a roomed satellite turns `responding`, the TTS stream token of its newest pipeline run is read from the run-start event in `hass.data[KEY_ASSIST_PIPELINE].pipeline_debug`, and `tts.async_get_stream(token).media_source_id` is played on the speaker: one synthesis, shared with the satellite (and the TTS cache). The panel's media player (found on the satellite's device) is muted from `processing` to `idle`. On `listening`, an idle Cast speaker gets the Default Media Receiver started (play_media type `cast`, `app_id`), once per turn, to save the Cast launch time. `ReplyRouter` holds the decisions (never replay a token, only unmute what it muted, unmute when nothing is played) and is tested; `reply_relay.py` only reads HA state and calls services. A relay agent or silent TTS was rejected: HA's TTS cache would skip the entity for repeated answers, and the pipeline handles sentence triggers and local intents before a non-HA agent.

**State and usage.** `StateTracker` holds per-request phases (idle / listening / queued / processing, aggregated by priority) plus cumulative counters: billed STT seconds (each attempt rounded up to a whole second), exact seconds sent, and TTS characters. The usage sensors are `RestoreSensor`s that push restored values back into the tracker with `restore_*` (taking the max) so totals survive restarts.

**Secrets.** The Azure key goes only into request headers. It must never appear in logs, URLs or exception messages; tests assert this using a sentinel key.

## Tests

`tests/fake_azure.py` is a local aiohttp server that mimics the short-audio endpoint and records headers, query, body and chunk timing; `test_tts.py` has a similar `FakeTts`. Tests run against these instead of Azure.

## Other

- Published at https://github.com/dankocrnkovic/AzureSpeech and installed through HACS (`hacs.json`, releases only). `.github/workflows/validate.yml` runs tests, ruff (versions pinned in `requirements_test.txt`), hassfest and the HACS action; `release.yml` runs on a `v*` tag, reuses validate.yml without the HACS job (`skip_hacs: true`), requires the tag to equal `version` in `manifest.json`, and publishes `azure_speech.zip` (the integration folder's contents) as a GitHub release.
- `backup/` (local only, gitignored) holds copies of HA's assist pipeline config from before the switch to Azure, for rollback. Don't edit them or add them to git.
- User-visible strings live in `strings.json` with `translations/en.json` and `translations/hr.json`; keep all three in sync.
