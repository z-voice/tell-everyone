"""Constants for the Z-Voice Tell Everyone integration."""

from __future__ import annotations

import re

DOMAIN = "z_voice_tell_everyone"

CONF_STT_ENTITY_ID = "stt_entity_id"

CONF_TTL_SECONDS = "ttl_seconds"
CONF_MIN_TRIM_MS = "min_trim_ms"
CONF_MAX_TRIM_MS = "max_trim_ms"
CONF_FALLBACK_TRIM_MS = "fallback_trim_ms"
CONF_SILENCE_RMS_THRESHOLD = "silence_rms_threshold"
CONF_TRIANGLE_BASE_FREQ = "triangle_base_freq"
CONF_TRIANGLE_DURATION_MS = "triangle_duration_ms"
CONF_TRIANGLE_VOLUME = "triangle_volume"
CONF_DINNER_BELL_MEDIA_ID = "dinner_bell_media_id"

DEFAULT_TTL_SECONDS = 300
DEFAULT_MIN_TRIM_MS = 450
DEFAULT_MAX_TRIM_MS = 1800
DEFAULT_FALLBACK_TRIM_MS = 1000
DEFAULT_SILENCE_RMS_THRESHOLD = 450
DEFAULT_TRIANGLE_BASE_FREQ = 2150.0
DEFAULT_TRIANGLE_DURATION_MS = 1500
DEFAULT_TRIANGLE_VOLUME = 50
DEFAULT_DINNER_BELL_MEDIA_ID = ""

DEFAULT_OPTIONS: dict[str, int | float | str] = {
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

# Sentence patterns ported verbatim from the Rust add-on (main.rs).
ANNOUNCE_RE = re.compile(r"(?i)^\s*(tell everyone|announce)\b[,:\s]*")
REPEAT_RE = re.compile(r"(?i)^\s*(repeat|repeat that|what did they say|say that again)[.!?]*\s*$")
FOOD_RE = re.compile(
    r"(?i)\b(dinner|lunch|breakfast|supper|brunch|food|eat|eating|pizza|tacos|burgers|pancakes|meal)\b"
)
