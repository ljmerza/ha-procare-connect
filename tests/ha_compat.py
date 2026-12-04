"""Home Assistant test helpers from whichever test package is installed.

requirements_test.txt installs pytest-homeassistant (HA 2026.11 and newer).
requirements_test_min.txt installs pytest-homeassistant-custom-component, whose last
release is HA 2026.10. Drop the fallback once hacs.json's minimum is 2026.11 or newer.
"""

from __future__ import annotations

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        async_fire_time_changed,
        snapshot_platform,
    )
    from pytest_homeassistant.syrupy import HomeAssistantSnapshotExtension
    from pytest_homeassistant.test_util.aiohttp import (
        AiohttpClientMocker,
        AiohttpClientMockResponse,
    )
except ImportError:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
        snapshot_platform,
    )
    from pytest_homeassistant_custom_component.syrupy import HomeAssistantSnapshotExtension
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
        AiohttpClientMockResponse,
    )

__all__ = [
    "AiohttpClientMocker",
    "AiohttpClientMockResponse",
    "HomeAssistantSnapshotExtension",
    "MockConfigEntry",
    "async_fire_time_changed",
    "snapshot_platform",
]
