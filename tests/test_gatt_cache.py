"""Incomplete host GATT cache: fbb89/fbb90 missing on a Type-1 brush (issue #216).

BlueZ sometimes keeps a service table without the session characteristics.
0307 then cannot be written and the poll used to report success with 0
sessions until HA was restarted.
"""

from __future__ import annotations

import asyncio
import dataclasses
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak import BleakError

from custom_components.oclean_ble.const import CMD_QUERY_RUNNING_DATA_T1, SEND_BRUSH_CMD_UUID
from custom_components.oclean_ble.protocol import TYPE1
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.fake_brush.profiles import PROFILES
from tests.test_fake_brush_scenarios import fake, ticking, times


def _sent_0307(brush) -> bool:
    return any(w.data == CMD_QUERY_RUNNING_DATA_T1 for w in brush.command_log)


async def test_stale_cache_is_cleared_and_poll_reconnects():
    b = fake("OCLEANY3P")
    s = b.brush(duration=120, score=90)
    b.stale_gatt_connections = 1

    r = await run_fake_poll(make_known_coordinator("OCLEANY3P"), b)

    assert len(r.clients) == 2
    r.clients[0].clear_cache.assert_awaited_once()
    assert times(r) == [int(s.when.timestamp())]


async def test_poll_fails_when_cache_stays_incomplete():
    b = fake("OCLEANY3M")
    b.brush(duration=120, score=90)
    b.stale_gatt_connections = 5
    coord = make_known_coordinator("OCLEANY3M")

    with pytest.raises(BleakError, match="fbb89"):
        await run_fake_poll(coord, b)
    assert not _sent_0307(b)


async def test_complete_cache_needs_one_connection():
    b = fake("OCLEANY3M")
    b.brush(duration=120, score=90)

    r = await run_fake_poll(make_known_coordinator("OCLEANY3M"), b)

    assert len(r.clients) == 1
    r.clients[0].clear_cache.assert_not_awaited()
    assert len(r.imported) == 1


async def test_unmapped_model_without_fbb89_still_polls():
    """An unmapped model (TYPE1 fallback) may really lack fbb89: no cache clear, no failure."""
    profile = dataclasses.replace(PROFILES["OCLEANY3M"], model_id="OCLEANZZ9")
    b = FakeOcleanBrush(profile, now=ticking())
    b.stale_gatt_connections = 5

    r = await run_fake_poll(make_known_coordinator("OCLEANZZ9"), b)

    assert len(r.clients) == 1
    r.clients[0].clear_cache.assert_not_awaited()


async def test_disconnect_mid_poll_is_not_a_stale_cache():
    """After a disconnect bleak reports every characteristic as not found."""
    coord = make_known_coordinator("OCLEANY3M")
    coord._protocol = TYPE1
    client = MagicMock()
    client.is_connected = False
    client.write_gatt_char = AsyncMock(side_effect=BleakError(f"Characteristic {SEND_BRUSH_CMD_UUID} was not found!"))
    received = asyncio.Event()
    received.set()

    await coord._send_query_commands(client, received)

    assert coord._missing_query_chars == set()
