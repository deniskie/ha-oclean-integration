"""No stored session may be lost, invented or mixed up: packet loss, failed imports, 0202 guard.

Findings of the review of #234. The records are real ones (OCLEANY3M, logs/ble_oclean.log).
"""

from __future__ import annotations

import asyncio
import itertools
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.oclean_ble.const import (
    CMD_CLEAR_RUNNING_DATA,
    DATA_HW_REVISION,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_PRESSURE_CODE,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    DATA_MODEL_ID,
    DATA_SESSION_LOCAL_TS,
    DATA_STORED_SESSIONS,
    DIS_HW_REV_UUID,
    RECEIVE_BRUSH_UUID,
)
from custom_components.oclean_ble.diagram import render_ring, zone_seconds
from custom_components.oclean_ble.parser import (
    _record_time,
    local_timestamp,
    oclean_tz_index,
    parse_t1_c3352g_record,
    parse_y3p_stream_record,
)
from custom_components.oclean_ble.protocol import coverage_rule
from custom_components.oclean_ble.statistics import StatisticsImportError
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.test_length_prefixed_records import HW_0010, RawReplyBrush, reply, v0_record, x_record, x_reply

_MOD = "custom_components.oclean_ble.coordinator"
REAL = [
    bytes.fromhex(h)
    for h in (
        "1a0315171a1300009600960804550000000f001b171c160f09100708130b0b00006200ffffffffffffff",
        "1a031617030d000096009606035a0000000f00191c151a0a0f0c0e080c0f0a00006300ffffffffffffff",
        "1a031715181700009600026400000000000f00000000000a0f0c0e080c0f0a00000100ffffffffffffff",
        "1a031715311952007800026400000000000f00000000000a0f0c0e080c0f0a00000100ffffffffffffff",
        "1a03171617364d009600960201600000000f001d1916180d0d0b0d080d0b0d00006400ffffffffffffff",
        "1a03181616184d0096009605025a0000000f00161c151d0b0a0d0e070d0d0e00006400ffffffffffffff",
    )
]


def when(record: bytes) -> int:
    y, *rest = record[:6]
    return _record_time(datetime(2000 + y, *rest), record[17])[DATA_LAST_BRUSH_TIME]


TRUTH = {when(r): (r[6], r[33]) for r in REAL}


def padded(packets: list[bytes]) -> list[bytes]:
    """The brush always sends full packets; the rest of the last one is filler."""
    return [p.ljust(20, b"\x00") for p in packets]


async def poll(coord, packets, model="OCLEANY3M", hw="Rev.D"):
    b = RawReplyBrush(packets, model=model, hw=hw)
    return await run_fake_poll(coord, b), b


def coordinator(model="OCLEANY3M"):
    coord = make_known_coordinator(model)
    coord._clear_after_import = True
    return coord


def parse_stream(packets: list[bytes], model="OCLEANY3M"):
    """Feed packets to the notification handler; returns (sessions, collected)."""
    coord = make_known_coordinator(model)
    collected: dict = {DATA_MODEL_ID: model}
    sessions: list[dict] = []
    handler, flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    for p in packets:
        handler(RECEIVE_BRUSH_UUID, bytearray(p))
    flush()
    return sessions, collected


# --- packet loss -----------------------------------------------------------------------------


@pytest.mark.parametrize("model", ["OCLEANY3M", "OCLEANY3P"])
def test_lost_packets_never_invent_a_session_or_allow_the_deletion(model):
    packets = padded(x_reply(REAL))
    positions = range(1, len(packets))
    lost_sets = [c for n in (1, 2, 3) for c in itertools.combinations(positions, n)]
    for lost in lost_sets:
        sessions, collected = parse_stream([p for i, p in enumerate(packets) if i not in lost], model)
        assert not collected.get("_stored_stream_complete"), lost
        for s in sessions:
            pnum, score = TRUTH[s[DATA_LAST_BRUSH_TIME]]
            assert s["last_brush_pnum"] == pnum, lost
            assert s.get(DATA_LAST_BRUSH_SCORE, 1) == score, lost


