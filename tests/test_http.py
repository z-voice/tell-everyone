"""Tests for the unauthenticated clip HTTP view."""

from __future__ import annotations

import logging
import threading

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone import audio, http
from custom_components.z_voice_tell_everyone.clips import ClipStore
from custom_components.z_voice_tell_everyone.const import (
    CONF_STT_ENTITY_ID,
    CONF_TRIANGLE_DURATION_MS,
    DEFAULT_TRIANGLE_BASE_FREQ,
    DEFAULT_TRIANGLE_VOLUME,
    DOMAIN,
)

PCM = bytes(range(1, 256))
BASE_URL = "http://192.168.1.10:8123"


async def _create_local_client(hass: HomeAssistant, hass_client_no_auth):
    """Create a test client whose URL matches the configured internal URL."""
    client = await hass_client_no_auth()
    hass.config.internal_url = str(client.make_url("/")).rstrip("/")
    return client


def _normalized(pcm: bytes) -> bytes:
    """Return the normalized voice PCM for the test clip format."""
    return audio.normalize_voice_pcm(pcm, 16000, 2, 1)


async def _setup_entry(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    """Set up the integration from one config entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.missing"},
        unique_id="stt.missing",
        title="Missing (Tell Everyone)",
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _add_clip(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    *,
    text: str = "tell everyone dinner is ready",
    ttl: float = 300,
    trim_offset: int = 0,
):
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    return store.add(
        entry_id=entry.entry_id,
        text=text,
        pcm=PCM,
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=ttl,
        trim_offset=trim_offset,
    )


async def test_clean_clip_is_served_without_auth(hass: HomeAssistant, hass_client_no_auth) -> None:
    """The clean WAV is 44 bytes of header plus PCM, with no auth needed."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry)
    client = await _create_local_client(hass, hass_client_no_auth)

    response = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")
    body = await response.read()

    assert response.status == 200
    assert response.headers["Content-Type"].startswith("audio/wav")
    assert len(body) == 44 + len(PCM)
    assert body[44:] == _normalized(PCM)


async def test_trimmed_clip_and_raw_clip_use_expected_pcm(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """Clean/fx WAVs start at trim_offset while _raw.wav serves the full recording."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry, trim_offset=32)
    assert clip.trim_offset == 32
    client = await _create_local_client(hass, hass_client_no_auth)

    clean = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")
    raw = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}_raw.wav")
    fx = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav")
    clean_body = await clean.read()
    raw_body = await raw.read()
    fx_body = await fx.read()

    assert clean.status == 200
    assert raw.status == 200
    assert fx.status == 200
    assert clean_body[44:] == _normalized(PCM[32:])
    assert raw_body[44:] == PCM
    assert len(raw_body) == 44 + len(PCM)
    assert fx_body.endswith(_normalized(PCM[32:]))


async def test_fx_clip_includes_chime_before_voice(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """The _fx WAV is longer than the clean WAV by exactly the chime."""
    options = {CONF_TRIANGLE_DURATION_MS: 200}
    entry = await _setup_entry(hass, options)
    clip = _add_clip(hass, entry)
    client = await _create_local_client(hass, hass_client_no_auth)

    clean = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")
    fx = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav")
    clean_body = await clean.read()
    fx_body = await fx.read()
    chime = audio.generate_triangle_pcm(
        16000,
        2,
        1,
        DEFAULT_TRIANGLE_BASE_FREQ,
        200,
        DEFAULT_TRIANGLE_VOLUME,
    )

    assert fx.status == 200
    assert len(fx_body) == len(clean_body) + len(chime)
    assert len(fx_body) > len(clean_body)
    assert fx_body[44 : 44 + len(chime)] == chime
    assert fx_body[44 + len(chime) :] == _normalized(PCM)


async def test_fx_clip_for_non_food_starts_with_announce_chime(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """The _fx WAV for a non-food clip starts with the announcement chime."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry, text="tell everyone the meeting starts now")
    client = await _create_local_client(hass, hass_client_no_auth)

    fx = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav")
    fx_body = await fx.read()
    chime = audio.generate_announce_chime_pcm(16000, 2, 1)

    assert fx.status == 200
    assert fx_body[44 : 44 + len(chime)] == chime
    assert fx_body[44 + len(chime) :] == _normalized(PCM)


async def test_unknown_and_malformed_clip_ids_return_404(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """Unknown or malformed clip filenames return 404."""
    await _setup_entry(hass)
    client = await _create_local_client(hass, hass_client_no_auth)

    unknown = await client.get("/api/z_voice_tell_everyone/clip/AAAAAAAAAAAAAAAAAAAAAA.wav")
    malformed = await client.get("/api/z_voice_tell_everyone/clip/not-a-clip.wav")

    assert unknown.status == 404
    assert malformed.status == 404


async def test_clip_view_renders_wav_in_executor(
    hass: HomeAssistant, hass_client_no_auth, monkeypatch
) -> None:
    """ClipView renders the WAV off the event loop."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry)
    client = await _create_local_client(hass, hass_client_no_auth)

    event_loop_thread = threading.get_ident()
    render_threads: list[int] = []
    real_render = http.render_clip_wav

    def _recording_render(*args, **kwargs):
        render_threads.append(threading.get_ident())
        return real_render(*args, **kwargs)

    monkeypatch.setattr(http, "render_clip_wav", _recording_render)

    response = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")

    assert response.status == 200
    assert render_threads
    assert render_threads[0] != event_loop_thread


async def test_clip_served_for_internal_host_from_local_ip(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """A clip is served when the Host matches the internal URL from a local IP."""
    entry = await _setup_entry(hass)
    hass.config.internal_url = BASE_URL
    clip = _add_clip(hass, entry)
    client = await hass_client_no_auth()

    response = await client.get(
        f"/api/z_voice_tell_everyone/clip/{clip.id}.wav",
        headers={"Host": "192.168.1.10:8123"},
    )

    assert response.status == 200


async def test_clip_returns_404_for_different_host_from_local_ip(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """A request with a different Host looks exactly like an unknown clip."""
    entry = await _setup_entry(hass)
    hass.config.internal_url = BASE_URL
    clip = _add_clip(hass, entry)
    client = await hass_client_no_auth()

    wrong_host = await client.get(
        f"/api/z_voice_tell_everyone/clip/{clip.id}.wav",
        headers={"Host": "ha.example.org"},
    )
    unknown = await client.get(
        "/api/z_voice_tell_everyone/clip/AAAAAAAAAAAAAAAAAAAAAA.wav",
        headers={"Host": "192.168.1.10:8123"},
    )

    assert wrong_host.status == 404
    assert unknown.status == 404
    assert await wrong_host.read() == await unknown.read()


async def test_clip_returns_404_for_right_host_from_public_ip(hass: HomeAssistant) -> None:
    """A clip is not served to a public client IP even with the right Host."""
    entry = await _setup_entry(hass)
    hass.config.internal_url = BASE_URL
    clip = _add_clip(hass, entry)
    path = f"/api/z_voice_tell_everyone/clip/{clip.id}.wav"
    request = make_mocked_request(
        "GET",
        path,
        headers={"Host": "192.168.1.10:8123"},
        app=hass.http.app,
    ).clone(remote="8.8.8.8")

    with pytest.raises(web.HTTPNotFound):
        await http.ClipView().get(request, f"{clip.id}.wav")


async def test_clip_returns_404_without_base_url(
    hass: HomeAssistant, hass_client_no_auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No clip is served when the internal base URL is unavailable."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry)
    client = await hass_client_no_auth()
    monkeypatch.setattr(http, "clip_base_url", lambda _hass: None)

    response = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")

    assert response.status == 404


async def test_clip_base_url_returns_none_and_warns_without_url(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a configured URL the base URL is None and a clear warning is logged."""

    def _no_url(*_args, **_kwargs):
        raise NoURLAvailableError

    monkeypatch.setattr(http, "get_url", _no_url)

    with caplog.at_level(logging.WARNING):
        assert http.clip_base_url(hass) is None

    assert (
        "Set an internal URL under Settings > System > Network so satellites can fetch clips"
        in caplog.text
    )


async def test_expired_clip_returns_404(
    hass: HomeAssistant, hass_client_no_auth, monkeypatch
) -> None:
    """An expired clip is no longer served."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry, ttl=1)
    client = await _create_local_client(hass, hass_client_no_auth)

    assert (await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")).status == 200

    import custom_components.z_voice_tell_everyone.clips as clips_module

    real_monotonic = clips_module.time.monotonic
    monkeypatch.setattr(clips_module.time, "monotonic", lambda: real_monotonic() + 5)
    expired = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")
    assert expired.status == 404
