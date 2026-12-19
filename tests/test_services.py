"""Tests for the get_clips service."""

from __future__ import annotations

from datetime import datetime
from typing import Any, TypedDict

import probatio
import pytest
from homeassistant.core import Context, HomeAssistant, ServiceResponse
from homeassistant.exceptions import Unauthorized
from homeassistant.util.json import JsonObjectType, JsonValueType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.z_voice_tell_everyone import clips as clips_module
from custom_components.z_voice_tell_everyone.clips import ClipStore
from custom_components.z_voice_tell_everyone.const import CONF_STT_ENTITY_ID, DOMAIN

BASE_URL = "http://192.168.1.10:8123"


class ClipResponse(TypedDict):
    """Typed shape of one clip in a get_clips response."""

    id: str
    text: str
    is_announce: bool
    has_food: bool
    age_seconds: int
    created: str
    url: str | None
    fx_url: str | None
    raw_url: str | None


class GetClipsResponse(TypedDict):
    """Typed shape of the get_clips service response."""

    clips: list[ClipResponse]


def _require_str(item: JsonObjectType, key: str) -> str:
    """Return a string field from a response item."""
    value = item[key]
    assert isinstance(value, str)
    return value


def _require_bool(item: JsonObjectType, key: str) -> bool:
    """Return a boolean field from a response item."""
    value = item[key]
    assert isinstance(value, bool)
    return value


def _require_int(item: JsonObjectType, key: str) -> int:
    """Return an integer field from a response item."""
    value = item[key]
    assert isinstance(value, int)
    return value


def _optional_str(item: JsonObjectType, key: str) -> str | None:
    """Return an optional string field from a response item."""
    value = item[key]
    assert value is None or isinstance(value, str)
    return value


def _clip(item: JsonValueType) -> ClipResponse:
    """Narrow one JSON clip item to its response type."""
    assert isinstance(item, dict)
    return {
        "id": _require_str(item, "id"),
        "text": _require_str(item, "text"),
        "is_announce": _require_bool(item, "is_announce"),
        "has_food": _require_bool(item, "has_food"),
        "age_seconds": _require_int(item, "age_seconds"),
        "created": _require_str(item, "created"),
        "url": _optional_str(item, "url"),
        "fx_url": _optional_str(item, "fx_url"),
        "raw_url": _optional_str(item, "raw_url"),
    }


def _clips_response(result: ServiceResponse) -> GetClipsResponse:
    """Narrow a get_clips service response to its typed shape."""
    assert result is not None
    clips = result.get("clips")
    assert isinstance(clips, list)
    return {"clips": [_clip(item) for item in clips]}


async def _setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Set up the integration from one config entry."""
    hass.config.internal_url = BASE_URL
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_STT_ENTITY_ID: "stt.missing"},
        unique_id="stt.missing",
        title="Missing (Tell Everyone)",
        options={},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_get_clips_returns_newest_first_with_urls(hass: HomeAssistant, monkeypatch) -> None:
    """The service returns the documented clip shape, newest first."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)

    now = [1000.0]
    monkeypatch.setattr(clips_module.time, "monotonic", lambda: now[0])

    older = store.add(
        entry_id=entry.entry_id,
        text="hello world",
        pcm=b"\x01\x02",
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=300,
    )
    now[0] += 5
    newer = store.add(
        entry_id=entry.entry_id,
        text="tell everyone dinner is ready",
        pcm=b"\x03\x04\x05\x06",
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=300,
    )
    now[0] += 3

    result = await hass.services.async_call(
        DOMAIN,
        "get_clips",
        {},
        blocking=True,
        return_response=True,
    )

    items = _clips_response(result)["clips"]
    assert [item["id"] for item in items] == [newer.id, older.id]
    expected_keys = {
        "id",
        "text",
        "is_announce",
        "has_food",
        "age_seconds",
        "created",
        "url",
        "fx_url",
        "raw_url",
    }
    for item in items:
        assert set(item) == expected_keys
        assert isinstance(item["age_seconds"], int)
        assert datetime.fromisoformat(item["created"]).tzinfo is not None

    newest_item, oldest_item = items
    assert newest_item["text"] == "tell everyone dinner is ready"
    assert newest_item["is_announce"] is True
    assert newest_item["has_food"] is True
    assert newest_item["age_seconds"] == 3
    assert newest_item["url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{newer.id}.wav")
    assert newest_item["fx_url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{newer.id}_fx.wav")
    assert newest_item["raw_url"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{newer.id}_raw.wav"
    )
    assert newest_item["created"] == newer.created_utc.isoformat()

    assert oldest_item["text"] == "hello world"
    assert oldest_item["is_announce"] is False
    assert oldest_item["has_food"] is False
    assert oldest_item["age_seconds"] == 8
    assert oldest_item["url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{older.id}.wav")
    assert oldest_item["fx_url"] == (f"{BASE_URL}/api/z_voice_tell_everyone/clip/{older.id}_fx.wav")
    assert oldest_item["raw_url"] == (
        f"{BASE_URL}/api/z_voice_tell_everyone/clip/{older.id}_raw.wav"
    )


