"""Multi-packet reassembly for BLE notifications.

Two reply formats span several notifications:

* The 0307 ``*B#`` session stream (TYPE1 and Air 1): a header packet with the
  record count and the first record bytes, then raw continuation packets until
  every record has arrived (APK ``w/b``).
* The ``'#'``-framed 0302 settings reply (every APK handler, ``w/a.java``):
  first packet ``0302 '#' LL`` + data, continuation packets ``0302`` + data,
  ``LL - 2`` data bytes in total.

The classes here only hold buffer state. Parsing the finished buffers and
merging the results stays in the coordinator.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from .const import RESP_DEVICE_SETTINGS
from .parser import (
    SE_RECORD_SIZE,
    T1_C3352G_RECORD_SIZE,
    iter_length_prefixed_records,
    iter_t1_records,
    parse_a1_record,
    parse_one_record,
    parse_se_record,
    parse_t1_c3352g_record,
    parse_t1_c3385w0_record,
    parse_y3p_stream_record,
    starts_with_dated_record,
)
from .protocol import A1_RECORD_MODELS, has_unix_records, is_se_model

RecordParser = Callable[..., dict[str, Any]]

# Magic header bytes of the *B# multi-packet format (after the 0307 prefix).
T1_MAGIC = b"\x2a\x42\x23"  # '*B#'


def is_t1_header(data: bytes) -> bool:
    """Return True for a 0307 *B# header packet."""
    return len(data) >= 8 and data[:2] == b"\x03\x07" and data[2:5] == T1_MAGIC


def record_size_for_model(model_id: str | None) -> int:
    """Full *B# record size: 40 bytes for the Oclean SE and One, 42 for every other model."""
    return SE_RECORD_SIZE if has_unix_records(model_id) else T1_C3352G_RECORD_SIZE


def select_t1_parser(model_id: str | None, first_record: bytes) -> tuple[RecordParser | None, str]:
    """Pick the record parser for a *B# page from the model and its first bytes.

    *first_record* starts at record byte 0 (year byte for OCLEANY3/Y3M,
    0x00 for the OCLEANY3P stream layout). Returns ``(None, name)`` when the
    layout can only be decided from the first dated record at flush time,
    see :func:`resolve_undated_parser`.
    """
    model = str(model_id or "")
    if has_unix_records(model_id):
        # Oclean SE / One: 40-byte records with a big-endian Unix timestamp;
        # only the One's gestureCode counts for the score.
        return (
            (parse_se_record, "SE (40-byte Unix)")
            if is_se_model(model_id)
            else (parse_one_record, "One (40-byte Unix)")
        )
    if model_id in A1_RECORD_MODELS:
        # Air 1 family: own record layout (APK g/f mode 1, issue #162).
        return parse_a1_record, "A1"
    if model.startswith("OCLEANY3P") and first_record[:6] == bytes(6):
        # OCLEANY3P firmware can keep an undated placeholder entry (date bytes
        # 0-5 all zero) and, the history being circular, put it first. Its zero
        # byte 0 says nothing about the page layout.
        return None, "Y3P (decided by first dated record)"
    if first_record[:1] == b"\x00":
        return parse_y3p_stream_record, "Y3P-stream"
    if model.startswith("OCLEANY3P"):
        return parse_t1_c3352g_record, "C3352g (Y3P)"
    return parse_t1_c3385w0_record, "C3385w0 (Y3M/Y3)"


def resolve_undated_parser(records: list[bytes]) -> RecordParser:
    """Decide the OCLEANY3P layout from the first dated record (year byte set → C3352g)."""
    first_dated = next((r for r in records if any(r[:6])), None)
    if first_dated is not None and first_dated[0] == 0x00:
        return parse_y3p_stream_record
    return parse_t1_c3352g_record


