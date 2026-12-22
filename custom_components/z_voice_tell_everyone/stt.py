"""Speech-to-text wrapper entity that caches every utterance."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterable, AsyncIterator
from typing import Literal, override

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
from homeassistant.components.stt.models import (
    DEFAULT_AUDIO_PROCESSING,
    SpeechAudioProcessing,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import audio
from .clips import ClipStore
from .const import (
    ANNOUNCE_BARE_RE,
    ANNOUNCE_RE,
    CANCEL_RE,
    CLIP_STORE,
    CONF_CACHE_ALL_VOICE,
    CONF_STT_ENTITY_ID,
    CONF_TTL_SECONDS,
    DEFAULT_OPTIONS,
    DEFAULT_TTL_SECONDS,
    REPLY_BARE_RE,
    REPLY_RE,
)
from .rooms import is_bare_room_phrase, match_room_prefix, room_names

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the wrapped STT entity."""
    async_add_entities([TellEveryoneSTTEntity(entry)])


class TellEveryoneSTTEntity(SpeechToTextEntity):
    """STT entity that delegates to another STT entity and caches audio."""

    def __init__(self, entry: ConfigEntry) -> None:
        """Initialize the wrapper entity."""
        self._entry = entry
        self._wrapped_entity_id = entry.data[CONF_STT_ENTITY_ID]
        self._attr_unique_id = entry.entry_id
        self._attr_name = entry.title

    def _wrapped(self) -> SpeechToTextEntity | None:
        """Return the wrapped STT entity, if it exists."""
        # Entity.hass is None until the entity is added; HA hides that from type checkers.
        if self.hass is None:  # pyright: ignore[reportUnnecessaryComparison]
            return None
        return stt.async_get_speech_to_text_entity(self.hass, self._wrapped_entity_id)

    # Entity declares available as a cached_property; integrations override it with a
    # plain property (as HA core's own integrations do), which pyright reports.
    @property
    @override
    def available(self) -> bool:  # pyright: ignore[reportIncompatibleVariableOverride]
        """Return False when the wrapped entity is missing."""
        wrapped = self._wrapped()
        return wrapped is not None and wrapped.available

    @property
    @override
    def supported_languages(self) -> list[str]:
        """Return the supported languages of the wrapped entity."""
        wrapped = self._wrapped()
        return wrapped.supported_languages if wrapped is not None else []

    @property
    @override
    def supported_formats(self) -> list[AudioFormats]:
        """Return the supported formats of the wrapped entity."""
        wrapped = self._wrapped()
        return wrapped.supported_formats if wrapped is not None else []

    @property
    @override
    def supported_codecs(self) -> list[AudioCodecs]:
        """Return the supported codecs of the wrapped entity."""
        wrapped = self._wrapped()
        return wrapped.supported_codecs if wrapped is not None else []

    @property
    @override
    def supported_bit_rates(self) -> list[AudioBitRates]:
        """Return the supported bit rates of the wrapped entity."""
        wrapped = self._wrapped()
        return wrapped.supported_bit_rates if wrapped is not None else []

    @property
    @override
    def supported_sample_rates(self) -> list[AudioSampleRates]:
        """Return the supported sample rates of the wrapped entity."""
        wrapped = self._wrapped()
        return wrapped.supported_sample_rates if wrapped is not None else []

    @property
    @override
    def supported_channels(self) -> list[AudioChannels]:
        """Return the supported channels of the wrapped entity."""
        wrapped = self._wrapped()
        return wrapped.supported_channels if wrapped is not None else []

    @property
    @override
    def audio_processing(self) -> SpeechAudioProcessing:
        """Return the audio processing settings of the wrapped entity."""
        wrapped = self._wrapped()
        if wrapped is None:
            return DEFAULT_AUDIO_PROCESSING
        return wrapped.audio_processing

    @override
    async def async_process_audio_stream(
        self, metadata: SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> SpeechResult:
        """Stream audio unchanged to the wrapped entity and cache it."""
        wrapped = self._wrapped()
        if wrapped is None:
            return SpeechResult(None, SpeechResultState.ERROR)

        captured = bytearray()

        async def _tee() -> AsyncIterator[bytes]:
            async for chunk in stream:
                captured.extend(chunk)
                yield chunk

        result = await wrapped.async_process_audio_stream(metadata, _tee())

        try:
            result = self._process_result(metadata, result, captured)
        except Exception:
            _LOGGER.exception("Failed to cache utterance for %s", self._wrapped_entity_id)

        return result

    def _store(self) -> ClipStore:
        """Return the integration's clip store, creating one if needed."""
        store = self.hass.data.get(CLIP_STORE)
        if store is None:
            store = ClipStore()
            self.hass.data[CLIP_STORE] = store
        return store

    def _process_result(
        self,
        metadata: SpeechMetadata,
        result: SpeechResult,
        captured: bytearray,
    ) -> SpeechResult:
        """Handle pending announcement follow-ups, then cache the utterance."""
        if result.result != SpeechResultState.SUCCESS or not result.text or not result.text.strip():
            return result

        text = result.text
        names = room_names(self.hass)
        if (
            ANNOUNCE_BARE_RE.search(text)
            or REPLY_BARE_RE.search(text)
            or is_bare_room_phrase(text, names)
        ):
            return result

        room_match = match_room_prefix(text, names)
        store = self.hass.data.get(CLIP_STORE)
        pending_kind: Literal["announce", "reply"] | None = None
        if isinstance(store, ClipStore):
            pending_kind = store.take_pending_kind()
        if pending_kind is not None:
            if CANCEL_RE.search(text):
                return result
            if pending_kind == "reply":
                if REPLY_RE.search(text) is None:
                    rewritten = SpeechResult(f"reply {text}", result.result)
                    self._cache_result(metadata, rewritten, captured, trim_prefix=False)
                    return rewritten
            elif ANNOUNCE_RE.search(text) is None and room_match is None:
                rewritten = SpeechResult(f"tell everyone {text}", result.result)
                self._cache_result(metadata, rewritten, captured, trim_prefix=False)
                return rewritten

        self._cache_result(metadata, result, captured)
        return result

    def _cache_result(
        self,
        metadata: SpeechMetadata,
        result: SpeechResult,
        captured: bytearray,
        *,
        trim_prefix: bool = True,
    ) -> None:
        """Store the captured utterance if it is cacheable."""
        if (
            result.result != SpeechResultState.SUCCESS
            or not result.text
            or not result.text.strip()
            or metadata.codec != AudioCodecs.PCM
            or not captured
        ):
            return

        options = {**DEFAULT_OPTIONS, **self._entry.options}
        room_match = match_room_prefix(result.text, room_names(self.hass))
        announce_match = ANNOUNCE_RE.match(result.text)
        reply_match = REPLY_RE.match(result.text)
        is_reply = reply_match is not None
        is_announce = (announce_match is not None or room_match is not None) and not is_reply
        if not options[CONF_CACHE_ALL_VOICE] and not is_announce and not is_reply:
            return

        rate = int(metadata.sample_rate)
        width = int(metadata.bit_rate) // 8
        channels = int(metadata.channel)
        pcm = bytes(captured)

        trim_offset = 0
        # A room prefix ("announce to the kitchen") also starts with a house-wide stem
        # ("announce"), so the longer room prefix must win.
        prefix: str | None = None
        if room_match is not None:
            prefix = room_match[1]
        elif announce_match is not None:
            prefix = announce_match.group(0)
        elif reply_match is not None:
            prefix = reply_match.group(0)
        if trim_prefix and prefix is not None:
            trim_offset = audio.find_prefix_end(
                pcm,
                rate,
                width,
                channels,
                result.text,
                prefix,
                self._entry.options,
            )

        if not pcm:
            return

        self._store().add(
            entry_id=self._entry.entry_id,
            text=result.text,
            pcm=pcm,
            rate=rate,
            width=width,
            channels=channels,
            ttl_seconds=self._entry.options.get(CONF_TTL_SECONDS, DEFAULT_TTL_SECONDS),
            trim_offset=trim_offset,
            is_announce=is_announce,
            is_reply=is_reply,
        )
