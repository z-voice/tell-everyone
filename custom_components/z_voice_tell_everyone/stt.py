"""Speech-to-text wrapper entity that caches every utterance."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterable, AsyncIterator
from typing import override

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
    ANNOUNCE_RE,
    CONF_CACHE_ALL_VOICE,
    CONF_STT_ENTITY_ID,
    CONF_TTL_SECONDS,
    DEFAULT_OPTIONS,
    DEFAULT_TTL_SECONDS,
    DOMAIN,
)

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
        if self.hass is None:
            return None
        return stt.async_get_speech_to_text_entity(self.hass, self._wrapped_entity_id)

    @property
    @override
    def available(self) -> bool:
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
            self._cache_result(metadata, result, captured)
        except Exception:
            _LOGGER.exception("Failed to cache utterance for %s", self._wrapped_entity_id)

        return result

    def _cache_result(
        self,
        metadata: SpeechMetadata,
        result: SpeechResult,
        captured: bytearray,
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
        if not options[CONF_CACHE_ALL_VOICE] and ANNOUNCE_RE.search(result.text) is None:
            return

        rate = int(metadata.sample_rate)
        width = int(metadata.bit_rate) // 8
        channels = int(metadata.channel)
        pcm = bytes(captured)

        trim_offset = 0
        match = ANNOUNCE_RE.match(result.text)
        if match is not None:
            trim_offset = audio.find_prefix_end(
                pcm,
                rate,
                width,
                channels,
                result.text,
                match.group(0),
                self._entry.options,
            )

        if not pcm:
            return

        store = self.hass.data.get(DOMAIN)
        if store is None:
            store = ClipStore()
            self.hass.data[DOMAIN] = store

        store.add(
            entry_id=self._entry.entry_id,
            text=result.text,
            pcm=pcm,
            rate=rate,
            width=width,
            channels=channels,
            ttl_seconds=self._entry.options.get(CONF_TTL_SECONDS, DEFAULT_TTL_SECONDS),
            trim_offset=trim_offset,
        )
