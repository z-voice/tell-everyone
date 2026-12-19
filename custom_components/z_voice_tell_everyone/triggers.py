"""Conversation trigger sentences that announce and repeat cached clips."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from homeassistant.components.conversation.agent_manager import get_agent_manager
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .clips import Clip, ClipStore
from .const import (
    ANNOUNCE_BARE_RE,
    ANNOUNCE_BARE_TEMPLATES,
    ANNOUNCE_SENTENCES,
    CANCEL_RE,
    CLIP_STORE,
    CONF_DINNER_BELL_MEDIA_ID,
    DOMAIN,
    PENDING_ANNOUNCE_SECONDS,
    REPEAT_SENTENCES,
)
from .http import clip_options, clip_url

if TYPE_CHECKING:
    from hassil.recognize import RecognizeResult
    from homeassistant.components.conversation.models import ConversationInput

# AssistSatelliteEntityFeature.ANNOUNCE and START_CONVERSATION in
# homeassistant.components.assist_satellite.const. Spelled out here so importing the
# integration does not load the satellite component's optional ffmpeg dependencies.
ANNOUNCE_FEATURE = 1
START_CONVERSATION_FEATURE = 2

ANNOUNCE_DELAY_S = 1.5
DINNER_BELL_DELAY_S = 2.0
IDLE_POLL_INTERVAL_S = 0.1
IDLE_TIMEOUT_S = 5.0
IDLE_MAX_POLLS = round(IDLE_TIMEOUT_S / IDLE_POLL_INTERVAL_S)

REPLY_ANNOUNCE = "Telling everyone."
REPLY_NO_RECORDING = "Sorry, I didn't get a recording of that."
REPLY_NOTHING_TO_REPEAT = "There's nothing to repeat."
REPLY_ASK_ANNOUNCEMENT = "What's the announcement?"
REPLY_SAY_MESSAGE = "Say tell everyone, then your message."

_LOGGER = logging.getLogger(__name__)


def _store(hass: HomeAssistant) -> ClipStore | None:
    """Return the integration's clip store, if it has been created."""
    store = hass.data.get(CLIP_STORE)
    return store if isinstance(store, ClipStore) else None


def _get_or_create_store(hass: HomeAssistant) -> ClipStore:
    """Return the integration's clip store, creating one if needed."""
    store = _store(hass)
    if store is None:
        store = ClipStore()
        hass.data[CLIP_STORE] = store
    return store


def _supported_features(state: State | None) -> int:
    """Return a satellite state's supported feature bits."""
    if state is None:
        return 0
    features = state.attributes.get("supported_features", 0)
    try:
        return int(features or 0)
    except (TypeError, ValueError):
        return 0


def _supports_announce(state: State | None) -> bool:
    """Return whether a satellite state supports announcements."""
    return bool(_supported_features(state) & ANNOUNCE_FEATURE)


def _supports_start_conversation(state: State | None) -> bool:
    """Return whether a satellite state supports starting conversations."""
    return bool(_supported_features(state) & START_CONVERSATION_FEATURE)


def _asking_satellite(
    hass: HomeAssistant, satellite_id: str | None, device_id: str | None
) -> str | None:
    """Return the satellite that asked, by id or its device's satellite entity."""
    if satellite_id:
        return satellite_id
    if device_id:
        ent_reg = er.async_get(hass)
        for entry in er.async_entries_for_device(
            ent_reg, device_id, include_disabled_entities=True
        ):
            if entry.entity_id.startswith("assist_satellite."):
                return entry.entity_id
    return None


def _all_satellites(hass: HomeAssistant) -> list[str]:
    """Return every assist_satellite entity id that can announce."""
    return [
        state.entity_id
        for state in hass.states.async_all()
        if state.entity_id.startswith("assist_satellite.") and _supports_announce(state)
    ]


def _dinner_bell_media_id(hass: HomeAssistant, clip: Clip) -> str:
    """Return the configured dinner bell media id, or an empty string."""
    value = clip_options(hass, clip).get(CONF_DINNER_BELL_MEDIA_ID, "")
    media_id = "" if value is None else str(value)
    return media_id if media_id.strip() else ""


def _repeat_targets(
    hass: HomeAssistant, satellite_id: str | None, device_id: str | None
) -> list[str]:
    """Return the satellites that should repeat the announcement."""
    target = _asking_satellite(hass, satellite_id, device_id)
    if target is not None:
        return [target] if _supports_announce(hass.states.get(target)) else []
    return _all_satellites(hass)


async def _announce(hass: HomeAssistant, targets: list[str], media_id: str) -> None:
    """Ask the target satellites to announce a media item."""
    await hass.services.async_call(
        "assist_satellite",
        "announce",
        {"entity_id": targets, "media_id": media_id, "preannounce": False},
        blocking=False,
    )


async def _play_on_targets(hass: HomeAssistant, clip: Clip, targets: list[str]) -> None:
    """Play a clip with the dinner bell or chime rules on the given targets."""
    bell_media_id = _dinner_bell_media_id(hass, clip)
    if clip.has_food and bell_media_id:
        url = clip_url(hass, clip, fx=False)
        if url is None:
            return
        await _announce(hass, targets, bell_media_id)
        await asyncio.sleep(DINNER_BELL_DELAY_S)
    else:
        url = clip_url(hass, clip, fx=True)
        if url is None:
            return
    await _announce(hass, targets, url)


