"""SSML building and billable character tests."""

import xml.etree.ElementTree as ET

import pytest

from azure_speech.ssml import (
    billable_characters,
    build_ssml,
    is_dragon_hd,
    prosody_value,
    supports_temperature,
    voice_locale,
)

NS = {"s": "http://www.w3.org/2001/10/synthesis", "m": "http://www.w3.org/2001/mstts"}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def parse(ssml: str) -> ET.Element:
    return ET.fromstring(ssml)


def test_native_voice_has_no_lang_element() -> None:
    req = build_ssml("Upali svjetlo.", "hr-HR-GabrijelaNeural", "hr-HR")
    root = parse(req.ssml)
    assert root.get(XML_LANG) == "hr-HR"
    voice = root.find("s:voice", NS)
    assert voice.get("name") == "hr-HR-GabrijelaNeural"
    assert voice.find("s:lang", NS) is None
    assert voice.text == "Upali svjetlo."
    assert req.billable_characters == len("Upali svjetlo.")


def test_multilingual_voice_forced_to_croatian() -> None:
    req = build_ssml("Dobar dan.", "it-IT-IsabellaMultilingualNeural", "hr-HR")
    lang = parse(req.ssml).find("s:voice/s:lang", NS)
    assert lang.get(XML_LANG) == "hr-HR"
    assert lang.text == "Dobar dan."
    # <lang ...> markup is billed, <speak>/<voice> are not.
    assert req.billable_characters == len('<lang xml:lang="hr-HR">Dobar dan.</lang>')


def test_dragon_hd_temperature_no_style() -> None:
    voice = "de-DE-Seraphina:DragonHDLatestNeural"
    req = build_ssml("Bok.", voice, "hr-HR", style="cheerful", temperature=0.8)
    root = parse(req.ssml)
    v = root.find("s:voice", NS)
    assert v.get("name") == voice
    assert v.get("parameters") == "temperature=0.8"
    assert root.find(".//m:express-as", NS) is None  # not supported by Dragon HD
    assert "prosody" not in req.ssml
    assert is_dragon_hd(voice) and supports_temperature(voice)


def test_style_for_regular_voice() -> None:
    req = build_ssml("Super!", "en-US-AriaNeural", "en-US", style="cheerful", style_degree=1.5)
    express = parse(req.ssml).find("s:voice/m:express-as", NS)
    assert express.get("style") == "cheerful"
    assert express.get("styledegree") == "1.5"
    assert express.text == "Super!"


def test_temperature_ignored_for_regular_voice() -> None:
    req = build_ssml("Bok.", "hr-HR-SreckoNeural", "hr-HR", temperature=0.5)
    assert "parameters" not in req.ssml


def test_text_is_escaped_and_counted_as_sent() -> None:
    req = build_ssml('Tom & "Jerry" <3', "hr-HR-GabrijelaNeural", "hr-HR")
    voice = parse(req.ssml).find("s:voice", NS)
    assert voice.text == 'Tom & "Jerry" <3'
    assert req.billable_characters == len("Tom &amp; &quot;Jerry&quot; &lt;3")


def test_attribute_injection_is_quoted() -> None:
    req = build_ssml("x", 'hr-HR-GabrijelaNeural" evil="1', "hr-HR")
    voice = parse(req.ssml).find("s:voice", NS)
    assert voice.get("name") == 'hr-HR-GabrijelaNeural" evil="1'
    assert voice.get("evil") is None


def test_cjk_counted_twice_and_unicode_code_points() -> None:
    assert billable_characters("你好") == 4
    assert billable_characters("čćžšđ") == 5
    assert billable_characters("a😀") == 2


def test_voice_locale() -> None:
    assert voice_locale("it-IT-IsabellaMultilingualNeural") == "it-IT"
    assert voice_locale("de-DE-Seraphina:DragonHDLatestNeural") == "de-DE"
    assert voice_locale("weird") == ""


def test_prosody_numbers_are_relative_percent() -> None:
    req = build_ssml("Bok.", "hr-HR-GabrijelaNeural", "hr-HR", rate=10, pitch=-5.5, volume=0)
    prosody = parse(req.ssml).find("s:voice/s:prosody", NS)
    assert prosody.get("rate") == "+10%"
    assert prosody.get("pitch") == "-5.5%"
    assert prosody.get("volume") is None  # 0 means no change
    assert prosody.text == "Bok."
    assert req.billable_characters == len('<prosody rate="+10%" pitch="-5.5%">Bok.</prosody>')


def test_no_prosody_without_changes() -> None:
    req = build_ssml("Bok.", "hr-HR-GabrijelaNeural", "hr-HR", rate=0, pitch=None, volume="")
    assert "prosody" not in req.ssml


def test_prosody_inside_style_and_lang() -> None:
    req = build_ssml(
        "Bok.", "it-IT-IsabellaMultilingualNeural", "hr-HR", style="cheerful", rate="slow"
    )
    prosody = parse(req.ssml).find("s:voice/s:lang/m:express-as/s:prosody", NS)
    assert prosody.get("rate") == "slow"
    assert prosody.text == "Bok."


def test_dragon_hd_gets_no_prosody() -> None:
    req = build_ssml("Bok.", "de-DE-Seraphina:DragonHDLatestNeural", "hr-HR", rate=20)
    assert "prosody" not in req.ssml


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("rate", "+10%", "+10%"),
        ("rate", "-20", "-20%"),
        ("rate", "FAST", "fast"),
        ("pitch", "+2st", "+2st"),
        ("pitch", "-20Hz", "-20Hz"),
        ("volume", "x-loud", "x-loud"),
        ("volume", 12, "+12%"),
    ],
)
def test_prosody_value_accepted(kind: str, value: object, expected: str) -> None:
    assert prosody_value(kind, value) == expected


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("rate", "+2st"),  # semitones only for pitch
        ("rate", "loud"),  # volume keyword
        ("pitch", 'x" evil="1'),
        ("volume", True),
        ("rate", "nan"),
        ("pitch", float("inf")),
    ],
)
def test_prosody_value_rejected(kind: str, value: object) -> None:
    with pytest.raises(ValueError):
        prosody_value(kind, value)
    with pytest.raises(ValueError):
        build_ssml("Bok.", "hr-HR-GabrijelaNeural", "hr-HR", **{kind: value})
