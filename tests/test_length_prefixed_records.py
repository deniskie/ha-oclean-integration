"""Length-prefixed *B# records of APK handler g/v0 (OCLEANY3XB, issue #233) and the 0202 guard.

The record layout comes from APK 4.0.8 (w/b.java:151-215, androidx/fragment/app/q.java:542);
only the empty reply is taken from a device log.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta

import pytest

from custom_components.oclean_ble.const import (
    CMD_CLEAR_RUNNING_DATA,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_GESTURE_CODE,
    DATA_LAST_BRUSH_PNUM,
    DATA_LAST_BRUSH_PRESSURE_RATIO,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_BRUSH_ZONE_LEVELS,
    DATA_STORED_SESSIONS,
    RECEIVE_BRUSH_UUID,
)
from custom_components.oclean_ble.parser import is_undated_record, split_length_prefixed_records
from custom_components.oclean_ble.protocol import has_length_prefixed_records
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.fake_brush.profiles import PROFILES

HW_0010 = "HH\x00\x10\x00\x01"
# logged on an X Pro 20 (issue #37): count 0, length 0, then the newest session behind its own length
INLINE_REPLY_37 = bytes.fromhex("03072a422300000000003f1a030a0a38040300b4")
EMPTY_REPLY_233 = bytes.fromhex("03072a4223000000004f4303782c28034800021a")
START = datetime.now().replace(microsecond=0) - timedelta(hours=3)
ZONES = (20, 5, 4, 0, 18, 17, 16, 15)


def v0_record(when: datetime = START, profile_len: int = 24, areas=ZONES, score: int = 88) -> bytes:
    body = bytes([when.year - 2000, when.month, when.day, when.hour, when.minute, when.second, 73])
    body += (150).to_bytes(2, "big") + (120).to_bytes(2, "big")
    body += bytes([10, 60, 20, 8, 2, 0, 0])  # pressureRatio, unused, no time zone
    body += bytes(areas) + bytes([score, 1, 0, 3]) + bytes(range(profile_len))
    return (len(body) + 2).to_bytes(2, "big") + body


def reply(records: list[bytes], packet: int = 20, missing: int = 0) -> list[bytes]:
    data = b"".join(records)
    raw = b"\x03\x07*B#" + len(records).to_bytes(2, "big") + len(data).to_bytes(2, "big") + data
    raw = raw[: len(raw) - missing]
    return [raw[i : i + packet] for i in range(0, len(raw), packet)]


class RawReplyBrush(FakeOcleanBrush):
    """Answers 0307 with fixed packets."""

    def __init__(self, packets: list[bytes], model: str = "OCLEANY3XB", hw: str | None = HW_0010) -> None:
        super().__init__(dataclasses.replace(PROFILES["OCLEANY3M"], model_id=model, hw_revision=hw))
        self.packets = packets

    def _on_0307(self, _data):
        return "handled", [(RECEIVE_BRUSH_UUID, p) for p in self.packets]

    @property
    def cleared(self) -> bool:
        return any(w.data[:2] == CMD_CLEAR_RUNNING_DATA for w in self.command_log)


async def poll(brush: RawReplyBrush, clear: bool = True):
    coord = make_known_coordinator(brush.profile.model_id)
    coord._clear_after_import = clear
    return await run_fake_poll(coord, brush)


def x_record(when: datetime = START) -> bytes:
    """A 42-byte record of the other X models."""
    return split_length_prefixed_records(v0_record(when))[0]


def x_reply(records: list[bytes]) -> list[bytes]:
    raw = b"\x03\x07*B#" + len(records).to_bytes(2, "big") + b"".join(records)
    return [raw[i : i + 20] for i in range(0, len(raw), 20)]


@pytest.mark.parametrize(
    ("model", "hw", "expected"),
    [
        ("OCLEANY3XB", HW_0010, True),
        ("OCLEANY3XB", None, True),
        ("whatever", "HH\x00\x0c\x00\x01", True),
        ("whatever", "HH\x00\x05\x00\x01", True),
        ("whatever", "HH\x00\x07\x00\x01", True),
        ("OCLEANX20", None, True),
        ("OCLEANY3XB", "HH\x00\x00\x00\x00", True),  # 0000 is no code
        ("OCLEANY3D2", HW_0010, False),  # the app ignores this model's code
        ("OCLEANY3XB", "HH\x00\x0b\x00\x01", False),  # the hardware code wins
        ("OCLEANY3X", "HH\x00\x0b\x00\x01", False),
        ("OCLEANY3M", "Rev.D", False),
        (None, None, False),
    ],
)
def test_layout_selection(model, hw, expected):
    assert has_length_prefixed_records(model, hw) is expected


def test_splitting_stops_at_bad_or_incomplete_record():
    good = v0_record(profile_len=10)
    assert len(split_length_prefixed_records(good + v0_record(profile_len=0))) == 2
    assert len(split_length_prefixed_records(good + good[:-1])) == 1
    assert len(split_length_prefixed_records(good + b"\x00\x05" + good)) == 1
    assert split_length_prefixed_records(b"") == []


def test_undated_record():
    assert is_undated_record(bytes(42))
    assert is_undated_record(bytes.fromhex("0000010d1f1e") + bytes(36))  # issue #155: the day counts on
    assert is_undated_record(bytes([0]) + x_record()[1:])  # year 0 in a stream with years
    assert not is_undated_record(bytes([0]) + x_record()[1:], year_optional=True)
    assert not is_undated_record(x_record())
    assert is_undated_record(b"\xff" * 40, unix_time=True)
    assert is_undated_record(bytes(40), unix_time=True)
    assert not is_undated_record((1_790_000_000).to_bytes(4, "big") + bytes(36), unix_time=True)


async def test_record_fields_and_five_second_rule():
    r = await poll(RawReplyBrush(reply([v0_record()])), clear=False)
    (s,) = r.imported
    assert s[DATA_LAST_BRUSH_TIME] == int(START.timestamp())
    assert s[DATA_LAST_BRUSH_PNUM] == 73
    assert s[DATA_LAST_BRUSH_DURATION] == 120
    assert s[DATA_LAST_BRUSH_DURATION_SCHEDULED] == 150
    assert s[DATA_LAST_BRUSH_PRESSURE_RATIO] == [10, 60, 20, 8, 2]
    assert s[DATA_LAST_BRUSH_SCORE] == 88
    assert tuple(s[DATA_LAST_BRUSH_AREAS].values()) == ZONES
    assert len(set(list(s[DATA_LAST_BRUSH_ZONE_LEVELS].values())[:2])) == 1  # 20 s and 5 s: both covered
    assert s[DATA_LAST_BRUSH_COVERAGE] == 75  # 4 s and 0 s are not
    assert DATA_LAST_BRUSH_GESTURE_CODE not in s


@pytest.mark.parametrize("packet", [20, 244])
@pytest.mark.parametrize("profile_len", [0, 10, 24, 60])
async def test_stream_is_imported_then_cleared(packet, profile_len):
    records = [v0_record(START + timedelta(minutes=10 * i), profile_len + i) for i in range(3)]
    b = RawReplyBrush(reply(records, packet))
    r = await poll(b)
    assert [s[DATA_LAST_BRUSH_TIME] for s in r.imported] == [int(START.timestamp()) + 600 * i for i in range(3)]
    assert b.cleared


async def test_truncated_stream_keeps_the_store():
    b = RawReplyBrush(reply([v0_record(), v0_record(START + timedelta(minutes=10))], missing=5))
    r = await poll(b)
    assert len(r.imported) == 1
    assert not b.cleared


async def test_empty_reply_from_issue_233():
    b = RawReplyBrush([EMPTY_REPLY_233])
    r = await poll(b)
    assert r.imported == []
    assert r.data[DATA_STORED_SESSIONS] == 0
    assert r.data.get(DATA_LAST_BRUSH_TIME) is None
    assert not b.cleared


async def test_count_zero_reply_with_the_newest_session():
    b = RawReplyBrush([INLINE_REPLY_37])
    r = await poll(b)
    assert [s[DATA_LAST_BRUSH_TIME] for s in r.imported] == [int(datetime(2026, 3, 10, 10, 56, 4).timestamp())]
    assert not b.cleared


async def test_hardware_code_with_a_whitespace_byte():
    """0x0C counts as whitespace; stripping it lost the code of the X Pro 20 (issue #37)."""
    b = RawReplyBrush(reply([v0_record()]), model="OCLEANX20", hw="HH\x00\x0c\x00\x00")
    r = await poll(b)
    assert len(r.imported) == 1
    assert b.cleared


@pytest.mark.parametrize("count", [1, 2])
async def test_unknown_layout_is_not_deleted(count):
    """Records this version cannot read used to be deleted without an import."""
    b = RawReplyBrush(reply([v0_record()] * count), model="OCLEANY3M", hw="Rev.D")
    r = await poll(b)
    assert int(START.timestamp()) not in [s[DATA_LAST_BRUSH_TIME] for s in r.imported]
    assert not b.cleared


async def test_one_unreadable_record_keeps_the_store():
    bad = bytearray(x_record())
    bad[1] = 77  # month
    b = RawReplyBrush(x_reply([x_record(), bytes(bad)]), model="OCLEANY3M", hw="Rev.D")
    r = await poll(b)
    assert len(r.imported) == 1
    assert not b.cleared


async def test_undated_record_does_not_block_the_deletion():
    undated = bytes([0, 0, 1]) + x_record()[3:]
    b = RawReplyBrush(x_reply([x_record(), undated]), model="OCLEANY3M", hw="Rev.D")
    r = await poll(b)
    assert len(r.imported) == 1
    assert b.cleared


async def test_only_undated_records_are_not_deleted():
    b = RawReplyBrush(x_reply([bytes(3) + x_record()[3:]]), model="OCLEANY3M", hw="Rev.D")
    r = await poll(b)
    assert r.imported == []
    assert not b.cleared
