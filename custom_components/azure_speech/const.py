"""Constants for the Azure Speech integration.

This module must not import Home Assistant so the core logic can be unit
tested without it.
"""

from typing import Final

DOMAIN: Final = "azure_speech"

CONF_API_KEY: Final = "api_key"
CONF_REGION: Final = "region"
CONF_LANGUAGE: Final = "language"
CONF_TIER: Final = "tier"
CONF_TTS_VOICE: Final = "tts_voice"
CONF_TTS_STYLE: Final = "tts_style"
CONF_TTS_STYLE_DEGREE: Final = "tts_style_degree"
CONF_TTS_TEMPERATURE: Final = "tts_temperature"
CONF_TTS_RATE: Final = "tts_rate"
CONF_TTS_PITCH: Final = "tts_pitch"
CONF_TTS_VOLUME: Final = "tts_volume"

# A room (config subentry): the satellite that listens, the speaker that answers.
SUBENTRY_ROOM: Final = "room"
CONF_SATELLITE: Final = "satellite"
CONF_SPEAKER: Final = "speaker"
CONF_MUTE_PANEL: Final = "mute_panel"

TIER_FREE: Final = "f0"
TIER_STANDARD: Final = "s0"
TIERS: Final = [TIER_FREE, TIER_STANDARD]

DEFAULT_REGION: Final = "westeurope"
DEFAULT_LANGUAGE: Final = "hr-HR"
DEFAULT_TIER: Final = TIER_FREE
DEFAULT_TITLE: Final = "Azure Speech"
DEFAULT_TTS_VOICE: Final = "hr-HR-GabrijelaNeural"

# Options a TTS call can carry (the pipeline sets "voice").
TTS_OPTION_VOICE: Final = "voice"
TTS_OPTION_STYLE: Final = "style"
TTS_OPTION_STYLE_DEGREE: Final = "style_degree"
TTS_OPTION_TEMPERATURE: Final = "temperature"
TTS_OPTION_RATE: Final = "rate"
TTS_OPTION_PITCH: Final = "pitch"
TTS_OPTION_VOLUME: Final = "volume"

# Audio the entity accepts (what the wall panels send).
SAMPLE_RATE: Final = 16000
SAMPLE_WIDTH: Final = 2  # bytes, 16-bit
CHANNELS: Final = 1
BYTES_PER_SECOND: Final = SAMPLE_RATE * SAMPLE_WIDTH * CHANNELS

# Azure: "Requests that use the REST API for short audio and transmit audio
# directly can contain no more than 60 seconds of audio."
MAX_AUDIO_SECONDS: Final = 60.0
MAX_AUDIO_BYTES: Final = int(MAX_AUDIO_SECONDS * BYTES_PER_SECOND)

# F0 allows one concurrent request. A request that arrives while another is
# running keeps receiving audio into a buffer and waits for its turn.
F0_MAX_CONCURRENT: Final = 1
QUEUE_MAX_WAIT_SECONDS: Final = 20.0
QUEUE_MAX_WAITING: Final = 2
QUEUE_MAX_BUFFER_SECONDS: Final = 30.0
QUEUE_MAX_BUFFER_BYTES: Final = int(QUEUE_MAX_BUFFER_SECONDS * BYTES_PER_SECOND)

# Network.
CONNECT_TIMEOUT_SECONDS: Final = 5.0
# How long to wait for Azure's answer after the last audio byte was sent.
RESPONSE_TIMEOUT_SECONDS: Final = 10.0
# One retry for transient errors (429 without quota, network, 5xx).
MAX_ATTEMPTS: Final = 2
RETRY_DELAY_SECONDS: Final = 0.5
# Azure docs: "If you're using chunked transfer, send Expect: 100-continue."
USE_EXPECT_100: Final = True

# Visible states (sensor, device_class enum).
STATE_IDLE: Final = "idle"
STATE_LISTENING: Final = "listening"
STATE_QUEUED: Final = "queued"
STATE_PROCESSING: Final = "processing"
STATES: Final = [STATE_IDLE, STATE_LISTENING, STATE_QUEUED, STATE_PROCESSING]

# Azure speech-to-text locales offered in the UI and to the pipeline.
SUPPORTED_LANGUAGES: Final = sorted(
    [
        "bg-BG",
        "bs-BA",
        "cs-CZ",
        "da-DK",
        "de-AT",
        "de-CH",
        "de-DE",
        "el-GR",
        "en-AU",
        "en-GB",
        "en-IE",
        "en-US",
        "es-ES",
        "es-MX",
        "et-EE",
        "fi-FI",
        "fr-FR",
        "hr-HR",
        "hu-HU",
        "it-IT",
        "ja-JP",
        "ko-KR",
        "lt-LT",
        "lv-LV",
        "mk-MK",
        "nb-NO",
        "nl-NL",
        "pl-PL",
        "pt-BR",
        "pt-PT",
        "ro-RO",
        "ru-RU",
        "sk-SK",
        "sl-SI",
        "sq-AL",
        "sr-RS",
        "sv-SE",
        "tr-TR",
        "uk-UA",
        "zh-CN",
    ]
)