@pytest.mark.parametrize("profile_len", [0, 24, 60])
def test_lost_packet_in_a_length_prefixed_stream(profile_len):
    start = datetime(2026, 3, 1, 8, 0, 0)
    packets = padded(reply([v0_record(start + timedelta(days=i), profile_len, score=80 + i) for i in range(5)]))
    truth = {int((start + timedelta(days=i)).timestamp()): 80 + i for i in range(5)}
    for lost in range(1, len(packets)):
        sessions, collected = parse_stream(packets[:lost] + packets[lost + 1 :], "OCLEANY3XB")
        assert not collected.get("_stored_stream_complete")
        for s in sessions:
            assert truth[s[DATA_LAST_BRUSH_TIME]] == s[DATA_LAST_BRUSH_SCORE]


async def test_lost_packet_is_repaired_by_the_next_poll():
    coord = coordinator()
    packets = padded(x_reply(REAL))
    r1, b1 = await poll(coord, packets[:5] + packets[6:])
    assert not b1.cleared
    r2, b2 = await poll(coord, packets)
    assert sorted(s[DATA_LAST_BRUSH_TIME] for s in r1.imported + r2.imported) == sorted(TRUTH)
    assert b2.cleared


def test_late_packet_does_not_set_the_score():
    packets = padded(x_reply(REAL))
    coord = make_known_coordinator("OCLEANY3M")
    collected: dict = {}
    handler, flush = coord._make_notification_handler(collected, [], set(), asyncio.Event())
    for p in packets[:6]:
        handler(RECEIVE_BRUSH_UUID, bytearray(p))
    flush()
    before = dict(collected)
    handler(RECEIVE_BRUSH_UUID, bytearray.fromhex("000000000f000d1423200a000c0f0e1d0e110000"))
    assert collected == before


@pytest.mark.parametrize("count", [1, 3, 7])
async def test_filler_behind_the_last_record_is_no_record(count):
    records = [x_record(datetime(2026, 3, 1 + i, 8, 0, 0)) for i in range(count)]
    packets = [p.ljust(20, b"\xff") for p in x_reply(records)]
    r, b = await poll(coordinator(), packets)
    assert len(r.imported) == count
    assert b.cleared


async def test_stream_longer_than_the_wait_is_read_completely():
    """Every packet restarts the wait (the app does the same)."""
    coord = coordinator()
    packets = padded(x_reply(REAL))
    received = asyncio.Event()
    sessions: list[dict] = []
    handler, _flush = coord._make_notification_handler({}, sessions, set(), received)

    async def send():
        for p in packets:
            handler(RECEIVE_BRUSH_UUID, bytearray(p))
            await asyncio.sleep(0.03)

    task = asyncio.create_task(send())
    await asyncio.sleep(0)
    await coord._wait_for_sessions(received, 0.1, True)  # the stream takes 0.4 s
    assert len(sessions) == len(REAL)
    await task


async def test_empty_reply_ends_the_wait():
    coord = coordinator()
    handler, _flush = coord._make_notification_handler({}, [], set(), asyncio.Event())
    handler(RECEIVE_BRUSH_UUID, bytearray.fromhex("03072a4223000000004f4303782c28034800021a"))
    await asyncio.wait_for(coord._wait_for_sessions(asyncio.Event(), 30, True), timeout=1)


# --- 0202 only after every session is in the statistics -----------------------------------------


async def test_session_readable_only_later_is_imported_before_the_deletion():
    coord = coordinator()
    bad = bytearray(REAL[0])
    bad[1] = 77
    r1, b1 = await poll(coord, x_reply([bytes(bad), REAL[1]]))
    assert [s[DATA_LAST_BRUSH_TIME] for s in r1.imported] == [when(REAL[1])]
    assert not b1.cleared

    count = coord._brush_head_sw_count
    r2, b2 = await poll(coord, x_reply(REAL[:2]))
    assert [s[DATA_LAST_BRUSH_TIME] for s in r2.imported] == [when(REAL[0])]
    assert b2.cleared
    assert coord._brush_head_sw_count == count  # not counted as new brushing

    r3, _ = await poll(coord, x_reply(REAL[:2]))
    assert r3.imported == []


