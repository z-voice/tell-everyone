"""HTTP view and clip URL helpers for Z-Voice Tell Everyone."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from ipaddress import ip_address
from typing import Any

import yarl
from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.util.network import is_local

from . import audio
from .clips import Clip, ClipStore
from .const import (
    CLIP_STORE,
    CONF_TRIANGLE_BASE_FREQ,
    CONF_TRIANGLE_DURATION_MS,
    CONF_TRIANGLE_VOLUME,
    DEFAULT_OPTIONS,
)

CLIP_URL_PATH = "/api/z_voice_tell_everyone/clip/{clip_file}"
_CLIP_FILE_RE = re.compile(r"^([A-Za-z0-9_-]{22})(_raw|_fx)?\.wav$")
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


def clip_url(hass: HomeAssistant, clip: Clip, *, fx: bool = False, raw: bool = False) -> str | None:
    """Return the clean, chime or raw URL for a clip, or None without a base URL."""
    base_url = clip_base_url(hass)
    if base_url is None:
        return None
    if fx:
        suffix = "_fx.wav"
    elif raw:
        suffix = "_raw.wav"
    else:
        suffix = ".wav"
    return f"{base_url}/api/z_voice_tell_everyone/clip/{clip.id}{suffix}"


def clip_options(hass: HomeAssistant, clip: Clip) -> Mapping[str, Any]:
    """Return the clip entry's options merged over defaults."""
    options: dict[str, Any] = dict(DEFAULT_OPTIONS)
    entry = hass.config_entries.async_get_entry(clip.entry_id)
    if entry is not None:
        options.update(entry.options)
    return options


def render_clip_wav(
    clip: Clip, chime_options: Mapping[str, Any] | None, raw: bool = False
) -> bytes:
    """Render a clip as a WAV file, preceded by its chime when options are given.

    Food clips get the dinner triangle (using chime_options); other clips get the
    announcement chime. Pure function so it can run in an executor thread; read
    options on the event loop.
    """
    chime = b""
    if chime_options is not None:
        if clip.has_food:
            options = chime_options
            chime = audio.generate_triangle_pcm(
                clip.rate,
                clip.width,
                clip.channels,
                options[CONF_TRIANGLE_BASE_FREQ],
                options[CONF_TRIANGLE_DURATION_MS],
                options[CONF_TRIANGLE_VOLUME],
            )
        else:
            chime = audio.generate_announce_chime_pcm(clip.rate, clip.width, clip.channels)
    if raw:
        voice_pcm = clip.pcm
    else:
        voice_pcm = audio.normalize_voice_pcm(
            clip.pcm[clip.trim_offset :], clip.rate, clip.width, clip.channels
        )
    return audio.render_wav(voice_pcm, clip.rate, clip.width, clip.channels, chime)


def _default_port(scheme: str) -> int:
    """Return the default port for a URL scheme."""
    return 443 if scheme == "https" else 80


def _host_port_for_request(request: web.Request) -> tuple[str, int] | None:
    """Return the lowercased host and resolved port from the request Host header."""
    host = request.host
    if not host:
        return None
    try:
        parsed = yarl.URL(f"{request.scheme}://{host}")
    except (TypeError, ValueError):
        return None
    if (
        parsed.host is None
        or parsed.raw_user is not None
        or parsed.raw_password is not None
        or parsed.raw_path not in ("", "/")
        or parsed.query_string
        or parsed.fragment
    ):
        return None
    port = parsed.port
    if port is None:
        port = _default_port(parsed.scheme)
    return parsed.host.lower(), port


def _host_matches_base_url(request: web.Request, base_url: str) -> bool:
    """Return whether the request Host header matches the clip base URL's authority."""
    try:
        base = yarl.URL(base_url)
    except (TypeError, ValueError):
        return False
    if not base.is_absolute() or base.host is None:
        return False
    base_port = base.port
    if base_port is None:
        base_port = _default_port(base.scheme)
    request_host_port = _host_port_for_request(request)
    if request_host_port is None:
        return False
    request_host, request_port = request_host_port
    return request_host == base.host.lower() and request_port == base_port


def _is_local_request(request: web.Request) -> bool:
    """Return whether the request comes from a local IP address."""
    remote = request.remote
    if remote is None:
        return False
    try:
        address = ip_address(remote)
    except (TypeError, ValueError):
        return False
    return is_local(address)


class ClipView(HomeAssistantView):
    """Serve cached clips as WAV files without authentication."""

    url = CLIP_URL_PATH
    name = "api:z_voice_tell_everyone:clip"
    requires_auth = False

    async def get(self, request: web.Request, clip_file: str) -> web.StreamResponse:
        """Return a clean, chime or raw clip WAV."""
        match = _CLIP_FILE_RE.fullmatch(clip_file)
        if match is None:
            raise web.HTTPNotFound

        clip_id, variant = match.groups()
        hass = request.app[KEY_HASS]
        base_url = clip_base_url(hass)
        if (
            base_url is None
            or not _host_matches_base_url(request, base_url)
            or not _is_local_request(request)
        ):
            _LOGGER.debug("Denying clip request from host %r at %r", request.host, request.remote)
            raise web.HTTPNotFound
        store = hass.data.get(CLIP_STORE)
        if not isinstance(store, ClipStore):
            raise web.HTTPNotFound

        clip = store.get(clip_id)
        if clip is None:
            raise web.HTTPNotFound

        chime_options = clip_options(hass, clip) if variant == "_fx" else None
        wav = await hass.async_add_executor_job(
            render_clip_wav, clip, chime_options, variant == "_raw"
        )
        return web.Response(body=wav, content_type="audio/wav")
