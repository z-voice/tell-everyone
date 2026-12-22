"""Tests for the caching speech-to-text wrapper entity."""

from __future__ import annotations

from collections.abc import AsyncIterable

import pytest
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
from homeassistant.components.stt.const import DATA_COMPONENT
from homeassistant.core import Context, HomeAssistant, SupportsResponse
from homeassistant.helpers import area_registry as ar
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.z_voice_tell_everyone import audio, clips
from custom_components.z_voice_tell_everyone import triggers as triggers_module
from custom_components.z_voice_tell_everyone.const import (
    ANNOUNCE_RE,
    CONF_CACHE_ALL_VOICE,
    CONF_STT_ENTITY_ID,
    DEFAULT_OPTIONS,
    DOMAIN,
    PENDING_ANNOUNCE_SECONDS,
    REPLY_RE,
)
from custom_components.z_voice_tell_everyone.rooms import match_room_prefix, room_names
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
    component = hass.data[DATA_COMPONENT]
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
    prefix_match = ANNOUNCE_RE.match(text)
    assert prefix_match is not None
    prefix = prefix_match.group(0)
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

    component = hass.data[DATA_COMPONENT]
    await component.async_remove_entity(fake.entity_id)
    await hass.async_block_till_done()
    assert wrapper.available is False

    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )
    assert result.result is SpeechResultState.ERROR


async def test_bare_announce_prefix_is_never_stored(hass: HomeAssistant) -> None:
    """A bare announce prefix does not become a stored clip, even with cache-all on."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)

    fake.result = SpeechResult("tell everyone", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )

    assert result is fake.result
    assert store.active() == []
    assert store.has_pending_announce() is True


async def test_room_announcement_is_stored_and_trimmed_with_cache_all_off(
    hass: HomeAssistant, area_registry: ar.AreaRegistry
) -> None:
    """A room announcement is stored as an announcement and trimmed when cache-all is off."""
    kitchen = area_registry.async_create("Kitchen")
    fake = FakeWrappedSTT()
    text = "Tell kitchen dinner is ready"
    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    pcm = make_sine_pcm(16000, 600, 440.0, 10000.0)
    pcm += bytes(200 * 32)
    pcm += make_sine_pcm(16000, 400, 440.0, 10000.0)
    match = match_room_prefix(text, room_names(hass))
    assert match is not None
    room, prefix = match
    assert room.area_id == kitchen.id
    expected_offset = audio.find_prefix_end(pcm, 16000, 2, 1, text, prefix, {})
    assert expected_offset > 0

    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: False})
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([pcm[:5000], pcm[5000:]])
    )

    assert result is fake.result
    clips_list = hass.data[DOMAIN].active()
    assert len(clips_list) == 1
    clip = clips_list[0]
    assert clip.text == text
    assert clip.is_announce is True
    assert clip.has_food is True
    assert clip.pcm == pcm
    assert clip.trim_offset == expected_offset
    assert clip.trim_offset % 2 == 0


async def test_room_prefix_wins_over_house_wide_stem_for_trimming(
    hass: HomeAssistant, area_registry: ar.AreaRegistry
) -> None:
    """ "Announce to the kitchen ..." trims the whole room prefix, not just "Announce"."""
    area_registry.async_create("Kitchen")
    fake = FakeWrappedSTT()
    text = "Announce to the kitchen dinner is ready"
    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    pcm = make_sine_pcm(16000, 300, 440.0, 10000.0)
    pcm += bytes(150 * 32)
    pcm += make_sine_pcm(16000, 700, 440.0, 10000.0)
    pcm += bytes(200 * 32)
    pcm += make_sine_pcm(16000, 400, 440.0, 10000.0)
    match = match_room_prefix(text, room_names(hass))
    assert match is not None
    room_offset = audio.find_prefix_end(pcm, 16000, 2, 1, text, match[1], {})
    stem_offset = audio.find_prefix_end(pcm, 16000, 2, 1, text, "Announce", {})
    assert room_offset > stem_offset

    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: False})
    await wrapper.async_process_audio_stream(make_metadata(), collect_chunks([pcm]))

    clips_list = hass.data[DOMAIN].active()
    assert len(clips_list) == 1
    assert clips_list[0].trim_offset == room_offset


async def test_bare_room_phrase_is_never_stored(
    hass: HomeAssistant, area_registry: ar.AreaRegistry
) -> None:
    """A bare room phrase does not become a stored clip, even with cache-all on."""
    area_registry.async_create("Kitchen")
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})

    fake.result = SpeechResult("tell kitchen", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )

    assert result is fake.result
    assert hass.data[DOMAIN].active() == []


async def test_pending_followup_with_room_prefix_takes_normal_path(
    hass: HomeAssistant, area_registry: ar.AreaRegistry
) -> None:
    """A follow-up that repeats a room prefix is left on the normal path."""
    area_registry.async_create("Kitchen")
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)

    text = "tell kitchen the meeting starts now"
    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02" * 32])
    )

    assert result is fake.result
    assert result.text == text
    assert store.has_pending_announce() is False
    clips_list = store.active()
    assert [clip.text for clip in clips_list] == [text]
    assert clips_list[0].is_announce is True


async def test_pending_followup_rewrites_and_stores_announcement(
    hass: HomeAssistant,
) -> None:
    """A follow-up message is rewritten as an announcement and stored untrimmed."""
    assert DEFAULT_OPTIONS[CONF_CACHE_ALL_VOICE] is False
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)

    fake.result = SpeechResult("dinner is ready", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02" * 32])
    )

    assert result is not fake.result
    assert result.text == "tell everyone dinner is ready"
    assert result.result is SpeechResultState.SUCCESS
    assert store.has_pending_announce() is False

    clips_list = store.active()
    assert len(clips_list) == 1
    clip = clips_list[0]
    assert clip.text == "tell everyone dinner is ready"
    assert clip.trim_offset == 0
    assert clip.is_announce is True
    assert clip.has_food is True


async def test_pending_is_consumed_by_one_utterance(hass: HomeAssistant) -> None:
    """The pending flag only rewrites the first follow-up utterance."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)

    fake.result = SpeechResult("dinner is ready", SpeechResultState.SUCCESS)
    await wrapper.async_process_audio_stream(make_metadata(), collect_chunks([b"\x01\x02"]))

    fake.result = SpeechResult("turn on the kitchen light", SpeechResultState.SUCCESS)
    second = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x03\x04"])
    )
    assert second is fake.result
    assert second.text == "turn on the kitchen light"
    assert [clip.text for clip in store.active()] == ["tell everyone dinner is ready"]


