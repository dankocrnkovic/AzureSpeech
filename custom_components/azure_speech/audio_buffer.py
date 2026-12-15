"""In-memory audio buffer that can be read while it is being filled."""

import asyncio
from collections.abc import AsyncIterator


class AudioBuffer:
    """Append-only list of audio chunks.

    One task appends audio as it arrives; readers iterate from the start and
    wait for more until the buffer is closed. Every reader sees all audio,
    so a request can be replayed (retry) without asking the caller again.
    """

    def __init__(self) -> None:
        """Initialize an empty buffer."""
        self._chunks: list[bytes] = []
        self._size = 0
        self._closed = False
        self._error: BaseException | None = None
        self._changed = asyncio.Event()

    @property
    def size(self) -> int:
        """Return the number of buffered bytes."""
        return self._size

    @property
    def closed(self) -> bool:
        """Return True once no more audio will be appended."""
        return self._closed

    def append(self, data: bytes) -> None:
        """Add a chunk of audio."""
        if self._closed:
            raise RuntimeError("Audio buffer is closed")
        if not data:
            return
        self._chunks.append(data)
        self._size += len(data)
        self._notify()

    def close(self, error: BaseException | None = None) -> None:
        """Mark the end of the audio, optionally because of an error."""
        if self._closed:
            return
        self._closed = True
        self._error = error
        self._notify()

    def _notify(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    async def read(self) -> AsyncIterator[bytes]:
        """Yield all audio from the start, waiting for more until closed."""
        index = 0
        while True:
            while index < len(self._chunks):
                chunk = self._chunks[index]
                index += 1
                yield chunk
            if self._closed:
                if self._error is not None:
                    raise AudioStreamAborted from self._error
                return
            await self._changed.wait()

    def getvalue(self) -> bytes:
        """Return all buffered audio (tests and diagnostics)."""
        return b"".join(self._chunks)


class AudioStreamAborted(Exception):
    """The incoming audio stream failed while it was being sent."""
