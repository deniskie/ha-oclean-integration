"""Encode brushing sessions into Oclean TYPE1 ``*B#`` records and BLE packets.

Record layout (42 bytes) as documented in ``parser.parse_t1_c3385w0_record``:
0 year-2000 (0x00 when the device has no year), 1 month, 2 day, 3 hour,
4 minute, 5 second, 6 pNum, 7-8 duration BE, 9-10 validDuration BE,
23-30 gestureArray (per-zone areas), 33 score (0xFF = absent).
Short records (issue #154) are 17 data bytes + 7 x 0xFF.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime

RECORD_SIZE = 42
SHORT_RECORD_SIZE = 24
SHORT_DATA_SIZE = 17
PACKET_SIZE = 20
_HEADER_PREFIX = bytes.fromhex("03072a4223")  # 0307 + "*B#"
_HEADER_SIZE = len(_HEADER_PREFIX) + 2  # + record count (2 bytes BE)


class ClockState(enum.Enum):
    """What the brush's clock can stamp into a record."""

    NEVER_SET = "never_set"  # year/month 0 (Y3PB between connections, issue #155)
    NO_YEAR = "no_year"  # RTC runs, year byte 0x00 (Y3/Y3P before an app sync)
    FULL = "full"  # year byte = year - 2000


@dataclass
class Session:
    when: datetime
    duration: int
    valid_duration: int | None = None
    score: int | None = None
    areas: tuple[int, ...] | None = None
    pnum: int = 0
    short: bool = False
    base: bytes | None = None
    clock: ClockState | None = None  # device clock when the session was stored


def encode_record(session: Session, clock: ClockState) -> bytes:
    """Return the 42-byte (or 24-byte short) record the brush would store."""
    if session.base is not None:
        rec = bytearray(session.base[:RECORD_SIZE].ljust(RECORD_SIZE, b"\x00"))
    else:
        rec = bytearray(RECORD_SIZE)
        rec[33] = 0xFF
    w = session.when
    if clock is ClockState.FULL:
        rec[0:3] = bytes([w.year - 2000, w.month, w.day])
    elif clock is ClockState.NO_YEAR:
        rec[0:3] = bytes([0, w.month, w.day])
    else:
        rec[0:3] = bytes([0, 0, 1])  # the day keeps counting (logs/155/oclean_y3pb_debug.log)
    rec[3:6] = bytes([w.hour, w.minute, w.second])
    rec[6] = session.pnum & 0xFF
    rec[7:9] = session.duration.to_bytes(2, "big")
    valid = session.duration if session.valid_duration is None else session.valid_duration
    rec[9:11] = valid.to_bytes(2, "big")
    if session.areas is not None:
        rec[23:31] = bytes(a & 0xFF for a in session.areas[:8])
    if session.score is not None:
        rec[33] = session.score & 0xFF
    if session.short:
        return bytes(rec[:SHORT_DATA_SIZE]) + b"\xff" * (SHORT_RECORD_SIZE - SHORT_DATA_SIZE)
    return bytes(rec)


def _fill(chunk: bytes, stale: bytes) -> bytes:
    """Unwritten positions of the 20-byte packet buffer keep their previous content."""
    return chunk + stale[len(chunk) : PACKET_SIZE]


def packetize_0307(records: list[bytes], stale: bytes = bytes(PACKET_SIZE)) -> list[bytes]:
    """Split records into the 20-byte notifications of a 0307 reply.

    The device always sends full 20-byte packets; the tail of the last packet
    (and the data part of an empty header) carries stale buffer bytes, as seen
    in every captured stream. ``stale`` is that previous buffer image.
    """
    stale = stale.ljust(PACKET_SIZE, b"\x00")
    data = b"".join(records)
    header = _HEADER_PREFIX + len(records).to_bytes(2, "big")
    first = PACKET_SIZE - _HEADER_SIZE
    packets = [_fill(header + data[:first], stale)]
    rest = data[first:]
    packets.extend(_fill(rest[i : i + PACKET_SIZE], stale) for i in range(0, len(rest), PACKET_SIZE))
    return packets
