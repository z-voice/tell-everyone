"""Tests for audio helpers."""

from __future__ import annotations

import struct

from custom_components.z_voice_tell_everyone import audio
from custom_components.z_voice_tell_everyone.const import DEFAULT_OPTIONS

from .conftest import make_sine_pcm


def test_wav_header_has_expected_fields() -> None:
    """The WAV header matches the standard 44-byte PCM layout."""
    header = audio.create_wav_header(1000, 16000, 2, 1)
    assert len(header) == 44
    assert header[0:4] == b"RIFF"
    assert struct.unpack_from("<I", header, 4)[0] == 36 + 1000
    assert header[8:16] == b"WAVEfmt "
    assert struct.unpack_from("<I", header, 16)[0] == 16
    assert struct.unpack_from("<H", header, 20)[0] == 1
    assert struct.unpack_from("<H", header, 22)[0] == 1
    assert struct.unpack_from("<I", header, 24)[0] == 16000
    assert struct.unpack_from("<I", header, 28)[0] == 32000
    assert struct.unpack_from("<H", header, 32)[0] == 2
    assert struct.unpack_from("<H", header, 34)[0] == 16
    assert header[36:40] == b"data"
    assert struct.unpack_from("<I", header, 40)[0] == 1000


def test_render_wav_length_with_and_without_chime() -> None:
    """Rendering includes the chime only when supplied."""
    voice = bytes([1] * 320)
    clean = audio.render_wav(voice, 16000, 2, 1)
    assert len(clean) == 44 + len(voice)

    chime = audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 1500, 50)
    with_fx = audio.render_wav(voice, 16000, 2, 1, chime)
    assert len(with_fx) == 44 + len(chime) + len(voice)
    assert len(with_fx) > len(clean)
    assert with_fx[44 : 44 + len(chime)] == chime
    assert with_fx[44 + len(chime) :] == voice


def test_detect_smart_offset_finds_cut_after_silent_gap() -> None:
    """Smart trimming cuts before the silent gap following the first phrase."""
    pcm = make_sine_pcm(16000, 600, 440.0, 10000.0)
    pcm += bytes(200 * 32)
    pcm += make_sine_pcm(16000, 400, 440.0, 10000.0)
    offset = audio.detect_smart_offset(pcm, 16000, 2, 1, DEFAULT_OPTIONS)
    assert offset == 730 * 32


def test_detect_smart_offset_uses_fallback_without_gap() -> None:
    """Without a silence gap the fallback trim offset is used."""
    pcm = make_sine_pcm(16000, 1200, 440.0, 10000.0)
    offset = audio.detect_smart_offset(pcm, 16000, 2, 1, DEFAULT_OPTIONS)
    assert offset == 1000 * 32


def test_triangle_volume_zero_is_silent() -> None:
    """A volume of zero produces a non-empty all-zero chime."""
    pcm = audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 1500, 0)
    assert pcm
    assert all(byte == 0 for byte in pcm)


def test_triangle_chime_is_deterministic_and_cached() -> None:
    """The chime is deterministic for the same inputs."""
    first = audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 1500, 50)
    second = audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 1500, 50)
    assert first == second
    assert first
    assert any(byte != 0 for byte in first)
    assert audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 1500, 50) is first
    assert audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 1500, 50.0) is first
