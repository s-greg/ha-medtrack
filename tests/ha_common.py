"""Test helpers from whichever Home Assistant test package is installed.

Home Assistant 2026.11+ ships the official `pytest-homeassistant` package.
Our minimum, 2026.10, only has `pytest-homeassistant-custom-component`
(discontinued after 2026.10.4). Both provide the same helpers; the tests
import them from here so one test suite runs on both.
"""

from __future__ import annotations

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_capture_events,
        async_fire_time_changed,
        async_mock_service,
    )
except ImportError:  # Home Assistant 2026.10
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_capture_events,
        async_fire_time_changed,
        async_mock_service,
    )

__all__ = [
    "MockConfigEntry",
    "async_capture_events",
    "async_fire_time_changed",
    "async_mock_service",
]