async def test_upgrade_imports_older_sessions_missing_in_the_history():
    coord = coordinator()
    coord._last_session_ts = when(REAL[5])
    r, b = await poll(coord, x_reply(REAL))
    assert when(REAL[0]) in [s[DATA_LAST_BRUSH_TIME] for s in r.imported]
    assert coord._imported_ts == set(TRUTH)
    assert b.cleared


async def test_imported_list_survives_a_restart():
    coord = coordinator()
    await poll(coord, x_reply(REAL))
    coord._store.async_save = AsyncMock()
    await coord._save_store()
    saved = coord._store.async_save.call_args.args[0]
    fresh = coordinator()
    fresh._store.async_load = AsyncMock(return_value=saved)
    await fresh._load_store()
    assert fresh._imported_ts == set(TRUTH)


async def test_rejected_statistics_keep_the_store_until_they_work(caplog):
    coord = coordinator()
    b = RawReplyBrush(x_reply(REAL[:1]), model="OCLEANY3M", hw="Rev.D")
    ts = when(REAL[0])

    async def fails(_hass, _slug, _name, sessions, last_ts):
        # like import_new_sessions: nothing to write, nothing to fail
        if not any(s[DATA_LAST_BRUSH_TIME] > last_ts for s in sessions):
            return last_ts
        raise StatisticsImportError("KeyError('recorder_instance')", ts)

    with patch("tests.fake_brush.harness.AsyncMock", side_effect=lambda **_k: fails):
        await run_fake_poll(coord, b)
        await run_fake_poll(coord, b)
    assert not b.cleared
    assert caplog.text.count("statistics import failed") == 1
    assert coord._brush_head_sw_count == 1  # counted once although the import is repeated

    r = await run_fake_poll(coord, b)
    assert [s[DATA_LAST_BRUSH_TIME] for s in r.imported] == [ts]
    assert b.cleared


@pytest.mark.parametrize("v0", [False, True])
async def test_dropped_future_session_keeps_the_store(v0):
    good, future = datetime.now().replace(microsecond=0) - timedelta(hours=3), datetime.now() + timedelta(days=900)
    if v0:
        r, b = await poll(coordinator("OCLEANY3XB"), reply([v0_record(good), v0_record(future)]), "OCLEANY3XB", HW_0010)
    else:
        r, b = await poll(coordinator(), x_reply([x_record(good), x_record(future)]))
    assert len(r.imported) == 1
    assert not b.cleared


async def test_clockless_records_do_not_block_the_deletion(caplog):
    """The four records of logs/155/oclean_y3pb_debug.log: month 0, but day 1 or 2."""
    clockless = [
        bytes.fromhex(h)
        for h in (
            "0000010d1f1e0100f000010a14460000000000000000000000000000000000000000030300ffffffffff",
            "00000200090e0200b400040a14460000000000000000000000000000000000000000030300ffffffffff",
            "00000200091f0200b4004b05144b0000000000000000000902151502000907000042030300ffffffffff",
        )
    ]
    r, b = await poll(coordinator(), x_reply([x_record(), *clockless]))
    assert len(r.imported) == 1
    assert b.cleared
    assert "could not be read" not in caplog.text


async def test_unexpected_error_while_deleting_keeps_the_poll_successful():
    coord = coordinator()
    coord._run_ble_action = AsyncMock(side_effect=IndexError("proxy"))
    r, b = await poll(coord, x_reply(REAL))
    assert len(r.imported) == len(REAL)
    assert coord.last_poll_successful
    assert not b.cleared


