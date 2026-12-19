"""Tests for the config and options flows."""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import BooleanSelector
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone.const import (
    CONF_CACHE_ALL_VOICE,
    CONF_DINNER_BELL_MEDIA_ID,
    CONF_FALLBACK_TRIM_MS,
    CONF_MAX_TRIM_MS,
    CONF_MIN_TRIM_MS,
    CONF_SILENCE_RMS_THRESHOLD,
    CONF_STT_ENTITY_ID,
    CONF_TRIANGLE_BASE_FREQ,
    CONF_TRIANGLE_DURATION_MS,
    CONF_TRIANGLE_VOLUME,
    CONF_TTL_SECONDS,
    DOMAIN,
)


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    """The user flow wraps a chosen STT entity."""
    hass.states.async_set("stt.fake", "idle", {"friendly_name": "Fake STT"})

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result.get("type") is FlowResultType.FORM
    assert result.get("step_id") == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STT_ENTITY_ID: "stt.fake"}
    )
    assert result.get("type") is FlowResultType.CREATE_ENTRY
    assert result.get("title") == "Fake STT (Tell Everyone)"
    assert result.get("data") == {CONF_STT_ENTITY_ID: "stt.fake"}
    created = result.get("result")
    assert created is not None
    assert created.unique_id == "stt.fake"


async def test_user_flow_rejects_own_entity(hass: HomeAssistant) -> None:
    """Entities created by this integration cannot be wrapped."""
    registry = er.async_get(hass)
    own = registry.async_get_or_create(
        "stt", DOMAIN, "own-unique-id", suggested_object_id="own_stt"
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STT_ENTITY_ID: own.entity_id}
    )
    assert result.get("type") is FlowResultType.FORM
    assert result.get("errors") == {CONF_STT_ENTITY_ID: "own_entity"}


async def test_user_flow_aborts_when_already_configured(hass: HomeAssistant) -> None:
    """An STT entity can only be wrapped once."""
    hass.states.async_set("stt.fake", "idle", {"friendly_name": "Fake STT"})
    MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.fake"},
        unique_id="stt.fake",
        title="Fake STT (Tell Everyone)",
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STT_ENTITY_ID: "stt.fake"}
    )
    assert result.get("type") is FlowResultType.ABORT
    assert result.get("reason") == "already_configured"


async def test_options_flow_saves_values(hass: HomeAssistant) -> None:
    """The options flow stores all configured option keys."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.fake"},
        unique_id="stt.fake",
        title="Fake STT (Tell Everyone)",
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result.get("type") is FlowResultType.FORM
    assert result.get("step_id") == "init"

    user_input: dict[str, Any] = {
        CONF_CACHE_ALL_VOICE: True,
        CONF_TTL_SECONDS: 120,
        CONF_MIN_TRIM_MS: 400,
        CONF_MAX_TRIM_MS: 1600,
        CONF_FALLBACK_TRIM_MS: 900,
        CONF_SILENCE_RMS_THRESHOLD: 500,
        CONF_TRIANGLE_BASE_FREQ: 2000.0,
        CONF_TRIANGLE_DURATION_MS: 1200,
        CONF_TRIANGLE_VOLUME: 80,
        CONF_DINNER_BELL_MEDIA_ID: "media-source://ding",
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    assert result.get("type") is FlowResultType.CREATE_ENTRY
    entry = hass.config_entries.async_get_entry(entry.entry_id)
    assert entry is not None
    assert dict(entry.options) == user_input
    assert entry.options[CONF_CACHE_ALL_VOICE] is True


async def test_options_flow_cache_all_voice_is_first_and_defaults_off(
    hass: HomeAssistant,
) -> None:
    """The cache-all-voice boolean is first in the form, defaults to off, and shows saved values."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.fake"},
        unique_id="stt.fake",
        title="Fake STT (Tell Everyone)",
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result.get("type") is FlowResultType.FORM
    schema_obj = result.get("data_schema")
    assert schema_obj is not None
    schema = schema_obj.schema
    assert isinstance(schema, dict)
    assert list(schema)[0] == CONF_CACHE_ALL_VOICE
    assert isinstance(schema[CONF_CACHE_ALL_VOICE], BooleanSelector)
    marker = next(key for key in schema if key == CONF_CACHE_ALL_VOICE)
    assert isinstance(marker, probatio.Optional)
    default = marker.default
    assert callable(default)
    assert default() is False

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CACHE_ALL_VOICE: True}
    )
    assert result.get("type") is FlowResultType.CREATE_ENTRY
    entry = hass.config_entries.async_get_entry(entry.entry_id)
    assert entry is not None
    assert entry.options[CONF_CACHE_ALL_VOICE] is True

    result = await hass.config_entries.options.async_init(entry.entry_id)
    schema_obj = result.get("data_schema")
    assert schema_obj is not None
    schema = schema_obj.schema
    assert isinstance(schema, dict)
    marker = next(key for key in schema if key == CONF_CACHE_ALL_VOICE)
    assert isinstance(marker, probatio.Optional)
    default = marker.default
    assert callable(default)
    assert default() is True
