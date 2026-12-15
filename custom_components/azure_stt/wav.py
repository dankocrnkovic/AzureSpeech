"""WAV header helpers (no Home Assistant imports)."""

from dataclasses import dataclass
import struct

from .const import CHANNELS, MAX_AUDIO_SECONDS, SAMPLE_RATE, SAMPLE_WIDTH

WAV_HEADER_SIZE = 44
# Do not look further than this for the "data" chunk of an incoming WAV.
MAX_HEADER_SEARCH = 65536


def build_wav_header(
    sample_rate: int = SAMPLE_RATE,
    sample_width: int = SAMPLE_WIDTH,
    channels: int = CHANNELS,
    data_size: int | None = None,
) -> bytes:
    """Return a 44-byte PCM WAV header.

    The audio is streamed, so its length is not known when the header is
    sent. Without ``data_size`` the header declares the largest amount of
    audio Azure accepts in one request (60 s); the stream simply ends earlier.
    """
    if data_size is None:
        data_size = int(MAX_AUDIO_SECONDS * sample_rate * sample_width * channels)
    byte_rate = sample_rate * sample_width * channels
    block_align = sample_width * channels
    return b"".join(
        (
            b"RIFF",
            struct.pack("<I", 36 + data_size),
            b"WAVE",
            b"fmt ",
            struct.pack(
                "<IHHIIHH",
                16,  # fmt chunk size
                1,  # PCM
                channels,
                sample_rate,
                byte_rate,
                block_align,
                sample_width * 8,
            ),
            b"data",
            struct.pack("<I", data_size),
        )
    )


@dataclass(frozen=True, slots=True)
class WavInfo:
    """Format of an incoming WAV stream."""

    sample_rate: int
    sample_width: int
    channels: int
    audio_format: int
    data_offset: int


class WavFormatError(ValueError):
    """Raised for a RIFF/WAV header that cannot be used."""


def is_riff(data: bytes) -> bool:
    """Return True if the data starts like a RIFF/WAVE file."""
    return len(data) >= 4 and data[:4] == b"RIFF"


def parse_wav_header(data: bytes) -> WavInfo | None:
    """Parse a WAV header at the start of ``data``.

    Returns None if more bytes are needed to find the "data" chunk.
    Raises WavFormatError if the data is not a usable WAV header.
    """
    if len(data) < 12:
        if b"RIFF".startswith(data[:4]):
            return None
        raise WavFormatError("Not a RIFF file")
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise WavFormatError("Not a RIFF/WAVE file")

    pos = 12
    fmt: tuple[int, int, int, int] | None = None
    while True:
        if pos + 8 > len(data):
            if pos > MAX_HEADER_SEARCH:
                raise WavFormatError("No data chunk in WAV header")
            return None
        chunk_id = data[pos : pos + 4]
        (chunk_size,) = struct.unpack("<I", data[pos + 4 : pos + 8])
        body = pos + 8
        if chunk_id == b"fmt ":
            if body + 16 > len(data):
                return None
            audio_format, channels, sample_rate, _, _, bits = struct.unpack(
                "<HHIIHH", data[body : body + 16]
            )
            fmt = (audio_format, channels, sample_rate, bits)
        elif chunk_id == b"data":
            if fmt is None:
                raise WavFormatError("WAV data chunk before fmt chunk")
            audio_format, channels, sample_rate, bits = fmt
            return WavInfo(
                sample_rate=sample_rate,
                sample_width=bits // 8,
                channels=channels,
                audio_format=audio_format,
                data_offset=body,
            )
        # Chunks are word aligned.
        pos = body + chunk_size + (chunk_size & 1)
        if pos > MAX_HEADER_SEARCH:
            raise WavFormatError("No data chunk in WAV header")
