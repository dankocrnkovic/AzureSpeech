"""AudioBuffer tests."""

import asyncio

import pytest

from azure_speech.audio_buffer import AudioBuffer, AudioStreamAborted


async def _collect(buffer: AudioBuffer) -> list[bytes]:
    return [chunk async for chunk in buffer.read()]


async def test_reader_waits_for_data_and_close() -> None:
    buffer = AudioBuffer()
    reader = asyncio.create_task(_collect(buffer))
    await asyncio.sleep(0)
    buffer.append(b"a")
    await asyncio.sleep(0)
    buffer.append(b"b")
    assert not reader.done()
    buffer.close()
    assert await reader == [b"a", b"b"]


async def test_replay_from_start() -> None:
    buffer = AudioBuffer()
    buffer.append(b"12")
    buffer.append(b"34")
    buffer.close()
    assert await _collect(buffer) == [b"12", b"34"]
    assert await _collect(buffer) == [b"12", b"34"]
    assert buffer.size == 4
    assert buffer.getvalue() == b"1234"


async def test_error_reaches_reader() -> None:
    buffer = AudioBuffer()
    buffer.append(b"x")
    buffer.close(RuntimeError("panel gone"))
    with pytest.raises(AudioStreamAborted):
        await _collect(buffer)


async def test_append_after_close_fails() -> None:
    buffer = AudioBuffer()
    buffer.close()
    with pytest.raises(RuntimeError):
        buffer.append(b"x")
