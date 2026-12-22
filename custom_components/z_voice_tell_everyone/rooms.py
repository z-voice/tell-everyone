"""Room announcement recognition helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

ROOM_VERBS: tuple[str, ...] = ("announce to", "broadcast to", "tell")

_HASSIL_TEMPLATE_CHARS = "[]{}()<>|"
_SKIPPED_ROOM_NAMES = frozenset({"everyone", "everybody"})
_SEPARATOR_CLASS = r"[\s,;:.!?]"


@dataclass(frozen=True)
class RoomName:
    """A spoken room name for an area."""

    area_id: str
    name: str


def _phrase_pattern(phrase: str) -> str:
    """Return a case-insensitive phrase pattern with flexible whitespace."""
    return r"\s+".join(re.escape(word) for word in phrase.split())


def _verbs_pattern() -> str:
    """Return the alternation of room verb phrases, longest first."""
    return "|".join(_phrase_pattern(verb) for verb in sorted(ROOM_VERBS, key=len, reverse=True))


def _names_pattern(names: list[RoomName]) -> str:
    """Return the alternation of spoken room names, longest first."""
    ordered: list[RoomName] = sorted(names, key=lambda room: len(room.name), reverse=True)
    return "|".join(_phrase_pattern(room.name) for room in ordered)


def _valid_spoken_name(name: str) -> str | None:
    """Return the trimmed spoken name, or None when it cannot be used."""
    stripped = name.strip()
    if not stripped:
        return None
    if any(char in _HASSIL_TEMPLATE_CHARS for char in stripped):
        return None
    if stripped.casefold() in _SKIPPED_ROOM_NAMES:
        return None
    return stripped


def room_names(hass: HomeAssistant) -> list[RoomName]:
    """Return every usable area name and alias as spoken room names."""
    names: list[RoomName] = []
    registry = ar.async_get(hass)
    for area in registry.async_list_areas():
        spoken_forms: list[str] = [area.name, *sorted(area.aliases)]
        for spoken in spoken_forms:
            valid = _valid_spoken_name(spoken)
            if valid is not None:
                names.append(RoomName(area_id=area.id, name=valid))
    return names


def room_prefix_re(names: list[RoomName]) -> re.Pattern[str] | None:
    """Return a regex matching a room announcement prefix at the start of text."""
    if not names:
        return None
    return re.compile(
        rf"(?i)^\s*,?\s*"
        rf"(?P<prefix>(?:{_verbs_pattern()})\s+(?:the\s+)?"
        rf"(?P<room>{_names_pattern(names)})(?:\s+that)?)"
        rf"(?:{_SEPARATOR_CLASS}+|$)"
    )


def match_room_prefix(text: str, names: list[RoomName]) -> tuple[RoomName, str] | None:
    """Return the matched room name and prefix text for a room announcement."""
    pattern = room_prefix_re(names)
    if pattern is None:
        return None
    match = pattern.match(text)
    if match is None:
        return None
    spoken = match.group("room")
    normalized = " ".join(spoken.split()).casefold()
    room = next(
        (
            candidate
            for candidate in names
            if " ".join(candidate.name.split()).casefold() == normalized
        ),
        None,
    )
    if room is None:
        return None
    prefix: str = match.group("prefix")
    return room, prefix


def is_bare_room_phrase(text: str, names: list[RoomName]) -> bool:
    """Return whether text is only a room announcement prefix."""
    if not names:
        return False
    pattern = re.compile(
        rf"(?i)^\s*(?:{_verbs_pattern()})\s+(?:the\s+)?"
        rf"(?:{_names_pattern(names)})(?:\s+that)?[\s.,;:!?]*$"
    )
    return pattern.search(text) is not None


def room_sentences(names: list[RoomName]) -> list[str]:
    """Return the hassil room announcement templates."""
    return [f"{verb} [the] {room.name} [that] {{message}}" for verb in ROOM_VERBS for room in names]


def room_bare_sentences(names: list[RoomName]) -> list[str]:
    """Return the hassil bare room announcement templates."""
    return [f"{verb} [the] {room.name} [that]" for verb in ROOM_VERBS for room in names]


def area_satellites(hass: HomeAssistant, area_id: str) -> list[str]:
    """Return assist_satellite entity ids assigned to an area."""
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    entity_ids: list[str] = []
    for entry in entity_registry.entities.values():
        if entry.domain != "assist_satellite":
            continue
        if entry.area_id == area_id:
            entity_ids.append(entry.entity_id)
            continue
        if entry.area_id is not None or entry.device_id is None:
            continue
        device = device_registry.async_get(entry.device_id)
        if device is not None and device.area_id == area_id:
            entity_ids.append(entry.entity_id)
    return sorted(entity_ids)
