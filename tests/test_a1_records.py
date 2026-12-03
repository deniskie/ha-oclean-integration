"""Oclean Air 1 family session records (issue #162).

APK 4.0.8 handler g/f mode 1 (OCLEANA1, A1a-A1d), g/f.java:884-1023: the
``0307*B#`` stream arrives on fbb90 like on the X family, but each 42-byte
record has no score and a 12-zone gestureArray at bytes 19-29.

The app computes the score locally (og/b.java c(), APK 4.0.4 smali kg/b.c),
including a random 0-3 bonus; the integration always adds the maximum 3.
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
from custom_components.oclean_ble.parser import a1_local_score, parse_a1_record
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
    # pNum 3 has no plan -> plan 0 (levels "1"); p0=10 -> k=6
    # int((100 - 20*.15 - 20*.1 - 10*.15 - 4) * 112/120 * .95) = 79, + 2//20 + 3
    assert r[DATA_LAST_BRUSH_SCORE] == 82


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
    assert sessions[0][DATA_LAST_BRUSH_SCORE] == 82


def test_issue_162_session_scores_79():
    # Reporter's session: the app showed 77 (= 76 + random 1); we add the maximum 3.
    raw = bytes.fromhex("1a0c0216393720009600962b12280000ffff5affffffffffffffffffffffffffff35c81f1cfdfe32ffff")
    assert parse_a1_record(raw)[DATA_LAST_BRUSH_SCORE] == 79


def test_score_short_session_is_1():
    assert a1_local_score(32, 150, 5, [43, 18, 40, 0, 0], 90) == 1


def test_score_mostly_light_pressure_is_1():
    # pressureRatio bucket 0 >= 85 %: the app scores 1.
    assert a1_local_score(32, 150, 150, [90, 5, 5, 0, 0], 90) == 1


def test_score_without_pressure_data():
    # all buckets 0: int(valid/duration * 100 * 0.95), no gesture/random bonus
    assert a1_local_score(32, 150, 150, [0, 0, 0, 0, 0], 90) == 95
    assert a1_local_score(32, 150, 75, [0, 0, 0, 0, 0], 90) == 47


def test_score_k0_branch():
    # plan 0 (levels "1"), p0 = 5 <= 6 -> k = 0:
    # int(100 - 50*.15 - 0 - 0) = 92, + 40//20 + 3
    assert a1_local_score(0, 120, 120, [5, 50, 45, 0, 0], 40) == 97


def test_score_capped_at_100():
    assert a1_local_score(0, 120, 120, [0, 0, 100, 0, 0], 255) == 100


def test_score_zero_duration_is_none():
    assert a1_local_score(32, 0, 0, [43, 18, 40, 0, 0], 90) is None


def _java_offset(s: str, i19: int) -> int:
    """Literal transcription of the i24 branch in APK kg/b.c() (jadx of 4.0.4 smali)."""
    i24 = 21
    if "1" in s and "2" in s and "3" in s:
        if i19 <= 21:
            if 11 <= i19 < 21:
                i24 = 10
            elif i19 < 7 or i19 >= 10:
                i24 = 0
            else:
                i24 = 6
    elif "1" in s and "2" in s:
        if 7 <= i19 < 21:
            i24 = 6
        elif i19 <= 21:
            i24 = 0
    elif "1" in s and "3" in s:
        if 7 <= i19 < 10:
            i24 = 6
        elif i19 > 10:
            i24 = 10
        else:
            i24 = 0
    elif "2" in s and "3" in s:
        if 11 <= i19 < 21:
            i24 = 10
        elif i19 <= 21:
            i24 = 0
    elif "1" in s:
        i24 = 6 if i19 > 6 else 0
    elif "2" in s:
        if i19 <= 21:
            i24 = 0
    elif "3" not in s or i19 <= 10:
        i24 = 0
    else:
        i24 = 10
    return i24


def test_level_offset_matches_app_for_all_inputs():
    from custom_components.oclean_ble.parser import _a1_level_offset

    for levels in ("", "1", "2", "3", "12", "21", "13", "23", "123", "312"):
        for p0 in range(101):
            assert _a1_level_offset(levels, p0) == _java_offset(levels, p0), (levels, p0)
