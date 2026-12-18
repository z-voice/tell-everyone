"""Tests for integration setup, purge scheduling and options reloads."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone import DOMAIN
from custom_components.z_voice_tell_everyone.clips import ClipStore
from custom_components.z_voice_tell_everyone.const import CONF_STT_ENTITY_ID


async def test_setup_schedules_purge_and_unload_last_cancels(
    hass: HomeAssistant, monkeypatch
) -> None:
    """The purge timer is scheduled once and cancelled when the last entry unloads."""
    import custom_components.z_voice_tell_everyone as integration

    unsub = MagicMock()
    track = MagicMock(return_value=unsub)
    monkeypatch.setattr(integration, "async_track_time_interval", track)

    entry1 = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.missing_1"},
        unique_id="stt.missing_1",
        title="Missing 1 (Tell Everyone)",
    )
    entry2 = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.missing_2"},
        unique_id="stt.missing_2",
        title="Missing 2 (Tell Everyone)",
    )
    entry1.add_to_hass(hass)
    entry2.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry1.entry_id)
    await hass.async_block_till_done()
    assert entry1.state.name == "LOADED"
    assert entry2.state.name == "LOADED"
    assert isinstance(hass.data[DOMAIN], ClipStore)
    assert track.call_count == 1
    _hass, callback, interval = track.call_args.args
    assert interval == timedelta(seconds=15)
    assert callable(callback)

    assert await hass.config_entries.async_unload(entry1.entry_id)
    assert unsub.call_count == 0
    assert await hass.config_entries.async_unload(entry2.entry_id)
    assert unsub.call_count == 1


async def test_purge_timer_removes_expired_clips(hass: HomeAssistant, monkeypatch) -> None:
    """When the purge interval elapses, expired clips are really removed."""
    import time as time_module

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.missing"},
        unique_id="stt.missing",
        title="Missing (Tell Everyone)",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    store: ClipStore = hass.data[DOMAIN]
    store.add(entry.entry_id, "turn on the light", b"\x01\x00", 16000, 2, 1, ttl_seconds=1)
    assert len(store._clips) == 1

    real_monotonic = time_module.monotonic
    monkeypatch.setattr(
        "custom_components.z_voice_tell_everyone.clips.time.monotonic",
        lambda: real_monotonic() + 5,
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=16))
    await hass.async_block_till_done()

    assert store._clips == {}
