"""Tests for audio helpers."""

from __future__ import annotations

import math
import struct

from custom_components.z_voice_tell_everyone import audio
from custom_components.z_voice_tell_everyone.const import (
    CONF_TRIANGLE_DURATION_MS,
    CONF_TRIANGLE_VOLUME,
    DEFAULT_OPTIONS,
    DEFAULT_TRIANGLE_BASE_FREQ,
    DEFAULT_TRIANGLE_DURATION_MS,
    DEFAULT_TRIANGLE_VOLUME,
)

from .conftest import make_sine_pcm


def _peak(pcm: bytes) -> int:
    """Return the peak absolute sample of 16-bit mono PCM."""
    return max(abs(sample) for (sample,) in struct.iter_unpack("<h", pcm))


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


def test_triangle_length_matches_duration_and_minimum() -> None:
    """The triangle lasts the requested duration with a 200 ms minimum."""
    half_second = audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 500, 75)
    assert len(half_second) == int(16000 * 0.5) * 2
    clamped = audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 50, 75)
    assert len(clamped) == int(16000 * 0.2) * 2


def test_triangle_peak_follows_volume() -> None:
    """The triangle is normalized to the configured volume fraction."""
    quiet = _peak(audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 200, 25))
    half = _peak(audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 200, 50))
    full = _peak(audio.generate_triangle_pcm(16000, 2, 1, 2150.0, 200, 100))
    assert full == 32767
    assert abs(half - 0.5 * 32767) <= 1
    assert abs(quiet - 0.25 * 32767) <= 1
    assert quiet < half < full


def test_triangle_defaults() -> None:
    """The dinner triangle defaults to 2300 ms, 75% volume and 2150 Hz."""
    assert DEFAULT_TRIANGLE_DURATION_MS == 2300
    assert DEFAULT_TRIANGLE_VOLUME == 75
    assert DEFAULT_TRIANGLE_BASE_FREQ == 2150.0
    assert DEFAULT_OPTIONS[CONF_TRIANGLE_DURATION_MS] == 2300
    assert DEFAULT_OPTIONS[CONF_TRIANGLE_VOLUME] == 75


def test_chimes_reject_non_16bit_width() -> None:
    """Both chimes return empty bytes for unsupported sample widths."""
    assert audio.generate_triangle_pcm(16000, 1, 1, 2150.0, 2300, 75) == b""
    assert audio.generate_announce_chime_pcm(16000, 1, 1) == b""
    assert audio.generate_announce_chime_pcm(16000, 3, 1) == b""


def test_announce_chime_length_mono_and_stereo() -> None:
    """The announcement chime is 1.75 s of int16 frames for mono and stereo."""
    frames = int(16000 * 1.75)
    mono = audio.generate_announce_chime_pcm(16000, 2, 1)
    stereo = audio.generate_announce_chime_pcm(16000, 2, 2)
    assert len(mono) == frames * 2
    assert len(stereo) == frames * 2 * 2

    mono_samples = struct.unpack(f"<{frames}h", mono)
    stereo_samples = struct.unpack(f"<{frames * 2}h", stereo)
    assert stereo_samples[0::2] == mono_samples
    assert stereo_samples[1::2] == mono_samples


def test_announce_chime_is_deterministic_and_cached() -> None:
    """The announcement chime is deterministic and cached."""
    first = audio.generate_announce_chime_pcm(16000, 2, 1)
    second = audio.generate_announce_chime_pcm(16000, 2, 1)
    assert first == second
    assert first
    assert any(byte != 0 for byte in first)
    assert audio.generate_announce_chime_pcm(16000, 2, 1) is first


def test_announce_chime_peak_is_three_quarters_full_scale() -> None:
    """The announcement chime peaks at 0.75 of full scale."""
    pcm = audio.generate_announce_chime_pcm(16000, 2, 1)
    assert abs(_peak(pcm) - 0.75 * 32767) <= 1


