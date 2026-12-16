"""TTS client and synthesizer tests against a fake Azure endpoint."""

import asyncio

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from azure_speech.api import AuthError, BadRequestError, QuotaError
from azure_speech.state import StateTracker
from azure_speech.tts_api import AzureTtsClient, voice_styles, voices_for_language
from azure_speech.tts_service import Synthesizer, VoiceSettings

SECRET = "tts-SECRET-key-0123456789"
AUDIO = b"ID3" + bytes(range(256)) * 40


class FakeTts:
    def __init__(self) -> None:
        self.requests: list[tuple[dict, bytes]] = []
        self.responses: list[tuple[int, str]] = []
        self.chunk_delay = 0.0
        self.voices = [
            {"ShortName": "hr-HR-GabrijelaNeural", "LocalName": "Gabrijela", "Locale": "hr-HR"},
            {"ShortName": "hr-HR-SreckoNeural", "LocalName": "Srećko", "Locale": "hr-HR"},
            {"ShortName": "it-IT-IsabellaMultilingualNeural", "LocalName": "Isabella", "Locale": "it-IT",
             "SecondaryLocaleList": ["hr-HR", "en-US"]},
            {"ShortName": "de-DE-Seraphina:DragonHDLatestNeural", "DisplayName": "Seraphina", "Locale": "de-DE"},
            {"ShortName": "en-US-AriaNeural", "LocalName": "Aria", "Locale": "en-US",
             "StyleList": ["cheerful", "sad"]},
        ]
        self.server: TestServer | None = None

    async def synth(self, request: web.Request) -> web.StreamResponse:
        self.requests.append((dict(request.headers), await request.read()))
        if self.responses:
            status, text = self.responses.pop(0)
            return web.Response(status=status, text=text)
        response = web.StreamResponse(headers={"Content-Type": "audio/mpeg"})
        await response.prepare(request)
        for i in range(0, len(AUDIO), 1000):
            await response.write(AUDIO[i : i + 1000])
            if self.chunk_delay:
                await asyncio.sleep(self.chunk_delay)
        await response.write_eof()
        return response

    async def list_voices(self, request: web.Request) -> web.Response:
        assert request.headers["Ocp-Apim-Subscription-Key"] == SECRET
        return web.json_response(self.voices)

    async def start(self) -> None:
        app = web.Application()
        app.router.add_post("/tts", self.synth)
        app.router.add_get("/voices", self.list_voices)
        self.server = TestServer(app)
        await self.server.start_server()

    def client(self, session) -> AzureTtsClient:
        return AzureTtsClient(
            session,
            SECRET,
            "westeurope",
            tts_url_builder=lambda region: str(self.server.make_url("/tts")),
            voices_url_builder=lambda region: str(self.server.make_url("/voices")),
        )


@pytest.fixture
async def fake():
    server = FakeTts()
    await server.start()
    yield server
    await server.server.close()


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as client_session:
        yield client_session


ISABELLA = VoiceSettings(voice="it-IT-IsabellaMultilingualNeural", language="hr-HR")


async def test_stream_headers_body_and_count(fake, session) -> None:
    tracker = StateTracker()
    synth = Synthesizer(fake.client(session), tracker, retry_delay=0.01)
    audio = await synth.stream("Dobar dan.", ISABELLA)
    assert b"".join([c async for c in audio]) == AUDIO
    headers, body = fake.requests[0]
    assert headers["Ocp-Apim-Subscription-Key"] == SECRET
    assert headers["Content-Type"] == "application/ssml+xml"
    assert headers["X-Microsoft-OutputFormat"] == "audio-24khz-48kbitrate-mono-mp3"
    assert headers["User-Agent"]
    assert b'<lang xml:lang="hr-HR">Dobar dan.</lang>' in body
    assert tracker.tts_characters == len('<lang xml:lang="hr-HR">Dobar dan.</lang>')
    assert tracker.tts_requests == 1


