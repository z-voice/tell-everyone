"""Conversation trigger sentences that announce and repeat cached clips."""

from __future__ import annotations

import asyncio
import datetime
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal, TypeIs

from homeassistant.components.conversation.agent_manager import get_agent_manager
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .clips import Clip, ClipStore
from .const import (
    ANNOUNCE_BARE_RE,
    ANNOUNCE_BARE_TEMPLATES,
    ANNOUNCE_SENTENCES,
    CANCEL_RE,
    CLIP_STORE,
    CONF_DINNER_BELL_MEDIA_ID,
    CONF_EXCLUDED_SATELLITES,
    CONF_PLAY_ON_ASKING_SATELLITE,
    CONF_QUIET_END,
    CONF_QUIET_SATELLITES,
    CONF_QUIET_START,
    DEFAULT_EXCLUDED_SATELLITES,
    DEFAULT_PLAY_ON_ASKING_SATELLITE,
    DEFAULT_QUIET_END,
    DEFAULT_QUIET_SATELLITES,
    DEFAULT_QUIET_START,
    DOMAIN,
    PENDING_ANNOUNCE_SECONDS,
    REPEAT_SENTENCES,
    REPLY_BARE_RE,
    REPLY_BARE_TEMPLATES,
    REPLY_SENTENCES,
)
from .http import clip_options, clip_url
from .rooms import (
    area_satellites,
    is_bare_room_phrase,
    match_room_prefix,
    room_bare_sentences,
    room_names,
    room_sentences,
)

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
REPLY_NO_REPLY_TARGET = "There's no announcement to reply to."
REPLY_SENDING = "Sending your reply."
REPLY_ASK_REPLY = "What's your reply?"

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


def _is_string_list(value: object) -> TypeIs[list[str]]:
    """Return whether a stored option is a list of strings."""
    if not isinstance(value, list):
        return False
    # isinstance(value, list) only narrows the elements to Unknown in pyright.
    return all(isinstance(item, str) for item in value)  # pyright: ignore[reportUnknownVariableType]


def _option_strings(options: Mapping[str, object], key: str, default: list[str]) -> set[str]:
    """Return a stored satellite-list option as a set, ignoring invalid data."""
    value = options.get(key, default)
    return set(value) if _is_string_list(value) else set()


def _option_time(options: Mapping[str, object], key: str, default: str) -> datetime.time | None:
    """Return a stored time option, or None when it is missing or invalid."""
    value = options.get(key, default)
    if not isinstance(value, str):
        return None
    return dt_util.parse_time(value)


def house_targets(
    all_targets: list[str],
    options: Mapping[str, object],
    asking_satellite: str | None,
    now: datetime.time,
) -> list[str]:
    """Return the house-wide announcement targets allowed by the options."""
    excluded = _option_strings(options, CONF_EXCLUDED_SATELLITES, DEFAULT_EXCLUDED_SATELLITES)
    quiet = _option_strings(options, CONF_QUIET_SATELLITES, DEFAULT_QUIET_SATELLITES)

    play_on_asking = options.get(CONF_PLAY_ON_ASKING_SATELLITE, DEFAULT_PLAY_ON_ASKING_SATELLITE)
    skip_asking = asking_satellite is not None and play_on_asking is False

    quiet_start = _option_time(options, CONF_QUIET_START, DEFAULT_QUIET_START)
    quiet_end = _option_time(options, CONF_QUIET_END, DEFAULT_QUIET_END)
    quiet_now = False
    if quiet_start is not None and quiet_end is not None and quiet_start != quiet_end:
        if quiet_start < quiet_end:
            quiet_now = quiet_start <= now < quiet_end
        else:
            quiet_now = now >= quiet_start or now < quiet_end

    targets: list[str] = []
    for target in all_targets:
        if target in excluded:
            continue
        if skip_asking and target == asking_satellite:
            continue
        if quiet_now and target in quiet:
            continue
        targets.append(target)
    return targets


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


async def _play_announce(hass: HomeAssistant, clip: Clip, asking_satellite: str | None) -> None:
    """Wait for the asking satellite's reply, then play on the house targets."""
    await asyncio.sleep(ANNOUNCE_DELAY_S)
    targets = house_targets(
        _all_satellites(hass),
        clip_options(hass, clip),
        asking_satellite,
        dt_util.now().time(),
    )
    if not targets:
        return
    await _play_on_targets(hass, clip, targets)


