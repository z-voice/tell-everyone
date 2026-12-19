"""Tests for the in-memory clip store."""

from __future__ import annotations

import pytest

from custom_components.z_voice_tell_everyone import clips
from custom_components.z_voice_tell_everyone.clips import ClipStore


class FakeClock:
    """Controllable monotonic clock."""

    def __init__(self) -> None:
        """Initialize at zero."""
        self.now = 1000.0

    def monotonic(self) -> float:
        """Return the current fake time."""
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Patch the clip store clock."""
    fake = FakeClock()
    monkeypatch.setattr(clips.time, "monotonic", fake.monotonic)
    return fake


def _add(store: ClipStore, text: str, ttl: float = 300.0):
    return store.add(
        entry_id="entry-1",
        text=text,
        pcm=b"\x01\x02",
        rate=16000,
        width=2,
        channels=1,
        ttl_seconds=ttl,
    )


def test_add_and_get_fields(clock: FakeClock) -> None:
    """Stored clips carry generated ids, flags and format data."""
    store = ClipStore()
    clip = _add(store, "Tell everyone dinner is ready", ttl=60)
    assert len(clip.id) > 10
    assert clip.is_announce is True
    assert clip.has_food is True
    assert clip.created == 1000.0
    assert clip.expires == 1060.0
    assert clip.created_utc.tzinfo is not None
    assert store.get(clip.id) is clip


def test_trim_offset_defaults_to_zero_and_stays_frame_aligned(clock: FakeClock) -> None:
    """Clips store full PCM and a frame-aligned trim offset."""
    store = ClipStore()
    clip = _add(store, "tell everyone dinner is ready")
    assert clip.trim_offset == 0

    trimmed = store.add(
        entry_id="entry-1",
        text="tell everyone dinner is ready",
        pcm=b"\x01\x02" * 10,
        rate=16000,
        width=2,
        channels=1,
        trim_offset=5,
    )
    assert trimmed.pcm == b"\x01\x02" * 10
    assert trimmed.trim_offset == 4


def test_ttl_expiry(clock: FakeClock) -> None:
    """Clips expire from get, active and purge after their TTL."""
    store = ClipStore()
    clip = _add(store, "hello", ttl=10)
    clock.now += 9
    assert store.get(clip.id) is clip
    assert store.active() == [clip]

    clock.now += 1
    assert store.get(clip.id) is None
    assert store.active() == []
    assert store.purge_expired() == 0

    clip2 = _add(store, "again", ttl=5)
    clock.now += 6
    assert store.purge_expired() == 1
    assert store.get(clip2.id) is None


def test_active_is_newest_first(clock: FakeClock) -> None:
    """Active clips are returned newest first."""
    store = ClipStore()
    first = _add(store, "first")
    clock.now += 1
    second = _add(store, "second")
    clock.now += 1
    third = _add(store, "third")
    assert store.active() == [third, second, first]


def test_find_recent_by_text_normalization_and_max_age(clock: FakeClock) -> None:
    """Text lookup normalizes case, whitespace and trailing punctuation."""
    store = ClipStore()
    clip = _add(store, "Tell Everyone: Dinner Is Ready!!!")
    assert store.find_recent_by_text("tell everyone:   dinner is ready") is clip
    assert store.find_recent_by_text("something else") is None

    clock.now += 31
    assert store.find_recent_by_text("tell everyone: dinner is ready") is None

    newer = _add(store, "tell everyone: dinner is ready")
    assert store.find_recent_by_text("TELL EVERYONE: DINNER IS READY?", max_age_s=5) is newer


def test_latest_announce(clock: FakeClock) -> None:
    """latest_announce returns the newest unexpired announcement."""
    store = ClipStore()
    assert store.latest_announce() is None
    _add(store, "just a normal sentence")
    older = _add(store, "tell everyone first")
    clock.now += 1
    newer = _add(store, "announce second")
    _add(store, "another normal sentence")
    assert store.latest_announce() is newer
    assert store.latest_announce() is not older

    clock.now += 301
    assert store.latest_announce() is None


def test_pending_announce_state_is_consumed_and_expires(clock: FakeClock) -> None:
    """Pending announcements are visible until taken, then cleared."""
    store = ClipStore()
    assert store.has_pending_announce() is False
    assert store.take_pending_announce() is False

    store.start_pending_announce(15)
    assert store.has_pending_announce() is True
    clock.now += 10
    assert store.has_pending_announce() is True
    assert store.take_pending_announce() is True
    assert store.has_pending_announce() is False
    assert store.take_pending_announce() is False

    store.start_pending_announce(15)
    clock.now += 15
    assert store.has_pending_announce() is False
    assert store.take_pending_announce() is False
    assert store.has_pending_announce() is False
