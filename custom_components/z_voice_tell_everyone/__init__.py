"""The Z-Voice Tell Everyone integration."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial

import probatio
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_interval

# HA types async_register_admin_service with a partially unknown probatio schema.
from homeassistant.helpers.service import async_register_admin_service  # pyright: ignore[reportUnknownVariableType]
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.json import JsonObjectType, JsonValueType

from .clips import ClipStore, normalize_text
from .const import CLIP_STORE, DOMAIN
from .http import ClipView, clip_url
from .triggers import async_register_triggers

PURGE_INTERVAL = timedelta(seconds=15)
_PURGE_UNSUB_KEY = f"{DOMAIN}_purge_unsub"
_ACTIVE_ENTRIES_KEY = f"{DOMAIN}_active_entries"
_TRIGGERS_UNSUB_KEY = f"{DOMAIN}_triggers_unsub"
_HTTP_VIEW_KEY = f"{DOMAIN}_http_view"
SERVICE_GET_CLIPS = "get_clips"

# HA's config_entry_only_config_schema uses bare dict types (partially unknown).
CONFIG_SCHEMA: Callable[[ConfigType], ConfigType] = cv.config_entry_only_config_schema(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    DOMAIN
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the HTTP view and services once."""
    if not hass.data.get(_HTTP_VIEW_KEY):
        hass.http.register_view(ClipView())
        hass.data[_HTTP_VIEW_KEY] = True
    if not hass.services.has_service(DOMAIN, SERVICE_GET_CLIPS):
        async_register_admin_service(
            hass,
            DOMAIN,
            SERVICE_GET_CLIPS,
            _async_handle_get_clips,
            schema=probatio.Schema(
                {
                    probatio.Optional("search"): cv.string,
                    probatio.Optional("announcements_only", default=False): cv.boolean,
                    probatio.Optional("limit"): probatio.All(
                        probatio.Coerce(int), probatio.Range(min=1, max=100)
                    ),
                }
            ),
            supports_response=SupportsResponse.ONLY,
        )
    return True


async def _async_handle_get_clips(call: ServiceCall) -> ServiceResponse:
    """Return active clips with their playback URLs, newest first."""
    hass = call.hass
    store = hass.data.get(CLIP_STORE)
    now = time.monotonic()
    search_words = [
        word
        for word in (normalize_text(part) for part in str(call.data.get("search", "")).split())
        if word
    ]
    announcements_only = bool(call.data.get("announcements_only", False))
    limit = call.data.get("limit")
    clips: list[JsonValueType] = []
    if isinstance(store, ClipStore):
        for clip in store.active():
            if announcements_only and not clip.is_announce:
                continue
            if search_words:
                text = normalize_text(clip.text)
                if not all(word in text for word in search_words):
                    continue
            entry: JsonObjectType = {
                "id": clip.id,
                "text": clip.text,
                "is_announce": clip.is_announce,
                "has_food": clip.has_food,
                "age_seconds": max(0, int(now - clip.created)),
                "created": clip.created_utc.isoformat(),
                "url": clip_url(hass, clip),
                "fx_url": clip_url(hass, clip, fx=True),
                "raw_url": clip_url(hass, clip, raw=True),
            }
            clips.append(entry)
            if limit is not None and len(clips) >= limit:
                break
    return {"clips": clips}


@callback
def _purge_clips(hass: HomeAssistant, _now: datetime) -> None:
    """Purge expired clips from the store."""
    store = hass.data.get(CLIP_STORE)
    if isinstance(store, ClipStore):
        store.purge_expired()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Z-Voice Tell Everyone from a config entry."""
    if not isinstance(hass.data.get(CLIP_STORE), ClipStore):
        hass.data[CLIP_STORE] = ClipStore()

    await hass.config_entries.async_forward_entry_setups(entry, [Platform.STT])

    active_entries = hass.data.setdefault(_ACTIVE_ENTRIES_KEY, set())
    active_entries.add(entry.entry_id)
    if _TRIGGERS_UNSUB_KEY not in hass.data:
        hass.data[_TRIGGERS_UNSUB_KEY] = async_register_triggers(hass)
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
        unsub_triggers = hass.data.pop(_TRIGGERS_UNSUB_KEY, None)
        if unsub_triggers is not None:
            unsub_triggers()
    return True
