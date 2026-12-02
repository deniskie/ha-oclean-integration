"""Fake brush state machine: APK command table, reply characteristics, clock quirks."""

from __future__ import annotations

from datetime import datetime

from custom_components.oclean_ble.const import (
    DATA_BATTERY,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
    SEND_BRUSH_CMD_UUID,
    WRITE_CHAR_UUID,
)
from custom_components.oclean_ble.parser import parse_notification
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.profiles import PROFILES
from tests.fake_brush.records import ClockState, encode_record


def brush(model="OCLEANY3P", **kw):
    return FakeOcleanBrush(PROFILES[model], now=lambda: datetime(2026, 12, 2, 7, 30), **kw)


def test_0307_returns_stream_on_fbb90_and_keeps_sessions():
    b = brush()
    b.brush(duration=120, score=90)
    replies = b.handle_write(SEND_BRUSH_CMD_UUID, bytes.fromhex("0307"))
    assert replies[0][0] == RECEIVE_BRUSH_UUID
    assert replies[0][1][:7] == bytes.fromhex("03072a42230001")
    assert len(b.sessions) == 1


def test_0202_clears_sessions():
    b = brush()
    b.brush(duration=120)
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0202")) == [
        (READ_NOTIFY_CHAR_UUID, bytes.fromhex("02024f4b"))
    ]
    assert b.sessions == []


def test_0307_on_fbb85_is_misrouted():
    b = brush()
    b.brush(duration=120)
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0307")) == []
    assert b.command_log[-1].outcome == "misrouted"


def test_y3pb_0201_sets_clock_until_disconnect():  # issue #155, 2026-12-02 08:59
    b = brush("OCLEANY3PB")
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0201") + bytes(8))
    assert b.clock is ClockState.FULL
    b.disconnect()
    assert b.clock is ClockState.NEVER_SET


def test_y3pb_020e_is_ignored():
    b = brush("OCLEANY3PB")
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("020e") + bytes(4)) == []
    assert b.command_log[-1].outcome == "ignored"


def test_other_models_keep_clock_after_disconnect():
    b = brush("OCLEANY3M")
    b.disconnect()
    assert b.clock is ClockState.FULL


def test_binding_success_is_acked():
    b = brush("OCLEANY3PB")
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("021302")) == [
        (READ_NOTIFY_CHAR_UUID, bytes.fromhex("02134f4b"))
    ]


def test_0303_reports_current_battery():
    b = brush(battery=42)
    ((uuid, frame),) = b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0303"))
    assert uuid == READ_NOTIFY_CHAR_UUID
    assert parse_notification(frame)[DATA_BATTERY] == 42


def test_0308_is_unknown_for_type1():
    b = brush()
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0308")) == []
    assert b.command_log[-1].outcome == "unknown"


def test_empty_after_clear_has_leftover_of_last_record():
    b = brush()
    s = b.brush(duration=180, score=66)
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    ((_, header),) = b.handle_write(SEND_BRUSH_CMD_UUID, bytes.fromhex("0307"))
    assert header[5:7] == b"\x00\x00"
    assert header[7:20] == encode_record(s, b.clock)[:13]


def test_record_keeps_clock_state_of_brush_time():  # issue #155: pre-calibration records stay 00 00
    b = brush("OCLEANY3PB")
    b.brush(duration=120)
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0201") + bytes(8))
    header = b.handle_write(SEND_BRUSH_CMD_UUID, bytes.fromhex("0307"))[0][1]
    assert b.clock is ClockState.FULL
    assert header[7:10] == b"\x00\x00\x00"


def test_unlisted_02xx_is_unknown():
    b = brush()
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0203")) == []
    assert b.command_log[-1].outcome == "unknown"


def test_listed_apk_setting_is_acked():
    b = brush()
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0209") + bytes(2)) == [
        (READ_NOTIFY_CHAR_UUID, bytes.fromhex("02094f4b"))
    ]
