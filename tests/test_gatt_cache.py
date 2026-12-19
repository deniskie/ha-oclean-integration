"""Incomplete host GATT cache: fbb89/fbb90 missing on a Type-1 brush (issue #216).

BlueZ sometimes keeps a service table without the session characteristics.
0307 then cannot be written and the poll used to report success with 0
sessions until HA was restarted.
"""

from __future__ import annotations

import pytest
from bleak import BleakError

from custom_components.oclean_ble.const import CMD_QUERY_RUNNING_DATA_T1
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.test_fake_brush_scenarios import fake, times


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
