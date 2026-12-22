"""Config flow for Z-Voice Tell Everyone."""

from __future__ import annotations

from typing import Any, override

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import ATTR_FRIENDLY_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

# Home Assistant's selector registry decorates selector classes with a bare
# Selector type, so their config type arguments are partially unknown.
from homeassistant.helpers.selector import (
    BooleanSelector,  # pyright: ignore[reportUnknownVariableType]
    EntitySelector,  # pyright: ignore[reportUnknownVariableType]
    EntitySelectorConfig,
    NumberSelector,  # pyright: ignore[reportUnknownVariableType]
    NumberSelectorConfig,
    NumberSelectorMode,
    Selector,
    TextSelector,  # pyright: ignore[reportUnknownVariableType]
    TextSelectorConfig,
    TimeSelector,  # pyright: ignore[reportUnknownVariableType]
)

from .const import (
    CONF_CACHE_ALL_VOICE,
    CONF_DINNER_BELL_MEDIA_ID,
    CONF_EXCLUDED_SATELLITES,
    CONF_FALLBACK_TRIM_MS,
    CONF_MAX_TRIM_MS,
    CONF_MIN_TRIM_MS,
    CONF_PLAY_ON_ASKING_SATELLITE,
    CONF_QUIET_END,
    CONF_QUIET_SATELLITES,
    CONF_QUIET_START,
    CONF_SILENCE_RMS_THRESHOLD,
    CONF_STT_ENTITY_ID,
    CONF_TRIANGLE_BASE_FREQ,
    CONF_TRIANGLE_DURATION_MS,
    CONF_TRIANGLE_VOLUME,
    CONF_TTL_SECONDS,
    DEFAULT_OPTIONS,
    DOMAIN,
)


def _friendly_name(hass: HomeAssistant, entity_id: str) -> str:
    """Resolve a display name for an STT entity."""
    state = hass.states.get(entity_id)
    if state is not None:
        friendly_name = state.attributes.get(ATTR_FRIENDLY_NAME)
        if isinstance(friendly_name, str) and friendly_name:
            return friendly_name
    registry_entry = er.async_get(hass).async_get(entity_id)
    if registry_entry is not None:
        if registry_entry.name:
            return registry_entry.name
        if registry_entry.original_name:
            return registry_entry.original_name
    return entity_id


class ZVoiceTellEveryoneConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Z-Voice Tell Everyone."""

    VERSION = 1

    @override
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            entity_id = user_input[CONF_STT_ENTITY_ID]
            registry_entry = er.async_get(self.hass).async_get(entity_id)
            if registry_entry is not None and registry_entry.platform == DOMAIN:
                errors[CONF_STT_ENTITY_ID] = "own_entity"
            else:
                await self.async_set_unique_id(entity_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"{_friendly_name(self.hass, entity_id)} (Tell Everyone)",
                    data={CONF_STT_ENTITY_ID: entity_id},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_STT_ENTITY_ID): EntitySelector(
                        EntitySelectorConfig(domain="stt")
                    )
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    @override
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> ZVoiceTellEveryoneOptionsFlow:
        """Return the options flow."""
        return ZVoiceTellEveryoneOptionsFlow()


class ZVoiceTellEveryoneOptionsFlow(OptionsFlow):
    """Handle options for Z-Voice Tell Everyone."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the integration options."""
        current = self.config_entry.options

        if user_input is not None:
            options = {
                key: user_input.get(key, current.get(key, default))
                for key, default in DEFAULT_OPTIONS.items()
            }
            return self.async_create_entry(title="", data=options)

        def number(
            key: str,
            minimum: float,
            maximum: float,
            step: float = 1,
            unit: str | None = None,
        ) -> Selector[NumberSelectorConfig]:
            config: dict[str, Any] = {
                "min": minimum,
                "max": maximum,
                "step": step,
                "mode": NumberSelectorMode.BOX,
            }
            if unit is not None:
                config["unit_of_measurement"] = unit
            return NumberSelector(config)  # pyright: ignore[reportUnknownVariableType]

        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_CACHE_ALL_VOICE,
                        default=current.get(
                            CONF_CACHE_ALL_VOICE,
                            DEFAULT_OPTIONS[CONF_CACHE_ALL_VOICE],
                        ),
                    ): BooleanSelector(),
                    probatio.Optional(
                        CONF_PLAY_ON_ASKING_SATELLITE,
                        default=current.get(
                            CONF_PLAY_ON_ASKING_SATELLITE,
                            DEFAULT_OPTIONS[CONF_PLAY_ON_ASKING_SATELLITE],
                        ),
                    ): BooleanSelector(),
                    # Suggest the saved list but fall back to the empty default, so clearing
                    # every satellite (the form then omits the field) really saves [].
                    probatio.Optional(
                        CONF_EXCLUDED_SATELLITES,
                        default=DEFAULT_OPTIONS[CONF_EXCLUDED_SATELLITES],
                        description={
                            "suggested_value": current.get(
                                CONF_EXCLUDED_SATELLITES, DEFAULT_OPTIONS[CONF_EXCLUDED_SATELLITES]
                            )
                        },
                    ): EntitySelector(
                        EntitySelectorConfig(domain="assist_satellite", multiple=True)
                    ),
                    # Suggest the saved list but fall back to the empty default, so clearing
                    # every satellite (the form then omits the field) really saves [].
                    probatio.Optional(
                        CONF_QUIET_SATELLITES,
                        default=DEFAULT_OPTIONS[CONF_QUIET_SATELLITES],
                        description={
                            "suggested_value": current.get(
                                CONF_QUIET_SATELLITES, DEFAULT_OPTIONS[CONF_QUIET_SATELLITES]
                            )
                        },
                    ): EntitySelector(
                        EntitySelectorConfig(domain="assist_satellite", multiple=True)
                    ),
                    probatio.Optional(
                        CONF_QUIET_START,
                        default=current.get(
                            CONF_QUIET_START,
                            DEFAULT_OPTIONS[CONF_QUIET_START],
                        ),
                    ): TimeSelector(),
                    probatio.Optional(
                        CONF_QUIET_END,
                        default=current.get(
                            CONF_QUIET_END,
                            DEFAULT_OPTIONS[CONF_QUIET_END],
                        ),
                    ): TimeSelector(),
                    probatio.Optional(
                        CONF_TTL_SECONDS,
                        default=current.get(CONF_TTL_SECONDS, DEFAULT_OPTIONS[CONF_TTL_SECONDS]),
                    ): number(CONF_TTL_SECONDS, 10, 86400, 10, "s"),
                    probatio.Optional(
                        CONF_MIN_TRIM_MS,
                        default=current.get(CONF_MIN_TRIM_MS, DEFAULT_OPTIONS[CONF_MIN_TRIM_MS]),
                    ): number(CONF_MIN_TRIM_MS, 0, 10000, 10, "ms"),
                    probatio.Optional(
                        CONF_MAX_TRIM_MS,
                        default=current.get(CONF_MAX_TRIM_MS, DEFAULT_OPTIONS[CONF_MAX_TRIM_MS]),
                    ): number(CONF_MAX_TRIM_MS, 0, 10000, 10, "ms"),
                    probatio.Optional(
                        CONF_FALLBACK_TRIM_MS,
                        default=current.get(
                            CONF_FALLBACK_TRIM_MS,
                            DEFAULT_OPTIONS[CONF_FALLBACK_TRIM_MS],
                        ),
                    ): number(CONF_FALLBACK_TRIM_MS, 0, 10000, 10, "ms"),
                    probatio.Optional(
                        CONF_SILENCE_RMS_THRESHOLD,
                        default=current.get(
                            CONF_SILENCE_RMS_THRESHOLD,
                            DEFAULT_OPTIONS[CONF_SILENCE_RMS_THRESHOLD],
                        ),
                    ): number(CONF_SILENCE_RMS_THRESHOLD, 0, 32768, 1),
                    probatio.Optional(
                        CONF_TRIANGLE_BASE_FREQ,
                        default=current.get(
                            CONF_TRIANGLE_BASE_FREQ,
                            DEFAULT_OPTIONS[CONF_TRIANGLE_BASE_FREQ],
                        ),
                    ): number(CONF_TRIANGLE_BASE_FREQ, 1, 20000, 1, "Hz"),
                    probatio.Optional(
                        CONF_TRIANGLE_DURATION_MS,
                        default=current.get(
                            CONF_TRIANGLE_DURATION_MS,
                            DEFAULT_OPTIONS[CONF_TRIANGLE_DURATION_MS],
                        ),
                    ): number(CONF_TRIANGLE_DURATION_MS, 100, 10000, 10, "ms"),
                    probatio.Optional(
                        CONF_TRIANGLE_VOLUME,
                        default=current.get(
                            CONF_TRIANGLE_VOLUME,
                            DEFAULT_OPTIONS[CONF_TRIANGLE_VOLUME],
                        ),
                    ): number(CONF_TRIANGLE_VOLUME, 0, 100, 1, "%"),
                    probatio.Optional(
                        CONF_DINNER_BELL_MEDIA_ID,
                        default=current.get(
                            CONF_DINNER_BELL_MEDIA_ID,
                            DEFAULT_OPTIONS[CONF_DINNER_BELL_MEDIA_ID],
                        ),
                    ): TextSelector(TextSelectorConfig()),
                }
            ),
        )
