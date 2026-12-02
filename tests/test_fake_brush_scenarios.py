"""End-to-end polls against the fake brush (#154, #155, #173).

Every scenario runs the real coordinator poll; only the BLE stack is replaced.
"""

from __future__ import annotations

import dataclasses
import time
from datetime import datetime, timedelta

import pytest

from custom_components.oclean_ble.const import (
    DATA_BATTERY,
    DATA_BRUSH_HEAD_DAYS,
    DATA_BRUSH_HEAD_USAGE,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    DATA_MODEL_ID,
    READ_NOTIFY_CHAR_UUID,
    WRITE_CHAR_UUID,
)
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.fake_brush.profiles import PROFILES
from tests.fake_brush.records import ClockState
from tests.integration_helpers import make_coordinator

KNOWN = ["OCLEANY3M", "OCLEANY3", "OCLEANY3P", "OCLEANY3MH", "OCLEANY3PB", "OCLEANX20", "OCLEANY5"]


def ticking(start=None):
    """A ``now`` that advances one minute per call, starting two hours ago.

    Relative to the real date: NO_YEAR records make the parser infer the year
    from the wall clock, so a fixed start date would break once it is a year old.
    """
    if start is None:
        start = datetime.now().replace(second=0, microsecond=0) - timedelta(hours=2)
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


async def test_y3pb_sends_app_identical_sequence():  # issue #155, APK 4.0.8 g/g.java
    b = fake("OCLEANY3PB")
    await run_fake_poll(make_known_coordinator("OCLEANY3PB"), b)
    sent = [w.data[:2].hex() for w in b.command_log]
    assert "020e" not in sent
    assert sent.index("0201") < sent.index("0213")


async def test_y3pb_session_after_calibration_imports_with_poll_time():  # issue #155
    """The Y3PB stores month=0 despite 0201: the poll time stands in for the date."""
    b = fake("OCLEANY3PB")
    coord = make_known_coordinator("OCLEANY3PB")
    await run_fake_poll(coord, b)  # calibrates via 0201, then disconnects
    b.brush(duration=180, score=66)
    before = int(time.time())
    r = await run_fake_poll(coord, b)
    assert len(r.imported) == 1
    assert before <= r.imported[0][DATA_LAST_BRUSH_TIME] <= int(time.time())
    assert r.imported[0][DATA_LAST_BRUSH_SCORE] == 66
    assert r.data[DATA_LAST_BRUSH_TIME] == r.imported[0][DATA_LAST_BRUSH_TIME]


async def test_y3pb_undated_session_is_imported_once():  # issue #155
    b = fake("OCLEANY3PB")
    coord = make_known_coordinator("OCLEANY3PB")
    await run_fake_poll(coord, b)
    b.brush(duration=180)
    assert len((await run_fake_poll(coord, b)).imported) == 1
    assert (await run_fake_poll(coord, b)).imported == []  # the brush keeps the record


async def test_y3pb_two_undated_sessions_between_polls_keep_their_order():  # issue #155
    b = fake("OCLEANY3PB")
    coord = make_known_coordinator("OCLEANY3PB")
    await run_fake_poll(coord, b)
    b.brush(duration=120, score=50)
    b.brush(duration=180, score=80)
    r = await run_fake_poll(coord, b)
    assert [s[DATA_LAST_BRUSH_SCORE] for s in r.imported] == [50, 80]
    assert times(r)[0] < times(r)[1]


async def test_session_brushed_before_calibration_is_not_imported():  # Review Focus 5, issue #155
    """Undated records already on the brush at the first poll have no known time."""
    b = fake("OCLEANY3PB")
    b.brush(duration=180)  # stored with month/day 0
    r = await run_fake_poll(make_known_coordinator("OCLEANY3PB"), b)
    assert r.imported == []


@pytest.mark.parametrize("model", ["OCLEANY3", "OCLEANY3P"])
async def test_no_year_record_imports_with_inferred_year(model):
    b = fake(model)
    s = b.brush(duration=120, score=90)  # stored before 0201: year byte 0x00
    r = await run_fake_poll(make_known_coordinator(model), b)
    assert times(r) == [int(s.when.timestamp())]


async def test_short_and_long_records_import_in_order():  # issue #154
    b = fake("OCLEANY3M")
    whens = [b.brush(duration=120, short=(i == 1)).when for i in range(3)]
    r = await run_fake_poll(make_known_coordinator("OCLEANY3M"), b)
    assert times(r) == [int(t.timestamp()) for t in whens]


async def test_seventeen_sessions_all_import():  # Review Focus 3
    b = fake("OCLEANY3P")
    for _ in range(17):
        b.brush(duration=120)
    whens = [s.when for s in b.sessions]
    r = await run_fake_poll(make_known_coordinator("OCLEANY3P"), b)
    assert times(r) == [int(t.timestamp()) for t in whens]


async def test_y3pb_settings_reply_sets_head_counter_and_switches():  # issue #154/#155
    b = fake("OCLEANY3PB")
    coord = make_known_coordinator("OCLEANY3PB")
    r = await run_fake_poll(coord, b)
    assert r.data[DATA_BRUSH_HEAD_USAGE] == 95
    assert r.data[DATA_BRUSH_HEAD_DAYS] == 70
    assert coord.area_remind is True
    assert coord.over_pressure is False


async def test_never_used_brush_imports_nothing():  # Review Focus 2
    b = fake("OCLEANY3M")
    r = await run_fake_poll(make_known_coordinator("OCLEANY3M"), b)
    assert r.imported == []


async def test_cleared_brush_reports_last_session_inline_and_dedup_skips_it():  # Review Focus 2
    """count=0 header still carries the last record's first 13 bytes (logs/oclean_ble.log:18-21).

    The coordinator parses them as an inline session by design; the already
    imported session must not be imported again.
    """
    b = fake("OCLEANY3M")
    s = b.brush(duration=60)
    coord = make_known_coordinator("OCLEANY3M")
    await run_fake_poll(coord, b)
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    r = await run_fake_poll(coord, b)
    assert r.imported == []
    assert coord._last_session_ts == int(s.when.timestamp())


async def test_second_poll_imports_nothing_new():  # Review Focus 4
    b = fake("OCLEANY3M")
    b.brush(duration=120)
    coord = make_known_coordinator("OCLEANY3M")
    first = await run_fake_poll(coord, b)
    second = await run_fake_poll(coord, b)
    assert len(first.imported) == 1
    assert second.imported == []


@pytest.mark.parametrize("model", KNOWN)
async def test_fresh_coordinator_detects_model_and_destroys_nothing(model):  # spec decision 2
    b = fake(model)
    b.brush(duration=120)
    coord = make_coordinator("AA:BB:CC:DD:EE:FF", "Fake")
    await run_fake_poll(coord, b)
    assert coord._last_raw.get(DATA_MODEL_ID) == model
    assert len(b.sessions) == 1


async def test_a1_battery_and_read_fallback():  # spec decision 3
    """Battery comes from 0x2A19; the fbb86 READ fallback runs but yields nothing (issue #7 log)."""
    b = fake("OCLEANA1", battery=55)
    r = await run_fake_poll(make_known_coordinator("OCLEANA1"), b)
    assert r.data[DATA_BATTERY] == 55
    r.client.read_gatt_char.assert_any_await(READ_NOTIFY_CHAR_UUID)


@pytest.mark.parametrize("model", KNOWN)
async def test_poll_sends_only_known_commands(model):
    b = fake(model)
    b.brush(duration=120)
    await run_fake_poll(make_known_coordinator(model), b)
    assert [w.data.hex() for w in b.command_log if w.outcome == "unknown"] == []
