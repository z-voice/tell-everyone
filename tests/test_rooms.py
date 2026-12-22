"""Tests for room announcement recognition helpers."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone.rooms import (
    ROOM_VERBS,
    RoomName,
    area_satellites,
    is_bare_room_phrase,
    match_room_prefix,
    room_bare_sentences,
    room_names,
    room_prefix_re,
    room_sentences,
)


def test_room_names_collects_area_names_and_aliases(
    hass: HomeAssistant, area_registry: ar.AreaRegistry
) -> None:
    """Area names and aliases become spoken room names."""
    kitchen = area_registry.async_create("Kitchen", aliases={"Cocina", "Küche"})
    living = area_registry.async_create("Living Room")

    names = room_names(hass)

    assert set(names) == {
        RoomName(kitchen.id, "Kitchen"),
        RoomName(kitchen.id, "Cocina"),
        RoomName(kitchen.id, "Küche"),
        RoomName(living.id, "Living Room"),
    }


def test_room_names_skips_unusable_spoken_forms(
    hass: HomeAssistant, area_registry: ar.AreaRegistry
) -> None:
    """Empty, template-syntax, and house-wide spoken forms are skipped."""
    kitchen = area_registry.async_create(
        "Kitchen",
        aliases={
            "",
            "   ",
            "Kitchen [Main]",
            "Kitchen {Main}",
            "Kitchen (Main)",
            "Kitchen <Main>",
            "Kitchen|Main",
            "everyone",
            "Everybody",
        },
    )
    area_registry.async_create("EVERYONE")

    names = room_names(hass)

    assert names == [RoomName(kitchen.id, "Kitchen")]


@pytest.mark.parametrize(
    "text",
    [
        "announce to the kitchen dinner is ready",
        "Tell kitchen, dinner is ready",
        "broadcast to the Living Room that dinner is ready",
        "BROADCAST TO THE LIVING ROOM THAT DINNER IS READY",
        "tell   living   room   dinner is ready",
    ],
)
def test_room_prefix_re_matches_room_announcements(text: str) -> None:
    """Room prefixes match verbs, optional 'the', and multi-word names."""
    names = [
        RoomName("kitchen", "Kitchen"),
        RoomName("living", "Living Room"),
    ]
    pattern = room_prefix_re(names)
    assert pattern is not None
    assert pattern.search(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "announce dinner is ready",
        "tell everyone dinner is ready",
        "broadcast to everybody that dinner is ready",
        "tell kitchenette dinner is ready",
        "turn on the kitchen light",
    ],
)
def test_room_prefix_re_rejects_non_room_phrases(text: str) -> None:
    """Missing verbs, house-wide targets, and partial names are not room prefixes."""
    names = [RoomName("kitchen", "Kitchen")]
    pattern = room_prefix_re(names)
    assert pattern is not None
    assert pattern.search(text) is None


def test_room_prefix_re_is_none_without_names() -> None:
    """No room names means no room prefix regex."""
    assert room_prefix_re([]) is None
    assert match_room_prefix("tell kitchen dinner is ready", []) is None


def test_longest_room_name_wins() -> None:
    """A longer spoken name is preferred over its prefix."""
    names = [
        RoomName("living", "Living"),
        RoomName("living_room", "Living Room"),
    ]
    result = match_room_prefix("tell the Living Room that dinner is ready", names)
    assert result is not None
    room, prefix = result
    assert room == RoomName("living_room", "Living Room")
    assert prefix == "tell the Living Room that"


def test_match_room_prefix_returns_room_and_prefix_text() -> None:
    """The match returns the area name and matched prefix without the separator."""
    names = [RoomName("kitchen", "Kitchen")]

    result = match_room_prefix("Tell kitchen, dinner is ready", names)
    assert result == (RoomName("kitchen", "Kitchen"), "Tell kitchen")

    result = match_room_prefix("announce to the kitchen dinner is ready", names)
    assert result == (RoomName("kitchen", "Kitchen"), "announce to the kitchen")

    result = match_room_prefix("tell KITCHEN that dinner is ready", names)
    assert result == (RoomName("kitchen", "Kitchen"), "tell KITCHEN that")

    assert match_room_prefix("tell everyone dinner is ready", names) is None


@pytest.mark.parametrize(
    "text",
    [
        "tell kitchen",
        "  Tell Kitchen!  ",
        "announce to the kitchen",
        "announce to the kitchen that",
        "broadcast to kitchen that.",
        "tell kitchen?",
    ],
)
def test_bare_room_phrase_detection(text: str) -> None:
    """A room prefix alone, with optional 'that' and punctuation, is bare."""
    names = [RoomName("kitchen", "Kitchen")]
    assert is_bare_room_phrase(text, names) is True


@pytest.mark.parametrize(
    "text",
    [
        "tell kitchen dinner is ready",
        "tell everyone",
        "announce dinner is ready",
        "tell kitchenette",
    ],
)
def test_bare_room_phrase_rejects_messages(text: str) -> None:
    """A room phrase with a message is not bare."""
    names = [RoomName("kitchen", "Kitchen")]
    assert is_bare_room_phrase(text, names) is False


def test_bare_room_phrase_is_false_without_names() -> None:
    """No room names means no bare room phrase."""
    assert is_bare_room_phrase("tell kitchen", []) is False


def test_room_sentences_and_bare_sentences() -> None:
    """Room sentence templates cover every verb and spoken name."""
    names = [
        RoomName("kitchen", "Kitchen"),
        RoomName("living", "Living Room"),
    ]
    expected = [
        f"{verb} [the] {name} [that]" for verb in ROOM_VERBS for name in ("Kitchen", "Living Room")
    ]
    assert room_bare_sentences(names) == expected
    assert room_sentences(names) == [f"{template} {{message}}" for template in expected]


async def test_area_satellites_by_entity_and_device_area(
    hass: HomeAssistant,
    area_registry: ar.AreaRegistry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Satellites are found by their own area or their device's area."""
    kitchen = area_registry.async_create("Kitchen")
    living = area_registry.async_create("Living Room")
    entry = MockConfigEntry(domain="test", data={}, unique_id="test-entry")
    entry.add_to_hass(hass)

    kitchen_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "kitchen-device")},
    )
    device_registry.async_update_device(kitchen_device.id, area_id=kitchen.id)
    living_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "living-device")},
    )
    device_registry.async_update_device(living_device.id, area_id=living.id)

    by_device = entity_registry.async_get_or_create(
        "assist_satellite",
        "test",
        "by-device",
        suggested_object_id="by_device",
        device_id=kitchen_device.id,
    )
    direct = entity_registry.async_get_or_create(
        "assist_satellite",
        "test",
        "direct",
        suggested_object_id="direct",
    )
    entity_registry.async_update_entity(direct.entity_id, area_id=kitchen.id)
    entity_overrides_device = entity_registry.async_get_or_create(
        "assist_satellite",
        "test",
        "overrides-device",
        suggested_object_id="overrides_device",
        device_id=living_device.id,
        original_name="Overrides Device",
    )
    entity_registry.async_update_entity(entity_overrides_device.entity_id, area_id=kitchen.id)
    in_living = entity_registry.async_get_or_create(
        "assist_satellite",
        "test",
        "in-living",
        suggested_object_id="in_living",
        device_id=living_device.id,
    )
    light = entity_registry.async_get_or_create(
        "light",
        "test",
        "kitchen-light",
        suggested_object_id="kitchen_light",
        device_id=kitchen_device.id,
        original_name="Kitchen Light",
    )
    entity_registry.async_update_entity(light.entity_id, area_id=kitchen.id)

    assert area_satellites(hass, kitchen.id) == sorted(
        [
            by_device.entity_id,
            direct.entity_id,
            entity_overrides_device.entity_id,
        ]
    )
    assert area_satellites(hass, living.id) == [in_living.entity_id]
    assert area_satellites(hass, "missing-area") == []
