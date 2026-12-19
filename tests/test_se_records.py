"""Oclean SE (OCLEANY2) session records, clock and calibration.

Real device log (FW 1.0.0.7, Rev.D, ESPHome proxy, 2026-12-10 13:10):
the 0307 ``*B#`` stream holds five 40-byte records whose bytes 0-3 are a
big-endian Unix timestamp. One is a real 2-minute session (2026-12-09
23:22:37 local, 120 s), four are short test runs (12/22/24/1 s) stamped by
a reset brush clock (2016-05-27, the factory default).

The 27-byte '#'-framed 0302 reply starts with the brush clock (Unix BE). It
read 2016-05-27 04:24:30/31 0.6 s after every TYPE1 ``0201`` calibration,
i.e. ``0201`` + datetime resets the SE clock instead of setting it.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock

import pytest

from custom_components.oclean_ble.const import (
    CMD_CALIBRATE_TIME_PREFIX,
    CMD_CALIBRATE_TIME_T1_PREFIX,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_PNUM,
    DATA_LAST_BRUSH_PRESSURE_RATIO,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    DATA_MODEL_ID,
    DATA_SE_CLOCK,
)
from custom_components.oclean_ble.parser import (
    SE_RECORD_SIZE,
    parse_se_clock,
    parse_se_record,
    split_t1_records,
)
from custom_components.oclean_ble.protocol import (
    SE_CLOCK_METHODS,
    TYPE1,
    allows_short_records,
    is_se_model,
)
from custom_components.oclean_ble.select import _schemes_for_model
from tests.test_coordinator import _make_coordinator

# Verbatim notifications from the device log (fbb90 / fbb86), in order.
_STREAM = [
    "03072a422300056b19d4ad000078007801025b08",
    "00ffff5affffffffffffffffffffffffffff4400",
    "e3ffffffffffff5747be1a000078000c64000000",
    "00ff0f5affffffffffffffffffffffffffff4380",
    "0bffffffffffff5747be934d009600161b1d2e00",
    "00ff0f5affffffffffffffffffffffffffff4380",
    "2900000000ffff5747be124d0096001819103607",
    "00ff0f5affffffffffffffffffffffffffff4380",
    "2900000000ffff5747bdf44d0096000164000000",
    "00ff0f5affffffffffffffffffffffffffff4380",
    "2900000000ffffffffffffffffffffffffffffff",
]
_SETTINGS = [
    "0302231d5747bdee00000000003e004dec000078",
    "03021a0c0a0d0a2500010f0000",
]
_REAL_SESSION_TS = 0x6B19D4AD  # 2026-12-09 22:22:37 UTC
_RESET_CLOCK_TS = 0x5747BDEE  # 2016-05-27 03:24:30 UTC


def _records() -> list[bytes]:
    buf = b"".join(bytes.fromhex(p) for p in _STREAM)[7:]  # strip 0307 *B# + count
    return split_t1_records(buf, allow_short=False, record_size=SE_RECORD_SIZE)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def test_stream_splits_into_five_40_byte_records():
    records = _records()
    assert len(records) == 5
    assert all(len(r) == SE_RECORD_SIZE for r in records)
    assert [r[0:4].hex() for r in records] == ["6b19d4ad", "5747be1a", "5747be93", "5747be12", "5747bdf4"]


def test_real_session_fields():
    rec = parse_se_record(_records()[0])
    assert rec[DATA_LAST_BRUSH_TIME] == _REAL_SESSION_TS
    assert rec[DATA_LAST_BRUSH_PNUM] == 0
    assert rec[DATA_LAST_BRUSH_DURATION] == 120
    assert rec[DATA_LAST_BRUSH_DURATION_SCHEDULED] == 120
    assert rec[DATA_LAST_BRUSH_PRESSURE_RATIO] == [1, 2, 91, 8, 0]
    assert 1 < rec[DATA_LAST_BRUSH_SCORE] <= 100


def test_sessions_from_reset_clock_are_dropped():
    assert [parse_se_record(r) for r in _records()[1:]] == [{}, {}, {}, {}]


def test_aborted_session_reports_brushed_time():
    """A 22 s run of the 150 s pNum-77 programme: valid=22, scheduled=150."""
    rec = bytearray(_records()[2])
    rec[0:4] = _REAL_SESSION_TS.to_bytes(4, "big")
    parsed = parse_se_record(bytes(rec))
    assert parsed[DATA_LAST_BRUSH_PNUM] == 77
    assert parsed[DATA_LAST_BRUSH_DURATION] == 22
    assert parsed[DATA_LAST_BRUSH_DURATION_SCHEDULED] == 150


def test_short_record_is_rejected():
    assert parse_se_record(_records()[0][:30]) == {}


def test_se_clock_from_settings_frame():
    frame = bytes.fromhex(_SETTINGS[0])[4:] + bytes.fromhex(_SETTINGS[1])[2:]
    assert len(frame) == 27
    assert parse_se_clock(frame) == _RESET_CLOCK_TS
    assert parse_se_clock(b"\x00\x00") is None
    assert parse_se_clock(b"\xff\xff\xff\xff") is None


def test_model_helpers():
    assert is_se_model("OCLEANY2")
    assert not is_se_model("OCLEANY2+")
    assert not is_se_model(None)
    assert allows_short_records("OCLEANY2") is False


def test_no_scheme_select_for_se():
    assert _schemes_for_model("OCLEANY2") is None
    assert _schemes_for_model("OCLEANY3M") is not None


# ---------------------------------------------------------------------------
# Coordinator: stream routing and clock read-back
# ---------------------------------------------------------------------------


def _feed(coord, packets: list[str]) -> tuple[dict, list]:
    collected: dict = {DATA_MODEL_ID: "OCLEANY2"}
    sessions: list = []
    handler, flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    for p in packets:
        handler(None, bytearray.fromhex(p))
    flush()
    return collected, sessions


def test_coordinator_parses_se_stream():
    coord = _make_coordinator()
    collected, sessions = _feed(coord, _STREAM)
    assert len(sessions) == 1
    assert sessions[0][DATA_LAST_BRUSH_TIME] == _REAL_SESSION_TS
    assert collected[DATA_LAST_BRUSH_DURATION] == 120
    assert DATA_LAST_BRUSH_SCORE in collected


def test_coordinator_reads_se_clock_from_0302():
    coord = _make_coordinator()
    collected, _ = _feed(coord, _SETTINGS)
    assert collected[DATA_SE_CLOCK] == _RESET_CLOCK_TS


def test_non_se_model_gets_no_se_clock():
    coord = _make_coordinator()
    collected: dict = {DATA_MODEL_ID: "OCLEANA1a"}
    handler, flush = coord._make_notification_handler(collected, [], set(), asyncio.Event())
    for p in _SETTINGS:
        handler(None, bytearray.fromhex(p))
    flush()
    assert DATA_SE_CLOCK not in collected


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------


def _se_coordinator(method_idx: int = 0):
    coord = _make_coordinator()
    coord._protocol = TYPE1
    coord._last_raw[DATA_MODEL_ID] = "OCLEANY2"
    coord._se_clock_method_idx = method_idx
    return coord


@pytest.mark.asyncio
async def test_se_calibration_uses_unix_timestamp_not_0201_datetime():
    coord = _se_coordinator(0)
    client = AsyncMock()
    before = int(time.time())
    await coord._calibrate_time(client)
    cmd = client.write_gatt_char.call_args.args[1]
    assert cmd[:2] == CMD_CALIBRATE_TIME_PREFIX
    assert len(cmd) == 6
    assert abs(int.from_bytes(cmd[2:], "big") - before) <= 2


@pytest.mark.asyncio
async def test_se_second_method_is_0201_with_unix_timestamp():
    coord = _se_coordinator(1)
    client = AsyncMock()
    await coord._calibrate_time(client)
    cmd = client.write_gatt_char.call_args.args[1]
    assert cmd[:2] == CMD_CALIBRATE_TIME_T1_PREFIX
    assert len(cmd) == 6


@pytest.mark.asyncio
async def test_se_last_method_sends_nothing():
    coord = _se_coordinator(len(SE_CLOCK_METHODS) - 1)
    client = AsyncMock()
    await coord._calibrate_time(client)
    client.write_gatt_char.assert_not_called()


@pytest.mark.asyncio
async def test_se_forced_sync_calibrates_even_after_methods_exhausted():
    coord = _se_coordinator(len(SE_CLOCK_METHODS) - 1)
    client = AsyncMock()
    await coord._calibrate_time(client, force=True)
    cmd = client.write_gatt_char.call_args.args[1]
    assert cmd[:2] == CMD_CALIBRATE_TIME_PREFIX


def _check(coord, clock: int) -> None:
    """Clock read-back after a poll that sent the current method."""
    coord._se_calibration_sent = SE_CLOCK_METHODS[coord._se_clock_method_idx]
    coord._check_se_clock({DATA_MODEL_ID: "OCLEANY2", DATA_SE_CLOCK: clock})


def test_clock_check_keeps_working_method():
    coord = _se_coordinator(0)
    coord._se_calibration_sent = "020e_unix"
    coord._check_se_clock({DATA_MODEL_ID: "OCLEANY2", DATA_SE_CLOCK: int(time.time()) - 3})
    assert coord._se_clock_method_idx == 0
    assert coord._se_clock_ok is True


def test_clock_check_advances_on_reset_clock():
    coord = _se_coordinator(0)
    _check(coord, _RESET_CLOCK_TS)
    assert coord._se_clock_method_idx == 1
    assert coord._se_clock_ok is False
    _check(coord, _RESET_CLOCK_TS)
    assert coord._se_clock_method_idx == 2
    # last method ("none") is kept
    _check(coord, _RESET_CLOCK_TS)
    assert coord._se_clock_method_idx == 2


def test_clock_check_does_not_advance_once_a_method_was_confirmed():
    """A later wrong reading (e.g. after a battery swap) must not drop a confirmed method."""
    coord = _se_coordinator(0)
    _check(coord, int(time.time()))
    _check(coord, _RESET_CLOCK_TS)
    assert coord._se_clock_method_idx == 0


def test_clock_check_ignores_other_models():
    coord = _se_coordinator(0)
    coord._check_se_clock({DATA_MODEL_ID: "OCLEANY3M", DATA_SE_CLOCK: _RESET_CLOCK_TS})
    assert coord._se_clock_method_idx == 0


def test_clock_check_does_not_judge_a_method_that_was_not_sent():
    """A failed write, or a first poll calibrated before the model was known,
    must not make the coordinator give up a method it never tried."""
    coord = _se_coordinator(0)
    coord._se_calibration_sent = None
    coord._check_se_clock({DATA_MODEL_ID: "OCLEANY2", DATA_SE_CLOCK: _RESET_CLOCK_TS})
    assert coord._se_clock_method_idx == 0
    assert coord._se_clock_ok is False


@pytest.mark.asyncio
async def test_first_poll_calibrates_se_from_dis_model():
    """_last_raw has no model before the first successful poll: the DIS model of
    this poll must select the SE calibration, not TYPE1's resetting 0201 datetime."""
    coord = _make_coordinator()
    coord._protocol = TYPE1
    coord._dis_model_id = "OCLEANY2"
    client = AsyncMock()
    await coord._calibrate_time(client)
    cmd = client.write_gatt_char.call_args.args[1]
    assert cmd[:2] == CMD_CALIBRATE_TIME_PREFIX
    assert len(cmd) == 6
    assert coord._se_calibration_sent == "020e_unix"


@pytest.mark.asyncio
async def test_failed_se_calibration_write_is_not_recorded():
    coord = _se_coordinator(0)
    client = AsyncMock()
    client.write_gatt_char.side_effect = TimeoutError
    await coord._calibrate_time(client)
    assert coord._se_calibration_sent is None


@pytest.mark.asyncio
async def test_forced_sync_uses_the_method_in_use():
    """Sync Time sends the method that works, not always the first one."""
    coord = _se_coordinator(1)
    client = AsyncMock()
    await coord._calibrate_time(client, force=True)
    cmd = client.write_gatt_char.call_args.args[1]
    assert cmd[:2] == CMD_CALIBRATE_TIME_T1_PREFIX
    assert len(cmd) == 6
    assert coord._se_calibration_sent is None  # a button press is not a poll
