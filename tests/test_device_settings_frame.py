"""0302 device settings arrive as a '#'-framed multi-packet reply (issue #154).

APK 4.0.8: every BLE handler reassembles 0302 with ``w/a.java`` ('#' + total
length byte, data = length - 2 bytes) and reads the same offsets from the data
(g/e, g/f, g/g, g/i): 11 pNum, 14-15 headUsedTimeLong, 16-21 device clock,
22 overPressure, 23 areaRemind, 24 tz, 25-26 headMaxTimeLong,
27-28 headUsedDays, 29-30 headUsedTimes, 31 deviceLanguage.
Continuation packets carry the 0302 prefix again.
"""

from __future__ import annotations

import asyncio

from custom_components.oclean_ble.const import (
    DATA_AREA_REMIND,
    DATA_BATTERY,
    DATA_BRUSH_HEAD_DAYS,
    DATA_BRUSH_HEAD_USAGE,
    DATA_BRUSH_MODE,
    DATA_OVER_PRESSURE,
)
from custom_components.oclean_ble.parser import parse_device_settings_frame
from tests.test_coordinator import _make_coordinator

# issue #161 (OCLEANA1a), 2026-11-06 17:41:55: both packets of one reply
A1A_PACKETS = [
    bytes.fromhex("0302231c6aee035300000000003e0020ec00014c"),
    bytes.fromhex("03021a0b0611293701010000"),
]
# issue #155 (OCLEANY3PB), 2026-12-02 07:37: second packet as posted by the
# reporter (data bytes 16-33). The first packet was not posted; its 16 data
# bytes are zero-filled here (assumed), with length 0x24 = 34 data bytes + 2.
Y3PB_SECOND = bytes.fromhex("03021a0c0207252700010f00f00046005f040001")
Y3PB_PACKETS = [bytes.fromhex("03022324") + bytes(16), Y3PB_SECOND]


def _data(packets):
    first, *rest = packets
    return first[4:] + b"".join(p[2:] for p in rest)


def test_y3pb_counters_from_real_bytes():
    r = parse_device_settings_frame(_data(Y3PB_PACKETS))
    assert r[DATA_BRUSH_HEAD_DAYS] == 0x46  # 70
    assert r[DATA_BRUSH_HEAD_USAGE] == 0x5F  # 95, counts up 95/96/97 across brushings
    assert r[DATA_OVER_PRESSURE] is False
    assert r[DATA_AREA_REMIND] is True


def test_no_battery_from_settings_frame():  # issue #161: 0x23 is '#', not 35 %
    assert DATA_BATTERY not in parse_device_settings_frame(_data(Y3PB_PACKETS))
    assert DATA_BATTERY not in parse_device_settings_frame(_data(A1A_PACKETS))


def test_pnum_is_the_mode():
    data = bytearray(34)
    data[11] = 7
    assert parse_device_settings_frame(bytes(data))[DATA_BRUSH_MODE] == 7


def test_short_a1a_frame_has_switches_but_no_counters():
    data = _data(A1A_PACKETS)
    assert len(data) == 26
    r = parse_device_settings_frame(data)
    assert r[DATA_OVER_PRESSURE] is True
    assert r[DATA_AREA_REMIND] is True
    assert DATA_BRUSH_HEAD_USAGE not in r
    assert DATA_BRUSH_HEAD_DAYS not in r


def _handler():
    coord = _make_coordinator()
    collected, sessions = {}, []
    handler, flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    return handler, flush, collected


def test_coordinator_reassembles_two_packet_reply():
    handler, _flush, collected = _handler()
    for p in Y3PB_PACKETS:
        handler(None, bytearray(p))
    assert collected[DATA_BRUSH_HEAD_USAGE] == 95
    assert collected[DATA_BRUSH_HEAD_DAYS] == 70
    assert DATA_BATTERY not in collected


def test_coordinator_flushes_incomplete_reply():
    handler, flush, collected = _handler()
    handler(None, bytearray(A1A_PACKETS[0]))
    assert DATA_AREA_REMIND not in collected
    flush()
    assert DATA_BRUSH_HEAD_USAGE not in collected  # only 16 of 26 bytes arrived


def test_coordinator_a1a_reply_sets_switches():
    handler, _flush, collected = _handler()
    for p in A1A_PACKETS:
        handler(None, bytearray(p))
    assert collected[DATA_AREA_REMIND] is True
    assert collected[DATA_OVER_PRESSURE] is True
    assert DATA_BATTERY not in collected


def test_new_header_restarts_unfinished_frame():
    # The first reply lost its continuation packet; the next reply must not be
    # appended to the old buffer (that shifts every offset).
    handler, _flush, collected = _handler()
    handler(None, bytearray(Y3PB_PACKETS[0]))
    for p in Y3PB_PACKETS:
        handler(None, bytearray(p))
    assert collected[DATA_BRUSH_HEAD_USAGE] == 95
    assert collected[DATA_BRUSH_HEAD_DAYS] == 70


def test_continuation_starting_with_hash_is_not_a_new_header():
    # Data byte 0x23 followed by a length that differs from the frame's own
    # length is plain continuation data.
    handler, _flush, collected = _handler()
    handler(None, bytearray(Y3PB_PACKETS[0]))
    handler(None, bytearray(bytes.fromhex("03022305") + Y3PB_SECOND[4:]))
    assert DATA_BRUSH_HEAD_USAGE in collected  # frame completed, not restarted
