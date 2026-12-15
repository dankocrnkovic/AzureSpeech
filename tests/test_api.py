"""Azure client tests: response parsing, error mapping, chunked streaming."""

import asyncio
import logging

import aiohttp
import pytest

from azure_speech.api import (
    AuthError,
    AzureSttClient,
    BadRequestError,
    NetworkError,
    QuotaError,
    RateLimitError,
    ResponseTimeoutError,
    ServiceError,
    build_url,
    classify_http_error,
    is_valid_region,
    normalize_region,
    parse_response,
)

from fake_azure import FakeAzure

SECRET = "0123456789abcdef-SECRET-KEY"


# --- parsing -------------------------------------------------------------


def test_parse_detailed_success() -> None:
    result = parse_response(
        {
            "RecognitionStatus": "Success",
            "Offset": "1000",
            "Duration": "25000000",
            "NBest": [
                {
                    "Confidence": 0.93,
                    "Lexical": "upali svjetlo",
                    "ITN": "upali svjetlo",
                    "MaskedITN": "upali svjetlo",
                    "Display": "Upali svjetlo.",
                },
                {"Confidence": 0.5, "Display": "Upali svijetlo."},
            ],
        }
    )
    assert result.has_text
    assert result.text == "Upali svjetlo."
    assert result.confidence == 0.93
    assert result.offset == 1000 and result.duration == 25000000


def test_parse_simple_success() -> None:
    result = parse_response({"RecognitionStatus": "Success", "DisplayText": " Bok. "})
    assert result.text == "Bok."
    assert result.confidence is None


@pytest.mark.parametrize("status", ["NoMatch", "InitialSilenceTimeout", "BabbleTimeout"])
def test_parse_no_speech(status: str) -> None:
    result = parse_response({"RecognitionStatus": status, "Offset": 0, "Duration": 0})
    assert not result.has_text
    assert result.status == status


def test_parse_success_without_text_is_not_text() -> None:
    assert not parse_response({"RecognitionStatus": "Success", "NBest": []}).has_text


@pytest.mark.parametrize(
    "data", [{"RecognitionStatus": "Error"}, {"RecognitionStatus": "Weird"}, {}, []]
)
def test_parse_errors(data: object) -> None:
    with pytest.raises(ServiceError):
        parse_response(data)


# --- error mapping -------------------------------------------------------


def test_classify() -> None:
    assert isinstance(classify_http_error(401, ""), AuthError)
    assert isinstance(classify_http_error(403, "Access denied"), AuthError)
    assert isinstance(
        classify_http_error(403, "Out of call volume quota for SpeechServices F0"),
        QuotaError,
    )
    assert isinstance(classify_http_error(429, "Quota exceeded"), QuotaError)
    err = classify_http_error(429, "Too many requests", {"Retry-After": "1"})
    assert isinstance(err, RateLimitError) and err.retryable and err.retry_after == 1.0
    assert isinstance(classify_http_error(400, "bad language"), BadRequestError)
    assert isinstance(classify_http_error(408, ""), ResponseTimeoutError)
    assert isinstance(classify_http_error(503, ""), ServiceError)
    assert not AuthError("x").retryable and not QuotaError("x").retryable


def test_region_and_url() -> None:
    assert normalize_region(" West Europe ") == "westeurope"
    assert is_valid_region("westeurope")
    assert not is_valid_region("west-europe.evil.com")
    assert build_url("westeurope", "hr-HR") == (
        "https://westeurope.stt.speech.microsoft.com/speech/recognition/"
        "conversation/cognitiveservices/v1?language=hr-HR&format=detailed"
    )


# --- HTTP ----------------------------------------------------------------


@pytest.fixture
async def fake() -> FakeAzure:
    server = FakeAzure()
    await server.start()
    yield server
    await server.close()


@pytest.fixture
async def session() -> aiohttp.ClientSession:
    async with aiohttp.ClientSession() as client_session:
        yield client_session


def make_client(session, fake, **kwargs) -> AzureSttClient:
    return AzureSttClient(session, SECRET, "westeurope", url_builder=fake.url_builder, **kwargs)


async def test_request_headers_and_body(fake, session) -> None:
    client = make_client(session, fake)

    async def audio():
        yield b"\x01\x00" * 100
        yield b"\x02\x00" * 100

    result = await client.recognize("hr-HR", audio())
    assert result.text == "Upali svjetlo u kuhinji."
    got = fake.received[0]
    assert got.headers["Ocp-Apim-Subscription-Key"] == SECRET
    assert got.headers["Content-Type"] == "audio/wav; codecs=audio/pcm; samplerate=16000"
    assert got.headers["Accept"] == "application/json"
    assert got.headers["Transfer-Encoding"] == "chunked"
    assert got.headers["Expect"] == "100-continue"
    assert got.query == {"language": "hr-HR", "format": "detailed"}
    assert got.body[:4] == b"RIFF"
    assert FakeAzure.pcm_of(got) == b"\x01\x00" * 100 + b"\x02\x00" * 100


async def test_audio_is_streamed_before_it_is_complete(fake, session) -> None:
    """The server must see the first audio while the caller still holds the rest."""
    first_audio_seen = asyncio.Event()
    fake.on_first_audio = first_audio_seen.set
    client = make_client(session, fake)
    sent_flag: list[bool] = []

    async def audio():
        yield b"\x05\x00" * 1600
        # Not streamed => the server never sees this chunk => timeout.
        await asyncio.wait_for(first_audio_seen.wait(), 2)
        yield b"\x06\x00" * 1600

    result = await client.recognize("hr-HR", audio(), on_audio_sent=lambda: sent_flag.append(True))
    assert result.has_text
    assert sent_flag == [True]
    assert FakeAzure.pcm_of(fake.received[0]) == b"\x05\x00" * 1600 + b"\x06\x00" * 1600


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (401, "Unauthorized", AuthError),
        (403, "Out of call volume quota", QuotaError),
        (429, "Too many requests", RateLimitError),
        (400, "Unsupported language", BadRequestError),
        (500, "boom", ServiceError),
    ],
)
async def test_http_errors(fake, session, status, body, error, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    fake.responses.append((status, body))
    client = make_client(session, fake)

    async def audio():
        yield b"\x00\x00" * 10

    with pytest.raises(error) as info:
        await client.recognize("hr-HR", audio())
    assert SECRET not in str(info.value)
    assert SECRET not in caplog.text
    assert SECRET not in repr(client)


async def test_response_timeout_after_audio(fake, session) -> None:
    fake.response_delay = 1.0
    client = make_client(session, fake, response_timeout=0.2)

    async def audio():
        yield b"\x00\x00" * 10

    with pytest.raises(ResponseTimeoutError):
        await client.recognize("hr-HR", audio())


async def test_network_error(session) -> None:
    client = AzureSttClient(
        session,
        SECRET,
        "westeurope",
        url_builder=lambda region, language: "http://127.0.0.1:9/speech",
        connect_timeout=1,
    )

    async def audio():
        yield b"\x00\x00" * 10

    with pytest.raises(NetworkError) as info:
        await client.recognize("hr-HR", audio())
    assert SECRET not in str(info.value)


async def test_validate_sends_silence(fake, session) -> None:
    fake.responses.append((200, {"RecognitionStatus": "InitialSilenceTimeout"}))
    client = make_client(session, fake)
    result = await client.validate("hr-HR")
    assert result.status == "InitialSilenceTimeout"
    pcm = FakeAzure.pcm_of(fake.received[0])
    assert pcm == b"\x00\x00" * 4000
