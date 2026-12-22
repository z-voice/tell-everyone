"""In-memory clip store for Z-Voice Tell Everyone."""

from __future__ import annotations

import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from .const import ANNOUNCE_RE, DEFAULT_TTL_SECONDS, FOOD_RE


def normalize_text(text: str) -> str:
    """Normalize text for comparison: casefold, collapse spaces, strip punctuation."""
    normalized = " ".join(text.casefold().split())
    return re.sub(r"[\W_]+$", "", normalized).strip()


@dataclass
class Clip:
    """A cached utterance recorded from a speech-to-text stream."""

    id: str
    entry_id: str
    text: str
    is_announce: bool
    has_food: bool
    pcm: bytes
    rate: int
    width: int
    channels: int
    created: float
    created_utc: datetime
    expires: float
    trim_offset: int = 0


class ClipStore:
    """In-memory store of recent utterances, expiring after a TTL."""

    def __init__(self, ttl_seconds: float = DEFAULT_TTL_SECONDS) -> None:
        """Initialize an empty clip store."""
        self._clips: dict[str, Clip] = {}
        self._default_ttl_seconds = float(ttl_seconds)
        self._pending_announce_expires: float | None = None

    def add(
        self,
        entry_id: str,
        text: str,
        pcm: bytes,
        rate: int,
        width: int,
        channels: int,
        ttl_seconds: float | None = None,
        trim_offset: int = 0,
        is_announce: bool | None = None,
    ) -> Clip:
        """Create and store a clip, returning it."""
        now = time.monotonic()
        ttl = self._default_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        pcm_bytes = bytes(pcm)
        frame_align = max(1, int(width) * int(channels))
        trim_offset = max(0, min(int(trim_offset), len(pcm_bytes)))
        trim_offset -= trim_offset % frame_align
        announce = bool(ANNOUNCE_RE.search(text)) if is_announce is None else is_announce
        clip = Clip(
            id=secrets.token_urlsafe(16),
            entry_id=entry_id,
            text=text,
            is_announce=announce,
            has_food=bool(FOOD_RE.search(text)),
            pcm=pcm_bytes,
            rate=int(rate),
            width=int(width),
            channels=int(channels),
            created=now,
            created_utc=datetime.now(UTC),
            expires=now + ttl,
            trim_offset=trim_offset,
        )
        self._clips[clip.id] = clip
        return clip

    def get(self, clip_id: str) -> Clip | None:
        """Return an unexpired clip by id, or None."""
        clip = self._clips.get(clip_id)
        if clip is None:
            return None
        if clip.expires <= time.monotonic():
            self._clips.pop(clip_id, None)
            return None
        return clip

    def active(self) -> list[Clip]:
        """Return all unexpired clips, newest first."""
        now = time.monotonic()
        clips = [clip for clip in reversed(self._clips.values()) if clip.expires > now]
        clips.sort(key=lambda clip: clip.created, reverse=True)
        return clips

    def find_recent_by_text(self, text: str, max_age_s: float = 30.0) -> Clip | None:
        """Return the newest recent clip whose normalized text matches."""
        query = normalize_text(text)
        now = time.monotonic()
        for clip in self.active():
            if now - clip.created > max_age_s:
                continue
            if normalize_text(clip.text) == query:
                return clip
        return None

    def latest_announce(self) -> Clip | None:
        """Return the newest unexpired announcement clip."""
        for clip in self.active():
            if clip.is_announce:
                return clip
        return None

    def start_pending_announce(self, seconds: float) -> None:
        """Mark that the next utterance is an announcement message for a while."""
        self._pending_announce_expires = time.monotonic() + float(seconds)

    def take_pending_announce(self) -> bool:
        """Consume and return whether an announcement follow-up is pending."""
        deadline = self._pending_announce_expires
        self._pending_announce_expires = None
        if deadline is None:
            return False
        return deadline > time.monotonic()

    def has_pending_announce(self) -> bool:
        """Return whether an unexpired announcement follow-up is pending."""
        deadline = self._pending_announce_expires
        return deadline is not None and deadline > time.monotonic()

    def purge_expired(self) -> int:
        """Remove expired clips and return the number removed."""
        now = time.monotonic()
        expired = [clip_id for clip_id, clip in self._clips.items() if clip.expires <= now]
        for clip_id in expired:
            del self._clips[clip_id]
        return len(expired)
