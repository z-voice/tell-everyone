"""Tests for the announce and repeat conversation triggers."""

from __future__ import annotations

import logging
from datetime import datetime, time
from typing import Any

import pytest
from homeassistant.core import Context, HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.network import NoURLAvailableError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.z_voice_tell_everyone import http, triggers
from custom_components.z_voice_tell_everyone.clips import ClipStore
from custom_components.z_voice_tell_everyone.const import (
    CONF_DINNER_BELL_MEDIA_ID,
    CONF_EXCLUDED_SATELLITES,
    CONF_PLAY_ON_ASKING_SATELLITE,
    CONF_QUIET_END,
    CONF_QUIET_SATELLITES,
    CONF_QUIET_START,
    CONF_STT_ENTITY_ID,
    DOMAIN,
)

BASE_URL = "http://192.168.1.10:8123"
# AssistSatelliteEntityFeature.ANNOUNCE and START_CONVERSATION values.
ANNOUNCE_FEATURE = 1
START_CONVERSATION_FEATURE = 2


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Replace playback sleeps with an immediate fake and record delays."""
    recorded: list[float] = []

    async def _sleep(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(triggers.asyncio, "sleep", _sleep)
    return recorded


async def _setup_entry(
    hass: HomeAssistant,
    *,
    options: dict[str, Any] | None = None,
    stt_entity: str = "stt.missing",
) -> MockConfigEntry:
    """Set up the integration from one config entry."""
    hass.config.internal_url = BASE_URL
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: stt_entity},
        unique_id=stt_entity,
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
    text: str,
    *,
    is_reply: bool = False,
):
    """Store a small clip in the integration's store."""
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    return store.add(
        entry_id=entry.entry_id,
        text=text,
        pcm=b"\x01\x02" * 16,
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=300,
        is_reply=is_reply,
    )


def _speech(result) -> str:
    """Return the plain speech text of a conversation result."""
    return result.response.speech.get("plain", {}).get("speech", "")


def _add_satellite(
    hass: HomeAssistant,
    entity_id: str,
    *,
    announce: bool = True,
    features: int | None = None,
) -> None:
    """Add an assist satellite state, with the ANNOUNCE feature by default."""
    if features is None:
        features = ANNOUNCE_FEATURE if announce else 0
    hass.states.async_set(entity_id, "idle", {"supported_features": features})


def _add_registered_satellite(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    *,
    unique_id: str,
    area_id: str | None = None,
    device_id: str | None = None,
    features: int = ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
) -> str:
    """Add an assist satellite registry entry with state and optional area."""
    entry = entity_registry.async_get_or_create(
        "assist_satellite",
        "test",
        unique_id,
        suggested_object_id=unique_id,
        device_id=device_id,
    )
    if area_id is not None:
        entity_registry.async_update_entity(entry.entity_id, area_id=area_id)
    hass.states.async_set(entry.entity_id, "idle", {"supported_features": features})
    return entry.entity_id


def _freeze_now(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    """Make triggers read the given local time."""

    def _now(*_args: object, **_kwargs: object) -> datetime:
        return moment

    monkeypatch.setattr(triggers.dt_util, "now", _now)


def _house_options(**overrides: object) -> dict[str, object]:
    """Return satellite targeting options with defaults overridden."""
    options: dict[str, object] = {
        CONF_PLAY_ON_ASKING_SATELLITE: True,
        CONF_EXCLUDED_SATELLITES: [],
        CONF_QUIET_SATELLITES: [],
        CONF_QUIET_START: "21:00:00",
        CONF_QUIET_END: "07:00:00",
    }
    options.update(overrides)
    return options


def test_house_targets_removes_excluded_and_keeps_order() -> None:
    """Excluded satellites are dropped without changing the remaining order."""
    targets = ["assist_satellite.kitchen", "assist_satellite.living", "assist_satellite.bedroom"]
    result = triggers.house_targets(
        targets,
        _house_options(**{CONF_EXCLUDED_SATELLITES: ["assist_satellite.living"]}),
        "assist_satellite.kitchen",
        time(12, 0),
    )
    assert result == ["assist_satellite.kitchen", "assist_satellite.bedroom"]


def test_house_targets_keeps_asking_satellite_by_default_and_when_enabled() -> None:
    """The asking satellite is included unless the option explicitly turns it off."""
    targets = ["assist_satellite.kitchen", "assist_satellite.living"]
    assert (
        triggers.house_targets(
            targets,
            {},
            "assist_satellite.kitchen",
            time(12, 0),
        )
        == targets
    )
    assert (
        triggers.house_targets(
            targets,
            _house_options(**{CONF_PLAY_ON_ASKING_SATELLITE: True}),
            "assist_satellite.kitchen",
            time(12, 0),
        )
        == targets
    )


def test_house_targets_skips_asking_satellite_when_disabled() -> None:
    """Turning off playback on the asking satellite removes only that satellite."""
    targets = ["assist_satellite.kitchen", "assist_satellite.living"]
    result = triggers.house_targets(
        targets,
        _house_options(**{CONF_PLAY_ON_ASKING_SATELLITE: False}),
        "assist_satellite.kitchen",
        time(12, 0),
    )
    assert result == ["assist_satellite.living"]
    assert (
        triggers.house_targets(
            targets,
            _house_options(**{CONF_PLAY_ON_ASKING_SATELLITE: False}),
            None,
            time(12, 0),
        )
        == targets
    )


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (time(21, 0), []),
        (time(23, 0), []),
        (time(6, 59), []),
        (time(7, 0), ["assist_satellite.bedroom"]),
        (time(12, 0), ["assist_satellite.bedroom"]),
    ],
)
def test_house_targets_quiet_window_crossing_midnight(moment: time, expected: list[str]) -> None:
    """A quiet window with start after end covers [start, end) across midnight."""
    targets = ["assist_satellite.kitchen", "assist_satellite.bedroom"]
    result = triggers.house_targets(
        targets,
        _house_options(**{CONF_QUIET_SATELLITES: ["assist_satellite.bedroom"]}),
        "assist_satellite.kitchen",
        moment,
    )
    assert result == ["assist_satellite.kitchen", *expected]


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (time(8, 59), ["assist_satellite.bedroom"]),
        (time(9, 0), []),
        (time(12, 0), []),
        (time(17, 0), ["assist_satellite.bedroom"]),
    ],
)
def test_house_targets_quiet_window_within_one_day(moment: time, expected: list[str]) -> None:
    """A same-day quiet window covers [start, end)."""
    targets = ["assist_satellite.kitchen", "assist_satellite.bedroom"]
    result = triggers.house_targets(
        targets,
        _house_options(
            **{
                CONF_QUIET_SATELLITES: ["assist_satellite.bedroom"],
                CONF_QUIET_START: "09:00:00",
                CONF_QUIET_END: "17:00:00",
            }
        ),
        "assist_satellite.kitchen",
        moment,
    )
    assert result == ["assist_satellite.kitchen", *expected]


