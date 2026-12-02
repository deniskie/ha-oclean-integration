"""Oclean Air 1 family session records (issue #162).

APK 4.0.8 handler g/f mode 1 (OCLEANA1, A1a-A1d), g/f.java:884-1023: the
``0307*B#`` stream arrives on fbb90 like on the X family, but each 42-byte
record has no score and a 12-zone gestureArray at bytes 19-29.
"""

from __future__ import annotations

import asyncio
import datetime
import time

from custom_components.oclean_ble.const import (
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_GESTURE_ARRAY,
    DATA_LAST_BRUSH_GESTURE_CODE,
    DATA_LAST_BRUSH_PNUM,
    DATA_LAST_BRUSH_POWER_ARRAY,
    DATA_LAST_BRUSH_PRESSURE_RATIO,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    DATA_MODEL_ID,
)
from custom_components.oclean_ble.parser import parse_a1_record
from custom_components.oclean_ble.protocol import allows_short_records
from tests.fake_brush.records import packetize_0307
from tests.test_coordinator import _make_coordinator


def _a1_record() -> bytes:
    rec = bytearray(42)
    rec[0:6] = bytes([26, 11, 6, 17, 41, 55])  # 2026-11-06 17:41:55
    rec[6] = 3  # pNum
    rec[7:9] = (120).to_bytes(2, "big")  # scheduled
    rec[9:11] = (112).to_bytes(2, "big")  # valid
    rec[11:16] = bytes([10, 20, 40, 20, 10])  # pressureRatio
    rec[16] = 0xAA  # discarded by the app
    rec[17] = 36  # time-zone index
    rec[18] = 2  # gestureCode
    rec[19:30] = bytes(range(1, 12))  # 11 zone values
    rec[30:33] = bytes([0b00011011, 0xFF, 0x00])  # powerArray nibbles
    rec[33] = 77  # NOT a score on A1
    return bytes(rec)


def test_layout_matches_apk():
    r = parse_a1_record(_a1_record())
    expected_ts = int(time.mktime(datetime.datetime(2026, 11, 6, 17, 41, 55).timetuple()))
    assert r[DATA_LAST_BRUSH_TIME] == expected_ts
    assert r[DATA_LAST_BRUSH_PNUM] == 3
    assert r[DATA_LAST_BRUSH_DURATION] == 112
    assert r[DATA_LAST_BRUSH_DURATION_SCHEDULED] == 120
    assert r[DATA_LAST_BRUSH_PRESSURE_RATIO] == [10, 20, 40, 20, 10]
    assert r[DATA_LAST_BRUSH_GESTURE_CODE] == 2
    assert r[DATA_LAST_BRUSH_GESTURE_ARRAY] == [*range(1, 12), 0]
    assert r[DATA_LAST_BRUSH_POWER_ARRAY] == [0, 1, 2, 3, 3, 3, 3, 3, 0, 0, 0, 0]
    assert DATA_LAST_BRUSH_SCORE not in r


def test_invalid_date_is_rejected():
    rec = bytearray(_a1_record())
    rec[1] = 0  # month 0: brush clock not set
    assert parse_a1_record(bytes(rec)) == {}
    assert parse_a1_record(_a1_record()[:30]) == {}


def test_a1_slices_fixed_records():
    for model in ("OCLEANA1", "OCLEANA1a", "OCLEANA1d"):
        assert allows_short_records(model) is False


def test_coordinator_uses_a1_parser_for_air1a():
    coord = _make_coordinator()
    collected: dict = {DATA_MODEL_ID: "OCLEANA1a"}
    sessions: list = []
    handler, _flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    for p in packetize_0307([_a1_record()]):
        handler(None, bytearray(p))
    assert len(sessions) == 1
    assert sessions[0][DATA_LAST_BRUSH_DURATION] == 112
    assert DATA_LAST_BRUSH_SCORE not in sessions[0]