def _area_announce_targets(hass: HomeAssistant, area_id: str) -> list[str]:
    """Return the announce-capable satellites in an area."""
    return [
        entity_id
        for entity_id in area_satellites(hass, area_id)
        if _supports_announce(hass.states.get(entity_id))
    ]


async def _play_room_announce(hass: HomeAssistant, clip: Clip, targets: list[str]) -> None:
    """Wait for the satellite's reply, then play on the requested room targets."""
    await asyncio.sleep(ANNOUNCE_DELAY_S)
    await _play_on_targets(hass, clip, targets)


async def _play_reply(hass: HomeAssistant, clip: Clip, target: str) -> None:
    """Wait for the asking satellite's reply, then play it on the target."""
    await asyncio.sleep(ANNOUNCE_DELAY_S)
    await _play_on_targets(hass, clip, [target])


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


async def _ask_for_announcement(
    hass: HomeAssistant,
    satellite_id: str,
    area_id: str | None = None,
    *,
    kind: Literal["announce", "reply"] = "announce",
) -> None:
    """Wait for the satellite to be idle, then ask for the announcement or reply."""
    attempts = 0
    while True:
        state = hass.states.get(satellite_id)
        if state is not None and state.state == "idle":
            break
        if attempts >= IDLE_MAX_POLLS:
            break
        await asyncio.sleep(IDLE_POLL_INTERVAL_S)
        attempts += 1
    question = REPLY_ASK_REPLY if kind == "reply" else REPLY_ASK_ANNOUNCEMENT
    try:
        try:
            response = await hass.services.async_call(
                "assist_satellite",
                "ask_question",
                {
                    "entity_id": satellite_id,
                    "question": question,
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
    if store is None:
        return
    store.record_sent(clip.id, satellite_id)
    if kind == "reply":
        target = store.reply_target(satellite_id)
        if target is None or not _supports_announce(hass.states.get(target)):
            return
        targets = [target]
    elif area_id is not None:
        targets = _area_announce_targets(hass, area_id)
    else:
        targets = house_targets(
            _all_satellites(hass),
            clip_options(hass, clip),
            satellite_id,
            dt_util.now().time(),
        )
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
        rooms = room_names(hass)
        if (
            ANNOUNCE_BARE_RE.search(user_input.text)
            or match_room_prefix(user_input.text, rooms) is not None
            or is_bare_room_phrase(user_input.text, rooms)
        ):
            # "announce to everyone" also fits "announce {message}"; let the bare
            # trigger answer (the default agent skips None responses). Room
            # phrases also fit the house-wide templates and are handled by the
            # room triggers.
            return None
        store = _store(hass)
        if store is None:
            return REPLY_NO_RECORDING
        clip = store.find_recent_by_text(user_input.text)
        if clip is None:
            return REPLY_NO_RECORDING
        asking_satellite = _asking_satellite(hass, user_input.satellite_id, user_input.device_id)
        if asking_satellite is not None:
            store.record_sent(clip.id, asking_satellite)
        hass.async_create_background_task(
            _play_announce(hass, clip, asking_satellite), name=f"{DOMAIN}_announce"
        )
        return REPLY_ANNOUNCE

    async def reply_callback(user_input: ConversationInput, result: RecognizeResult) -> str | None:
        """Play the reply recording on the satellite that sent the announcement."""
        if REPLY_BARE_RE.search(user_input.text):
            # Bare reply phrases also fit "reply {message}"; let the bare trigger
            # answer.
            return None
        store = _store(hass)
        asking = _asking_satellite(hass, user_input.satellite_id, user_input.device_id)
        if store is None or asking is None:
            return REPLY_NO_REPLY_TARGET
        target = store.reply_target(asking)
        if target is None or not _supports_announce(hass.states.get(target)):
            return REPLY_NO_REPLY_TARGET
        clip = store.find_recent_by_text(user_input.text)
        if clip is None:
            return REPLY_NO_RECORDING
        store.record_sent(clip.id, asking)
        hass.async_create_background_task(_play_reply(hass, clip, target), name=f"{DOMAIN}_reply")
        return REPLY_SENDING

    async def reply_bare_callback(user_input: ConversationInput, result: RecognizeResult) -> str:
        """Ask for the reply message and target the satellite that announced."""
        asking = _asking_satellite(hass, user_input.satellite_id, user_input.device_id)
        if asking is None or not _supports_start_conversation(hass.states.get(asking)):
            return REPLY_SAY_MESSAGE
        store = _get_or_create_store(hass)
        if store.reply_target(asking) is None:
            return REPLY_NO_REPLY_TARGET
        store.start_pending_announce(PENDING_ANNOUNCE_SECONDS, kind="reply")
        hass.async_create_background_task(
            _ask_for_announcement(hass, asking, kind="reply"),
            name=f"{DOMAIN}_ask_reply",
        )
        return ""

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

    async def room_callback(user_input: ConversationInput, result: RecognizeResult) -> str | None:
        """Play the recording matching a room announcement on that room's satellites."""
        rooms = room_names(hass)
        if is_bare_room_phrase(user_input.text, rooms):
            # "announce to the kitchen that" also fits "<room> [that] {message}";
            # let the bare room trigger ask for the message.
            return None
        match = match_room_prefix(user_input.text, rooms)
        if match is None:
            return None
        room, _prefix = match
        area = ar.async_get(hass).async_get_area(room.area_id)
        if area is None:
            return None
        area_name = area.name
        store = _store(hass)
        if store is None:
            return REPLY_NO_RECORDING
        clip = store.find_recent_by_text(user_input.text)
        if clip is None:
            return REPLY_NO_RECORDING
        targets = _area_announce_targets(hass, room.area_id)
        if not targets:
            return f"There's no speaker in the {area_name}."
        asking_satellite = _asking_satellite(hass, user_input.satellite_id, user_input.device_id)
        if asking_satellite is not None:
            store.record_sent(clip.id, asking_satellite)
        hass.async_create_background_task(
            _play_room_announce(hass, clip, targets), name=f"{DOMAIN}_announce_room"
        )
        return f"Telling the {area_name}."

    async def room_bare_callback(
        user_input: ConversationInput, result: RecognizeResult
    ) -> str | None:
        """Ask for the announcement message, then play it in the requested room."""
        match = match_room_prefix(user_input.text, room_names(hass))
        if match is None:
            return None
        room, _prefix = match
        satellite_id = _asking_satellite(hass, user_input.satellite_id, user_input.device_id)
        if satellite_id is None or not _supports_start_conversation(hass.states.get(satellite_id)):
            return REPLY_SAY_MESSAGE
        store = _get_or_create_store(hass)
        store.start_pending_announce(PENDING_ANNOUNCE_SECONDS)
        hass.async_create_background_task(
            _ask_for_announcement(hass, satellite_id, room.area_id),
            name=f"{DOMAIN}_ask_announcement",
        )
        return ""

    unregister_announce = manager.register_trigger(ANNOUNCE_SENTENCES, announce_callback)
    unregister_repeat = manager.register_trigger(REPEAT_SENTENCES, repeat_callback)
    unregister_announce_bare = manager.register_trigger(
        ANNOUNCE_BARE_TEMPLATES, announce_bare_callback
    )
    unregister_reply = manager.register_trigger(REPLY_SENTENCES, reply_callback)
    unregister_reply_bare = manager.register_trigger(REPLY_BARE_TEMPLATES, reply_bare_callback)

    room_unregisters: list[CALLBACK_TYPE] = []

    @callback
    def unregister_rooms() -> None:
        """Unregister the room triggers, if any are registered."""
        while room_unregisters:
            room_unregisters.pop()()

    @callback
    def register_rooms() -> None:
        """Register room triggers for the current area names."""
        unregister_rooms()
        names = room_names(hass)
        if not names:
            return
        room_unregisters.append(manager.register_trigger(room_sentences(names), room_callback))
        room_unregisters.append(
            manager.register_trigger(room_bare_sentences(names), room_bare_callback)
        )

    register_rooms()

    @callback
    def area_registry_updated(_event: Event[ar.EventAreaRegistryUpdatedData]) -> None:
        """Re-register room triggers when the area registry changes."""
        register_rooms()

    unregister_area_listener = hass.bus.async_listen(
        ar.EVENT_AREA_REGISTRY_UPDATED, area_registry_updated
    )

    @callback
    def unregister() -> None:
        """Unregister all conversation triggers."""
        unregister_area_listener()
        unregister_rooms()
        unregister_announce()
        unregister_repeat()
        unregister_announce_bare()
        unregister_reply()
        unregister_reply_bare()

    return unregister
