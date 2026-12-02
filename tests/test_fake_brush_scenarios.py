"""End-to-end polls against the fake brush (#154, #155, #173).

Every scenario runs the real coordinator poll; only the BLE stack is replaced.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta

import pytest

from custom_components.oclean_ble.const import (
    DATA_BATTERY,
    DATA_LAST_BRUSH_TIME,
    DATA_MODEL_ID,
    WRITE_CHAR_UUID,
)
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.fake_brush.profiles import PROFILES
from tests.fake_brush.records import ClockState
from tests.integration_helpers import make_coordinator

KNOWN = ["OCLEANY3M", "OCLEANY3", "OCLEANY3P", "OCLEANY3MH", "OCLEANY3PB", "OCLEANX20", "OCLEANY5"]


def ticking(start=datetime(2026, 12, 1, 7, 30)):
    """A ``now`` that advances one minute per call."""
    state = {"t": start - timedelta(minutes=1)}

    def now():
        state["t"] += timedelta(minutes=1)
        return state["t"]

    return now


def fake(model, **kw):
    return FakeOcleanBrush(PROFILES[model], now=ticking(), **kw)


def times(result):
    return [x[DATA_LAST_BRUSH_TIME] for x in result.imported]


@pytest.mark.parametrize("model", KNOWN)
async def test_poll_leaves_sessions_on_brush(model):
    b = fake(model)
    b.brush(duration=120, score=90)
    await run_fake_poll(make_known_coordinator(model), b)
    assert len(b.sessions) == 1
    assert not any(w.data[:2] == b"\x02\x02" for w in b.command_log)


@pytest.mark.parametrize("model", KNOWN)
async def test_no_misrouted_writes(model):
    b = fake(model)
    await run_fake_poll(make_known_coordinator(model), b)
    assert [w for w in b.command_log if w.outcome == "misrouted"] == []


@pytest.mark.parametrize("model", ["OCLEANY3M", "OCLEANY3", "OCLEANY3P", "OCLEANY3MH"])
async def test_session_is_imported_with_its_time(model):
    b = fake(model)
    s = b.brush(duration=120, score=90)
    r = await run_fake_poll(make_known_coordinator(model), b)
    assert times(r) == [int(s.when.timestamp())]


async def test_y3pb_session_after_calibration_imports_with_correct_date():  # issue #155
    b = fake("OCLEANY3PB")
    coord = make_known_coordinator("OCLEANY3PB")
    await run_fake_poll(coord, b)  # calibrates via 020E
    assert b.clock is ClockState.FULL
    s = b.brush(duration=180, score=66)
    r = await run_fake_poll(coord, b)
    assert times(r) == [int(s.when.timestamp())]


async def test_never_set_clock_session_is_not_imported():  # Review Focus 5
    b = fake("OCLEANY3PB")
    b.brush(duration=180)
    b.profile = dataclasses.replace(b.profile, accepts_020e=False)
    r = await run_fake_poll(make_known_coordinator("OCLEANY3PB"), b)
    assert r.imported == []


async def test_short_and_long_records_import_in_order():  # issue #154
    b = fake("OCLEANY3M")
    whens = [b.brush(duration=120, short=(i == 1)).when for i in range(3)]
    r = await run_fake_poll(make_known_coordinator("OCLEANY3M"), b)
    assert times(r) == [int(t.timestamp()) for t in whens]


async def test_seventeen_sessions_all_import():  # Review Focus 3
    b = fake("OCLEANY3P")
    for _ in range(17):
        b.brush(duration=120)
    r = await run_fake_poll(make_known_coordinator("OCLEANY3P"), b)
    assert len(r.imported) == 17


async def test_never_used_brush_imports_nothing():  # Review Focus 2
    b = fake("OCLEANY3M")
    r = await run_fake_poll(make_known_coordinator("OCLEANY3M"), b)
    assert r.imported == []


async def test_cleared_brush_reports_last_session_inline_and_dedup_skips_it():  # Review Focus 2
    """count=0 header still carries the last record's first 13 bytes (logs/oclean_ble.log:18-21).

    The coordinator parses them as an inline session by design; an already
    imported session must not count as new.
    """
    b = fake("OCLEANY3M")
    s = b.brush(duration=60)
    coord = make_known_coordinator("OCLEANY3M")
    await run_fake_poll(coord, b)
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    r = await run_fake_poll(coord, b)
    assert times(r) == [int(s.when.timestamp())]
    assert coord._last_session_ts == int(s.when.timestamp())


async def test_second_poll_imports_nothing_new():  # Review Focus 4
    b = fake("OCLEANY3M")
    b.brush(duration=120)
    coord = make_known_coordinator("OCLEANY3M")
    first = await run_fake_poll(coord, b)
    second = await run_fake_poll(coord, b)
    assert len(first.imported) == 1
    assert [x for x in second.imported if x[DATA_LAST_BRUSH_TIME] > coord._last_session_ts] == []


@pytest.mark.parametrize("model", KNOWN)
async def test_fresh_coordinator_detects_model_and_destroys_nothing(model):  # spec decision 2
    b = fake(model)
    b.brush(duration=120)
    coord = make_coordinator("AA:BB:CC:DD:EE:FF", "Fake")
    await run_fake_poll(coord, b)
    assert coord._last_raw.get(DATA_MODEL_ID) == model
    assert len(b.sessions) == 1


async def test_a1_battery_and_state():  # spec decision 3
    b = fake("OCLEANA1", battery=55)
    r = await run_fake_poll(make_known_coordinator("OCLEANA1"), b)
    assert r.data[DATA_BATTERY] == 55