async def test_expired_pending_announcement_does_not_rewrite(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A follow-up after the pending window is left unchanged."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    now = [1000.0]
    monkeypatch.setattr(clips.time, "monotonic", lambda: now[0])

    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)
    now[0] += PENDING_ANNOUNCE_SECONDS + 1
    fake.result = SpeechResult("dinner is ready", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )

    assert result is fake.result
    assert result.text == "dinner is ready"
    assert store.active() == []
    assert store.has_pending_announce() is False


async def test_never_mind_during_pending_is_not_rewritten_or_stored(
    hass: HomeAssistant,
) -> None:
    """A cancel phrase consumes pending and is neither rewritten nor stored."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)

    fake.result = SpeechResult("never mind", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )

    assert result is fake.result
    assert result.text == "never mind"
    assert store.active() == []
    assert store.has_pending_announce() is False


async def test_pending_followup_with_prefix_takes_normal_path(hass: HomeAssistant) -> None:
    """A follow-up that repeats the announce prefix is left on the normal path."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)

    text = "tell everyone the meeting starts now"
    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02" * 32])
    )

    assert result is fake.result
    assert result.text == text
    assert store.has_pending_announce() is False
    clips_list = store.active()
    assert [clip.text for clip in clips_list] == [text]
    assert clips_list[0].is_announce is True


async def test_pending_followup_stored_with_cache_all_voice_off(hass: HomeAssistant) -> None:
    """The follow-up announcement is stored even when cache-all voice is off."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: False})
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)

    fake.result = SpeechResult("the bus is late", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )

    assert result.text == "tell everyone the bus is late"
    clips_list = store.active()
    assert [clip.text for clip in clips_list] == ["tell everyone the bus is late"]
    assert clips_list[0].is_announce is True
    assert clips_list[0].has_food is False


async def test_pending_followup_plays_through_announce_trigger(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The follow-up goes through the STT wrapper and ask_question plays the clip."""
    from homeassistant.components.conversation import async_converse

    base_url = "http://192.168.1.10:8123"
    hass.config.internal_url = base_url

    async def _sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(triggers_module.asyncio, "sleep", _sleep)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    hass.states.async_set(
        "assist_satellite.kitchen",
        "idle",
        {"supported_features": 3},
    )

    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    question_calls = []

    async def _ask_question(call):
        question_calls.append(call)
        assert store.has_pending_announce() is True
        fake.result = SpeechResult("dinner is ready", SpeechResultState.SUCCESS)
        stt_result = await wrapper.async_process_audio_stream(
            make_metadata(), collect_chunks([b"\x01\x02" * 32])
        )
        assert stt_result.text == "tell everyone dinner is ready"
        return {"id": None, "sentence": stt_result.text}

    hass.services.async_register(
        "assist_satellite",
        "ask_question",
        _ask_question,
        supports_response=SupportsResponse.ONLY,
    )

    ask = await async_converse(
        hass,
        "tell everyone",
        None,
        Context(),
        language="en",
        satellite_id="assist_satellite.kitchen",
    )
    speech = ask.response.speech.get("plain", {}).get("speech", "")
    assert speech == ""
    await hass.async_block_till_done()
    assert len(question_calls) == 1
    assert question_calls[0].data["question"] == "What's the announcement?"
    assert store.has_pending_announce() is False
    clip = store.active()[0]
    assert clip.text == "tell everyone dinner is ready"
    assert clip.trim_offset == 0
    assert clip.is_announce is True
    assert clip.has_food is True

    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]
    assert calls[0].data["media_id"] == (
        f"{base_url}/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav"
    )


