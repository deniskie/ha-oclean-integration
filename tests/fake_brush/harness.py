"""Run ``OcleanCoordinator._poll_device`` against a ``FakeOcleanBrush``.

Unlike ``integration_helpers.run_poll`` nothing inside the poll is stubbed:
session pagination, notification waits and the A1 read fallback all run, and
only timings are shortened. ``import_new_sessions`` is recorded instead of
writing HA statistics.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, patch

from custom_components.oclean_ble.const import DATA_LAST_BRUSH_TIME, DATA_MODEL_ID
from custom_components.oclean_ble.coordinator import OcleanCoordinator
from tests.fake_brush.client import FakeBleakClient
from tests.fake_brush.device import FakeOcleanBrush
from tests.integration_helpers import make_coordinator, make_service_info

_MOD = "custom_components.oclean_ble.coordinator"
_SHORT_WAIT = 0.05
_TIMINGS = (
    "BLE_NOTIFICATION_WAIT",
    "BLE_NOTIFICATION_WAIT_NO_SUB",
    "BLE_ENRICHMENT_WAIT",
    "BLE_READ_FALLBACK_DELAY",
    "BLE_PAGINATION_TIMEOUT",
)
_real_sleep = asyncio.sleep


async def _yield_once(*_args: Any, **_kwargs: Any) -> None:
    """Replacement for ``asyncio.sleep``: no delay, but lets queued notifications run."""
    await _real_sleep(0)


@dataclass
class PollResult:
    data: Any
    imported: list[dict] = field(default_factory=list)  # sessions newer than last_session_ts
    client: FakeBleakClient | None = None
    clients: list[FakeBleakClient] = field(default_factory=list)  # one per connection


def make_known_coordinator(model_id: str) -> OcleanCoordinator:
    """A coordinator that already knows its model from an earlier DIS read."""
    coord = make_coordinator("AA:BB:CC:DD:EE:FF", "Fake")
    coord._last_raw[DATA_MODEL_ID] = model_id
    return coord


async def run_fake_poll(coord: OcleanCoordinator, brush: FakeOcleanBrush) -> PollResult:
    result = PollResult(data=None)

    async def _record_import(_hass, _slug, _name, sessions, last_ts):
        # same filter as statistics.import_new_sessions
        new = [s for s in sessions if s.get(DATA_LAST_BRUSH_TIME, 0) > last_ts]
        result.imported.extend(new)
        return max((s[DATA_LAST_BRUSH_TIME] for s in new), default=last_ts)

    async def _connect(*_args: Any, **_kwargs: Any) -> FakeBleakClient:
        result.client = FakeBleakClient(brush)
        result.clients.append(result.client)
        return result.client

    timing_patches = [patch(f"{_MOD}.{name}", _SHORT_WAIT) for name in _TIMINGS]
    with (
        patch(f"{_MOD}.bluetooth") as bt_mock,
        patch(f"{_MOD}.establish_connection", side_effect=_connect),
        patch(f"{_MOD}.asyncio.sleep", side_effect=_yield_once),
        patch(f"{_MOD}.import_new_sessions", new=AsyncMock(side_effect=_record_import)),
    ):
        for p in timing_patches:
            p.start()
        try:
            bt_mock.async_last_service_info.return_value = make_service_info(coord._mac)
            result.data = await coord._poll_device()
        finally:
            for p in timing_patches:
                p.stop()
    for client in result.clients:
        if client.handler_errors:
            raise client.handler_errors[0]
    return result


async def run_fake_action(coord: OcleanCoordinator, brush: FakeOcleanBrush, action: Any) -> FakeBleakClient | None:
    """Run a coordinator write action (``action(coord)`` coroutine) against *brush*."""
    clients: list[FakeBleakClient] = []

    async def _connect(*_args: Any, **_kwargs: Any) -> FakeBleakClient:
        clients.append(FakeBleakClient(brush))
        return clients[-1]

    with (
        patch(f"{_MOD}.bluetooth") as bt_mock,
        patch(f"{_MOD}.establish_connection", side_effect=_connect),
        patch(f"{_MOD}.asyncio.sleep", side_effect=_yield_once),
        patch.object(coord, "_save_store", new=AsyncMock()),
    ):
        bt_mock.async_last_service_info.return_value = make_service_info(coord._mac)
        await action(coord)
    return clients[-1] if clients else None