def test_house_targets_start_equals_end_has_no_quiet_hours() -> None:
    """Equal quiet start and end times never mute a satellite."""
    targets = ["assist_satellite.kitchen", "assist_satellite.bedroom"]
    result = triggers.house_targets(
        targets,
        _house_options(
            **{
                CONF_QUIET_SATELLITES: ["assist_satellite.bedroom"],
                CONF_QUIET_START: "21:00:00",
                CONF_QUIET_END: "21:00:00",
            }
        ),
        "assist_satellite.kitchen",
        time(21, 0),
    )
    assert result == targets


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("not-a-time", "07:00:00"),
        ("21:00:00", "not-a-time"),
        ("25:00:00", "07:00:00"),
        ("21:00:00", "99:99:99"),
        (None, "07:00:00"),
    ],
)
def test_house_targets_invalid_quiet_times_has_no_quiet_hours(start: object, end: object) -> None:
    """Invalid stored quiet hours are ignored instead of raising."""
    targets = ["assist_satellite.kitchen", "assist_satellite.bedroom"]
    result = triggers.house_targets(
        targets,
        _house_options(
            **{
                CONF_QUIET_SATELLITES: ["assist_satellite.bedroom"],
                CONF_QUIET_START: start,
                CONF_QUIET_END: end,
            }
        ),
        "assist_satellite.kitchen",
        time(23, 0),
    )
    assert result == targets


async def test_announce_food_plays_fx_on_all_satellites(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A food announcement plays the chime clip on every satellite."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    clip = _add_clip(hass, entry, "tell everyone dinner is ready")

    result = await triggers_converse(hass, "tell everyone dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert set(calls[0].data["entity_id"]) == {
        "assist_satellite.kitchen",
        "assist_satellite.living",
    }
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav"
    )
    assert calls[0].data["preannounce"] is False
    assert [delay for delay in sleeps if delay] == [1.5]


async def test_announce_non_food_plays_fx_url(hass: HomeAssistant, sleeps: list[float]) -> None:
    """A non-food announcement plays the announcement-chime clip URL."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    clip = _add_clip(hass, entry, "tell everyone the meeting starts now")

    result = await triggers_converse(hass, "tell everyone the meeting starts now")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav"
    )


async def test_announce_skips_satellites_without_announce_feature(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Announce skips a satellite lacking ANNOUNCE and still plays on the rest."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    hass.states.async_set(
        "assist_satellite.living",
        "idle",
        {"supported_features": START_CONVERSATION_FEATURE},
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")

    result = await triggers_converse(hass, "tell everyone dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]


async def test_announce_skips_excluded_and_quiet_satellites(
    hass: HomeAssistant,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Announce drops excluded satellites and quiet satellites during quiet hours."""
    entry = await _setup_entry(
        hass,
        options={
            CONF_EXCLUDED_SATELLITES: ["assist_satellite.kitchen"],
            CONF_QUIET_SATELLITES: ["assist_satellite.living"],
            CONF_QUIET_START: "21:00:00",
            CONF_QUIET_END: "07:00:00",
        },
    )
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    _add_satellite(hass, "assist_satellite.bedroom")
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _freeze_now(monkeypatch, datetime(2026, 1, 1, 23, 0, 0))

    result = await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.bedroom"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.bedroom"]