def _loudness_db(pcm: bytes, rate: int = 16000, channels: int = 1) -> float:
    """Return the loudest-25% RMS loudness in dBFS for 16-bit PCM."""
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm[: (len(pcm) // 2) * 2])
    frame_samples = int(rate * 0.02) * channels
    frame_rms = []
    for start in range(0, len(samples), frame_samples):
        frame = samples[start : start + frame_samples]
        frame_rms.append(math.sqrt(sum(s * s for s in frame) / len(frame)) / 32768.0)
    loudest = sorted(frame_rms, reverse=True)[: max(1, len(frame_rms) // 4)]
    loudness = math.sqrt(sum(value * value for value in loudest) / len(loudest))
    return 20.0 * math.log10(loudness)


def test_normalize_voice_boosts_quiet_speech_like_input() -> None:
    """Quiet speech with silent gaps is brought to about -13 dBFS."""
    speech = make_sine_pcm(16000, 200, 440.0, 0.05 * 32767)
    gap = bytes(200 * 32)
    pcm = speech + gap + speech + gap + speech + gap + speech + gap
    out = audio.normalize_voice_pcm(pcm, 16000, 2, 1)

    assert len(out) == len(pcm)
    assert out != pcm
    assert abs(_loudness_db(out) - (-13.0)) < 0.1
    assert _peak(out) > _peak(pcm)


def test_normalize_voice_turns_down_loud_input() -> None:
    """Loud input is reduced toward the loudness target."""
    pcm = make_sine_pcm(16000, 400, 440.0, 0.9 * 32767)
    out = audio.normalize_voice_pcm(pcm, 16000, 2, 1)

    assert len(out) == len(pcm)
    assert abs(_loudness_db(out) - (-13.0)) < 0.1
    assert _peak(out) < _peak(pcm)


def test_normalize_voice_respects_peak_ceiling() -> None:
    """A peaky signal is limited to 0.89 full scale despite the loudness target."""
    samples = [0] * 320
    samples[0] = 32767
    pcm = struct.pack("<320h", *samples)
    out = audio.normalize_voice_pcm(pcm, 16000, 2, 1)

    assert len(out) == len(pcm)
    assert _peak(out) <= audio.VOICE_PEAK_CEILING * 32768
    assert abs(_peak(out) - audio.VOICE_PEAK_CEILING * 32767) <= 1


def test_normalize_voice_caps_gain_for_near_silent_input() -> None:
    """Near-silent input is boosted by no more than the 16x maximum gain."""
    pcm = struct.pack("<320h", *([1] * 320))
    out = audio.normalize_voice_pcm(pcm, 16000, 2, 1)

    samples = struct.unpack("<320h", out)
    assert max(samples) == 16
    assert min(samples) == 16


def test_normalize_voice_leaves_zero_and_unsupported_width_unchanged() -> None:
    """All-zero PCM, empty input and non-16-bit widths are returned unchanged."""
    zero = bytes(640)
    assert audio.normalize_voice_pcm(zero, 16000, 2, 1) == zero
    assert audio.normalize_voice_pcm(b"", 16000, 2, 1) == b""
    pcm = bytes(range(1, 101))
    assert audio.normalize_voice_pcm(pcm, 16000, 1, 1) == pcm
    assert audio.normalize_voice_pcm(pcm, 16000, 3, 1) == pcm


def test_normalize_voice_handles_stereo_and_preserves_length() -> None:
    """Stereo input is normalized per interleaved frame without changing its length."""
    mono = struct.unpack("<1600h", make_sine_pcm(16000, 100, 440.0, 0.05 * 32767))
    stereo = struct.pack("<3200h", *(value for sample in mono for value in (sample, sample)))
    out = audio.normalize_voice_pcm(stereo, 16000, 2, 2)

    assert len(out) == len(stereo)
    assert abs(_loudness_db(out, 16000, 2) - (-13.0)) < 0.1
    decoded = struct.unpack("<3200h", out)
    assert decoded[0::2] == decoded[1::2]
    assert _peak(out) > _peak(stereo)

    partial = struct.pack("<700h", *([100] * 700))
    out_partial = audio.normalize_voice_pcm(partial, 16000, 2, 1)
    assert len(out_partial) == len(partial)

    odd = bytes(range(1, 101))
    assert len(audio.normalize_voice_pcm(odd, 16000, 2, 1)) == len(odd)
