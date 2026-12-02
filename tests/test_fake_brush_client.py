"""FakeBleakClient: async notification delivery and the real GATT error surface."""

from __future__ import annotations

import asyncio

import pytest
from bleak import BleakError

from custom_components.oclean_ble.const import (
    BATTERY_CHAR_UUID,
    CHANGE_INFO_UUID,
    DIS_MODEL_UUID,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
    SEND_BRUSH_CMD_UUID,
    WRITE_CHAR_UUID,
)
from tests.fake_brush.client import FakeBleakClient
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.profiles import PROFILES


async def test_reply_delivered_async_to_subscriber():
    b = FakeOcleanBrush(PROFILES["OCLEANY3P"])
    c = FakeBleakClient(b)
    got = []
    await c.start_notify(READ_NOTIFY_CHAR_UUID, lambda _s, d: got.append(bytes(d)))
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    assert got == []  # not synchronous
    await asyncio.sleep(0)
    assert got == [bytes.fromhex("02024f4b")]


async def test_reply_to_unsubscribed_char_is_dropped_not_replayed():
    b = FakeOcleanBrush(PROFILES["OCLEANY3P"])
    c = FakeBleakClient(b)
    got = []
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    await asyncio.sleep(0)
    await c.start_notify(READ_NOTIFY_CHAR_UUID, lambda _s, d: got.append(bytes(d)))
    await asyncio.sleep(0)
    assert got == []


async def test_stop_notify_stops_delivery():
    b = FakeOcleanBrush(PROFILES["OCLEANY3P"])
    c = FakeBleakClient(b)
    got = []
    await c.start_notify(READ_NOTIFY_CHAR_UUID, lambda _s, d: got.append(bytes(d)))
    await c.stop_notify(READ_NOTIFY_CHAR_UUID)
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0303"))
    await asyncio.sleep(0)
    assert got == []


async def test_fbb89_cannot_be_subscribed():
    c = FakeBleakClient(FakeOcleanBrush(PROFILES["OCLEANY3P"]))
    with pytest.raises(BleakError, match="not supported"):
        await c.start_notify(SEND_BRUSH_CMD_UUID, lambda *_: None)


async def test_change_info_not_found():
    c = FakeBleakClient(FakeOcleanBrush(PROFILES["OCLEANY3P"]))
    with pytest.raises(BleakError, match="not found"):
        await c.start_notify(CHANGE_INFO_UUID, lambda *_: None)


async def test_a1_has_no_receive_brush_and_no_fbb86_cccd():
    c = FakeBleakClient(FakeOcleanBrush(PROFILES["OCLEANA1"]))
    with pytest.raises(BleakError, match="not found"):
        await c.start_notify(RECEIVE_BRUSH_UUID, lambda *_: None)
    with pytest.raises(BleakError, match="CCCD"):
        await c.start_notify(READ_NOTIFY_CHAR_UUID, lambda *_: None)


async def test_dis_strings():
    c = FakeBleakClient(FakeOcleanBrush(PROFILES["OCLEANY3PB"]))
    assert bytes(await c.read_gatt_char(DIS_MODEL_UUID)) == b"OCLEANY3PB"


async def test_battery_read_follows_brush_state():
    b = FakeOcleanBrush(PROFILES["OCLEANY3M"], battery=64)
    c = FakeBleakClient(b)
    assert bytes(await c.read_gatt_char(BATTERY_CHAR_UUID)) == bytes([64])


async def test_a1_fbb86_read_is_empty():
    """Every READ fallback in logs/oclean_ble_air1_issue7.log (lines 18, 38) returns no data."""
    b = FakeOcleanBrush(PROFILES["OCLEANA1"], battery=55)
    c = FakeBleakClient(b)
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0303"))
    await asyncio.sleep(0)
    assert bytes(await c.read_gatt_char(READ_NOTIFY_CHAR_UUID)) == b""


async def test_calls_are_recorded_and_disconnect_clears_connection():
    c = FakeBleakClient(FakeOcleanBrush(PROFILES["OCLEANY3P"]))
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0303"), response=True)
    c.write_gatt_char.assert_awaited_once()
    assert c.services.get_characteristic(WRITE_CHAR_UUID) is None
    await c.disconnect()
    assert not c.is_connected


async def test_disconnect_reaches_the_brush():
    b = FakeOcleanBrush(PROFILES["OCLEANY3PB"])
    c = FakeBleakClient(b)
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0201") + bytes(8))
    await c.disconnect()
    assert b.clock.value == "never_set"