async def test_announce_skips_asking_satellite_when_option_is_off(
    hass: HomeAssistant,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Announce leaves out the asking satellite when play_on_asking_satellite is off."""
    entry = await _setup_entry(
        hass,
        options={CONF_PLAY_ON_ASKING_SATELLITE: False},
    )
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _freeze_now(monkeypatch, datetime(2026, 1, 1, 12, 0, 0))

    result = await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.living"]


async def test_announce_skips_asking_satellite_resolved_from_device(
    hass: HomeAssistant,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The asking satellite found through the device registry is skipped when off."""
    entry = await _setup_entry(
        hass,
        options={CONF_PLAY_ON_ASKING_SATELLITE: False},
    )
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.living")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "porch-device")},
    )
    porch = er.async_get(hass).async_get_or_create(
        "assist_satellite",
        "test",
        "porch-unique-id",
        suggested_object_id="porch",
        device_id=device.id,
    )
    _add_satellite(hass, porch.entity_id)
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _freeze_now(monkeypatch, datetime(2026, 1, 1, 12, 0, 0))

    result = await triggers_converse(hass, "tell everyone dinner is ready", device_id=device.id)
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.living"]


async def test_announce_plays_nothing_when_no_targets_remain(
    hass: HomeAssistant,
    sleeps: list[float],
) -> None:
    """Announce makes no service call when every satellite is filtered out."""
    entry = await _setup_entry(
        hass,
        options={CONF_EXCLUDED_SATELLITES: ["assist_satellite.kitchen"]},
    )
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry, "tell everyone dinner is ready")

    result = await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert calls == []


async def test_announce_dinner_bell_plays_bell_then_clean_clip(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A configured dinner bell plays first, then the clean clip."""
    entry = await _setup_entry(hass, options={CONF_DINNER_BELL_MEDIA_ID: "media-source://bell.mp3"})
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    clip = _add_clip(hass, entry, "announce lunch is ready")

    result = await triggers_converse(hass, "announce lunch is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 2
    assert calls[0].data["media_id"] == "media-source://bell.mp3"
    assert calls[1].data["media_id"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{clip.id}.wav")
    for call in calls:
        assert call.data["entity_id"] == ["assist_satellite.kitchen"]
        assert call.data["preannounce"] is False
    assert [delay for delay in sleeps if delay] == [1.5, 2.0]


async def test_announce_without_matching_clip_is_sorry(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """An announcement with no stored recording gets the sorry reply."""
    await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")

    result = await triggers_converse(hass, "tell everyone dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Sorry, I didn't get a recording of that."
    assert calls == []


async def test_repeat_plays_latest_announcement_on_asking_satellite(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Repeat plays the newest announcement only on the asking satellite."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    announce = _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "turn on the kitchen light")

    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{announce.id}_fx.wav"
    )
    assert [delay for delay in sleeps if delay] == [1.5]


async def test_repeat_on_satellite_without_announce_feature_plays_nothing(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Repeat does not fall back to other satellites when the asker cannot announce."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen", announce=False)
    _add_satellite(hass, "assist_satellite.living")
    _add_clip(hass, entry, "tell everyone dinner is ready")

    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert calls == []


async def test_repeat_non_food_plays_fx_url(hass: HomeAssistant, sleeps: list[float]) -> None:
    """Repeating a non-food announcement plays its announcement-chime URL."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    announce = _add_clip(hass, entry, "tell everyone the meeting starts now")

    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(calls) == 1
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{announce.id}_fx.wav"
    )
    assert [delay for delay in sleeps if delay] == [1.5]


async def test_repeat_on_excluded_quiet_satellite_still_plays_there(
    hass: HomeAssistant,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeat ignores satellite targeting and quiet-hour options."""
    entry = await _setup_entry(
        hass,
        options={
            CONF_PLAY_ON_ASKING_SATELLITE: False,
            CONF_EXCLUDED_SATELLITES: ["assist_satellite.kitchen"],
            CONF_QUIET_SATELLITES: ["assist_satellite.kitchen"],
            CONF_QUIET_START: "21:00:00",
            CONF_QUIET_END: "07:00:00",
        },
    )
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _freeze_now(monkeypatch, datetime(2026, 1, 1, 23, 0, 0))

    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]


async def test_repeat_uses_device_registry_when_satellite_id_missing(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A device id maps to that device's assist_satellite entity."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry, "tell everyone dinner is ready")

    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "porch-device")},
    )
    porch = er.async_get(hass).async_get_or_create(
        "assist_satellite",
        "test",
        "porch-unique-id",
        suggested_object_id="porch",
        device_id=device.id,
    )
    _add_satellite(hass, porch.entity_id)

    result = await triggers_converse(hass, "what did they say", device_id=device.id)
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [porch.entity_id]


async def test_repeat_without_announcement_says_nothing_to_repeat(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Repeat without a stored announcement gets the nothing-to-repeat reply."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_clip(hass, entry, "turn on the kitchen light")

    result = await triggers_converse(hass, "say that again")
    await hass.async_block_till_done()

    assert _speech(result) == "There's nothing to repeat."
    assert calls == []


async def test_normal_sentence_is_not_handled_by_our_triggers(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A normal sentence does not hit the announce or repeat callbacks."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry, "tell everyone dinner is ready")

    result = await triggers_converse(hass, "turn on the kitchen light")
    await hass.async_block_till_done()

    assert _speech(result) not in {
        "Telling everyone.",
        "Sorry, I didn't get a recording of that.",
        "There's nothing to repeat.",
    }
    assert calls == []


@pytest.mark.parametrize(
    "text",
    [
        "broadcast that dinner is ready",
        "tell everybody that we're leaving",
        "make an announcement the car is here",
    ],
)
async def test_expanded_announce_phrases_play_clip(
    hass: HomeAssistant, sleeps: list[float], text: str
) -> None:
    """The extra announce sentences trigger playback through conversation."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    clip = _add_clip(hass, entry, text)

    result = await triggers_converse(hass, text)
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav"
    )


