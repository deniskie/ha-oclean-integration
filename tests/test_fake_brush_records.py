"""Golden tests: the fake brush encoder must reproduce real *B# streams from logs/."""

from __future__ import annotations

import dataclasses
from datetime import datetime

import pytest

from tests.fake_brush.fixtures import STREAMS
from tests.fake_brush.records import ClockState, Session, encode_record, packetize_0307

RECORD = 42


def records_from_stream(packets: list[bytes]) -> list[bytes]:
    """Reassemble complete 42-byte records from a logged stream (header first)."""
    count = int.from_bytes(packets[0][5:7], "big")
    buf = packets[0][7:] + b"".join(packets[1:])
    complete = min(count, len(buf) // RECORD)
    return [buf[i * RECORD : (i + 1) * RECORD] for i in range(complete)]


def session_from_record(raw: bytes) -> Session:
    year = 2000 + raw[0] if raw[0] else 2026
    return Session(
        when=datetime(year, raw[1], raw[2], raw[3], raw[4], raw[5]),
        duration=int.from_bytes(raw[7:9], "big"),
        valid_duration=int.from_bytes(raw[9:11], "big"),
        score=None if raw[33] == 0xFF else raw[33],
        areas=tuple(raw[23:31]),
        pnum=raw[6],
    )


@pytest.mark.parametrize("key", ["y3p_full_1", "y3m_full_1", "y3mh_full_1"])
def test_packetize_reproduces_logged_stream(key):
    packets = STREAMS[key]
    records = records_from_stream(packets)
    assert packetize_0307(records, stale=packets[-1]) == packets


def test_packetize_reproduces_truncated_17_record_stream():
    """The device stopped after 473 bytes (11 complete records); compare what was captured."""
    packets = STREAMS["y3p_no_year_17"]
    records = records_from_stream(packets)
    assert len(records) == 11
    built = packetize_0307(records)
    assert built[0][7:] == packets[0][7:]
    assert built[1:23] == packets[1:23]


@pytest.mark.parametrize("key", ["y3p_no_year_17", "y3p_full_1", "y3m_full_1", "y3mh_full_1"])
def test_encode_rebuilds_logged_record_from_fields(key):
    for raw in records_from_stream(STREAMS[key]):
        s = session_from_record(raw)
        clock = ClockState.NO_YEAR if raw[0] == 0 else ClockState.FULL
        assert encode_record(dataclasses.replace(s, base=raw), clock) == raw
        fresh = encode_record(s, clock)
        assert fresh[:11] == raw[:11]
        assert fresh[23:31] == raw[23:31]
        assert fresh[33] == raw[33]


def test_empty_stream_header_matches_log():
    logged = STREAMS["y3m_empty"]
    assert packetize_0307([], stale=logged[0]) == logged


def test_empty_stream_without_stale_is_zero_padded():
    assert packetize_0307([]) == [bytes.fromhex("03072a42230000") + bytes(13)]


def test_never_set_clock_zeroes_date():
    rec = encode_record(Session(datetime(2026, 12, 2, 7, 39, 12), duration=180), ClockState.NEVER_SET)
    assert rec[0:3] == b"\x00\x00\x00"
    assert rec[3:6] == bytes([7, 39, 12])


def test_no_year_clock_keeps_month_and_day():
    rec = encode_record(Session(datetime(2026, 12, 2, 7, 39, 12), duration=180), ClockState.NO_YEAR)
    assert rec[0:3] == bytes([0, 12, 2])


def test_full_clock_encodes_year_offset():
    rec = encode_record(Session(datetime(2026, 12, 2, 7, 39, 12), duration=180), ClockState.FULL)
    assert rec[0] == 26


def test_absent_score_is_ff_and_valid_duration_defaults_to_duration():
    rec = encode_record(Session(datetime(2026, 3, 1, 8, 0, 0), duration=150), ClockState.FULL)
    assert rec[33] == 0xFF
    assert rec[7:11] == bytes.fromhex("00960096")


def test_short_record_is_24_bytes_with_ff_tail():
    rec = encode_record(Session(datetime(2026, 3, 1, 8, 0, 0), duration=120, short=True), ClockState.FULL)
    assert len(rec) == 24
    assert rec[17:] == b"\xff" * 7


def test_packets_never_exceed_20_bytes_and_carry_every_record_byte():
    recs = [encode_record(Session(datetime(2026, 3, 1, 8, i, 0), duration=120), ClockState.FULL) for i in range(17)]
    packets = packetize_0307(recs)
    assert all(len(p) == 20 for p in packets)
    assert packets[0][5:7] == (17).to_bytes(2, "big")
    payload = packets[0][7:] + b"".join(packets[1:])
    assert payload[: 17 * RECORD] == b"".join(recs)
