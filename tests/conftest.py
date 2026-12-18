"""Shared fixtures for Z-Voice Tell Everyone tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Generator

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> Generator[None]:
    """Enable custom integrations."""
    yield


@pytest.fixture(autouse=True)
async def setup_homeassistant_component(hass: HomeAssistant) -> None:
    """Set up the core component that conversation (a dependency) needs."""
    assert await async_setup_component(hass, "homeassistant", {})


async def collect_chunks(chunks: list[bytes]) -> AsyncIterator[bytes]:
    """Yield chunks as an async stream."""
    for chunk in chunks:
        yield chunk


def make_sine_pcm(rate: int, ms: int, freq: float, amp: float) -> bytes:
    """Generate 16-bit mono little-endian sine wave PCM."""
    import math
    import struct

    samples = (rate * ms) // 1000
    out = bytearray()
    for i in range(samples):
        t = i / rate
        sample = int(amp * math.sin(2.0 * math.pi * freq * t))
        out.extend(struct.pack("<h", sample))
    return bytes(out)