@pytest.mark.parametrize(
    "text",
    [
        "can you repeat that",
        "play the announcement again",
    ],
)
async def test_expanded_repeat_phrases_play_latest_announcement(
    hass: HomeAssistant, sleeps: list[float], text: str
) -> None:
    """The extra repeat sentences repeat the latest announcement."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    announce = _add_clip(hass, entry, "tell everyone dinner is ready")

    result = await triggers_converse(hass, text, satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{announce.id}_fx.wav"
    )


async def test_announce_without_url_logs_warning_and_skips_playback(
    hass: HomeAssistant,
    sleeps: list[float],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a usable URL, playback is skipped and a clear warning is logged."""
    entry = await _setup_entry(hass)

    def _no_url(*_args, **_kwargs):
        raise NoURLAvailableError

    monkeypatch.setattr(http, "get_url", _no_url)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry, "tell everyone dinner is ready")

    with caplog.at_level(logging.WARNING):
        result = await triggers_converse(hass, "tell everyone dinner is ready")
        await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert calls == []
    assert (
        "Set an internal URL under Settings > System > Network so satellites can fetch clips"
        in caplog.text
    )


async def test_triggers_unregister_when_last_entry_unloads(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Triggers stay registered until the last config entry unloads."""
    entry1 = await _setup_entry(hass, stt_entity="stt.missing_1")
    entry2 = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.missing_2"},
        unique_id="stt.missing_2",
        title="Missing 2 (Tell Everyone)",
    )
    entry2.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry2.entry_id)
    await hass.async_block_till_done()

    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry1, "tell everyone dinner is ready")

    assert await hass.config_entries.async_unload(entry1.entry_id)
    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()
    assert _speech(result) == ""
    assert len(calls) == 1

    calls.clear()
    assert await hass.config_entries.async_unload(entry2.entry_id)
    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()
    assert _speech(result) != ""
    assert _speech(result) != "There's nothing to repeat."
    assert calls == []


async def test_bare_tell_everyone_asks_for_the_announcement(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A bare announce prefix asks the satellite for the follow-up."""
    await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "tell everyone dinner is ready"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    assert store.has_pending_announce() is False

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert store.has_pending_announce() is False
    assert announces == []
    assert len(questions) == 1
    assert questions[0].data["entity_id"] == "assist_satellite.kitchen"
    assert questions[0].data["question"] == "What's the announcement?"
    assert questions[0].data["preannounce"] is False
    assert [delay for delay in sleeps if delay] == []


async def test_bare_announce_without_start_conversation_feature_returns_hint(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A satellite without START_CONVERSATION gets the usage hint."""
    await _setup_entry(hass)
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(hass, "assist_satellite.kitchen", features=ANNOUNCE_FEATURE)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == "Say tell everyone, then your message."
    assert store.has_pending_announce() is False
    assert questions == []


async def test_bare_announce_without_asking_satellite_returns_hint(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Typed input with no asking satellite gets the usage hint, not another one."""
    await _setup_entry(hass)
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    result = await triggers_converse(hass, "tell everyone")
    await hass.async_block_till_done()

    assert _speech(result) == "Say tell everyone, then your message."
    assert store.has_pending_announce() is False
    assert questions == []


async def test_bare_announce_waits_until_satellite_is_idle(
    hass: HomeAssistant,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ask_question call waits for a busy satellite to become idle."""
    await _setup_entry(hass)
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    hass.states.async_set(
        "assist_satellite.kitchen",
        "responding",
        {"supported_features": ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE},
    )
    calls_before_idle: list[int] = []

    async def _sleep(delay: float) -> None:
        sleeps.append(delay)
        if delay:
            calls_before_idle.append(len(questions))
            hass.states.async_set(
                "assist_satellite.kitchen",
                "idle",
                {"supported_features": ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE},
            )

    monkeypatch.setattr(triggers.asyncio, "sleep", _sleep)

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert calls_before_idle == [0]
    assert [delay for delay in sleeps if delay] == [0.1]
    assert len(questions) == 1
    assert questions[0].data["entity_id"] == "assist_satellite.kitchen"
    assert questions[0].data["question"] == "What's the announcement?"
    assert questions[0].data["preannounce"] is False


async def test_bare_announce_asks_question_after_idle_timeout(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A satellite that never turns idle is called anyway after five seconds."""
    await _setup_entry(hass)
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    hass.states.async_set(
        "assist_satellite.kitchen",
        "responding",
        {"supported_features": ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE},
    )

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert [delay for delay in sleeps if delay] == [0.1] * 50
    assert len(questions) == 1
    assert questions[0].data["entity_id"] == "assist_satellite.kitchen"
    assert questions[0].data["question"] == "What's the announcement?"
    assert questions[0].data["preannounce"] is False


async def test_bare_announce_uses_device_registry_when_satellite_id_missing(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A device id resolves the asking satellite without falling back."""
    entry = await _setup_entry(hass)
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "porch-device")},
    )
    porch = er.async_get(hass).async_get_or_create(
        "assist_satellite",
        "test",
        "porch-unique-id",
        suggested_object_id="porch",
        device_id=device.id,
    )
    _add_satellite(
        hass,
        porch.entity_id,
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    result = await triggers_converse(hass, "tell everyone", device_id=device.id)
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert store.has_pending_announce() is False
    assert len(questions) == 1
    assert questions[0].data["entity_id"] == porch.entity_id
    assert questions[0].data["question"] == "What's the announcement?"
    assert questions[0].data["preannounce"] is False


async def test_bare_announce_plays_matching_clip_after_ask_question(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A matching clip from the ask_question answer plays on every announce satellite."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "tell everyone dinner is ready"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_satellite(hass, "assist_satellite.living", features=ANNOUNCE_FEATURE)
    _add_satellite(
        hass,
        "assist_satellite.porch",
        features=START_CONVERSATION_FEATURE,
    )
    clip = _add_clip(hass, entry, "tell everyone dinner is ready")
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(questions) == 1
    assert store.has_pending_announce() is False
    assert len(announces) == 1
    assert set(announces[0].data["entity_id"]) == {
        "assist_satellite.kitchen",
        "assist_satellite.living",
    }
    assert announces[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav"
    )
    assert announces[0].data["preannounce"] is False
    assert [delay for delay in sleeps if delay] == []


async def test_bare_announce_applies_satellite_and_quiet_filters(
    hass: HomeAssistant,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The two-step announce path applies excluded, quiet and asking-satellite filters."""
    entry = await _setup_entry(
        hass,
        options={
            CONF_PLAY_ON_ASKING_SATELLITE: False,
            CONF_EXCLUDED_SATELLITES: ["assist_satellite.kitchen"],
            CONF_QUIET_SATELLITES: ["assist_satellite.living"],
            CONF_QUIET_START: "21:00:00",
            CONF_QUIET_END: "07:00:00",
        },
    )
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "tell everyone dinner is ready"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(hass, "assist_satellite.kitchen", features=ANNOUNCE_FEATURE)
    _add_satellite(hass, "assist_satellite.living", features=ANNOUNCE_FEATURE)
    _add_satellite(
        hass,
        "assist_satellite.bedroom",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_satellite(hass, "assist_satellite.porch", features=ANNOUNCE_FEATURE)
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _freeze_now(monkeypatch, datetime(2026, 1, 1, 23, 0, 0))

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.bedroom")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(questions) == 1
    assert len(announces) == 1
    assert announces[0].data["entity_id"] == ["assist_satellite.porch"]


async def test_bare_announce_never_mind_plays_nothing(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A cancel phrase from ask_question plays nothing."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "never mind"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "never mind")
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(questions) == 1
    assert announces == []
    assert store.has_pending_announce() is False


async def test_bare_announce_without_matching_clip_plays_nothing(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """An ask_question answer with no matching clip plays nothing."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "tell everyone the bus is late"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(questions) == 1
    assert announces == []
    assert store.has_pending_announce() is False


async def test_bare_announce_ask_question_failure_plays_nothing_and_clears_pending(
    hass: HomeAssistant,
    sleeps: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failed ask_question call plays nothing and clears the pending window."""
    await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    question_calls: list[Any] = []

    async def _fail_ask_question(call):
        question_calls.append(call)
        assert store.has_pending_announce() is True
        raise HomeAssistantError("No answer from question")

    hass.services.async_register(
        "assist_satellite",
        "ask_question",
        _fail_ask_question,
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )

    with caplog.at_level(logging.DEBUG):
        result = await triggers_converse(
            hass, "tell everyone", satellite_id="assist_satellite.kitchen"
        )
        await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(question_calls) == 1
    assert announces == []
    assert store.has_pending_announce() is False
    assert "No answer from question on assist_satellite.kitchen" in caplog.text


async def test_bare_announce_logs_warning_when_ask_question_fails(
    hass: HomeAssistant,
    sleeps: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unexpected ask_question failure logs a warning instead of raising."""
    await _setup_entry(hass)
    async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        supports_response=SupportsResponse.ONLY,
        raise_exception=RuntimeError("boom"),
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    with caplog.at_level(logging.WARNING):
        result = await triggers_converse(
            hass, "tell everyone", satellite_id="assist_satellite.kitchen"
        )
        await hass.async_block_till_done()

    assert _speech(result) == ""
    assert store.has_pending_announce() is False
    assert "Could not ask question on assist_satellite.kitchen" in caplog.text


@pytest.mark.parametrize(
    "text", ["announce to everyone", "broadcast to everyone", "tell everyone that"]
)
async def test_bare_phrase_that_fits_announce_template_still_asks(
    hass: HomeAssistant, sleeps: list[float], text: str
) -> None:
    """Bare phrases that also fit "<stem> {message}" ask instead of failing."""
    await _setup_entry(hass)
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    result = await triggers_converse(hass, text, satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert store.has_pending_announce() is False
    assert len(questions) == 1
    assert questions[0].data["entity_id"] == "assist_satellite.kitchen"
    assert questions[0].data["question"] == "What's the announcement?"
    assert questions[0].data["preannounce"] is False


async def test_room_announce_plays_only_in_requested_room(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A room announcement plays only in that room and does not run house-wide."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    kitchen = area_registry.async_create("Kitchen")
    living = area_registry.async_create("Living Room")
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    _add_registered_satellite(hass, entity_registry, unique_id="living", area_id=living.id)
    clip = _add_clip(hass, entry, "announce to the kitchen dinner is ready")
    await hass.async_block_till_done()

    result = await triggers_converse(hass, "announce to the kitchen dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling the Kitchen."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [kitchen_satellite]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav"
    )
    assert [delay for delay in sleeps if delay] == [1.5]


async def test_room_announce_via_alias_replies_with_area_name(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """An area alias triggers the room announcement and the reply uses the area name."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    kitchen = area_registry.async_create("Kitchen", aliases={"Cocina"})
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    _add_clip(hass, entry, "tell cocina dinner is ready")
    await hass.async_block_till_done()

    result = await triggers_converse(hass, "tell cocina dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling the Kitchen."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [kitchen_satellite]


async def test_room_announce_targets_satellite_through_device_area(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A satellite assigned to the area through its device is targeted."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    kitchen = area_registry.async_create("Kitchen")
    device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "kitchen-device")},
    )
    device_registry.async_update_device(device.id, area_id=kitchen.id)
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", device_id=device.id
    )
    _add_clip(hass, entry, "tell kitchen dinner is ready")
    await hass.async_block_till_done()

    result = await triggers_converse(hass, "tell kitchen dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling the Kitchen."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [kitchen_satellite]


async def test_room_announce_without_satellite_replies_no_speaker(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """An area with no satellite replies that there is no speaker and plays nothing."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    area_registry.async_create("Kitchen")
    living = area_registry.async_create("Living Room")
    _add_registered_satellite(hass, entity_registry, unique_id="living", area_id=living.id)
    _add_clip(hass, entry, "announce to the kitchen dinner is ready")
    await hass.async_block_till_done()

    result = await triggers_converse(hass, "announce to the kitchen dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "There's no speaker in the Kitchen."
    assert calls == []


async def test_room_announce_ignores_excluded_and_quiet_options(
    hass: HomeAssistant,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Excluded, quiet and asking-satellite filters do not apply to room announcements."""
    entry = await _setup_entry(
        hass,
        options={
            CONF_PLAY_ON_ASKING_SATELLITE: False,
            CONF_EXCLUDED_SATELLITES: ["assist_satellite.kitchen"],
            CONF_QUIET_SATELLITES: ["assist_satellite.kitchen"],
            CONF_QUIET_START: "21:00:00",
            CONF_QUIET_END: "07:00:00",
        },
    )
    calls = async_mock_service(hass, "assist_satellite", "announce")
    kitchen = area_registry.async_create("Kitchen")
    living = area_registry.async_create("Living Room")
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    _add_registered_satellite(hass, entity_registry, unique_id="living", area_id=living.id)
    _add_clip(hass, entry, "tell kitchen dinner is ready")
    _freeze_now(monkeypatch, datetime(2026, 1, 1, 23, 0, 0))
    await hass.async_block_till_done()

    result = await triggers_converse(
        hass, "tell kitchen dinner is ready", satellite_id=kitchen_satellite
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Telling the Kitchen."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [kitchen_satellite]


async def test_bare_room_announce_asks_and_plays_answer_only_in_room(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A bare room phrase asks for the message and plays the answer only in that room."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "tell kitchen dinner is ready"},
        supports_response=SupportsResponse.ONLY,
    )
    kitchen = area_registry.async_create("Kitchen")
    living = area_registry.async_create("Living Room")
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    _add_registered_satellite(hass, entity_registry, unique_id="living", area_id=living.id)
    clip = _add_clip(hass, entry, "tell kitchen dinner is ready")
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    await hass.async_block_till_done()

    result = await triggers_converse(
        hass, "announce to the kitchen", satellite_id=kitchen_satellite
    )
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert store.has_pending_announce() is False
    assert len(questions) == 1
    assert questions[0].data["entity_id"] == kitchen_satellite
    assert questions[0].data["question"] == "What's the announcement?"
    assert len(announces) == 1
    assert announces[0].data["entity_id"] == [kitchen_satellite]
    assert announces[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{clip.id}_fx.wav"
    )


@pytest.mark.parametrize(
    "text", ["announce to the kitchen that", "tell the kitchen that", "broadcast to kitchen"]
)
async def test_bare_room_phrase_with_that_always_asks(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
    text: str,
) -> None:
    """Bare room phrases that also fit "<room> [that] {message}" ask instead of failing."""
    await _setup_entry(hass)
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "never mind"},
        supports_response=SupportsResponse.ONLY,
    )
    kitchen = area_registry.async_create("Kitchen")
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    await hass.async_block_till_done()

    result = await triggers_converse(hass, text, satellite_id=kitchen_satellite)
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(questions) == 1


async def test_new_and_renamed_areas_register_room_triggers_without_reload(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Areas created or renamed after setup get working room triggers."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    kitchen = area_registry.async_create("Kitchen")
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    _add_clip(hass, entry, "announce to the kitchen dinner is ready")
    await hass.async_block_till_done()

    result = await triggers_converse(hass, "announce to the kitchen dinner is ready")
    await hass.async_block_till_done()
    assert _speech(result) == "Telling the Kitchen."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [kitchen_satellite]

    calls.clear()
    area_registry.async_update(kitchen.id, name="Den")
    await hass.async_block_till_done()
    _add_clip(hass, entry, "announce to the den dinner is ready")

    result = await triggers_converse(hass, "announce to the den dinner is ready")
    await hass.async_block_till_done()
    assert _speech(result) == "Telling the Den."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [kitchen_satellite]


async def test_house_wide_announce_still_plays_everywhere_with_rooms(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A house-wide announcement still plays on every announce-capable satellite."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    kitchen = area_registry.async_create("Kitchen")
    living = area_registry.async_create("Living Room")
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    living_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="living", area_id=living.id
    )
    _add_clip(hass, entry, "announce dinner is ready")
    await hass.async_block_till_done()

    result = await triggers_converse(hass, "announce dinner is ready")
    await hass.async_block_till_done()

    assert _speech(result) == "Telling everyone."
    assert len(calls) == 1
    assert set(calls[0].data["entity_id"]) == {kitchen_satellite, living_satellite}


async def test_reply_plays_only_on_announcing_satellite(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A reply plays only on the satellite that sent the announcement."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    _add_clip(hass, entry, "tell everyone dinner is ready")
    reply_clip = _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    announce_result = await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    assert _speech(announce_result) == "Telling everyone."
    assert len(calls) == 1
    assert set(calls[0].data["entity_id"]) == {
        "assist_satellite.kitchen",
        "assist_satellite.living",
    }
    calls.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.living"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Sending your reply."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{reply_clip.id}_fx.wav"
    )


async def test_reply_back_and_forth_targets_the_other_satellite(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A satellite replies to a reply, targeting the previous sender."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)
    second_reply = _add_clip(hass, entry, "reply see you soon", is_reply=True)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    calls.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.living"
    )
    await hass.async_block_till_done()
    assert _speech(result) == "Sending your reply."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.kitchen"]
    calls.clear()

    result = await triggers_converse(
        hass, "reply see you soon", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Sending your reply."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.living"]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{second_reply.id}_fx.wav"
    )


async def test_reply_to_own_announcement_has_no_target(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Replying to your own announcement does not target yourself."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    calls.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "There's no announcement to reply to."
    assert calls == []


async def test_typed_reply_has_no_target(hass: HomeAssistant, sleeps: list[float]) -> None:
    """Typed input with no asking satellite cannot target anyone."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    calls.clear()

    result = await triggers_converse(hass, "reply I'll be right down")
    await hass.async_block_till_done()

    assert _speech(result) == "There's no announcement to reply to."
    assert calls == []


async def test_reply_after_announcement_expires_has_no_target(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """An expired announcement no longer gives a reply target."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    announcement = _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    calls.clear()
    announcement.expires = 0.0

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.living"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "There's no announcement to reply to."
    assert calls == []


async def test_reply_without_matching_recording_is_sorry(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A reply with no stored recording gets the sorry reply."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    _add_clip(hass, entry, "tell everyone dinner is ready")

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    calls.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.living"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Sorry, I didn't get a recording of that."
    assert calls == []


async def test_reply_to_satellite_that_cannot_announce_has_no_target(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A sender that cannot announce is not a valid reply target."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(
        hass,
        "assist_satellite.living",
        features=START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.living"
    )
    await hass.async_block_till_done()
    calls.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "There's no announcement to reply to."
    assert calls == []


@pytest.mark.parametrize("text", ["reply", "reply with"])
async def test_bare_reply_asks_and_plays_answer_on_sender(
    hass: HomeAssistant, sleeps: list[float], text: str
) -> None:
    """Bare reply phrases ask for the reply and play it only on the sender."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "reply I'll be right down"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_satellite(
        hass,
        "assist_satellite.living",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")
    reply_clip = _add_clip(hass, entry, "reply I'll be right down", is_reply=True)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    announces.clear()

    result = await triggers_converse(hass, text, satellite_id="assist_satellite.living")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert store.has_pending_announce() is False
    assert len(questions) == 1
    assert questions[0].data["entity_id"] == "assist_satellite.living"
    assert questions[0].data["question"] == "What's your reply?"
    assert questions[0].data["preannounce"] is False
    assert len(announces) == 1
    assert announces[0].data["entity_id"] == ["assist_satellite.kitchen"]
    assert announces[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{reply_clip.id}_fx.wav"
    )


async def test_bare_reply_answer_can_be_replied_to(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A reply answered through the question path is recorded as sent."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "reply I'll be right down"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_satellite(
        hass,
        "assist_satellite.living",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)
    second_reply = _add_clip(hass, entry, "reply see you soon", is_reply=True)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    announces.clear()

    await triggers_converse(hass, "reply", satellite_id="assist_satellite.living")
    await hass.async_block_till_done()
    assert len(announces) == 1
    assert announces[0].data["entity_id"] == ["assist_satellite.kitchen"]
    announces.clear()

    result = await triggers_converse(
        hass, "reply see you soon", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Sending your reply."
    assert len(announces) == 1
    assert announces[0].data["entity_id"] == ["assist_satellite.living"]
    assert announces[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{second_reply.id}_fx.wav"
    )


async def test_bare_reply_without_start_conversation_returns_hint(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A satellite without START_CONVERSATION gets the usage hint."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    _add_clip(hass, entry, "tell everyone dinner is ready")

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    announces.clear()

    result = await triggers_converse(hass, "reply", satellite_id="assist_satellite.living")
    await hass.async_block_till_done()

    assert _speech(result) == "Say tell everyone, then your message."
    assert questions == []
    assert announces == []


async def test_bare_reply_without_target_returns_no_target_without_asking(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A bare reply with no announcement sender does not ask a question."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": ""},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    announces.clear()

    result = await triggers_converse(hass, "reply", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == "There's no announcement to reply to."
    assert questions == []
    assert store.has_pending_announce() is False
    assert announces == []


async def test_bare_reply_never_mind_plays_nothing(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A cancel phrase from the reply question plays nothing."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "never mind"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(
        hass,
        "assist_satellite.kitchen",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_satellite(
        hass,
        "assist_satellite.living",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "never mind")
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    announces.clear()

    result = await triggers_converse(hass, "reply", satellite_id="assist_satellite.living")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(questions) == 1
    assert questions[0].data["question"] == "What's your reply?"
    assert announces == []
    assert store.has_pending_announce() is False


async def test_repeat_after_reply_plays_latest_announcement(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """Repeat still plays the latest announcement after a reply was sent."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(hass, "assist_satellite.living")
    announcement = _add_clip(hass, entry, "tell everyone dinner is ready")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    await triggers_converse(
        hass, "tell everyone dinner is ready", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()
    calls.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.living"
    )
    await hass.async_block_till_done()
    assert _speech(result) == "Sending your reply."
    calls.clear()

    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.living")
    await hass.async_block_till_done()

    assert _speech(result) == ""
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == ["assist_satellite.living"]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{announcement.id}_fx.wav"
    )


async def test_repeat_ignores_reply_clips(hass: HomeAssistant, sleeps: list[float]) -> None:
    """A reply clip is not an announcement and cannot be repeated as one."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    result = await triggers_converse(hass, "repeat", satellite_id="assist_satellite.kitchen")
    await hass.async_block_till_done()

    assert _speech(result) == "There's nothing to repeat."
    assert calls == []


async def test_room_announcement_records_sender_for_reply(
    hass: HomeAssistant,
    sleeps: list[float],
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A reply to a room announcement targets the satellite that announced it."""
    entry = await _setup_entry(hass)
    calls = async_mock_service(hass, "assist_satellite", "announce")
    kitchen = area_registry.async_create("Kitchen")
    living = area_registry.async_create("Living Room")
    kitchen_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="kitchen", area_id=kitchen.id
    )
    living_satellite = _add_registered_satellite(
        hass, entity_registry, unique_id="living", area_id=living.id
    )
    _add_clip(hass, entry, "announce to the kitchen dinner is ready")
    reply_clip = _add_clip(hass, entry, "reply I'll be right down", is_reply=True)
    await hass.async_block_till_done()

    result = await triggers_converse(
        hass, "announce to the kitchen dinner is ready", satellite_id=living_satellite
    )
    await hass.async_block_till_done()
    assert _speech(result) == "Telling the Kitchen."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [kitchen_satellite]
    calls.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id=kitchen_satellite
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Sending your reply."
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == [living_satellite]
    assert calls[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{reply_clip.id}_fx.wav"
    )


async def test_bare_announcement_records_sender_for_reply(
    hass: HomeAssistant, sleeps: list[float]
) -> None:
    """A reply to a two-step announcement targets the satellite that announced it."""
    entry = await _setup_entry(hass)
    announces = async_mock_service(hass, "assist_satellite", "announce")
    questions = async_mock_service(
        hass,
        "assist_satellite",
        "ask_question",
        response={"id": None, "sentence": "tell everyone dinner is ready"},
        supports_response=SupportsResponse.ONLY,
    )
    _add_satellite(hass, "assist_satellite.kitchen")
    _add_satellite(
        hass,
        "assist_satellite.living",
        features=ANNOUNCE_FEATURE | START_CONVERSATION_FEATURE,
    )
    _add_clip(hass, entry, "tell everyone dinner is ready")
    reply_clip = _add_clip(hass, entry, "reply I'll be right down", is_reply=True)

    result = await triggers_converse(hass, "tell everyone", satellite_id="assist_satellite.living")
    await hass.async_block_till_done()
    assert _speech(result) == ""
    assert len(questions) == 1
    assert questions[0].data["question"] == "What's the announcement?"
    assert len(announces) == 1
    assert set(announces[0].data["entity_id"]) == {
        "assist_satellite.kitchen",
        "assist_satellite.living",
    }
    announces.clear()

    result = await triggers_converse(
        hass, "reply I'll be right down", satellite_id="assist_satellite.kitchen"
    )
    await hass.async_block_till_done()

    assert _speech(result) == "Sending your reply."
    assert len(announces) == 1
    assert announces[0].data["entity_id"] == ["assist_satellite.living"]
    assert announces[0].data["media_id"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{reply_clip.id}_fx.wav"
    )


async def triggers_converse(
    hass: HomeAssistant,
    text: str,
    *,
    satellite_id: str | None = None,
    device_id: str | None = None,
):
    """Run text through the real conversation component."""
    from homeassistant.components.conversation import async_converse

    return await async_converse(
        hass,
        text,
        None,
        Context(),
        language="en",
        satellite_id=satellite_id,
        device_id=device_id,
    )