async def test_x_ultra_20_is_cleared_once_per_session():
    coord = coordinator("OCLEANV20")
    b = RawReplyBrush([bytes.fromhex("03072a422300000000003f1a030a0a38040300b4")], model="OCLEANV20", hw=None)
    for _ in range(3):
        await run_fake_poll(coord, b)
    assert sum(w.data[:2] == CMD_CLEAR_RUNNING_DATA for w in b.command_log) == 1


# --- values of one session ------------------------------------------------------------------------


async def test_session_without_score_does_not_take_the_previous_one():
    r, _ = await poll(coordinator(), x_reply(REAL[1:3]))  # the second one is voided (score byte 1)
    assert r.imported[0][DATA_LAST_BRUSH_SCORE] == 99
    assert DATA_LAST_BRUSH_SCORE not in r.imported[1]
    assert r.data.get(DATA_LAST_BRUSH_SCORE) is None


def test_push_before_the_record_is_kept():
    coord = make_known_coordinator("OCLEANY3M")
    collected: dict = {}
    sessions: list[dict] = []
    handler, _flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    handler(RECEIVE_BRUSH_UUID, bytearray.fromhex("00005f00ffffffffffffff000000000000000000"))
    for p in x_reply(REAL[2:3]):
        handler(RECEIVE_BRUSH_UUID, bytearray(p))
    assert collected[DATA_LAST_BRUSH_SCORE] == 95


async def test_coverage_and_pressure_stay_after_an_empty_poll():
    coord = coordinator()
    first, _ = await poll(coord, x_reply(REAL[:1]))
    second, _ = await poll(coord, [bytes.fromhex("03072a42230000ffffffffffffffffffffffffff")])
    for key in (DATA_LAST_BRUSH_COVERAGE, DATA_LAST_BRUSH_PRESSURE_CODE, DATA_LAST_BRUSH_AREAS):
        assert first.data[key] is not None
        assert second.data[key] == first.data[key]


@pytest.mark.parametrize("parse", [parse_t1_c3352g_record, parse_y3p_stream_record])
def test_record_without_gesture_data_is_parsed(parse):
    assert parse(REAL[0], include_gesture_power=False)[DATA_LAST_BRUSH_SCORE] == 98
    padded_zone = bytearray(REAL[0])
    padded_zone[23] = 0xFF
    assert parse(bytes(padded_zone))[DATA_LAST_BRUSH_SCORE] == 98


async def test_parser_error_does_not_stop_the_other_records():
    def broken(record, **_kwargs):
        if record == REAL[0]:
            raise KeyError("x")
        return {DATA_LAST_BRUSH_TIME: when(record)}

    with patch("custom_components.oclean_ble.reassembly.parse_t1_c3385w0_record", broken):
        r, b = await poll(coordinator(), x_reply(REAL[:3]))
    assert len(r.imported) == 2
    assert not b.cleared


# --- time zone of the record ------------------------------------------------------------------------


