"""Tests for the unauthenticated clip HTTP view."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone import audio
from custom_components.z_voice_tell_everyone.clips import ClipStore
from custom_components.z_voice_tell_everyone.const import (
    CONF_STT_ENTITY_ID,
    CONF_TRIANGLE_DURATION_MS,
    DEFAULT_TRIANGLE_BASE_FREQ,
    DEFAULT_TRIANGLE_VOLUME,
    DOMAIN,
)

PCM = bytes(range(1, 256))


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


def _add_clip(hass: HomeAssistant, entry: MockConfigEntry, *, ttl: float = 300):
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    return store.add(
        entry_id=entry.entry_id,
        text="tell everyone dinner is ready",
        pcm=PCM,
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=ttl,
    )


async def test_clean_clip_is_served_without_auth(hass: HomeAssistant, hass_client_no_auth) -> None:
    """The clean WAV is 44 bytes of header plus PCM, with no auth needed."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry)
    client = await hass_client_no_auth()

    response = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")
    body = await response.read()

    assert response.status == 200
    assert response.headers["Content-Type"].startswith("audio/wav")
    assert len(body) == 44 + len(PCM)
    assert body[44:] == PCM


async def test_fx_clip_includes_chime_before_voice(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """The _fx WAV is longer than the clean WAV by exactly the chime."""
    options = {CONF_TRIANGLE_DURATION_MS: 200}
    entry = await _setup_entry(hass, options)
    clip = _add_clip(hass, entry)
    client = await hass_client_no_auth()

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
    assert fx_body[44 + len(chime) :] == PCM


async def test_unknown_and_malformed_clip_ids_return_404(
    hass: HomeAssistant, hass_client_no_auth
) -> None:
    """Unknown or malformed clip filenames return 404."""
    await _setup_entry(hass)
    client = await hass_client_no_auth()

    unknown = await client.get("/api/z_voice_tell_everyone/clip/AAAAAAAAAAAAAAAAAAAAAA.wav")
    malformed = await client.get("/api/z_voice_tell_everyone/clip/not-a-clip.wav")

    assert unknown.status == 404
    assert malformed.status == 404


async def test_expired_clip_returns_404(
    hass: HomeAssistant, hass_client_no_auth, monkeypatch
) -> None:
    """An expired clip is no longer served."""
    entry = await _setup_entry(hass)
    clip = _add_clip(hass, entry, ttl=1)
    client = await hass_client_no_auth()

    assert (await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")).status == 200

    import custom_components.z_voice_tell_everyone.clips as clips_module

    real_monotonic = clips_module.time.monotonic
    monkeypatch.setattr(clips_module.time, "monotonic", lambda: real_monotonic() + 5)
    expired = await client.get(f"/api/z_voice_tell_everyone/clip/{clip.id}.wav")
    assert expired.status == 404
