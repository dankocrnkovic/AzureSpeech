"""A local HTTP server that behaves like the Azure short-audio endpoint."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import json
import time

from aiohttp import web
from aiohttp.test_utils import TestServer

from azure_speech.wav import parse_wav_header


@dataclass
class Received:
    headers: dict[str, str]
    query: dict[str, str]
    body: bytes
    chunk_times: list[float]
    started: float
    finished: float


@dataclass
class FakeAzure:
    """Configurable fake. ``responses`` are popped per request."""

    responses: list[tuple[int, object]] = field(default_factory=list)
    default: tuple[int, object] = (
        200,
        {
            "RecognitionStatus": "Success",
            "Offset": 100,
            "Duration": 200,
            "NBest": [{"Confidence": 0.9, "Display": "Upali svjetlo u kuhinji."}],
        },
    )
    received: list[Received] = field(default_factory=list)
    active: int = 0
    peak_active: int = 0
    max_concurrent: int | None = None  # emulate F0: 429 when exceeded
    response_delay: float = 0.0
    on_first_audio: Callable[[], None] | None = None
    server: TestServer | None = None

    async def handler(self, request: web.Request) -> web.StreamResponse:
        self.active += 1
        self.peak_active = max(self.peak_active, self.active)
        try:
            if self.max_concurrent is not None and self.active > self.max_concurrent:
                return web.Response(status=429, text="Too many requests")
            started = time.monotonic()
            body = bytearray()
            times: list[float] = []
            notified = False
            async for chunk in request.content.iter_any():
                body.extend(chunk)
                times.append(time.monotonic())
                if not notified and len(body) > 44 and self.on_first_audio:
                    notified = True
                    self.on_first_audio()
            self.received.append(
                Received(
                    headers=dict(request.headers),
                    query=dict(request.query),
                    body=bytes(body),
                    chunk_times=times,
                    started=started,
                    finished=time.monotonic(),
                )
            )
            if self.response_delay:
                await asyncio.sleep(self.response_delay)
            status, payload = self.responses.pop(0) if self.responses else self.default
            if isinstance(payload, str):
                return web.Response(status=status, text=payload)
            return web.Response(
                status=status, text=json.dumps(payload), content_type="application/json"
            )
        finally:
            self.active -= 1

    async def start(self) -> None:
        app = web.Application()
        app.router.add_post("/speech", self.handler)
        self.server = TestServer(app)
        await self.server.start_server()

    async def close(self) -> None:
        if self.server:
            await self.server.close()

    def url_builder(self, region: str, language: str) -> str:
        assert self.server is not None
        return str(self.server.make_url(f"/speech?language={language}&format=detailed"))

    @staticmethod
    def pcm_of(received: Received) -> bytes:
        info = parse_wav_header(received.body)
        assert info is not None
        return received.body[info.data_offset :]
