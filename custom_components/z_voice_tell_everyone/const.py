"""Constants for the Z-Voice Tell Everyone integration."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from homeassistant.util.hass_dict import HassKey

if TYPE_CHECKING:
    from .clips import ClipStore

DOMAIN = "z_voice_tell_everyone"
CLIP_STORE: HassKey[ClipStore] = HassKey(DOMAIN)

CONF_STT_ENTITY_ID = "stt_entity_id"
CONF_CACHE_ALL_VOICE = "cache_all_voice"
CONF_PLAY_ON_ASKING_SATELLITE = "play_on_asking_satellite"
CONF_EXCLUDED_SATELLITES = "excluded_satellites"
CONF_QUIET_SATELLITES = "quiet_satellites"
CONF_QUIET_START = "quiet_start"
CONF_QUIET_END = "quiet_end"

CONF_TTL_SECONDS = "ttl_seconds"
CONF_MIN_TRIM_MS = "min_trim_ms"
CONF_MAX_TRIM_MS = "max_trim_ms"
CONF_FALLBACK_TRIM_MS = "fallback_trim_ms"
CONF_SILENCE_RMS_THRESHOLD = "silence_rms_threshold"
CONF_TRIANGLE_BASE_FREQ = "triangle_base_freq"
CONF_TRIANGLE_DURATION_MS = "triangle_duration_ms"
CONF_TRIANGLE_VOLUME = "triangle_volume"
CONF_DINNER_BELL_MEDIA_ID = "dinner_bell_media_id"

DEFAULT_CACHE_ALL_VOICE = False
DEFAULT_PLAY_ON_ASKING_SATELLITE = True
DEFAULT_EXCLUDED_SATELLITES: list[str] = []
DEFAULT_QUIET_SATELLITES: list[str] = []
DEFAULT_QUIET_START = "21:00:00"
DEFAULT_QUIET_END = "07:00:00"
DEFAULT_TTL_SECONDS = 300
DEFAULT_MIN_TRIM_MS = 450
DEFAULT_MAX_TRIM_MS = 2500
DEFAULT_FALLBACK_TRIM_MS = 1000
DEFAULT_SILENCE_RMS_THRESHOLD = 450
DEFAULT_TRIANGLE_BASE_FREQ = 2150.0
DEFAULT_TRIANGLE_DURATION_MS = 2300
DEFAULT_TRIANGLE_VOLUME = 75
DEFAULT_DINNER_BELL_MEDIA_ID = ""
PENDING_ANNOUNCE_SECONDS = 15

DEFAULT_OPTIONS: dict[str, int | float | str | bool | list[str]] = {
    CONF_CACHE_ALL_VOICE: DEFAULT_CACHE_ALL_VOICE,
    CONF_PLAY_ON_ASKING_SATELLITE: DEFAULT_PLAY_ON_ASKING_SATELLITE,
    CONF_EXCLUDED_SATELLITES: DEFAULT_EXCLUDED_SATELLITES,
    CONF_QUIET_SATELLITES: DEFAULT_QUIET_SATELLITES,
    CONF_QUIET_START: DEFAULT_QUIET_START,
    CONF_QUIET_END: DEFAULT_QUIET_END,
    CONF_TTL_SECONDS: DEFAULT_TTL_SECONDS,
    CONF_MIN_TRIM_MS: DEFAULT_MIN_TRIM_MS,
    CONF_MAX_TRIM_MS: DEFAULT_MAX_TRIM_MS,
    CONF_FALLBACK_TRIM_MS: DEFAULT_FALLBACK_TRIM_MS,
    CONF_SILENCE_RMS_THRESHOLD: DEFAULT_SILENCE_RMS_THRESHOLD,
    CONF_TRIANGLE_BASE_FREQ: DEFAULT_TRIANGLE_BASE_FREQ,
    CONF_TRIANGLE_DURATION_MS: DEFAULT_TRIANGLE_DURATION_MS,
    CONF_TRIANGLE_VOLUME: DEFAULT_TRIANGLE_VOLUME,
    CONF_DINNER_BELL_MEDIA_ID: DEFAULT_DINNER_BELL_MEDIA_ID,
}

# Single source of truth for announce phrases. Each entry is
# (stem, optional_that_in_hassil_template). The regex below matches both the
# bare and "that" forms of every stem, so the regex and templates stay in sync.
ANNOUNCE_PREFIX_STEMS: tuple[tuple[str, bool], ...] = (
    ("announce", False),
    ("announce to everyone", True),
    ("broadcast", False),
    ("broadcast to everyone", True),
    ("tell everyone", True),
    ("tell everybody", True),
    ("make an announcement", True),
)

ANNOUNCE_PREFIXES: tuple[str, ...] = tuple(
    f"{stem}{suffix}" for stem, _optional_that in ANNOUNCE_PREFIX_STEMS for suffix in ("", " that")
)

ANNOUNCE_BARE_SENTENCES: list[str] = [stem for stem, _optional_that in ANNOUNCE_PREFIX_STEMS]
# Trigger templates for a bare stem, with the optional "that" ANNOUNCE_BARE_RE also accepts.
ANNOUNCE_BARE_TEMPLATES: list[str] = [f"{stem} [that]" for stem in ANNOUNCE_BARE_SENTENCES]


def _announce_sentences() -> list[str]:
    """Build the hassil announce templates from the shared prefix stems."""
    sentences: list[str] = []
    for stem, optional_that in ANNOUNCE_PREFIX_STEMS:
        if optional_that:
            sentences.append(f"{stem} [that] {{message}}")
        else:
            sentences.append(f"{stem} {{message}}")
            sentences.append(f"{stem} that {{message}}")
    return sentences


ANNOUNCE_SENTENCES = _announce_sentences()

# Single source of truth for reply phrases. REPLY_PREFIX_PATTERN accepts each
# stem with an optional "that" or "with", mirroring ANNOUNCE_PREFIX_STEMS.
REPLY_STEMS: tuple[str, ...] = ("reply", "send a reply")

REPLY_PREFIXES: tuple[str, ...] = tuple(
    f"{stem}{suffix}" for stem in REPLY_STEMS for suffix in ("", " that", " with")
)
REPLY_BARE_TEMPLATES: list[str] = [f"{stem} [that|with]" for stem in REPLY_STEMS]


def _reply_sentences() -> list[str]:
    """Build the hassil reply templates from the shared reply stems."""
    sentences: list[str] = []
    for stem in REPLY_STEMS:
        sentences.append(f"{stem} [that] {{message}}")
        sentences.append(f"{stem} with {{message}}")
    return sentences


REPLY_SENTENCES: list[str] = _reply_sentences()

REPEAT_SENTENCES = [
    "repeat",
    "repeat that",
    "say that again",
    "can you repeat that",
    "what did they say",
    "what was that [again]",
    "repeat the announcement",
    "repeat the last announcement",
    "what was the announcement",
    "play the announcement again",
]


def expand_sentence_template(template: str) -> list[str]:
    """Expand hassil [optional] words in a sentence template into phrases."""
    phrases = [""]
    for token in template.split():
        if token.startswith("[") and token.endswith("]"):
            # "[that]" is optional; "[that|with]" is an optional choice.
            words = token[1:-1].split("|")
            phrases = [
                candidate
                for phrase in phrases
                for candidate in (phrase, *(f"{phrase} {word}".strip() for word in words))
            ]
        else:
            phrases = [f"{phrase} {token}".strip() for phrase in phrases]
    return phrases


def _phrase_pattern(phrase: str) -> str:
    """Return a case-insensitive phrase pattern with flexible whitespace."""
    return r"\s+".join(re.escape(word) for word in phrase.split())


_ANNOUNCE_PREFIX_PATTERN = "|".join(
    re.escape(prefix) for prefix in sorted(ANNOUNCE_PREFIXES, key=len, reverse=True)
)
# A prefix must be followed by end of input or a separator (whitespace or
# punctuation); word characters and apostrophes are not boundaries, so
# "announcements" and possessive "everybody's" do not count as prefixes.
ANNOUNCE_RE = re.compile(rf"(?i)^\s*,?\s*(?:{_ANNOUNCE_PREFIX_PATTERN})(?:[\s,;:.!?]+|$)")

_ANNOUNCE_BARE_PATTERN = "|".join(
    _phrase_pattern(stem) for stem in sorted(ANNOUNCE_BARE_SENTENCES, key=len, reverse=True)
)
ANNOUNCE_BARE_RE = re.compile(rf"(?i)^\s*(?:{_ANNOUNCE_BARE_PATTERN})(?:\s+that)?[\s.,;:!?]*$")

_REPLY_PREFIX_PATTERN = "|".join(
    re.escape(prefix) for prefix in sorted(REPLY_PREFIXES, key=len, reverse=True)
)
# Like ANNOUNCE_RE, a reply prefix counts only at the start and must be followed
# by end of input or a separator, so "replying" and possessive "reply's" do not
# count as prefixes.
REPLY_RE = re.compile(rf"(?i)^\s*,?\s*(?:{_REPLY_PREFIX_PATTERN})(?:[\s,;:.!?]+|$)")

_REPLY_BARE_PATTERN = "|".join(
    _phrase_pattern(stem) for stem in sorted(REPLY_STEMS, key=len, reverse=True)
)
REPLY_BARE_RE = re.compile(rf"(?i)^\s*(?:{_REPLY_BARE_PATTERN})(?:\s+(?:that|with))?[\s.,;:!?]*$")

_CANCEL_PHRASES = ("cancel", "never mind", "nevermind", "stop", "forget it", "nothing")
_CANCEL_PATTERN = "|".join(
    _phrase_pattern(phrase) for phrase in sorted(_CANCEL_PHRASES, key=len, reverse=True)
)
CANCEL_RE = re.compile(rf"(?i)^\s*(?:{_CANCEL_PATTERN})[\s.,;:!?]*$")

_REPEAT_PATTERN = "|".join(
    _phrase_pattern(phrase)
    for template in REPEAT_SENTENCES
    for phrase in expand_sentence_template(template)
)
REPEAT_RE = re.compile(rf"(?i)^\s*(?:{_REPEAT_PATTERN})[.!?]*\s*$")

FOOD_RE = re.compile(
    r"(?i)\b(dinner|lunch|breakfast|supper|brunch|food|eat|eating|pizza|tacos|burgers|pancakes|meal)\b"
)