async def test_get_clips_empty_store_returns_empty_list(hass: HomeAssistant) -> None:
    """With no clips, the service returns an empty list."""
    await _setup_entry(hass)

    result = await hass.services.async_call(
        DOMAIN,
        "get_clips",
        {},
        blocking=True,
        return_response=True,
    )

    assert result == {"clips": []}


async def test_get_clips_works_for_admin_user(hass: HomeAssistant, hass_admin_user) -> None:
    """An admin user can call get_clips."""
    await _setup_entry(hass)

    result = await hass.services.async_call(
        DOMAIN,
        "get_clips",
        {},
        blocking=True,
        return_response=True,
        context=Context(user_id=hass_admin_user.id),
    )

    assert result == {"clips": []}


async def test_get_clips_raises_unauthorized_for_non_admin_user(
    hass: HomeAssistant, hass_read_only_user
) -> None:
    """A non-admin user is not allowed to call get_clips."""
    await _setup_entry(hass)

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "get_clips",
            {},
            blocking=True,
            return_response=True,
            context=Context(user_id=hass_read_only_user.id),
        )


async def _call_get_clips(hass: HomeAssistant, data: dict[str, Any]) -> GetClipsResponse:
    """Call get_clips and return its response."""
    result = await hass.services.async_call(
        DOMAIN,
        "get_clips",
        data,
        blocking=True,
        return_response=True,
    )
    return _clips_response(result)


def _add_clips(
    store: ClipStore,
    entry_id: str,
    texts: list[str],
    monkeypatch,
) -> list:
    """Add clips with increasing timestamps and return them oldest first."""
    now = [1000.0]
    monkeypatch.setattr(clips_module.time, "monotonic", lambda: now[0])
    added = []
    for text in texts:
        added.append(
            store.add(
                entry_id=entry_id,
                text=text,
                pcm=b"\x01\x02",
                rate=16000,
                width=2,
                channels=1,
                ttl_seconds=300,
            )
        )
        now[0] += 1
    return added


async def test_get_clips_search_one_word(hass: HomeAssistant, monkeypatch) -> None:
    """Search matches clips containing the word."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    older, dinner, newer = _add_clips(
        store,
        entry.entry_id,
        ["hello world", "dinner is ready", "tell everyone dinner is ready"],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {"search": "dinner"})

    assert [item["id"] for item in result["clips"]] == [newer.id, dinner.id]
    assert older.id not in [item["id"] for item in result["clips"]]


async def test_get_clips_search_several_words_any_order(hass: HomeAssistant, monkeypatch) -> None:
    """All search words must appear, in any order."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    _older, match, partial_match = _add_clips(
        store,
        entry.entry_id,
        [
            "tell everyone dinner is served",
            "dinner is ready now",
            "dinner is served",
        ],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {"search": "ready dinner"})

    assert [item["id"] for item in result["clips"]] == [match.id]
    assert partial_match.id not in [item["id"] for item in result["clips"]]


