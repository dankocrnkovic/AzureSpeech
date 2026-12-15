"""Config flow for Azure STT: key, region, language, tier; options; reauth."""

from collections.abc import Mapping
import logging
from typing import Any, override

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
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
from .const import (
    CONF_API_KEY,
    CONF_LANGUAGE,
    CONF_REGION,
    CONF_TIER,
    DEFAULT_LANGUAGE,
    DEFAULT_REGION,
    DEFAULT_TIER,
    DEFAULT_TITLE,
    DOMAIN,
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
    """Set up Azure STT."""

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


class AzureSttOptionsFlow(OptionsFlowWithReload):
    """Change tier, region and language later."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the settings."""
        entry = self.config_entry
        current = {
            CONF_REGION: entry.options.get(CONF_REGION, entry.data.get(CONF_REGION)),
            CONF_LANGUAGE: entry.options.get(
                CONF_LANGUAGE, entry.data.get(CONF_LANGUAGE, DEFAULT_LANGUAGE)
            ),
            CONF_TIER: entry.options.get(
                CONF_TIER, entry.data.get(CONF_TIER, DEFAULT_TIER)
            ),
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            new = {
                CONF_REGION: normalize_region(user_input[CONF_REGION]),
                CONF_LANGUAGE: user_input[CONF_LANGUAGE].strip(),
                CONF_TIER: user_input[CONF_TIER],
            }
            if (
                new[CONF_REGION] != current[CONF_REGION]
                or new[CONF_LANGUAGE] != current[CONF_LANGUAGE]
            ):
                # The key belongs to one region; check the new combination.
                errors = await _validate(
                    self.hass,
                    entry.data[CONF_API_KEY],
                    new[CONF_REGION],
                    new[CONF_LANGUAGE],
                )
            if not errors:
                return self.async_create_entry(data=new)
            current = new

        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(_settings_schema(current)),
            errors=errors,
        )
