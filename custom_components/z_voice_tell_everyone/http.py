"""HTTP view and clip URL helpers for Z-Voice Tell Everyone."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView
from homeassistant.helpers.network import NoURLAvailableError, get_url

from . import audio
from .clips import Clip, ClipStore
from .const import (
    CONF_TRIANGLE_BASE_FREQ,
    CONF_TRIANGLE_DURATION_MS,
    CONF_TRIANGLE_VOLUME,
    DEFAULT_OPTIONS,
    DOMAIN,
)

CLIP_URL_PATH = "/api/z_voice_tell_everyone/clip/{clip_file}"
_CLIP_FILE_RE = re.compile(r"^([A-Za-z0-9_-]{22})(_fx)?\.wav$")
_LOGGER = logging.getLogger(__name__)


def clip_base_url(hass: HomeAssistant) -> str | None:
    """Return the LAN base URL used for satellites to fetch clips, or None."""
    try:
        return get_url(hass, prefer_external=False, allow_cloud=False).rstrip("/")
    except NoURLAvailableError:
        _LOGGER.warning(
            "No Home Assistant URL is available to serve clips. "
            "Set an internal URL under Settings > System > Network so satellites can fetch clips"
        )
        return None


def clip_url(hass: HomeAssistant, clip: Clip, *, fx: bool = False) -> str | None:
    """Return the clean or dinner-chime URL for a clip, or None without a base URL."""
    base_url = clip_base_url(hass)
    if base_url is None:
        return None
    suffix = "_fx.wav" if fx else ".wav"
    return f"{base_url}/api/z_voice_tell_everyone/clip/{clip.id}{suffix}"


def clip_options(hass: HomeAssistant, clip: Clip) -> Mapping[str, Any]:
    """Return the clip entry's options merged over defaults."""
    options: dict[str, Any] = dict(DEFAULT_OPTIONS)
    entry = hass.config_entries.async_get_entry(clip.entry_id)
    if entry is not None:
        options.update(entry.options)
    return options


def render_clip_wav(clip: Clip, chime_options: Mapping[str, Any] | None) -> bytes:
    """Render a clip as a WAV file, preceded by the triangle chime when options are given.

    Pure function so it can run in an executor thread; read options on the event loop.
    """
    chime = b""
    if chime_options is not None:
        options = chime_options
        chime = audio.generate_triangle_pcm(
            clip.rate,
            clip.width,
            clip.channels,
            options[CONF_TRIANGLE_BASE_FREQ],
            options[CONF_TRIANGLE_DURATION_MS],
            options[CONF_TRIANGLE_VOLUME],
        )
    return audio.render_wav(clip.pcm, clip.rate, clip.width, clip.channels, chime)


class ClipView(HomeAssistantView):
    """Serve cached clips as WAV files without authentication."""

    url = CLIP_URL_PATH
    name = "api:z_voice_tell_everyone:clip"
    requires_auth = False

    async def get(self, request: web.Request, clip_file: str) -> web.StreamResponse:
        """Return a clean or dinner-chime clip WAV."""
        match = _CLIP_FILE_RE.fullmatch(clip_file)
        if match is None:
            raise web.HTTPNotFound

        clip_id, fx_suffix = match.groups()
        hass = request.app[KEY_HASS]
        store = hass.data.get(DOMAIN)
        if not isinstance(store, ClipStore):
            raise web.HTTPNotFound

        clip = store.get(clip_id)
        if clip is None:
            raise web.HTTPNotFound

        chime_options = clip_options(hass, clip) if fx_suffix is not None else None
        wav = await hass.async_add_executor_job(render_clip_wav, clip, chime_options)
        return web.Response(body=wav, content_type="audio/wav")
