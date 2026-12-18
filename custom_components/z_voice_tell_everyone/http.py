"""HTTP view and clip URL helpers for Z-Voice Tell Everyone."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView
from homeassistant.helpers.network import get_url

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


def clip_base_url(hass: HomeAssistant) -> str:
    """Return the LAN base URL used for satellites to fetch clips."""
    return get_url(hass, prefer_external=False, allow_cloud=False).rstrip("/")


def clip_url(hass: HomeAssistant, clip: Clip, *, fx: bool = False) -> str:
    """Return the clean or dinner-chime URL for a clip."""
    suffix = "_fx.wav" if fx else ".wav"
    return f"{clip_base_url(hass)}/api/z_voice_tell_everyone/clip/{clip.id}{suffix}"


def clip_options(hass: HomeAssistant, clip: Clip) -> Mapping[str, Any]:
    """Return the clip entry's options merged over defaults."""
    options: dict[str, Any] = dict(DEFAULT_OPTIONS)
    entry = hass.config_entries.async_get_entry(clip.entry_id)
    if entry is not None:
        options.update(entry.options)
    return options


def render_clip_wav(hass: HomeAssistant, clip: Clip, *, fx: bool) -> bytes:
    """Render a clip as a WAV file, optionally preceded by the triangle chime."""
    chime = b""
    if fx:
        options = clip_options(hass, clip)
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

        wav = render_clip_wav(hass, clip, fx=fx_suffix is not None)
        return web.Response(body=wav, content_type="audio/wav")
