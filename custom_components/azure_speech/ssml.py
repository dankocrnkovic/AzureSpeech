"""Build SSML for Azure text to speech and count billable characters.

No Home Assistant imports.

Azure bills "all markup within the text field of the request body in the
SSML format, except for <speak> and <voice> tags", every Unicode code point,
and counts each Chinese character (also kanji, hanja) twice.
"""

from dataclasses import dataclass
import math
import re
from xml.sax.saxutils import escape, quoteattr

SSML_NS = "http://www.w3.org/2001/10/synthesis"
MSTTS_NS = "http://www.w3.org/2001/mstts"

_XML_ESCAPES = {'"': "&quot;", "'": "&apos;"}


@dataclass(frozen=True, slots=True)
class SsmlRequest:
    """SSML body plus the number of characters Azure bills for it."""

    ssml: str
    billable_characters: int


def voice_locale(voice: str) -> str:
    """Return the locale part of a voice name, e.g. it-IT."""
    parts = voice.split("-")
    if len(parts) < 3:
        return ""
    return f"{parts[0]}-{parts[1]}"


def is_dragon_hd(voice: str) -> bool:
    """Return True for Dragon HD voices (no prosody, no styles)."""
    return ":DragonHD" in voice and ":DragonHDOmni" not in voice


def supports_styles(voice: str) -> bool:
    """Return False for voices documented without mstts:express-as."""
    return not is_dragon_hd(voice)


def supports_prosody(voice: str) -> bool:
    """Return False for voices documented without <prosody>."""
    return not is_dragon_hd(voice)


PROSODY_RATE = "rate"
PROSODY_PITCH = "pitch"
PROSODY_VOLUME = "volume"

_PROSODY_KEYWORDS = {
    PROSODY_RATE: {"x-slow", "slow", "medium", "fast", "x-fast", "default"},
    PROSODY_PITCH: {"x-low", "low", "medium", "high", "x-high", "default"},
    PROSODY_VOLUME: {"silent", "x-soft", "soft", "medium", "loud", "x-loud", "default"},
}
_PERCENT = re.compile(r"^[+-]?\d+(\.\d+)?%$")
_PITCH_UNITS = re.compile(r"^[+-]?\d+(\.\d+)?(st|Hz)$")


def prosody_value(kind: str, value: float | str | None) -> str | None:
    """Return a <prosody> attribute value, or None for "no change".

    A number is a relative change in percent (10 means "+10%"; 0 means no
    change). Strings Azure accepts pass through: "+10%", keywords such as
    "slow" or "loud", and for pitch also semitones ("+2st") and hertz
    ("-20Hz"). Anything else raises ValueError.
    """
    if value is None:
        return None
    # A bool is an int; as text ("True") it is rejected below.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            lowered = text.lower()
            if lowered in _PROSODY_KEYWORDS[kind]:
                return lowered
            if _PERCENT.match(text) or (
                kind == PROSODY_PITCH and _PITCH_UNITS.match(text)
            ):
                return text
            raise ValueError(f"Invalid {kind}: {value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"Invalid {kind}: {value!r}")
    if number == 0:
        return None
    return f"{number:+g}%"


def supports_temperature(voice: str) -> bool:
    """Return True for HD voices that take a temperature parameter."""
    return ":DragonHD" in voice


def _is_double_billed(char: str) -> bool:
    code = ord(char)
    return (
        0x4E00 <= code <= 0x9FFF  # CJK unified ideographs
        or 0x3400 <= code <= 0x4DBF  # extension A
        or 0x20000 <= code <= 0x2FA1F  # extensions B.., compatibility suppl.
        or 0xF900 <= code <= 0xFAFF  # compatibility ideographs
    )


def billable_characters(markup: str) -> int:
    """Count characters the way Azure bills them."""
    return sum(2 if _is_double_billed(char) else 1 for char in markup)


def build_ssml(
    text: str,
    voice: str,
    language: str,
    *,
    style: str | None = None,
    style_degree: float | None = None,
    temperature: float | None = None,
    rate: float | str | None = None,
    pitch: float | str | None = None,
    volume: float | str | None = None,
) -> SsmlRequest:
    """Build the SSML for one request.

    ``language`` is the language to speak. A voice from another locale
    (multilingual voices) gets ``<lang xml:lang=...>``, which is what the
    "Language skill" choice of the Azure voice gallery does. A voice of the
    same locale gets no <lang> element: non-multilingual voices reject it and
    it would only add billable characters.

    ``rate``, ``pitch`` and ``volume`` (see :func:`prosody_value`) become a
    <prosody> element; Dragon HD voices get none. Raises ValueError for a
    value Azure would not accept.
    """
    inner = escape(text.strip(), _XML_ESCAPES)

    prosody = {
        kind: prosody_value(kind, value)
        for kind, value in (
            (PROSODY_RATE, rate),
            (PROSODY_PITCH, pitch),
            (PROSODY_VOLUME, volume),
        )
    }
    attributes = "".join(
        f" {kind}={quoteattr(value)}" for kind, value in prosody.items() if value
    )
    if attributes and supports_prosody(voice):
        inner = f"<prosody{attributes}>{inner}</prosody>"

    if style and supports_styles(voice):
        degree = ""
        if style_degree is not None:
            degree = f" styledegree={quoteattr(f'{style_degree:g}')}"
        inner = (
            f"<mstts:express-as style={quoteattr(style)}{degree}>"
            f"{inner}</mstts:express-as>"
        )

    if voice_locale(voice).lower() != language.lower():
        inner = f"<lang xml:lang={quoteattr(language)}>{inner}</lang>"

    parameters = ""
    if temperature is not None and supports_temperature(voice):
        parameters = f" parameters={quoteattr(f'temperature={temperature:g}')}"

    ssml = (
        f'<speak version="1.0" xmlns="{SSML_NS}" xmlns:mstts="{MSTTS_NS}"'
        f" xml:lang={quoteattr(language)}>"
        f"<voice name={quoteattr(voice)}{parameters}>{inner}</voice>"
        "</speak>"
    )
    return SsmlRequest(ssml=ssml, billable_characters=billable_characters(inner))