class T1StreamAssembler:
    """Buffer for one 0307 *B# record stream.

    Only packets from the characteristic that delivered the header belong to
    the stream (issue #172, APK g/e.java ``uuid.compareTo(this.B)``).
    """

    def __init__(self) -> None:
        self.in_progress = False
        self.buf = bytearray()
        self.expected = 0
        self.count = 0
        self.src: str | None = None
        self.allow_short = True
        self.parse_fn: RecordParser | None = parse_t1_c3385w0_record
        self.record_size = T1_C3352G_RECORD_SIZE
        self.length_prefixed = False
        self.cut_off = False

    def start(
        self,
        inline: bytes,
        count: int,
        src: str | None,
        allow_short: bool,
        parse_fn: RecordParser | None,
        record_size: int = T1_C3352G_RECORD_SIZE,
    ) -> None:
        """Begin a stream from a header with *count* records and *inline* bytes."""
        self.buf = bytearray(inline)
        self.record_size = record_size
        self.expected = count * record_size
        self.count = count
        self.src = src
        self.allow_short = allow_short
        self.parse_fn = parse_fn
        self.length_prefixed = False
        self.cut_off = False
        self.in_progress = True

    def start_length_prefixed(self, inline: bytes, count: int, src: str | None) -> None:
        """Begin a stream of a WiFi model: *inline* starts with the total data length (APK ``w/b.c()``)."""
        self.start(inline[2:], count, src, False, parse_t1_c3385w0_record)
        self.expected = int.from_bytes(inline[:2], "big")
        self.length_prefixed = True

    def owns(self, src: str | None) -> bool:
        """Return True when a packet from *src* is continuation data of the active stream."""
        return self.in_progress and self._same_char(src)

    def is_late(self, src: str | None) -> bool:
        """Return True when a packet from *src* may belong to a stream taken before its end.

        Such a fragment can start with any known prefix, e.g. ``0000`` (score).
        """
        return self.cut_off and not self.in_progress and self._same_char(src)

    def _same_char(self, src: str | None) -> bool:
        return src is None or self.src is None or src == self.src

    def abort(self) -> None:
        """Drop the active stream (a new header restarts the reassembly, APK ``w/b.e()``)."""
        self.in_progress = False
        self.buf = bytearray()

    def extend(self, data: bytes) -> None:
        self.buf.extend(data)

    def _iter_records(self) -> Iterator[tuple[bytes, int]]:
        if self.length_prefixed:
            return iter_length_prefixed_records(bytes(self.buf[: self.expected]))
        return iter_t1_records(bytes(self.buf), self.allow_short, self.record_size)

    def records(self) -> list[bytes]:
        """Complete records in the buffer; an incomplete trailing fragment is dropped."""
        return [record for record, _end in self._iter_records()]

    def is_complete(self) -> bool:
        """All bytes or all records arrived.

        Short records (issue #154) make the stream shorter than count × record size, so
        the record count is checked as well. Length-prefixed streams announce
        their exact size.
        """
        if self.length_prefixed:
            return len(self.buf) >= self.expected
        return len(self.buf) >= self.expected or len(self.records()) >= self.count

    def _confirmed_records(self) -> list[bytes]:
        """The records of an incomplete stream that end where the next dated record starts.

        A packet may be missing anywhere, not only at the end, and then two
        sessions are joined into one record (issue #172). Everything from the
        first record without a proper successor on is left for the next poll. So is
        a short record: a full one that lost three packets looks the same.
        """
        unix_time = self.record_size != T1_C3352G_RECORD_SIZE
        confirmed: list[bytes] = []
        previous_end = 0
        for record, end in self._iter_records():
            if not self.length_prefixed and end - previous_end < self.record_size:
                break
            previous_end = end
            start = end + 2 if self.length_prefixed else end
            if not starts_with_dated_record(bytes(self.buf[start : start + 6]), unix_time):
                break
            confirmed.append(record)
        return confirmed

    def take(self) -> tuple[list[bytes], RecordParser | None, int, bool]:
        """Return ``(records, parse_fn, announced_count, complete)`` and reset the buffer.

        Bytes after the announced records are filler of the last packet.
        """
        complete = self.is_complete()
        records = (self.records() if complete else self._confirmed_records())[: self.count]
        self.cut_off = not complete
        parse_fn, count = self.parse_fn, self.count
        self.in_progress = False
        self.buf = bytearray()
        self.expected = 0
        self.parse_fn = parse_t1_c3385w0_record
        self.record_size = T1_C3352G_RECORD_SIZE
        self.length_prefixed = False
        return records, parse_fn, count, complete


class SettingsFrameAssembler:
    """Buffer for the '#'-framed 0302 settings reply."""

    def __init__(self) -> None:
        self.in_progress = False
        self.buf = bytearray()
        self.expected = 0

    def feed(self, data: bytes) -> tuple[bool, bytes | None]:
        """Feed one notification.

        Returns ``(consumed, frame)``: *consumed* is False when the packet is
        not part of a '#' frame and must be dispatched normally; *frame* is the
        finished data once all bytes arrived.
        """
        if data[:2] != RESP_DEVICE_SETTINGS:
            return False, None
        is_header = len(data) >= 4 and data[2] == 0x23 and data[3] >= 4
        # A header with this frame's own length while a frame is open means the
        # previous reply lost a packet: start over instead of appending to it.
        # Other lengths are continuation data that happens to start with '#'.
        if self.in_progress and not (is_header and data[3] - 2 == self.expected):
            self.buf.extend(data[2:])
        elif is_header:
            self.buf = bytearray(data[4:])
            self.expected = data[3] - 2
            self.in_progress = True
        else:
            return False, None
        if len(self.buf) >= self.expected:
            return True, self.take()
        return True, None

    def take(self) -> bytes:
        """Return the buffered data (complete or partial) and reset."""
        buf = bytes(self.buf)
        self.in_progress = False
        self.buf = bytearray()
        return buf
