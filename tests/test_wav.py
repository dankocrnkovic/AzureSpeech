"""WAV header tests."""

import struct
import wave
import io

import pytest

from azure_speech.const import MAX_AUDIO_SECONDS
from azure_speech.wav import (
    WavFormatError,
    build_wav_header,
    is_riff,
    parse_wav_header,
)


def test_header_fields_match_panel_format() -> None:
    header = build_wav_header(data_size=32000)
    assert len(header) == 44
    assert header[:4] == b"RIFF" and header[8:16] == b"WAVEfmt "
    assert struct.unpack("<I", header[4:8])[0] == 36 + 32000
    fmt = struct.unpack("<IHHIIHH", header[16:36])
    assert fmt == (16, 1, 1, 16000, 32000, 2, 16)
    assert header[36:40] == b"data"
    assert struct.unpack("<I", header[40:44])[0] == 32000


def test_streaming_header_declares_60_seconds() -> None:
    header = build_wav_header()
    assert struct.unpack("<I", header[40:44])[0] == int(MAX_AUDIO_SECONDS * 32000)


def test_header_readable_by_wave_module() -> None:
    pcm = b"\x01\x00" * 1600
    with wave.open(io.BytesIO(build_wav_header(data_size=len(pcm)) + pcm)) as wav:
        assert wav.getframerate() == 16000
        assert wav.getsampwidth() == 2
        assert wav.getnchannels() == 1
        assert wav.readframes(10_000) == pcm


def test_parse_roundtrip_and_python_wave_output() -> None:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 100)
    data = buf.getvalue()
    info = parse_wav_header(data)
    assert info is not None
    assert (info.sample_rate, info.sample_width, info.channels) == (16000, 2, 1)
    assert data[info.data_offset :] == b"\x00\x00" * 100


def test_parse_skips_extra_chunks() -> None:
    header = build_wav_header(data_size=4)
    extra = b"LIST" + struct.pack("<I", 5) + b"abcde" + b"\x00"  # odd size, padded
    data = header[:36] + extra + header[36:] + b"\x01\x02\x03\x04"
    info = parse_wav_header(data)
    assert info is not None
    assert data[info.data_offset :] == b"\x01\x02\x03\x04"


def test_parse_needs_more_data() -> None:
    header = build_wav_header()
    assert parse_wav_header(header[:2]) is None
    assert parse_wav_header(header[:20]) is None
    assert parse_wav_header(header[:40]) is None
    assert parse_wav_header(header) is not None


def test_parse_rejects_non_wav() -> None:
    with pytest.raises(WavFormatError):
        parse_wav_header(b"\x00\x01" * 20)
    assert not is_riff(b"\x00\x01\x02\x03")
    assert is_riff(build_wav_header())
