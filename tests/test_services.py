"""Tests for the get_clips service."""

from __future__ import annotations

from datetime import datetime

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone import clips as clips_module
from custom_components.z_voice_tell_everyone.clips import ClipStore
from custom_components.z_voice_tell_everyone.const import CONF_STT_ENTITY_ID, DOMAIN

BASE_URL = "http://192.168.1.10:8123"


async def _setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Set up the integration from one config entry."""
    hass.config.internal_url = BASE_URL
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.missing"},
        unique_id="stt.missing",
        title="Missing (Tell Everyone)",
        options={},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_get_clips_returns_newest_first_with_urls(hass: HomeAssistant, monkeypatch) -> None:
    """The service returns the documented clip shape, newest first."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    now = [1000.0]
    monkeypatch.setattr(clips_module.time, "monotonic", lambda: now[0])

    older = store.add(
        entry_id=entry.entry_id,
        text="hello world",
        pcm=b"\x01\x02",
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=300,
    )
    now[0] += 5
    newer = store.add(
        entry_id=entry.entry_id,
        text="tell everyone dinner is ready",
        pcm=b"\x03\x04\x05\x06",
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=300,
    )
    now[0] += 3

    result = await hass.services.async_call(
        DOMAIN,
        "get_clips",
        {},
        blocking=True,
        return_response=True,
    )

    assert result is not None
    items = result["clips"]
    assert [item["id"] for item in items] == [newer.id, older.id]
    expected_keys = {
        "id",
        "text",
        "is_announce",
        "has_food",
        "age_seconds",
        "created",
        "url",
        "fx_url",
        "raw_url",
    }
    for item in items:
        assert set(item) == expected_keys
        assert isinstance(item["age_seconds"], int)
        assert datetime.fromisoformat(item["created"]).tzinfo is not None

    newest_item, oldest_item = items
    assert newest_item["text"] == "tell everyone dinner is ready"
    assert newest_item["is_announce"] is True
    assert newest_item["has_food"] is True
    assert newest_item["age_seconds"] == 3
    assert newest_item["url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{newer.id}.wav")
    assert newest_item["fx_url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{newer.id}_fx.wav")
    assert newest_item["raw_url"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{newer.id}_raw.wav"
    )
    assert newest_item["created"] == newer.created_utc.isoformat()

    assert oldest_item["text"] == "hello world"
    assert oldest_item["is_announce"] is False
    assert oldest_item["has_food"] is False
    assert oldest_item["age_seconds"] == 8
    assert oldest_item["url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{older.id}.wav")
    assert oldest_item["fx_url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{older.id}_fx.wav")
    assert oldest_item["raw_url"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{older.id}_raw.wav"
    )


async def test_get_clips_empty_store_returns_empty_list(hass: HomeAssistant) -> None:
    """With no clips, the service returns an empty list."""
    await _setup_entry(hass)

    result = await hass.services.async_call(
        DOMAIN,
        "get_clips",
        {},
        blocking=True,
        return_response=True,
    )

    assert result == {"clips": []}


async def test_get_clips_works_for_admin_user(hass: HomeAssistant, hass_admin_user) -> None:
    """An admin user can call get_clips."""
    await _setup_entry(hass)

    result = await hass.services.async_call(
        DOMAIN,
        "get_clips",
        {},
        blocking=True,
        return_response=True,
        context=Context(user_id=hass_admin_user.id),
    )

    assert result == {"clips": []}


async def test_get_clips_raises_unauthorized_for_non_admin_user(
    hass: HomeAssistant, hass_read_only_user
) -> None:
    """A non-admin user is not allowed to call get_clips."""
    await _setup_entry(hass)

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "get_clips",
            {},
            blocking=True,
            return_response=True,
            context=Context(user_id=hass_read_only_user.id),
        )
