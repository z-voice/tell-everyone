"""Tests for transcript-guided announcement trimming."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.z_voice_tell_everyone import audio
from custom_components.z_voice_tell_everyone.const import (
    ANNOUNCE_RE,
    CONF_FALLBACK_TRIM_MS,
    CONF_MAX_TRIM_MS,
    CONF_MIN_TRIM_MS,
    DEFAULT_OPTIONS,
)

RATE = 16000
WIDTH = 2
CHANNELS = 1
FRAME_ALIGN = WIDTH * CHANNELS

TRANSCRIPTS = {
    "tell everyone dinner is ready": [1, 3, 2, 1, 2],
    "broadcast to everyone that the car is here": [2, 1, 3, 1, 1, 1, 1, 1],
    "announce we are leaving in five minutes": [2, 1, 1, 2, 1, 1, 2],
}


def _announce_prefix(text: str) -> str:
    """Return the announcement prefix matched by ANNOUNCE_RE."""
    match = ANNOUNCE_RE.match(text)
    assert match is not None
    return match.group(0)


def _silence(ms: float) -> np.ndarray:
    """Return zero samples for the requested duration."""
    return np.zeros(int(round(RATE * ms / 1000.0)), dtype=np.float64)


def synthesize_speech(
    text: str,
    *,
    leading_ms: float,
    trailing_ms: float = 300.0,
    gaps_ms: list[float] | None = None,
    noise_rms: float = 80.0,
    speech_peak: float = 10000.0,
    seed: int = 0,
) -> tuple[bytes, list[tuple[float, float]]]:
    """Build synthetic harmonic speech and return PCM plus word spans in ms."""
    words = text.split()
    counts = TRANSCRIPTS[text]
    if gaps_ms is None:
        gaps_ms = [0.0] * (len(words) - 1)

    rng = np.random.default_rng(seed)
    pieces: list[np.ndarray] = [_silence(leading_ms)]
    elapsed_ms = float(leading_ms)
    spans: list[tuple[float, float]] = []
    syllable_index = 0

    for word_index, (word, syllable_count) in enumerate(zip(words, counts, strict=True)):
        word_start = elapsed_ms
        letters = sum(1 for char in word if char.isalpha())
        letters_per_syllable = letters / syllable_count
        word_duration_ms = min(220.0, max(120.0, 120.0 + 40.0 * (letters_per_syllable - 2.0)))
        for syllable in range(syllable_count):
            duration_ms = word_duration_ms
            frequency = 110.0 + ((syllable_index * 29 + word_index * 7) % 111)
            sample_count = int(round(RATE * duration_ms / 1000.0))
            t = np.arange(sample_count) / RATE
            tone = (
                np.sin(2.0 * np.pi * frequency * t)
                + 0.5 * np.sin(2.0 * np.pi * 2.0 * frequency * t)
                + 0.3 * np.sin(2.0 * np.pi * 3.0 * frequency * t)
                + 0.2 * np.sin(2.0 * np.pi * 4.0 * frequency * t)
            )
            tone /= np.max(np.abs(tone))

            envelope = np.ones(sample_count, dtype=np.float64)
            attack = min(int(RATE * 0.015), sample_count // 2)
            decay = min(int(RATE * 0.020), sample_count - attack)
            start_level = 0.0 if syllable == 0 else 0.25
            end_level = 0.0 if syllable == syllable_count - 1 else 0.25
            envelope[:attack] = np.linspace(start_level, 1.0, attack)
            envelope[-decay:] = np.linspace(1.0, end_level, decay)

            pieces.append(tone * envelope * speech_peak)
            elapsed_ms += duration_ms
            syllable_index += 1
        spans.append((word_start, elapsed_ms))
        if word_index < len(words) - 1:
            gap = float(gaps_ms[word_index])
            if gap > 0:
                pieces.append(_silence(gap))
            elapsed_ms += gap

    pieces.append(_silence(trailing_ms))
    signal = np.concatenate(pieces)
    if noise_rms > 0:
        signal = signal + rng.normal(0.0, noise_rms, signal.size)
    pcm_samples = np.clip(np.round(signal), -32768, 32767).astype("<i2")
    return pcm_samples.tobytes(), spans


def _gaps_for(text: str, leading_ms: float) -> list[float]:
    """Return word gaps including a 0/45/90 ms boundary after the prefix."""
    word_count = len(text.split())
    prefix_words = _announce_prefix(text).split()
    prefix_gap = {300.0: 0.0, 600.0: 45.0, 1000.0: 90.0}[float(leading_ms)]
    gaps: list[float] = []
    for index in range(word_count - 1):
        if index == len(prefix_words) - 1:
            gaps.append(prefix_gap)
        elif prefix_gap == 0.0:
            gaps.append(0.0)
        else:
            gaps.append(float((index * 23 + 7) % 31))
    return gaps


CASES = [
    pytest.param(text, leading_ms, 80.0, 10000.0, id=f"{text}-lead{int(leading_ms)}")
    for text in TRANSCRIPTS
    for leading_ms in (300.0, 600.0, 1000.0)
] + [
    pytest.param(
        "tell everyone dinner is ready",
        600.0,
        600.0,
        12000.0,
        id="tell-everyone-loud-noise",
    )
]


@pytest.mark.parametrize(("text", "leading_ms", "noise_rms", "speech_peak"), CASES)
def test_find_prefix_end_trims_synthetic_announcements(
    text: str,
    leading_ms: float,
    noise_rms: float,
    speech_peak: float,
) -> None:
    """The cut lands between the end of the prefix and the start of the message."""
    prefix_match = ANNOUNCE_RE.match(text)
    assert prefix_match is not None
    prefix = prefix_match.group(0)
    prefix_word_count = len(prefix.split())

    pcm, spans = synthesize_speech(
        text,
        leading_ms=leading_ms,
        gaps_ms=_gaps_for(text, leading_ms),
        noise_rms=noise_rms,
        speech_peak=speech_peak,
    )

    offset = audio.find_prefix_end(pcm, RATE, WIDTH, CHANNELS, text, prefix, DEFAULT_OPTIONS)

    prefix_end_ms = spans[prefix_word_count - 1][1]
    message_start_ms = spans[prefix_word_count][0]
    cut_ms = offset / (RATE * WIDTH * CHANNELS / 1000.0)
    assert offset % FRAME_ALIGN == 0
    assert 0 <= offset < len(pcm)
    assert prefix_end_ms - 60.0 <= cut_ms <= message_start_ms + 80.0


def test_find_prefix_end_stereo_matches_mono() -> None:
    """Stereo input averages channels and returns a frame-aligned offset."""
    text = "announce we are leaving in five minutes"
    prefix = _announce_prefix(text)
    pcm, spans = synthesize_speech(
        text,
        leading_ms=300.0,
        gaps_ms=_gaps_for(text, 300.0),
        noise_rms=80.0,
        seed=4,
    )
    mono_offset = audio.find_prefix_end(pcm, RATE, WIDTH, 1, text, prefix, DEFAULT_OPTIONS)

    mono = np.frombuffer(pcm, dtype="<i2")
    stereo = np.repeat(mono[:, None], 2, axis=1).reshape(-1).astype("<i2").tobytes()
    stereo_offset = audio.find_prefix_end(stereo, RATE, WIDTH, 2, text, prefix, DEFAULT_OPTIONS)

    assert stereo_offset == mono_offset * 2
    assert stereo_offset % (WIDTH * 2) == 0
    prefix_end_ms = spans[0][1]
    message_start_ms = spans[1][0]
    cut_ms = stereo_offset / (RATE * WIDTH * 2 / 1000.0)
    assert prefix_end_ms - 60.0 <= cut_ms <= message_start_ms + 80.0


def test_find_prefix_end_silent_input_falls_back() -> None:
    """Silent input uses the fallback trim without crashing."""
    pcm = bytes(RATE * WIDTH * 2)
    text = "tell everyone dinner is ready"
    prefix = _announce_prefix(text)

    offset = audio.find_prefix_end(pcm, RATE, WIDTH, CHANNELS, text, prefix, DEFAULT_OPTIONS)
    fallback = audio.detect_smart_offset(pcm, RATE, WIDTH, CHANNELS, DEFAULT_OPTIONS)

    assert offset == fallback
    assert offset % FRAME_ALIGN == 0


def test_find_prefix_end_short_speech_falls_back() -> None:
    """Speech shorter than 300 ms uses the fallback trim without crashing."""
    pcm = _silence(50.0).astype("<i2").tobytes()
    t = np.arange(int(RATE * 0.12)) / RATE
    short_speech = (np.sin(2.0 * np.pi * 180.0 * t) * 10000.0).astype("<i2").tobytes()
    pcm += short_speech + _silence(50.0).astype("<i2").tobytes()
    text = "announce we are leaving in five minutes"
    prefix = _announce_prefix(text)

    offset = audio.find_prefix_end(pcm, RATE, WIDTH, CHANNELS, text, prefix, DEFAULT_OPTIONS)
    fallback = audio.detect_smart_offset(pcm, RATE, WIDTH, CHANNELS, DEFAULT_OPTIONS)

    assert offset == fallback
    assert offset % FRAME_ALIGN == 0


def test_find_prefix_end_ignores_fallback_options_on_transcript_path() -> None:
    """Min/max/fallback trim options only affect the fallback path."""
    text = "tell everyone dinner is ready"
    prefix = _announce_prefix(text)
    pcm, _spans = synthesize_speech(
        text,
        leading_ms=300.0,
        gaps_ms=_gaps_for(text, 300.0),
        noise_rms=80.0,
    )
    default_offset = audio.find_prefix_end(
        pcm, RATE, WIDTH, CHANNELS, text, prefix, DEFAULT_OPTIONS
    )
    custom_options = {
        **DEFAULT_OPTIONS,
        CONF_MIN_TRIM_MS: 5000,
        CONF_MAX_TRIM_MS: 10,
        CONF_FALLBACK_TRIM_MS: 5000,
    }
    custom_offset = audio.find_prefix_end(pcm, RATE, WIDTH, CHANNELS, text, prefix, custom_options)

    assert custom_offset == default_offset
