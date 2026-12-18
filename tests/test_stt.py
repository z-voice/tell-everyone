"""Tests for the caching speech-to-text wrapper entity."""

from __future__ import annotations

from collections.abc import AsyncIterable

import pytest
from homeassistant.components import stt
from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
    SpeechResult,
    SpeechResultState,
    SpeechToTextEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone import audio
from custom_components.z_voice_tell_everyone.const import (
    ANNOUNCE_RE,
    CONF_CACHE_ALL_VOICE,
    CONF_STT_ENTITY_ID,
    DEFAULT_OPTIONS,
    DOMAIN,
)
from custom_components.z_voice_tell_everyone.stt import TellEveryoneSTTEntity

from .conftest import collect_chunks, make_sine_pcm


class FakeWrappedSTT(SpeechToTextEntity):
    """Fake STT entity that records the stream it receives."""

    _attr_name = "Fake Wrapped"
    _attr_unique_id = "fake-wrapped"

    def __init__(self) -> None:
        """Initialize the fake."""
        self.received: list[bytes] = []
        self.result = SpeechResult("hello world", SpeechResultState.SUCCESS)

    @property
    def supported_languages(self) -> list[str]:
        """Return supported languages."""
        return ["en", "de"]

    @property
    def supported_formats(self) -> list[AudioFormats]:
        """Return supported formats."""
        return [AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[AudioCodecs]:
        """Return supported codecs."""
        return [AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[AudioBitRates]:
        """Return supported bit rates."""
        return [AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[AudioSampleRates]:
        """Return supported sample rates."""
        return [AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[AudioChannels]:
        """Return supported channels."""
        return [AudioChannels.CHANNEL_MONO]

    async def async_process_audio_stream(
        self, metadata: SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> SpeechResult:
        """Consume the stream and return the configured result."""
        async for chunk in stream:
            self.received.append(chunk)
        return self.result


def make_metadata() -> SpeechMetadata:
    """Return standard 16 kHz mono 16-bit PCM metadata."""
    return SpeechMetadata(
        language="en",
        format=AudioFormats.WAV,
        codec=AudioCodecs.PCM,
        bit_rate=AudioBitRates.BITRATE_16,
        sample_rate=AudioSampleRates.SAMPLERATE_16000,
        channel=AudioChannels.CHANNEL_MONO,
    )


async def setup_integration(
    hass: HomeAssistant,
    wrapped: FakeWrappedSTT | None = None,
    *,
    options: dict | None = None,
) -> tuple[TellEveryoneSTTEntity, MockConfigEntry]:
    """Set up the wrapper entity for tests."""
    assert await async_setup_component(hass, "stt", {})
    component = hass.data[stt.DATA_COMPONENT]
    if wrapped is not None:
        await component.async_add_entities([wrapped])
        await hass.async_block_till_done()
        entity_id = wrapped.entity_id
    else:
        entity_id = "stt.missing"

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: entity_id},
        unique_id=entity_id,
        title="Fake Wrapped (Tell Everyone)",
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    wrapper = next(
        entity for entity in component.entities if isinstance(entity, TellEveryoneSTTEntity)
    )
    return wrapper, entry


async def test_audio_and_result_pass_through_and_clip_is_stored(
    hass: HomeAssistant,
) -> None:
    """Audio streams unchanged, the result is returned unchanged, and a clip is stored."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})
    assert wrapper.available is True
    assert wrapper.supported_languages == fake.supported_languages
    assert wrapper.audio_processing == fake.audio_processing

    chunks = [b"\x01\x02", b"\x03\x04", b"\x05\x06"]
    result = await wrapper.async_process_audio_stream(make_metadata(), collect_chunks(chunks))
    assert result is fake.result
    assert fake.received == chunks

    store = hass.data[DOMAIN]
    clips = store.active()
    assert len(clips) == 1
    clip = clips[0]
    assert clip.text == "hello world"
    assert clip.pcm == b"\x01\x02\x03\x04\x05\x06"
    assert clip.rate == 16000
    assert clip.width == 2
    assert clip.channels == 1
    assert clip.is_announce is False
    assert clip.trim_offset == 0


async def test_default_cache_all_voice_drops_non_announcements(
    hass: HomeAssistant,
) -> None:
    """With the default off, only announcements are stored; normal commands are dropped."""
    assert DEFAULT_OPTIONS[CONF_CACHE_ALL_VOICE] is False
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)

    command = "turn on the kitchen light"
    fake.result = SpeechResult(command, SpeechResultState.SUCCESS)
    chunks = [b"\x01\x02", b"\x03\x04"]
    result = await wrapper.async_process_audio_stream(make_metadata(), collect_chunks(chunks))
    assert result is fake.result
    assert fake.received == chunks
    assert hass.data[DOMAIN].active() == []

    announcement = "tell everyone dinner is ready"
    fake.result = SpeechResult(announcement, SpeechResultState.SUCCESS)
    announcement_chunks = [b"\x05\x06"]
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks(announcement_chunks)
    )
    assert result is fake.result
    assert fake.received == chunks + announcement_chunks
    clips = hass.data[DOMAIN].active()
    assert [clip.text for clip in clips] == [announcement]


async def test_cache_all_voice_stores_every_utterance(hass: HomeAssistant) -> None:
    """With the option on, announcements and normal commands are both stored."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})

    for text, pcm in (
        ("turn on the kitchen light", b"\x01\x02"),
        ("tell everyone dinner is ready", b"\x03\x04"),
    ):
        fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
        result = await wrapper.async_process_audio_stream(make_metadata(), collect_chunks([pcm]))
        assert result is fake.result
        assert fake.received[-1] == pcm

    clips = hass.data[DOMAIN].active()
    assert [clip.text for clip in clips] == [
        "tell everyone dinner is ready",
        "turn on the kitchen light",
    ]
    assert [clip.is_announce for clip in clips] == [True, False]


async def test_announcement_clip_is_trimmed(hass: HomeAssistant) -> None:
    """Announcement clips keep full PCM and store the transcript-guided trim offset."""
    fake = FakeWrappedSTT()
    text = "Tell everyone dinner is ready"
    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    pcm = make_sine_pcm(16000, 600, 440.0, 10000.0)
    pcm += bytes(200 * 32)
    pcm += make_sine_pcm(16000, 400, 440.0, 10000.0)
    prefix = ANNOUNCE_RE.match(text).group(0)
    expected_offset = audio.find_prefix_end(pcm, 16000, 2, 1, text, prefix, {})

    wrapper, _entry = await setup_integration(hass, fake)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([pcm[:5000], pcm[5000:]])
    )
    assert result is fake.result

    clip = hass.data[DOMAIN].active()[0]
    assert clip.text == text
    assert clip.is_announce is True
    assert clip.has_food is True
    assert clip.pcm == pcm
    assert clip.trim_offset == expected_offset
    assert clip.trim_offset % 2 == 0
    assert 600 * 32 <= clip.trim_offset <= 800 * 32


async def test_caching_failure_does_not_affect_result(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure while caching leaves the transcription result untouched."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})

    store = hass.data[DOMAIN]

    def _boom(*_args, **_kwargs):
        raise RuntimeError("cache failed")

    monkeypatch.setattr(store, "add", _boom)

    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )
    assert result is fake.result
    assert store.active() == []


async def test_wrapper_unavailable_when_wrapped_missing(
    hass: HomeAssistant,
) -> None:
    """The wrapper reports unavailable when its wrapped entity is gone."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    assert wrapper.available is True

    component = hass.data[stt.DATA_COMPONENT]
    await component.async_remove_entity(fake.entity_id)
    await hass.async_block_till_done()
    assert wrapper.available is False

    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )
    assert result.result is SpeechResultState.ERROR
