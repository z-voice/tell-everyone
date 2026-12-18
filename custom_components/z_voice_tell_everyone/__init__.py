"""The Z-Voice Tell Everyone integration."""

from __future__ import annotations

from datetime import datetime, timedelta
from functools import partial

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .clips import ClipStore
from .const import DOMAIN

PURGE_INTERVAL = timedelta(seconds=15)
_PURGE_UNSUB_KEY = f"{DOMAIN}_purge_unsub"
_ACTIVE_ENTRIES_KEY = f"{DOMAIN}_active_entries"


@callback
def _purge_clips(hass: HomeAssistant, _now: datetime) -> None:
    """Purge expired clips from the store."""
    store = hass.data.get(DOMAIN)
    if isinstance(store, ClipStore):
        store.purge_expired()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Z-Voice Tell Everyone from a config entry."""
    if not isinstance(hass.data.get(DOMAIN), ClipStore):
        hass.data[DOMAIN] = ClipStore()

    await hass.config_entries.async_forward_entry_setups(entry, [Platform.STT])

    active_entries = hass.data.setdefault(_ACTIVE_ENTRIES_KEY, set())
    active_entries.add(entry.entry_id)
    if _PURGE_UNSUB_KEY not in hass.data:
        hass.data[_PURGE_UNSUB_KEY] = async_track_time_interval(
            hass, partial(_purge_clips, hass), PURGE_INTERVAL
        )
    entry.async_on_unload(entry.add_update_listener(_async_update_options))
    return True


async def _async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, [Platform.STT])
    if not unloaded:
        return False

    active_entries = hass.data.get(_ACTIVE_ENTRIES_KEY)
    if isinstance(active_entries, set):
        active_entries.discard(entry.entry_id)
        is_last = not active_entries
    else:
        is_last = not any(
            other.entry_id != entry.entry_id and other.state is ConfigEntryState.LOADED
            for other in hass.config_entries.async_entries(DOMAIN)
        )
    if is_last:
        unsub = hass.data.pop(_PURGE_UNSUB_KEY, None)
        if unsub is not None:
            unsub()
    return True
