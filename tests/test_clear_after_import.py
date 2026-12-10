"""0202 (clearRunningDate) after the stored sessions are imported (CONF_CLEAR_AFTER_IMPORT)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.oclean_ble.const import (
    CMD_CLEAR_RUNNING_DATA,
    DATA_LAST_BRUSH_TIME,
    DATA_STORED_SESSIONS,
    WRITE_CHAR_UUID,
)
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.test_fake_brush_scenarios import fake, times

MODELS = ["OCLEANY3M", "OCLEANY3", "OCLEANY3P", "OCLEANY3MH"]


def _clearing(model: str):
    coord = make_known_coordinator(model)
    coord._clear_after_import = True
    return coord


def _clear_writes(brush) -> list:
    return [w for w in brush.command_log if w.data[:2] == CMD_CLEAR_RUNNING_DATA]


async def _fail_if_called(*_args, **_kwargs):
    raise AssertionError("no BLE connection expected")


# ---------------------------------------------------------------------------
# End to end against the fake brush
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", MODELS)
async def test_sessions_deleted_after_import(model):
    b = fake(model)
    s = b.brush(duration=120, score=90)
    coord = _clearing(model)

    r = await run_fake_poll(coord, b)

    assert times(r) == [int(s.when.timestamp())]
    assert b.sessions == []
    writes = _clear_writes(b)
    assert len(writes) == 1
    assert writes[0].uuid == WRITE_CHAR_UUID
    assert r.data[DATA_STORED_SESSIONS] == 0


async def test_next_poll_imports_only_the_new_session():
    b = fake("OCLEANY3P")
    b.brush(duration=120, score=90)
    coord = _clearing("OCLEANY3P")
    await run_fake_poll(coord, b)

    s2 = b.brush(duration=100, score=80)
    r = await run_fake_poll(coord, b)

    assert times(r) == [int(s2.when.timestamp())]
    assert len(_clear_writes(b)) == 2


async def test_no_0202_without_stored_sessions():
    b = fake("OCLEANY3P")
    await run_fake_poll(_clearing("OCLEANY3P"), b)
    assert _clear_writes(b) == []


@pytest.mark.parametrize("model", MODELS)
async def test_option_off_keeps_sessions(model):
    b = fake(model)
    b.brush(duration=120, score=90)
    await run_fake_poll(make_known_coordinator(model), b)
    assert len(b.sessions) == 1
    assert _clear_writes(b) == []


# ---------------------------------------------------------------------------
# Safety conditions of _clear_stored_sessions
# ---------------------------------------------------------------------------


def _unit_coord():
    coord = _clearing("OCLEANY3P")
    coord._last_session_ts = 2000
    return coord


async def _run_action_with_mock_client(_description, action):
    await action(MagicMock())


async def test_skipped_when_stream_incomplete():
    coord = _unit_coord()
    coord._run_ble_action = _fail_if_called
    ok = await coord._clear_stored_sessions({DATA_STORED_SESSIONS: 3}, [{DATA_LAST_BRUSH_TIME: 2000}], False)
    assert ok is False


async def test_skipped_when_newest_session_not_imported():
    coord = _unit_coord()
    coord._run_ble_action = _fail_if_called
    ok = await coord._clear_stored_sessions({DATA_STORED_SESSIONS: 1}, [{DATA_LAST_BRUSH_TIME: 2001}], True)
    assert ok is False


async def test_skipped_when_count_zero_or_missing():
    coord = _unit_coord()
    coord._run_ble_action = _fail_if_called
    assert await coord._clear_stored_sessions({DATA_STORED_SESSIONS: 0}, [], True) is False
    assert await coord._clear_stored_sessions({}, [], True) is False


async def test_ok_reply_returns_true():
    coord = _unit_coord()
    coord._run_ble_action = _run_action_with_mock_client
    coord._write_and_await_reply = AsyncMock(return_value=b"OK")
    ok = await coord._clear_stored_sessions({DATA_STORED_SESSIONS: 1}, [{DATA_LAST_BRUSH_TIME: 2000}], True)
    assert ok is True
    assert coord._write_and_await_reply.call_args.args[1] == CMD_CLEAR_RUNNING_DATA


@pytest.mark.parametrize(
    "reply",
    [AsyncMock(return_value=b"NO"), AsyncMock(side_effect=TimeoutError)],
    ids=["rejected", "no-reply"],
)
async def test_failure_only_logs(reply):
    coord = _unit_coord()
    coord._run_ble_action = _run_action_with_mock_client
    coord._write_and_await_reply = reply
    ok = await coord._clear_stored_sessions({DATA_STORED_SESSIONS: 1}, [{DATA_LAST_BRUSH_TIME: 2000}], True)
    assert ok is False


async def test_unreachable_brush_only_logs():
    from bleak import BleakError

    coord = _unit_coord()
    coord._run_ble_action = AsyncMock(side_effect=BleakError("gone"))
    ok = await coord._clear_stored_sessions({DATA_STORED_SESSIONS: 1}, [{DATA_LAST_BRUSH_TIME: 2000}], True)
    assert ok is False