async def _play_announce(hass: HomeAssistant, clip: Clip) -> None:
    """Wait for the asking satellite's reply, then play on every satellite."""
    await asyncio.sleep(ANNOUNCE_DELAY_S)
    targets = _all_satellites(hass)
    if not targets:
        return
    await _play_on_targets(hass, clip, targets)


async def _play_repeat(
    hass: HomeAssistant,
    clip: Clip,
    satellite_id: str | None,
    device_id: str | None,
) -> None:
    """Wait for the asking satellite's reply, then repeat on that satellite."""
    await asyncio.sleep(ANNOUNCE_DELAY_S)
    targets = _repeat_targets(hass, satellite_id, device_id)
    if not targets:
        return
    await _play_on_targets(hass, clip, targets)


async def _ask_for_announcement(hass: HomeAssistant, satellite_id: str) -> None:
    """Wait for the satellite to be idle, then ask for the announcement."""
    attempts = 0
    while True:
        state = hass.states.get(satellite_id)
        if state is not None and state.state == "idle":
            break
        if attempts >= IDLE_MAX_POLLS:
            break
        await asyncio.sleep(IDLE_POLL_INTERVAL_S)
        attempts += 1
    try:
        try:
            response = await hass.services.async_call(
                "assist_satellite",
                "ask_question",
                {
                    "entity_id": satellite_id,
                    "question": REPLY_ASK_ANNOUNCEMENT,
                    "preannounce": False,
                },
                blocking=True,
                return_response=True,
            )
        except HomeAssistantError as err:
            _LOGGER.debug("No answer from question on %s: %s", satellite_id, err)
            return
        except Exception as err:
            _LOGGER.warning("Could not ask question on %s: %s", satellite_id, err)
            return
    finally:
        store = _store(hass)
        if store is not None:
            store.take_pending_announce()

    sentence = response.get("sentence") if response else None
    if not isinstance(sentence, str) or not sentence.strip():
        return
    if CANCEL_RE.search(sentence):
        return
    store = _store(hass)
    clip = store.find_recent_by_text(sentence) if store is not None else None
    if clip is None:
        _LOGGER.debug("No matching clip for answer on %s: %s", satellite_id, sentence)
        return
    targets = _all_satellites(hass)
    if not targets:
        return
    await _play_on_targets(hass, clip, targets)


@callback
def async_register_triggers(hass: HomeAssistant) -> CALLBACK_TYPE:
    """Register the announce and repeat conversation triggers."""
    manager = get_agent_manager(hass)

    async def announce_callback(
        user_input: ConversationInput, result: RecognizeResult
    ) -> str | None:
        """Play back the recording matching the spoken announcement."""
        if ANNOUNCE_BARE_RE.search(user_input.text):
            # "announce to everyone" also fits "announce {message}"; let the bare
            # trigger answer (the default agent skips None responses).
            return None
        store = _store(hass)
        clip = store.find_recent_by_text(user_input.text) if store is not None else None
        if clip is None:
            return REPLY_NO_RECORDING
        hass.async_create_background_task(_play_announce(hass, clip), name=f"{DOMAIN}_announce")
        return REPLY_ANNOUNCE

    async def repeat_callback(user_input: ConversationInput, result: RecognizeResult) -> str:
        """Repeat the latest announcement on the asking satellite."""
        store = _store(hass)
        clip = store.latest_announce() if store is not None else None
        if clip is None:
            return REPLY_NOTHING_TO_REPEAT
        hass.async_create_background_task(
            _play_repeat(hass, clip, user_input.satellite_id, user_input.device_id),
            name=f"{DOMAIN}_repeat",
        )
        # default_agent._handle_trigger_result treats an explicit "" from a trigger
        # as the final response (response_set_by_trigger=True) and sets empty speech.
        # assist_pipeline skips TTS when tts_input.strip() is empty, so "" is silent.
        return ""

    async def announce_bare_callback(user_input: ConversationInput, result: RecognizeResult) -> str:
        """Ask for the announcement message and wait briefly for the follow-up."""
        satellite_id = _asking_satellite(hass, user_input.satellite_id, user_input.device_id)
        if satellite_id is None or not _supports_start_conversation(hass.states.get(satellite_id)):
            return REPLY_SAY_MESSAGE
        store = _get_or_create_store(hass)
        store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)
        hass.async_create_background_task(
            _ask_for_announcement(hass, satellite_id),
            name=f"{DOMAIN}_ask_announcement",
        )
        # An explicit "" is the final response and skips TTS (see repeat_callback),
        # while ask_question plays the question and listens for the message.
        return ""

    unregister_announce = manager.register_trigger(ANNOUNCE_SENTENCES, announce_callback)
    unregister_repeat = manager.register_trigger(REPEAT_SENTENCES, repeat_callback)
    unregister_announce_bare = manager.register_trigger(
        ANNOUNCE_BARE_TEMPLATES, announce_bare_callback
    )

    @callback
    def unregister() -> None:
        """Unregister all conversation triggers."""
        unregister_announce()
        unregister_repeat()
        unregister_announce_bare()

    return unregister
