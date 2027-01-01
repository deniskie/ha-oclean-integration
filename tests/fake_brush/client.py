"""Drop-in replacement for ``BleakClient`` that talks to a ``FakeOcleanBrush``.

Replies are delivered asynchronously (``loop.call_soon``) to the handler
subscribed for their characteristic, as a real BLE stack would deliver
notifications. Replies for characteristics nobody subscribed to are lost.
On OCLEANA1 (fbb86 without CCCD) a READ of fbb86 returns no data, as every
READ fallback in logs/oclean_ble_air1_issue7.log does.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from bleak import BleakError

from custom_components.oclean_ble.const import (
    BATTERY_CHAR_UUID,
    CHANGE_INFO_UUID,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
    SEND_BRUSH_CMD_UUID,
)
from tests.fake_brush.device import FakeOcleanBrush

Handler = Callable[[Any, bytearray], Any]


class FakeBleakClient:
    """The subset of ``BleakClient`` the coordinator uses."""

    def __init__(self, brush: FakeOcleanBrush) -> None:
        self.brush = brush
        self.is_connected = True
        self._handlers: dict[str, Handler] = {}
        self.handler_errors: list[Exception] = []  # call_soon would only log them
        self.missing_chars = brush.take_missing_chars()
        self.clear_cache = AsyncMock(return_value=True)
        # _clear_cccd exits early when the characteristic is unknown (as in _make_bleak_client).
        self.services = MagicMock()
        self.services.get_characteristic.return_value = None
        for name in (
            "write_gatt_char",
            "start_notify",
            "stop_notify",
            "write_gatt_descriptor",
            "read_gatt_char",
            "disconnect",
        ):
            setattr(self, name, AsyncMock(wraps=getattr(self, f"_{name}")))

    def _check_cached(self, uuid: str) -> None:
        if uuid in self.missing_chars:
            raise BleakError(f"Characteristic {uuid} was not found!")

    async def _write_gatt_char(self, uuid: str, data: bytes | bytearray, response: bool = False) -> None:
        self._check_cached(str(uuid))
        loop = asyncio.get_running_loop()
        for reply_uuid, payload in self.brush.handle_write(str(uuid), bytes(data)):
            loop.call_soon(self._deliver, reply_uuid, payload)

    def _deliver(self, uuid: str, payload: bytes) -> None:
        handler = self._handlers.get(uuid)
        if handler is not None:
            try:
                handler(uuid, bytearray(payload))
            except Exception as err:  # noqa: BLE001 – re-raised by the harness
                self.handler_errors.append(err)

    async def _start_notify(self, uuid: str, handler: Handler) -> None:
        uuid = str(uuid)
        self._check_cached(uuid)
        profile = self.brush.profile
        if uuid == SEND_BRUSH_CMD_UUID:
            raise BleakError("Operation is not supported")
        if uuid == CHANGE_INFO_UUID or (uuid == RECEIVE_BRUSH_UUID and not profile.has_receive_brush):
            raise BleakError(f"Characteristic {uuid} not found")
        if uuid == READ_NOTIFY_CHAR_UUID and not profile.fbb86_has_cccd:
            raise BleakError("No CCCD")
        self._handlers[uuid] = handler

    async def _stop_notify(self, uuid: str) -> None:
        self._handlers.pop(str(uuid), None)

    async def _write_gatt_descriptor(self, handle: Any, data: bytes | bytearray) -> None:
        return None

    async def _read_gatt_char(self, uuid: str) -> bytearray:
        uuid = str(uuid)
        self._check_cached(uuid)
        if uuid == BATTERY_CHAR_UUID:
            return bytearray([self.brush.battery & 0xFF])
        if uuid == READ_NOTIFY_CHAR_UUID:
            return bytearray()
        value = self.brush.dis(uuid)
        if value is None:
            raise BleakError(f"Characteristic {uuid} not found")
        return bytearray(value)

    async def _disconnect(self) -> None:
        self.is_connected = False
        self._handlers.clear()
        self.brush.disconnect()
