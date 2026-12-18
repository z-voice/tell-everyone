"""Audio helpers ported from the Rust Wyoming Voice Cache add-on."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from .const import (
    CONF_FALLBACK_TRIM_MS,
    CONF_MAX_TRIM_MS,
    CONF_MIN_TRIM_MS,
    CONF_SILENCE_RMS_THRESHOLD,
    DEFAULT_FALLBACK_TRIM_MS,
    DEFAULT_MAX_TRIM_MS,
    DEFAULT_MIN_TRIM_MS,
    DEFAULT_SILENCE_RMS_THRESHOLD,
)


def _option(options: Mapping[str, Any] | Any | None, key: str, default: Any) -> Any:
    """Return an option from a mapping or an attribute-style object."""
    if options is None:
        return default
    if isinstance(options, Mapping):
        return options.get(key, default)
    return getattr(options, key, default)


def frame_rms(frame_bytes: bytes) -> float:
    """Return the RMS amplitude of 16-bit little-endian PCM bytes."""
    if len(frame_bytes) < 2:
        return 0.0
    count = len(frame_bytes) // 2
    sum_sq = 0.0
    for (sample,) in struct.iter_unpack("<h", frame_bytes[: count * 2]):
        value = float(sample)
        sum_sq += value * value
    return math.sqrt(sum_sq / count)


def detect_smart_offset(
    pcm: bytes,
    rate: int,
    width: int,
    channels: int,
    options: Mapping[str, Any] | Any | None = None,
) -> int:
    """Return the byte offset to trim an announcement utterance at."""
    rate = int(rate)
    width = int(width)
    channels = int(channels)
    min_trim_ms = int(_option(options, CONF_MIN_TRIM_MS, DEFAULT_MIN_TRIM_MS))
    max_trim_ms = int(_option(options, CONF_MAX_TRIM_MS, DEFAULT_MAX_TRIM_MS))
    fallback_trim_ms = int(_option(options, CONF_FALLBACK_TRIM_MS, DEFAULT_FALLBACK_TRIM_MS))
    threshold = float(_option(options, CONF_SILENCE_RMS_THRESHOLD, DEFAULT_SILENCE_RMS_THRESHOLD))

    bytes_per_ms = (rate * width * channels) // 1000
    if bytes_per_ms == 0 or width != 2:
        return min(len(pcm), fallback_trim_ms * bytes_per_ms)

    frame_ms = 20
    frame_bytes = frame_ms * bytes_per_ms
    min_byte = min(len(pcm), min_trim_ms * bytes_per_ms)
    max_byte = min(len(pcm), max_trim_ms * bytes_per_ms)

    pos = min_byte
    silent_frames = 0
    saw_pause = False

    while pos + frame_bytes <= max_byte:
        rms = frame_rms(pcm[pos : pos + frame_bytes])
        if rms < threshold:
            silent_frames += 1
            if silent_frames >= 3:
                saw_pause = True
        elif saw_pause:
            lead_in = 3 * frame_bytes
            return max(0, pos - lead_in)
        else:
            silent_frames = 0
        pos += frame_bytes

    return min(len(pcm), fallback_trim_ms * bytes_per_ms)


@lru_cache(maxsize=32)
def generate_triangle_pcm(
    rate: int,
    width: int,
    channels: int,
    base_freq: float,
    duration_ms: int | float,
    volume: int | float,
) -> bytes:
    """Generate the dinner triangle chime as PCM bytes."""
    rate = int(rate)
    width = int(width)
    channels = int(channels)
    if width != 2:
        return b""

    total_sec = max(float(duration_ms) / 1000.0, 0.2)
    # Relative timing scaled to total duration (reference pacing calibrated to 1.5s)
    scale = total_sec / 1.50
    strikes = (
        (0.00 * scale, 0.25 * scale, 0.70),  # Strike 1
        (0.18 * scale, 0.25 * scale, 0.75),  # Strike 2
        (0.36 * scale, 1.14 * scale, 1.00),  # Strike 3 (lingering sustain)
    )
    base_freq = float(base_freq)
    decay_scale = max(scale, 0.1)
    partials = (
        (1.000, 0.55, 3.2 / decay_scale),
        (2.756, 0.35, 5.5 / decay_scale),
        (5.404, 0.20, 9.0 / decay_scale),
        (8.933, 0.10, 14.0 / decay_scale),
    )
    total_samples = int(float(rate) * total_sec)
    max_amp = 30000.0 * min(max(float(volume) / 100.0, 0.0), 1.0)
    two_pi = 2.0 * math.pi

    out = bytearray()
    for i in range(total_samples):
        t = i / rate
        mix = 0.0
        shimmer = 0.88 + 0.12 * math.sin(two_pi * 16.0 * t)

        for start, dur, gain in strikes:
            if start <= t <= start + dur:
                dt = t - start
                attack = min(dt / 0.0015, 1.0)
                if dt > dur - 0.03:
                    release = max((dur - dt) / 0.03, 0.0)
                else:
                    release = 1.0
                strike_sum = 0.0
                for ratio, amp, decay in partials:
                    freq = base_freq * ratio
                    if freq < rate * 0.45:
                        strike_sum += amp * math.exp(-dt * decay) * math.sin(two_pi * freq * dt)
                mix += gain * attack * release * strike_sum

        sample_value = mix * shimmer
        sample_value = min(max(sample_value, -1.0), 1.0) * max_amp
        sample = int(sample_value)
        sample_bytes = struct.pack("<h", sample)
        for _ in range(channels):
            out.extend(sample_bytes)

    return bytes(out)


def create_wav_header(data_len: int, rate: int, width: int, channels: int) -> bytes:
    """Create a 44-byte WAV header for PCM data."""
    data_len = int(data_len)
    rate = int(rate)
    width = int(width)
    channels = int(channels)
    byte_rate = rate * width * channels
    block_align = width * channels
    return struct.pack(
        "<4sI8sIHHIIHH4sI",
        b"RIFF",
        (36 + data_len) & 0xFFFFFFFF,
        b"WAVEfmt ",
        16,
        1,
        channels & 0xFFFF,
        rate & 0xFFFFFFFF,
        byte_rate & 0xFFFFFFFF,
        block_align & 0xFFFF,
        (width * 8) & 0xFFFF,
        b"data",
        data_len & 0xFFFFFFFF,
    )


def render_wav(
    voice_pcm: bytes,
    rate: int,
    width: int,
    channels: int,
    chime_pcm: bytes = b"",
) -> bytes:
    """Render a WAV file containing an optional chime followed by voice PCM."""
    data_len = len(chime_pcm) + len(voice_pcm)
    header = create_wav_header(data_len, rate, width, channels)
    return header + bytes(chime_pcm) + bytes(voice_pcm)
