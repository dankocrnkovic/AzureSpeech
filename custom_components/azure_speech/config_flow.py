"""Config flow for Azure Speech: key, region, language, tier; options; reauth."""

from collections.abc import Mapping
import logging
from typing import Any, override

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    OptionsFlowWithReload,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    AuthError,
    AzureSttClient,
    AzureSttError,
    BadRequestError,
    NetworkError,
    QuotaError,
    is_valid_region,
    normalize_region,
)
from .ssml import build_ssml, supports_styles
from .tts_api import AzureTtsClient, voice_styles, voices_for_language
from .const import (
    CONF_API_KEY,
    CONF_LANGUAGE,
    CONF_MUTE_PANEL,
    CONF_REGION,
    CONF_SATELLITE,
    CONF_SPEAKER,
    CONF_TIER,
    CONF_TTS_PITCH,
    CONF_TTS_RATE,
    CONF_TTS_STYLE,
    CONF_TTS_STYLE_DEGREE,
    CONF_TTS_TEMPERATURE,
    CONF_TTS_VOICE,
    CONF_TTS_VOLUME,
    DEFAULT_LANGUAGE,
    DEFAULT_REGION,
    DEFAULT_TIER,
    DEFAULT_TITLE,
    DEFAULT_TTS_VOICE,
    DOMAIN,
    SUBENTRY_ROOM,
    SUPPORTED_LANGUAGES,
    TIERS,
)

_LOGGER = logging.getLogger(__name__)

KEY_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
REGION_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
LANGUAGE_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=SUPPORTED_LANGUAGES,
        mode=SelectSelectorMode.DROPDOWN,
        custom_value=True,
    )
)
TIER_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=TIERS,
        mode=SelectSelectorMode.LIST,
        translation_key="tier",
    )
)


def _settings_schema(defaults: Mapping[str, Any]) -> dict[Any, Any]:
    return {
        probatio.Required(
            CONF_REGION, default=defaults.get(CONF_REGION, DEFAULT_REGION)
        ): REGION_SELECTOR,
        probatio.Required(
            CONF_LANGUAGE, default=defaults.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
        ): LANGUAGE_SELECTOR,
        probatio.Required(
            CONF_TIER, default=defaults.get(CONF_TIER, DEFAULT_TIER)
        ): TIER_SELECTOR,
    }


async def _validate(
    hass: HomeAssistant, api_key: str, region: str, language: str
) -> dict[str, str]:
    """Check key, region and language against Azure. Return form errors."""
    if not is_valid_region(region):
        return {CONF_REGION: "invalid_region"}
    client = AzureSttClient(async_get_clientsession(hass), api_key, region)
    try:
        await client.validate(language)
    except AuthError:
        return {"base": "invalid_auth"}
    except QuotaError:
        return {"base": "quota_exceeded"}
    except BadRequestError:
        return {CONF_LANGUAGE: "invalid_language"}
    except NetworkError:
        return {"base": "cannot_connect"}
    except AzureSttError as err:
        _LOGGER.warning("Azure check failed: %s", err.code)
        return {"base": "cannot_connect"}
    except Exception:
        _LOGGER.exception("Unexpected error while checking the Azure key")
        return {"base": "unknown"}
    return {}


class AzureSttConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up Azure Speech."""

    VERSION = 1

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for key, region, language and tier."""
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            region = normalize_region(user_input[CONF_REGION])
            language = user_input[CONF_LANGUAGE].strip()
            self._async_abort_entries_match({CONF_API_KEY: api_key})
            errors = await _validate(self.hass, api_key, region, language)
            if not errors:
                return self.async_create_entry(
                    title=DEFAULT_TITLE,
                    data={
                        CONF_API_KEY: api_key,
                        CONF_REGION: region,
                        CONF_LANGUAGE: language,
                        CONF_TIER: user_input[CONF_TIER],
                    },
                )

        defaults = {k: v for k, v in (user_input or {}).items() if k != CONF_API_KEY}
        schema = probatio.Schema(
            {
                probatio.Required(CONF_API_KEY): KEY_SELECTOR,
                **_settings_schema(defaults),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Azure rejected the key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new key."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        region = str(entry.options.get(CONF_REGION, entry.data[CONF_REGION]))
        language = str(
            entry.options.get(CONF_LANGUAGE, entry.data.get(CONF_LANGUAGE, DEFAULT_LANGUAGE))
        )
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            errors = await _validate(self.hass, api_key, region, language)
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: api_key}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=probatio.Schema({probatio.Required(CONF_API_KEY): KEY_SELECTOR}),
            errors=errors,
            description_placeholders={"region": region},
        )

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> "AzureSttOptionsFlow":
        """Return the options flow."""
        return AzureSttOptionsFlow()

    @classmethod
    @callback
    @override
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Rooms: a satellite whose replies another speaker plays."""
        return {SUBENTRY_ROOM: RoomSubentryFlow}


class RoomSubentryFlow(ConfigSubentryFlow):
    """Add or change a room: the satellite that listens, the speaker that answers."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a room."""
        return await self._async_room_form("user", user_input, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a room."""
        return await self._async_room_form(
            "reconfigure", user_input, self._get_reconfigure_subentry()
        )

    def _name(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return state.name if state is not None else entity_id

    async def _async_room_form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        subentry: ConfigSubentry | None,
    ) -> SubentryFlowResult:
        entry = self._get_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            satellite = str(user_input[CONF_SATELLITE])
            speaker = str(user_input[CONF_SPEAKER])
            taken = {
                other.data.get(CONF_SATELLITE)
                for other in entry.subentries.values()
                if other.subentry_type == SUBENTRY_ROOM
                and (subentry is None or other.subentry_id != subentry.subentry_id)
            }
            if satellite in taken:
                errors[CONF_SATELLITE] = "satellite_taken"
            else:
                data = {
                    CONF_SATELLITE: satellite,
                    CONF_SPEAKER: speaker,
                    CONF_MUTE_PANEL: bool(user_input.get(CONF_MUTE_PANEL, True)),
                }
                title = f"{self._name(satellite)} → {self._name(speaker)}"
                if subentry is None:
                    return self.async_create_entry(
                        title=title, data=data, unique_id=satellite
                    )
                return self.async_update_and_abort(
                    entry, subentry, title=title, data=data, unique_id=satellite
                )

        suggested: dict[str, Any] = {CONF_MUTE_PANEL: True}
        if subentry is not None:
            suggested.update(subentry.data)
        if user_input is not None:
            suggested.update(user_input)
        schema = probatio.Schema(
            {
                probatio.Required(CONF_SATELLITE): EntitySelector(
                    EntitySelectorConfig(filter={"domain": "assist_satellite"})
                ),
                probatio.Required(CONF_SPEAKER): EntitySelector(
                    EntitySelectorConfig(filter={"domain": "media_player"})
                ),
                probatio.Optional(CONF_MUTE_PANEL): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )


TTS_KEYS = (
    CONF_TTS_VOICE,
    CONF_TTS_STYLE,
    CONF_TTS_STYLE_DEGREE,
    CONF_TTS_TEMPERATURE,
    CONF_TTS_RATE,
    CONF_TTS_PITCH,
    CONF_TTS_VOLUME,
)
OPTIONAL_TTS_KEYS = TTS_KEYS[1:]
NUMBER_TTS_KEYS = (
    CONF_TTS_STYLE_DEGREE,
    CONF_TTS_TEMPERATURE,
    CONF_TTS_RATE,
    CONF_TTS_PITCH,
    CONF_TTS_VOLUME,
)
# Relative change in percent: (min, max).
PROSODY_RANGES = {
    CONF_TTS_RATE: (-50, 100),
    CONF_TTS_PITCH: (-50, 50),
    CONF_TTS_VOLUME: (-50, 50),
}
TTS_CHECK_TEXT = "U redu."


def _percent_selector(key: str) -> NumberSelector:
    low, high = PROSODY_RANGES[key]
    return NumberSelector(
        NumberSelectorConfig(
            min=low,
            max=high,
            step=1,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement="%",
        )
    )


def _tts_schema(
    voice_options: list[dict[str, str]], style_options: list[str]
) -> dict[Any, Any]:
    style_selector: Any
    if style_options:
        # Styles of the saved voice; typing another one is still allowed.
        style_selector = SelectSelector(
            SelectSelectorConfig(
                options=style_options,
                mode=SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        )
    else:
        style_selector = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
    voice_selector: Any
    if voice_options:
        voice_selector = SelectSelector(
            SelectSelectorConfig(
                options=voice_options,
                mode=SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        )
    else:
        voice_selector = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
    return {
        probatio.Required(CONF_TTS_VOICE, default=DEFAULT_TTS_VOICE): voice_selector,
        probatio.Optional(CONF_TTS_STYLE): style_selector,
        probatio.Optional(CONF_TTS_STYLE_DEGREE): NumberSelector(
            NumberSelectorConfig(
                min=0.01, max=2, step=0.01, mode=NumberSelectorMode.BOX
            )
        ),
        probatio.Optional(CONF_TTS_TEMPERATURE): NumberSelector(
            NumberSelectorConfig(min=0, max=1, step=0.05, mode=NumberSelectorMode.BOX)
        ),
        probatio.Optional(CONF_TTS_RATE): _percent_selector(CONF_TTS_RATE),
        probatio.Optional(CONF_TTS_PITCH): _percent_selector(CONF_TTS_PITCH),
        probatio.Optional(CONF_TTS_VOLUME): _percent_selector(CONF_TTS_VOLUME),
    }


async def _validate_tts(
    hass: HomeAssistant, api_key: str, region: str, language: str, settings: Mapping[str, Any]
) -> dict[str, str]:
    """Synthesize a two-word sentence with the chosen voice."""
    request = build_ssml(
        TTS_CHECK_TEXT,
        str(settings[CONF_TTS_VOICE]),
        language,
        style=settings.get(CONF_TTS_STYLE) or None,
        style_degree=settings.get(CONF_TTS_STYLE_DEGREE),
        temperature=settings.get(CONF_TTS_TEMPERATURE),
        rate=settings.get(CONF_TTS_RATE),
        pitch=settings.get(CONF_TTS_PITCH),
        volume=settings.get(CONF_TTS_VOLUME),
    )
    client = AzureTtsClient(async_get_clientsession(hass), api_key, region)
    try:
        audio = await client.synthesize(request.ssml)
    except AuthError:
        return {"base": "invalid_auth"}
    except QuotaError:
        return {"base": "quota_exceeded"}
    except BadRequestError:
        return {CONF_TTS_VOICE: "invalid_voice"}
    except AzureSttError as err:
        _LOGGER.warning("Azure TTS check failed: %s", err.code)
        return {"base": "cannot_connect"}
    except Exception:
        _LOGGER.exception("Unexpected error while checking the Azure voice")
        return {"base": "unknown"}
    if not audio:
        return {CONF_TTS_VOICE: "invalid_voice"}
    return {}


class AzureSttOptionsFlow(OptionsFlowWithReload):
    """Change tier, region and language later."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the settings."""
        entry = self.config_entry
        runtime = getattr(entry, "runtime_data", None)
        voices = runtime.voices if runtime is not None else []

        def current_value(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        current: dict[str, Any] = {
            CONF_REGION: current_value(CONF_REGION),
            CONF_LANGUAGE: current_value(CONF_LANGUAGE, DEFAULT_LANGUAGE),
            CONF_TIER: current_value(CONF_TIER, DEFAULT_TIER),
            CONF_TTS_VOICE: current_value(CONF_TTS_VOICE, DEFAULT_TTS_VOICE),
        }
        for key in OPTIONAL_TTS_KEYS:
            if (value := current_value(key)) not in (None, ""):
                current[key] = value

        errors: dict[str, str] = {}
        if user_input is not None:
            new: dict[str, Any] = {
                CONF_REGION: normalize_region(user_input[CONF_REGION]),
                CONF_LANGUAGE: user_input[CONF_LANGUAGE].strip(),
                CONF_TIER: user_input[CONF_TIER],
                CONF_TTS_VOICE: str(user_input[CONF_TTS_VOICE]).strip(),
            }
            if style := str(user_input.get(CONF_TTS_STYLE) or "").strip():
                new[CONF_TTS_STYLE] = style
            for key in NUMBER_TTS_KEYS:
                if user_input.get(key) is not None:
                    new[key] = float(user_input[key])

            # Free check against the voice list before a billed test sentence.
            if style and supports_styles(new[CONF_TTS_VOICE]):
                styles = voice_styles(voices, new[CONF_TTS_VOICE])
                if styles is not None and style not in styles:
                    errors = {CONF_TTS_STYLE: "invalid_style"}

            api_key = entry.data[CONF_API_KEY]
            if not errors and (
                new[CONF_REGION] != current[CONF_REGION]
                or new[CONF_LANGUAGE] != current[CONF_LANGUAGE]
            ):
                # The key belongs to one region; check the new combination.
                errors = await _validate(
                    self.hass, api_key, new[CONF_REGION], new[CONF_LANGUAGE]
                )
            tts_changed = new[CONF_LANGUAGE] != current[CONF_LANGUAGE] or any(
                new.get(key) != current.get(key) for key in TTS_KEYS
            )
            if not errors and tts_changed:
                # Costs a few characters; tells at once if the voice works.
                errors = await _validate_tts(
                    self.hass, api_key, new[CONF_REGION], new[CONF_LANGUAGE], new
                )
            if not errors:
                return self.async_create_entry(data=new)
            current = new

        voice_options: list[dict[str, str]] = []
        if voices:
            voice_options = [
                {"value": voice_id, "label": label}
                for voice_id, label in voices_for_language(
                    voices, str(current[CONF_LANGUAGE])
                )
            ]
            if current[CONF_TTS_VOICE] not in {o["value"] for o in voice_options}:
                voice_options.insert(
                    0,
                    {"value": current[CONF_TTS_VOICE], "label": current[CONF_TTS_VOICE]},
                )

        style_options = list(voice_styles(voices, str(current[CONF_TTS_VOICE])) or [])
        if (style := current.get(CONF_TTS_STYLE)) and style not in style_options:
            style_options.insert(0, style)

        schema = probatio.Schema(
            {**_settings_schema(current), **_tts_schema(voice_options, style_options)}
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            errors=errors,
        )