async def test_audio_arrives_before_synthesis_ends(fake, session) -> None:
    fake.chunk_delay = 0.05
    synth = Synthesizer(fake.client(session), StateTracker())
    audio = await synth.stream("Bok.", ISABELLA)
    loop = asyncio.get_running_loop()
    start = loop.time()
    first = await anext(audio)
    first_at = loop.time() - start
    rest = b"".join([c async for c in audio])
    total = loop.time() - start
    assert first + rest == AUDIO
    assert first_at < total / 2


async def test_retry_on_429_counts_once(fake, session) -> None:
    fake.responses.append((429, "Too many requests"))
    tracker = StateTracker()
    synth = Synthesizer(fake.client(session), tracker, retry_delay=0.01)
    audio = await synth.stream("Bok.", ISABELLA)
    assert b"".join([c async for c in audio]) == AUDIO
    assert len(fake.requests) == 2
    assert tracker.tts_requests == 1


@pytest.mark.parametrize(
    ("status", "text", "error"),
    [(400, "", BadRequestError), (401, "", AuthError), (403, "Out of call volume quota", QuotaError)],
)
async def test_errors_are_not_counted(fake, session, status, text, error, caplog) -> None:
    fake.responses.append((status, text))
    tracker = StateTracker()
    synth = Synthesizer(fake.client(session), tracker, retry_delay=0.01)
    with pytest.raises(error) as info:
        await synth.stream("Bok.", ISABELLA)
    assert tracker.tts_characters == 0
    assert len(fake.requests) == 1
    assert SECRET not in str(info.value) and SECRET not in caplog.text
    if status == 400:
        assert "voice name" in str(info.value)


async def test_voices_list_and_filter(fake, session) -> None:
    voices = await fake.client(session).voices()
    hr = voices_for_language(voices, "hr-HR")
    ids = [v for v, _ in hr]
    assert ids[:2] == ["hr-HR-GabrijelaNeural", "hr-HR-SreckoNeural"]
    assert "it-IT-IsabellaMultilingualNeural" in ids
    assert "de-DE-Seraphina:DragonHDLatestNeural" in ids
    assert "en-US-AriaNeural" not in ids
    assert ("hr-HR-SreckoNeural", "Srećko (hr-HR-SreckoNeural)") in hr


def test_tts_usage_restore() -> None:
    tracker = StateTracker()
    seen: list[int] = []
    tracker.add_usage_listener(lambda: seen.append(tracker.tts_characters))
    tracker.restore_tts_characters(1000)
    tracker.add_tts_characters(40)
    assert tracker.tts_characters == 1040
    assert seen == [1040]


def test_voice_styles() -> None:
    voices = FakeTts().voices
    assert voice_styles(voices, "en-US-AriaNeural") == ["cheerful", "sad"]
    assert voice_styles(voices, "hr-HR-GabrijelaNeural") == []
    assert voice_styles(voices, "xx-XX-UnknownNeural") is None
    assert voice_styles([], "en-US-AriaNeural") is None


async def test_stream_sends_prosody(fake, session) -> None:
    synth = Synthesizer(fake.client(session), StateTracker())
    settings = VoiceSettings(
        voice="hr-HR-GabrijelaNeural", language="hr-HR", rate=15, pitch="+2st"
    )
    audio = await synth.stream("Bok.", settings)
    assert b"".join([c async for c in audio]) == AUDIO
    _, body = fake.requests[0]
    assert b'<prosody rate="+15%" pitch="+2st">Bok.</prosody>' in body


async def test_invalid_prosody_sends_nothing(fake, session) -> None:
    tracker = StateTracker()
    synth = Synthesizer(fake.client(session), tracker)
    settings = VoiceSettings(voice="hr-HR-GabrijelaNeural", language="hr-HR", rate="loud")
    with pytest.raises(ValueError):
        await synth.stream("Bok.", settings)
    assert fake.requests == []
    assert tracker.tts_characters == 0
