"""Issue #172 (OCLEANY3PD): *B# stream routing, command pacing, scheme ACK.

APK 4.0.8, handler g/e (Y3P/Y3PD, mode 0):
- notifications are dispatched by characteristic; only fbb90 feeds the
  ``w/b`` stream reassembler (``uuid.compareTo(this.B)``), and a new
  ``0307*B#`` header restarts it,
- ``w/b.e()`` reads ``count × 42`` bytes: no short records,
- g/b.java writes one command, then blocks until its notification arrives;
  the 020B scheme continuation is only sent after the 0206 "OK".
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak import BleakError

from custom_components.oclean_ble.const import (
    CMD_SET_BRUSH_SCHEME,
    CMD_SET_BRUSH_SCHEME_CONT,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_TIME,
    DATA_MODEL_ID,
    DATA_STORED_SESSIONS,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
)
from custom_components.oclean_ble.parser import split_t1_records
from custom_components.oclean_ble.protocol import allows_short_records
from tests.test_coordinator import _make_c3352g_record_bytes, _make_coordinator

# Two full 42-byte Y3P records (2026-11-30 17:29:39 / 17:39:46, 150 s / 120 s).
_REC_A = _make_c3352g_record_bytes(month=11, day=30, hour=17, minute=29, second=39, duration=150, score=88)
_REC_B = _make_c3352g_record_bytes(month=11, day=30, hour=17, minute=39, second=46, duration=120, score=90)
# A late 0302 continuation packet on fbb86 (issue #155 golden data shape).
_LATE_0302 = bytes.fromhex("03020c0207252700010f00f00046005f040001")


class _Char:
    def __init__(self, uuid: str) -> None:
        self.uuid = uuid


def _stream(records: list[bytes]) -> list[bytes]:
    data = bytes([0x03, 0x07, 0x2A, 0x42, 0x23, 0x00, len(records)]) + b"".join(records)
    return [data[i : i + 20] for i in range(0, len(data), 20)]


def _handler(model: str = "OCLEANY3PD"):
    coord = _make_coordinator()
    collected: dict = {DATA_MODEL_ID: model}
    sessions: list = []
    handler, flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    return handler, flush, sessions


def test_records_are_valid_fixture():
    for rec in (_REC_A, _REC_B):
        assert len(rec) == 42


def test_packet_from_other_characteristic_does_not_shift_records():
    handler, _flush, sessions = _handler()
    fbb90, fbb86 = _Char(RECEIVE_BRUSH_UUID), _Char(READ_NOTIFY_CHAR_UUID)
    packets = _stream([_REC_A, _REC_B])
    handler(fbb90, bytearray(packets[0]))
    handler(fbb86, bytearray(_LATE_0302))  # interleaved reply on fbb86
    for p in packets[1:]:
        handler(fbb90, bytearray(p))
    assert [s[DATA_LAST_BRUSH_DURATION] for s in sessions] == [150, 120]
    assert all(s[DATA_LAST_BRUSH_TIME] < 2_000_000_000 for s in sessions)


def test_unknown_sender_keeps_legacy_append_behaviour():
    # READ fallbacks of old setups passed None: still treated as stream data.
    handler, _flush, sessions = _handler()
    for p in _stream([_REC_A]):
        handler(None, bytearray(p))
    assert len(sessions) == 1


def test_new_header_restarts_reassembly():
    handler, _flush, sessions = _handler()
    fbb90 = _Char(RECEIVE_BRUSH_UUID)
    first = _stream([_REC_A, _REC_B])
    handler(fbb90, bytearray(first[0]))  # stream starts, then is restarted
    for p in _stream([_REC_B]):
        handler(fbb90, bytearray(p))
    assert [s[DATA_LAST_BRUSH_DURATION] for s in sessions] == [120]


def test_y3p_family_slices_fixed_records():
    assert allows_short_records("OCLEANY3PD") is False
    assert allows_short_records("OCLEANY3P") is False
    assert allows_short_records("OCLEANY3X") is True
    assert allows_short_records(None) is True
    # A full record with 0xFF in the middle followed by a record start must not
    # be cut by the short-record heuristic on g/e devices.
    # 0xFF from byte 17 to 29, then a power byte that looks like a year (0x1A).
    rec = bytes(_REC_A[:17]) + b"\xff" * 13 + b"\x1a" + bytes(_REC_A[31:])
    assert split_t1_records(rec + _REC_B)[0] != rec  # the heuristic would cut it
    buf = rec + _REC_B
    assert split_t1_records(buf, allow_short=False) == [rec, _REC_B]


class _ReplyingClient:
    """Mock client that answers a query write with a notification."""

    def __init__(self, handler, reply_for: set[bytes]):
        self.handler = handler
        self.reply_for = reply_for
        self.order: list[tuple[str, bytes]] = []

    async def write_gatt_char(self, uuid, data, response=True):
        self.order.append(("write", bytes(data)))
        if bytes(data)[:2] in self.reply_for:
            asyncio.get_running_loop().call_soon(self._reply, bytes(data)[:2])

    def _reply(self, prefix):
        self.order.append(("reply", prefix))
        self.handler(_Char(READ_NOTIFY_CHAR_UUID), bytearray(prefix + b"\x00\x01"))


async def test_query_commands_wait_for_reply_before_next():
    coord = _make_coordinator()
    collected: dict = {}
    reply = asyncio.Event()
    handler, _flush = coord._make_notification_handler(collected, [], set(), asyncio.Event(), reply)
    prefixes = {cmd[:2] for _uuid, cmd in coord._protocol.query_commands}
    client = _ReplyingClient(handler, prefixes)
    import custom_components.oclean_ble.coordinator as coord_mod

    coord_mod.BLE_COMMAND_REPLY_WAIT = 1.0  # restored by the autouse fixture
    coord_mod.BLE_NOTIFICATION_WAIT = 0.01
    try:
        await coord._send_query_commands(client, asyncio.Event(), reply_received=reply)
    finally:
        coord_mod.BLE_NOTIFICATION_WAIT = 8
    writes = [i for i, (kind, _) in enumerate(client.order) if kind == "write"]
    # every write except the first is preceded by the reply to the previous one
    for prev, nxt in zip(writes, writes[1:], strict=False):
        assert ("reply", client.order[prev][1][:2]) in client.order[prev + 1 : nxt]


def _scheme_coord():
    coord = _make_coordinator()
    coord._save_store = AsyncMock()
    # A model with a confirmed scheme list, so the model guard permits the write.
    coord.data = SimpleNamespace(model_id="OCLEANY3M")
    return coord


def _scheme_client(ack_0206: bytes | None):
    client = MagicMock()
    handlers = []
    writes: list[bytes] = []

    async def start_notify(_uuid, handler):
        handlers.append(handler)

    async def write(_uuid, data, response=True):
        writes.append(bytes(data))
        if bytes(data)[:2] == CMD_SET_BRUSH_SCHEME and ack_0206 is not None:
            loop = asyncio.get_running_loop()
            for h in handlers:
                loop.call_soon(h, _Char(READ_NOTIFY_CHAR_UUID), bytearray(CMD_SET_BRUSH_SCHEME + ack_0206))

    client.start_notify = AsyncMock(side_effect=start_notify)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    return client, writes


async def _run_scheme(coord, client):
    async def run_action(_desc, action):
        import custom_components.oclean_ble.coordinator as coord_mod

        real_sleep = coord_mod.asyncio.sleep
        coord_mod.asyncio.sleep = AsyncMock()  # skip the 2 s post-write wait
        try:
            await action(client)
        finally:
            coord_mod.asyncio.sleep = real_sleep

    coord._run_ble_action = run_action
    # 8 steps -> payload > 16 bytes -> two packets (0206 + 020B)
    await coord.async_set_custom_scheme(230, [(5, 15)] * 8)


async def test_scheme_continuation_sent_after_ok():
    coord = _scheme_coord()
    client, writes = _scheme_client(b"OK")
    await _run_scheme(coord, client)
    assert [w[:2] for w in writes] == [CMD_SET_BRUSH_SCHEME, CMD_SET_BRUSH_SCHEME_CONT]


async def test_scheme_rejected_raises_and_skips_continuation():
    coord = _scheme_coord()
    client, writes = _scheme_client(b"NG")
    with pytest.raises(BleakError):
        await _run_scheme(coord, client)
    assert [w[:2] for w in writes] == [CMD_SET_BRUSH_SCHEME]


async def test_scheme_without_ack_still_sends_continuation():
    coord = _scheme_coord()
    client, writes = _scheme_client(None)
    await _run_scheme(coord, client)
    assert [w[:2] for w in writes] == [CMD_SET_BRUSH_SCHEME, CMD_SET_BRUSH_SCHEME_CONT]


def test_magic_without_0307_prefix_does_not_start_stream():
    coord = _make_coordinator()
    collected: dict = {DATA_MODEL_ID: "OCLEANY3PD"}
    handler, _flush = coord._make_notification_handler(collected, [], set(), asyncio.Event())
    # 0303 reply whose bytes 2-4 happen to read '*B#'
    handler(_Char(RECEIVE_BRUSH_UUID), bytearray(bytes.fromhex("03032a4223000500")))
    assert DATA_STORED_SESSIONS not in collected


def test_reply_event_waits_for_the_last_0302_packet():
    """X-29: g/b.java keeps waiting while a '#' 0302 frame is incomplete."""
    coord = _make_coordinator()
    reply = asyncio.Event()
    handler, _flush = coord._make_notification_handler({}, [], set(), asyncio.Event(), reply)
    char = _Char(READ_NOTIFY_CHAR_UUID)
    # '#' frame with LL = 34 → 32 data bytes, split over two packets.
    handler(char, bytearray(b"\x03\x02\x23\x22" + bytes(16)))
    assert not reply.is_set()
    handler(char, bytearray(b"\x03\x02" + bytes(16)))
    assert reply.is_set()


def test_reply_event_set_by_single_packet_reply():
    coord = _make_coordinator()
    reply = asyncio.Event()
    handler, _flush = coord._make_notification_handler({}, [], set(), asyncio.Event(), reply)
    handler(_Char(READ_NOTIFY_CHAR_UUID), bytearray(b"\x03\x03\x02\x0e\x30\x16\x00"))
    assert reply.is_set()