def local_index(when_: datetime) -> int:
    return oclean_tz_index(int(when_.astimezone().utcoffset().total_seconds() // 60))


def test_record_zone_is_used():
    dt = datetime(2026, 11, 19, 4, 55, 50)
    for index, hours in ((16, 2), (15, 1), (14, 0)):
        expected = int((dt - timedelta(hours=hours) - datetime(1970, 1, 1)).total_seconds())
        assert _record_time(dt, index)[DATA_LAST_BRUSH_TIME] == expected


@pytest.mark.parametrize("index", [0, 27, 34, 255])
def test_unusable_zone_falls_back_to_local_time(index):
    dt = datetime(2026, 11, 19, 4, 55, 50)
    assert _record_time(dt, index) == {DATA_LAST_BRUSH_TIME: local_timestamp(dt)}


def test_rounded_index_of_the_own_zone_keeps_local_time():
    """Adelaide (UTC+10:30) is not in the table; the calibration sends the nearest index."""
    dt = datetime(2026, 11, 19, 4, 55, 50)
    assert DATA_SESSION_LOCAL_TS not in _record_time(dt, local_index(dt))


def _other_zone_record() -> bytes:
    record = bytearray(REAL[0])
    record[17] = local_index(datetime(2026, 3, 21)) + 1
    return bytes(record)


async def test_upgrade_does_not_import_a_redated_session_as_new():
    record = bytearray(_other_zone_record())
    record[17] -= 2  # further west: the real time is later than the local one
    local = local_timestamp(datetime(2026, 3, 21, 23, 26, 19))
    coord = coordinator()
    coord._last_session_ts = local
    await poll(coord, x_reply([bytes(record)]))
    assert coord._brush_head_sw_count == 0


async def test_inline_copy_of_a_redated_session_is_no_new_session():
    record = _other_zone_record()
    coord = coordinator()
    first, _ = await poll(coord, x_reply([record]))
    second, _ = await poll(coord, [b"\x03\x07*B#\x00\x00" + record[:13]])
    assert len(first.imported) == 1
    assert second.imported == []
    assert second.data[DATA_LAST_BRUSH_TIME] == first.data[DATA_LAST_BRUSH_TIME]
    assert second.data[DATA_STORED_SESSIONS] == 0


# --- logging, device information, images ----------------------------------------------------------------


async def test_unreadable_record_is_reported_once_without_raw_data(caplog):
    caplog.set_level("WARNING")
    coord = coordinator()
    bad = bytearray(REAL[0])
    bad[1] = 77
    for _ in range(3):
        await poll(coord, x_reply([bytes(bad), REAL[1]]))
    assert caplog.text.count("could not be read") == 1
    assert bytes(bad).hex() not in caplog.text


async def test_fewer_records_than_announced_is_reported(caplog):
    records = [v0_record(), v0_record(), v0_record()]
    wrong = [(len(r) - 2).to_bytes(2, "big") + r[2:] for r in records]  # length without its own bytes
    _r, b = await poll(coordinator("OCLEANY3XB"), reply(wrong), "OCLEANY3XB", HW_0010)
    assert "announced 3 stored session(s)" in caplog.text
    assert not b.cleared


@pytest.mark.parametrize(("error", "cached"), [("timeout", False), ("Characteristic was not found", True)])
async def test_failed_hardware_revision_read_is_repeated(error, cached):
    coord = coordinator("OCLEANX20")
    client = AsyncMock()

    async def read(uuid):
        if uuid == DIS_HW_REV_UUID:
            raise OSError(error)
        return bytearray(b"OCLEANX20")

    client.read_gatt_char = read
    await coord._read_device_info_service(client, {})
    assert (coord._dis_last_read_ts > 0) is cached
    coord._last_raw[DATA_HW_REVISION] = HW_0010
    await coord._read_device_info_service(client, {})
    assert coord._dis_last_read_ts > 0


@pytest.mark.parametrize(
    ("model", "hw", "rule"),
    [
        ("OCLEANY3XB", HW_0010, (5, True)),
        ("x", "HH\x00\x05\x00\x01", (8, True)),
        ("OCLEANY3PB", "HH\x00\x03\x00\x04", (8, True)),
        ("OCLEANY3X", "HH\x00\x0b\x00\x01", (9, True)),
        ("OCLEANY3PD", "Rev.D", (10, False)),
        ("OCLEANY3M", "Rev.D", (9, False)),
        (None, None, (9, False)),
    ],
)
def test_coverage_rule(model, hw, rule):
    assert coverage_rule(model, hw) == rule


def test_ring_shows_raw_seconds_and_the_models_threshold():
    areas = dict.fromkeys(
        (f"{j}_{s}_{f}" for j in ("upper", "lower") for s in ("left", "right") for f in ("out", "in")), 6
    )
    assert set(zone_seconds(areas, 120, raw_seconds=True).values()) == {6.0}
    assert set(zone_seconds(areas, 120).values()) == {15.0}
    levels = dict.fromkeys(areas, 2)
    seconds = zone_seconds(areas, 120, raw_seconds=True)
    assert render_ring(levels, seconds, 120, threshold_s=5) != render_ring(levels, seconds, 120)
