"""Oclean One (OCLEANX1) session records (issue #221).

Real device log (v1.7.0, FW 1.0.1.18, Rev.D, ESPHome proxy, 2026-12-19
20:09): the 0307 ``*B#`` stream announces 2 records of 40 bytes with a
big-endian Unix timestamp, the layout of the Oclean SE (APK 4.0.8 g/a1 →
``w.b.d()`` + ``androidx/fragment/app/q.java`` ``G()``). v1.7.0 split it into
42-byte C3385w0 records and imported nothing ("month must be in 1..12").

The brush clock in the 0302 reply (bytes 0-3) read the host time right after
the TYPE1 ``0201`` calibration, so the One gets no SE calibration.
"""

from __future__ import annotations

import asyncio

from custom_components.oclean_ble.const import (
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
    a1_local_score,
    parse_one_record,
    parse_se_record,
    split_t1_records,
)
from custom_components.oclean_ble.protocol import (
    TYPE1,
    allows_short_records,
    device_switch_keys,
    has_device_brush_head,
    has_unix_records,
    is_known_model,
    is_se_model,
    protocol_for_model,
    supports_brush_head_max,
)
from custom_components.oclean_ble.reassembly import record_size_for_model, select_t1_parser
from custom_components.oclean_ble.select import _schemes_for_model
from tests.test_coordinator import _make_coordinator

# Verbatim fbb90 notifications from the device log, in order.
_STREAM = [
    "03072a422300026b24756c200096009613104200",
    "00ffff5c14241910ffffffffffffffffffff5348",
    "f401f5f13affff6b24f1d1200096009618153900",
    "00ffff64171e131bffffffffffffffffffff5248",
    "f405f3f733ffff6b1f20052000960096140e4300",
]
_SETTINGS = [
    "0302231d6b26d67800000002003e012001008b56",
    "03021a0c1314092f00010f0000",
]
_SESSION_1_TS = 0x6B24756C  # 2026-12-17 23:51:08 UTC
_SESSION_2_TS = 0x6B24F1D1  # 2026-12-18 08:41:53 UTC
_BRUSH_CLOCK_TS = 0x6B26D678  # 2026-12-19 19:09:44 UTC (host: 20:09:47 CET)


def _records() -> list[bytes]:
    buf = b"".join(bytes.fromhex(p) for p in _STREAM)[7:]  # strip 0307 *B# + count
    return split_t1_records(buf, allow_short=False, record_size=SE_RECORD_SIZE)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def test_stream_splits_into_40_byte_records():
    records = _records()
    # 2 announced records; the last packet already starts a third (13 bytes), dropped.
    assert [r[0:4].hex() for r in records] == ["6b24756c", "6b24f1d1"]
    assert all(len(r) == SE_RECORD_SIZE for r in records)


def test_session_fields():
    first, second = (parse_one_record(r) for r in _records())
    assert first[DATA_LAST_BRUSH_TIME] == _SESSION_1_TS
    assert second[DATA_LAST_BRUSH_TIME] == _SESSION_2_TS
    for rec in (first, second):
        assert rec[DATA_LAST_BRUSH_PNUM] == 32
        assert rec[DATA_LAST_BRUSH_DURATION] == 150
        assert rec[DATA_LAST_BRUSH_DURATION_SCHEDULED] == 150
    assert first[DATA_LAST_BRUSH_PRESSURE_RATIO] == [19, 16, 66, 0, 0]
    assert second[DATA_LAST_BRUSH_PRESSURE_RATIO] == [24, 21, 57, 0, 0]


def test_score_includes_gesture_code():
    """Byte 16 (gestureCode, q.java:438) varies on the One (92, 100) and counts like on the Air 1."""
    record = _records()[0]
    assert record[16] == 92
    expected = a1_local_score(32, 150, 150, [19, 16, 66, 0, 0], 92)
    assert parse_one_record(record)[DATA_LAST_BRUSH_SCORE] == expected
    # The SE parser ignores the gesture byte, so the One scores 92 // 20 = 4 points higher.
    assert parse_se_record(record)[DATA_LAST_BRUSH_SCORE] == min(expected - 4, 100)


def test_short_record_is_rejected():
    assert parse_one_record(_records()[0][:30]) == {}


# ---------------------------------------------------------------------------
# Model gates
# ---------------------------------------------------------------------------


def test_model_mapping():
    assert protocol_for_model("OCLEANX1") is TYPE1
    assert is_known_model("OCLEANX1")
    assert not is_known_model("OCLEANX1+")


def test_record_layout_helpers():
    assert has_unix_records("OCLEANX1")
    assert has_unix_records("OCLEANY2")
    assert not has_unix_records("OCLEANX1+")
    assert not has_unix_records(None)
    assert record_size_for_model("OCLEANX1") == SE_RECORD_SIZE
    assert allows_short_records("OCLEANX1") is False
    parse_fn, _name = select_t1_parser("OCLEANX1", bytes.fromhex(_STREAM[0])[7:])
    assert parse_fn is parse_one_record


def test_one_is_not_an_se_for_clock_calibration():
    assert not is_se_model("OCLEANX1")


def test_one_feature_gates():
    assert _schemes_for_model("OCLEANX1") is None
    assert not supports_brush_head_max("OCLEANX1")
    assert not has_device_brush_head("OCLEANX1")
    assert device_switch_keys("OCLEANX1", "Rev.D") == frozenset()


# ---------------------------------------------------------------------------
# Coordinator
# ---------------------------------------------------------------------------


def _feed(coord, packets: list[str]) -> tuple[dict, list]:
    collected: dict = {DATA_MODEL_ID: "OCLEANX1"}
    sessions: list = []
    handler, flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    for p in packets:
        handler(None, bytearray.fromhex(p))
    flush()
    return collected, sessions


def test_coordinator_imports_both_sessions():
    coord = _make_coordinator()
    collected, sessions = _feed(coord, _STREAM)
    assert sorted(s[DATA_LAST_BRUSH_TIME] for s in sessions) == [_SESSION_1_TS, _SESSION_2_TS]
    assert collected[DATA_LAST_BRUSH_TIME] == _SESSION_2_TS
    assert DATA_LAST_BRUSH_SCORE in collected


def test_coordinator_reads_no_se_clock():
    coord = _make_coordinator()
    collected, _ = _feed(coord, _SETTINGS)
    assert DATA_SE_CLOCK not in collected
    assert int.from_bytes(bytes.fromhex(_SETTINGS[0])[4:8], "big") == _BRUSH_CLOCK_TS
