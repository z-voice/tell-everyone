"""Audio helpers ported from the Rust Wyoming Voice Cache add-on."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, TypeIs

import numpy as np
from numpy.typing import NDArray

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


def _is_mapping(value: object) -> TypeIs[Mapping[str, Any]]:
    """Return whether a value is a mapping."""
    return isinstance(value, Mapping)


# ConfigEntry.options is MappingProxyType[str, Any] in Home Assistant, so the
# values passed in (and returned by _option) remain Any.
def _option(options: Mapping[str, Any] | None, key: str, default: Any) -> Any:
    """Return an option from a mapping or an attribute-style object."""
    if options is None:
        return default
    if _is_mapping(options):
        return options.get(key, default)
    return getattr(options, key, default)


VOICE_TARGET_LOUDNESS = 10 ** (-13 / 20)
VOICE_PEAK_CEILING = 0.89
VOICE_MAX_GAIN = 16.0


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


def normalize_voice_pcm(pcm: bytes, rate: int, width: int, channels: int) -> bytes:
    """Normalize 16-bit PCM voice loudness without allowing clipping."""
    if width != 2 or not pcm:
        return pcm

    rate = int(rate)
    channels = int(channels)
    if rate <= 0 or channels <= 0:
        return pcm

    usable_len = len(pcm) - (len(pcm) % 2)
    trailing = pcm[usable_len:]
    sample_count = usable_len // 2
    if sample_count == 0:
        return pcm
    samples = struct.unpack(f"<{sample_count}h", pcm[:usable_len])

    frame_samples = int(rate * 0.02) * channels
    if frame_samples <= 0:
        return pcm

    frame_rms_values: list[float] = []
    for start in range(0, sample_count, frame_samples):
        frame = samples[start : start + frame_samples]
        if not frame:
            continue
        sum_sq = 0.0
        for sample in frame:
            value = float(sample)
            sum_sq += value * value
        frame_rms_values.append(math.sqrt(sum_sq / len(frame)) / 32768.0)

    loudness_count = max(1, len(frame_rms_values) // 4)
    loudest = sorted(frame_rms_values, reverse=True)[:loudness_count]
    loudness = math.sqrt(sum(value * value for value in loudest) / len(loudest))
    if loudness == 0.0:
        return pcm

    peak_abs = max(abs(sample) for sample in samples)
    gain = min(
        VOICE_TARGET_LOUDNESS / loudness,
        VOICE_PEAK_CEILING * 32767.0 / peak_abs,
        VOICE_MAX_GAIN,
    )

    out = bytearray()
    for sample in samples:
        value = int(round(sample * gain))
        value = max(-32768, min(32767, value))
        out.extend(struct.pack("<h", value))
    out.extend(trailing)
    return bytes(out)


def detect_smart_offset(
    pcm: bytes,
    rate: int,
    width: int,
    channels: int,
    options: Mapping[str, Any] | None = None,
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


def _align_offset(offset: int, pcm_len: int, frame_align: int) -> int:
    """Clamp and align a byte offset down to a whole frame."""
    offset = max(0, min(int(offset), pcm_len))
    return offset - (offset % frame_align)


def find_prefix_end(
    pcm: bytes,
    rate: int,
    width: int,
    channels: int,
    text: str,
    prefix: str,
    options: Mapping[str, Any] | None = None,
) -> int:
    """Return the byte offset where an announcement prefix ends."""
    rate = int(rate)
    width = int(width)
    channels = int(channels)
    frame_align = max(1, width * channels)

    def _fallback() -> int:
        offset = detect_smart_offset(pcm, rate, width, channels, options)
        return _align_offset(offset, len(pcm), frame_align)

    if width != 2 or rate <= 0 or channels <= 0:
        return _fallback()

    # 10 ms frames: tuned on synthesized speech, where they placed cuts much closer
    # to the true word boundary than 20 ms frames.
    frame_ms = 10
    run = 60 // frame_ms  # frames in a row needed to count as speech onset/offset
    frame_samples = (rate * frame_ms) // 1000
    if frame_samples <= 0:
        return _fallback()
    frame_bytes = frame_samples * frame_align
    if len(pcm) < frame_bytes:
        return _fallback()

    usable_len = (len(pcm) // frame_align) * frame_align
    samples: NDArray[np.float64] = np.frombuffer(pcm[:usable_len], dtype="<i2").astype(np.float64)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)

    frame_count = samples.size // frame_samples
    if frame_count == 0:
        return _fallback()
    frames: NDArray[np.float64] = samples[: frame_count * frame_samples].reshape(
        frame_count, frame_samples
    )
    rms: NDArray[np.float64] = np.sqrt(np.mean(frames * frames, axis=1))

    noise_floor = float(np.percentile(rms, 20))
    peak = float(np.percentile(rms, 95))
    threshold_option = float(
        _option(options, CONF_SILENCE_RMS_THRESHOLD, DEFAULT_SILENCE_RMS_THRESHOLD)
    )
    threshold = max(threshold_option, 3.0 * noise_floor)
    threshold = min(threshold, 0.3 * peak)
    if threshold <= 0.0:
        return _fallback()

    above = rms > threshold
    onset: int | None = None
    for index in range(frame_count - run + 1):
        if above[index : index + run].all():
            onset = index
            break

    offset: int | None = None
    for index in range(frame_count - 1, run - 2, -1):
        if above[index - run + 1 : index + 1].all():
            offset = index
            break

    if onset is None or offset is None or (offset - onset) * frame_ms < 300:
        return _fallback()

    def _letters(value: str) -> int:
        return sum(1 for char in value.casefold() if "a" <= char <= "z")

    total_letters = _letters(text)
    if total_letters == 0:
        return _fallback()
    fraction = _letters(prefix) / total_letters
    est = onset + fraction * (offset - onset)

    half_window = max(150.0 / frame_ms, 0.35 * (est - onset))
    low = max(onset + 100.0 / frame_ms, est - half_window)
    high = min(offset - 100.0 / frame_ms, est + half_window)
    first = int(math.ceil(low - 1e-9))
    last = int(math.floor(high + 1e-9))
    if first > last:
        first = last = max(onset, min(offset, int(round(est))))

    # Pick the gap on a ~60 ms moving average so dips between syllables inside a word
    # do not win; the forward snap below then works on the unsmoothed frames.
    smooth = max(1, 60 // frame_ms) | 1
    padded = np.pad(rms, (smooth // 2, smooth // 2), mode="edge")
    smoothed = np.convolve(padded, np.ones(smooth) / smooth, mode="valid")

    best_index = first
    best_score = math.inf
    for index in range(first, last + 1):
        score = smoothed[index] / threshold + 0.5 * abs(index - est) / half_window
        if score < best_score:
            best_score = score
            best_index = index

    # The quietest point is often still inside the prefix's fading last sound; when it
    # is a real gap, move forward to just before the message starts again (at most
    # 150 ms). Without a gap (words run together) a forward move would eat the message.
    if rms[best_index] < threshold:
        resume_level = max(2.0 * rms[best_index], 0.5 * threshold)
        resume = best_index
        while resume < min(frame_count - 1, best_index + 150 // frame_ms) and (
            rms[resume] < resume_level
        ):
            resume += 1
        best_index = max(best_index, resume - 1)

    return best_index * frame_bytes


def _add_ringing_note(
    mix: list[float],
    rate: int,
    frequency: float,
    start_s: float,
    attack_s: float,
    partials: tuple[tuple[float, float, float], ...],
    gain: float = 1.0,
) -> None:
    """Add one ringing note to a mono float sample buffer."""
    max_frequency = 0.45 * rate
    active_partials = [
        (frequency * ratio, amp, decay)
        for ratio, amp, decay in partials
        if frequency * ratio < max_frequency
    ]
    if not active_partials:
        return

    two_pi = 2.0 * math.pi
    first_index = max(0, int(math.floor(start_s * rate)))
    for index in range(first_index, len(mix)):
        t = index / rate
        if t < start_s:
            continue
        dt = t - start_s
        attack = min(dt / attack_s, 1.0)
        partial_sum = 0.0
        for partial_freq, amp, decay in active_partials:
            partial_sum += amp * math.exp(-dt * decay) * math.sin(two_pi * partial_freq * dt)
        mix[index] += gain * attack * partial_sum


def _pack_normalized_pcm(mix: list[float], channels: int, target_peak: float) -> bytes:
    """Normalize a mono float mix to a target peak and pack as 16-bit PCM."""
    peak = max((abs(value) for value in mix), default=0.0)
    if peak <= 0.0 or target_peak <= 0.0:
        return bytes(len(mix) * 2 * channels)

    scale = target_peak / peak
    out = bytearray()
    for value in mix:
        sample = int(round(value * scale))
        sample = max(-32768, min(32767, sample))
        out.extend(struct.pack("<h", sample) * channels)
    return bytes(out)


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
    scale = total_sec / 2.3
    total_samples = int(rate * total_sec)
    base_freq = float(base_freq)
    partials = (
        (1.000, 0.55, 1.1 / scale),
        (2.756, 0.35, 2.0 / scale),
        (5.404, 0.20, 3.5 / scale),
        (8.933, 0.10, 6.0 / scale),
    )
    strike_starts = (0.002, 0.1264, 0.2444, 0.3556, 0.4768, 0.606, 0.7121, 0.8451)
    mix = [0.0] * total_samples
    for index, start in enumerate(strike_starts):
        gain = 1.0 if index % 2 == 0 else 0.75
        _add_ringing_note(mix, rate, base_freq, start * scale, 0.0015, partials, gain)

    two_pi = 2.0 * math.pi
    for index in range(total_samples):
        t = index / rate
        mix[index] *= 0.88 + 0.12 * math.sin(two_pi * 16.0 * t)

    fade_samples = min(total_samples, max(1, int(rate * 0.05)))
    if fade_samples > 1:
        fade_start = total_samples - fade_samples
        for offset in range(fade_samples):
            mix[fade_start + offset] *= 1.0 - offset / (fade_samples - 1)
    elif total_samples:
        mix[-1] = 0.0

    volume_fraction = min(max(float(volume) / 100.0, 0.0), 1.0)
    return _pack_normalized_pcm(mix, channels, volume_fraction * 32767.0)


@lru_cache(maxsize=32)
def generate_announce_chime_pcm(rate: int, width: int, channels: int) -> bytes:
    """Generate the everyday announcement chime as PCM bytes."""
    rate = int(rate)
    width = int(width)
    channels = int(channels)
    if width != 2:
        return b""

    total_samples = int(rate * 1.75)
    mix = [0.0] * total_samples
    note_a_partials = (
        (1.0, 0.8, 2.6),
        (1.0, 0.35, 25.0),
        (2.0, 0.3, 25.0),
        (0.5, 0.3, 25.0),
    )
    note_b_partials = (
        (1.0, 1.0, 5.2),
        (4.0, 0.85, 6.3),
        (3.0, 0.03, 4.0),
        (2.0, 0.10, 11.0),
        (0.5, 0.10, 11.0),
    )
    _add_ringing_note(mix, rate, 349.2, 0.0, 0.006, note_a_partials)
    _add_ringing_note(mix, rate, 466.2, 0.46, 0.006, note_b_partials)

    fade_samples = min(total_samples, max(1, int(rate * 0.45)))
    if fade_samples > 1:
        fade_start = total_samples - fade_samples
        for offset in range(fade_samples):
            g = 1.0 - offset / (fade_samples - 1)
            mix[fade_start + offset] *= g * g
    elif total_samples:
        mix[-1] = 0.0

    return _pack_normalized_pcm(mix, channels, 0.75 * 32767.0)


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