async def test_get_clips_search_case_insensitive(hass: HomeAssistant, monkeypatch) -> None:
    """Search ignores case."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    _older, match = _add_clips(
        store,
        entry.entry_id,
        ["hello world", "Tell Everyone DINNER is Ready"],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {"search": "dinner READY"})

    assert [item["id"] for item in result["clips"]] == [match.id]


async def test_get_clips_search_no_match_returns_empty_list(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A search that matches nothing returns an empty list."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    _add_clips(store, entry.entry_id, ["hello world", "dinner is ready"], monkeypatch)

    result = await _call_get_clips(hass, {"search": "lunch"})

    assert result == {"clips": []}


async def test_get_clips_announcements_only(hass: HomeAssistant, monkeypatch) -> None:
    """announcements_only keeps only announcement clips, newest first."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    _voice, older_announce, _voice2, newer_announce = _add_clips(
        store,
        entry.entry_id,
        [
            "hello world",
            "tell everyone dinner is ready",
            "what time is it",
            "announce lunch is ready",
        ],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {"announcements_only": True})

    assert [item["id"] for item in result["clips"]] == [newer_announce.id, older_announce.id]
    assert all(item["is_announce"] is True for item in result["clips"])


async def test_get_clips_limit_returns_newest_clips(hass: HomeAssistant, monkeypatch) -> None:
    """limit returns at most that many clips after filtering."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    oldest, middle, newest = _add_clips(
        store,
        entry.entry_id,
        ["dinner one", "dinner two", "dinner three"],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {"search": "dinner", "limit": 2})

    assert [item["id"] for item in result["clips"]] == [newest.id, middle.id]
    assert oldest.id not in [item["id"] for item in result["clips"]]


async def test_get_clips_combined_filters(hass: HomeAssistant, monkeypatch) -> None:
    """Search, announcements_only and limit combine after filtering."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    older_announce, _voice, _other_announce, newer_announce = _add_clips(
        store,
        entry.entry_id,
        [
            "tell everyone dinner is ready",
            "dinner is ready",
            "tell everyone lunch is ready",
            "tell everyone dinner ready now",
        ],
        monkeypatch,
    )

    result = await _call_get_clips(
        hass,
        {"search": "dinner ready", "announcements_only": True},
    )
    assert [item["id"] for item in result["clips"]] == [
        newer_announce.id,
        older_announce.id,
    ]

    limited = await _call_get_clips(
        hass,
        {"search": "dinner ready", "announcements_only": True, "limit": 1},
    )
    assert [item["id"] for item in limited["clips"]] == [newer_announce.id]


async def test_get_clips_search_preserves_newest_first_order(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Filtered results stay newest first."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    oldest, middle, newest = _add_clips(
        store,
        entry.entry_id,
        ["dinner oldest", "dinner middle", "dinner newest"],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {"search": "dinner"})

    assert [item["id"] for item in result["clips"]] == [newest.id, middle.id, oldest.id]


@pytest.mark.parametrize("limit", [0, 101])
async def test_get_clips_rejects_invalid_limit(hass: HomeAssistant, limit: int) -> None:
    """The schema rejects a limit outside 1-100."""
    await _setup_entry(hass)

    with pytest.raises(probatio.Invalid):
        await _call_get_clips(hass, {"limit": limit})


async def test_get_clips_without_fields_returns_all_clips(hass: HomeAssistant, monkeypatch) -> None:
    """With no fields, all clips are returned as before, newest first."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    oldest, middle, newest = _add_clips(
        store,
        entry.entry_id,
        ["hello world", "tell everyone dinner is ready", "what time is it"],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {})

    assert [item["id"] for item in result["clips"]] == [newest.id, middle.id, oldest.id]


async def test_get_clips_blank_search_returns_all_clips(hass: HomeAssistant, monkeypatch) -> None:
    """An empty or whitespace-only search does not filter."""
    entry = await _setup_entry(hass)
    store = hass.data[DOMAIN]
    assert isinstance(store, ClipStore)
    oldest, newest = _add_clips(
        store,
        entry.entry_id,
        ["hello world", "dinner is ready"],
        monkeypatch,
    )

    result = await _call_get_clips(hass, {"search": "   "})

    assert [item["id"] for item in result["clips"]] == [newest.id, oldest.id]