async def test_reply_is_stored_and_trimmed_with_cache_all_off(hass: HomeAssistant) -> None:
    """A reply is stored as a reply and trimmed even when cache-all is off."""
    fake = FakeWrappedSTT()
    text = "reply I'll be right down"
    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    pcm = make_sine_pcm(16000, 600, 440.0, 10000.0)
    pcm += bytes(200 * 32)
    pcm += make_sine_pcm(16000, 400, 440.0, 10000.0)
    prefix_match = REPLY_RE.match(text)
    assert prefix_match is not None
    prefix = prefix_match.group(0)
    expected_offset = audio.find_prefix_end(pcm, 16000, 2, 1, text, prefix, {})
    assert expected_offset > 0

    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: False})
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([pcm[:5000], pcm[5000:]])
    )
    assert result is fake.result

    clips_list = hass.data[DOMAIN].active()
    assert len(clips_list) == 1
    clip = clips_list[0]
    assert clip.text == text
    assert clip.is_reply is True
    assert clip.is_announce is False
    assert clip.pcm == pcm
    assert clip.trim_offset == expected_offset
    assert clip.trim_offset % 2 == 0


@pytest.mark.parametrize("text", ["reply", "send a reply", "reply."])
async def test_bare_reply_is_never_stored(hass: HomeAssistant, text: str) -> None:
    """A bare reply does not become a stored clip, even with cache-all on."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})

    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )

    assert result is fake.result
    assert hass.data[DOMAIN].active() == []


async def test_pending_reply_followup_rewrites_and_stores_reply(hass: HomeAssistant) -> None:
    """A pending reply follow-up is rewritten as a reply and stored untrimmed."""
    assert DEFAULT_OPTIONS[CONF_CACHE_ALL_VOICE] is False
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS, "reply")

    fake.result = SpeechResult("I'll be right down", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02" * 32])
    )

    assert result is not fake.result
    assert result.text == "reply I'll be right down"
    assert result.result is SpeechResultState.SUCCESS
    assert store.has_pending_announce() is False

    clips_list = store.active()
    assert len(clips_list) == 1
    clip = clips_list[0]
    assert clip.text == "reply I'll be right down"
    assert clip.trim_offset == 0
    assert clip.is_reply is True
    assert clip.is_announce is False

    fake.result = SpeechResult("turn on the kitchen light", SpeechResultState.SUCCESS)
    second = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x03\x04"])
    )
    assert second is fake.result
    assert second.text == "turn on the kitchen light"
    assert [item.text for item in store.active()] == ["reply I'll be right down"]


async def test_pending_reply_followup_with_prefix_takes_normal_path(
    hass: HomeAssistant,
) -> None:
    """A pending reply follow-up that repeats the reply prefix follows the normal path."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake)
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS, "reply")

    text = "reply I'll be right down"
    fake.result = SpeechResult(text, SpeechResultState.SUCCESS)
    pcm = make_sine_pcm(16000, 600, 440.0, 10000.0)
    pcm += bytes(200 * 32)
    pcm += make_sine_pcm(16000, 400, 440.0, 10000.0)
    prefix_match = REPLY_RE.match(text)
    assert prefix_match is not None
    expected_offset = audio.find_prefix_end(pcm, 16000, 2, 1, text, prefix_match.group(0), {})

    result = await wrapper.async_process_audio_stream(make_metadata(), collect_chunks([pcm]))

    assert result is fake.result
    assert result.text == text
    assert store.has_pending_announce() is False
    clips_list = store.active()
    assert [clip.text for clip in clips_list] == [text]
    assert clips_list[0].is_reply is True
    assert clips_list[0].is_announce is False
    assert clips_list[0].trim_offset == expected_offset


async def test_cancel_during_pending_reply_is_not_rewritten_or_stored(
    hass: HomeAssistant,
) -> None:
    """A cancel phrase consumes a pending reply and is neither rewritten nor stored."""
    fake = FakeWrappedSTT()
    wrapper, _entry = await setup_integration(hass, fake, options={CONF_CACHE_ALL_VOICE: True})
    store = hass.data[DOMAIN]
    store.start_pending_announce(PENDING_ANNOUNCE_SECONDS, "reply")

    fake.result = SpeechResult("never mind", SpeechResultState.SUCCESS)
    result = await wrapper.async_process_audio_stream(
        make_metadata(), collect_chunks([b"\x01\x02"])
    )

    assert result is fake.result
    assert result.text == "never mind"
    assert store.active() == []
    assert store.has_pending_announce() is False
