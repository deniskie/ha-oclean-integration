"""Brush pause (0222), lift to wake (0223) and wake-up mode (0209).

APK 4.0.8:
- OcleanBleManager.setBrushPause -> g.d.q0 -> ``0222`` + 01/00,
  setRaiseWake -> N0 -> ``0223`` + 01/00, setRunningPattern -> m0 -> ``0209`` +
  01 / EC (236). The device page calls all three (DeviceInfoPageImpl.java:316,
  329, 381; labels "Toothbrush paused", "Lift toothbrush to wake up",
  "Wake-up mode").
- Handlers: g/e mode 0, g/g and g/i mode 0 send all three; g/i mode 1 and every
  g/f mode send only 0209; g/e mode 1 (A1e/A1f) sends none (g/d returns false).
- Readback in the 0302 data (g/e, g/g, g/i, g/f): byte 1 brushPause, byte 2
  raiseWake, byte 12 brushMode (``!= 236``).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.oclean_ble.const import (
    DATA_BRUSH_PAUSE,
    DATA_RAISE_WAKE,
    DATA_WAKE_UP_MODE,
    WRITE_CHAR_UUID,
)
from custom_components.oclean_ble.parser import parse_device_settings_frame
from custom_components.oclean_ble.protocol import device_switch_keys, protocol_for_model
from custom_components.oclean_ble.switch import DEVICE_SWITCH_DESCRIPTIONS, OcleanDeviceSwitch
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.harness import make_known_coordinator, run_fake_action
from tests.fake_brush.profiles import PROFILES

ALL = {DATA_BRUSH_PAUSE, DATA_RAISE_WAKE, DATA_WAKE_UP_MODE}

# issue #172 (OCLEANY3P, handler g/e mode 0), reassembled 0302 data
Y3P_SETTINGS = bytes.fromhex("0c010100000000000c0100000000037f1a0c0214202100010f00f006f00e5f0c000000")
# issue #161 (OCLEANA1a, handler g/f mode 1), reassembled 0302 data (26 bytes)
A1A_SETTINGS = bytes.fromhex("6aee035300000000003e0020ec00014c1a0b0611293701010000")


# ---------------------------------------------------------------------------
# Readback from the 0302 settings data
# ---------------------------------------------------------------------------


def test_y3p_real_frame_reads_all_three():
    r = parse_device_settings_frame(Y3P_SETTINGS)
    assert r[DATA_BRUSH_PAUSE] is True
    assert r[DATA_RAISE_WAKE] is True
    assert r[DATA_WAKE_UP_MODE] is True  # byte 12 = 0x00, not 0xEC


def test_a1a_real_frame_wake_up_mode_off():
    assert parse_device_settings_frame(A1A_SETTINGS)[DATA_WAKE_UP_MODE] is False  # byte 12 = 0xEC


def test_zero_bytes_read_as_off():
    r = parse_device_settings_frame(bytes(34))
    assert r[DATA_BRUSH_PAUSE] is False
    assert r[DATA_RAISE_WAKE] is False
    assert r[DATA_WAKE_UP_MODE] is True  # only 0xEC means off


def test_short_frame_has_no_wake_up_mode():
    r = parse_device_settings_frame(bytes(12))
    assert DATA_WAKE_UP_MODE not in r
    assert DATA_BRUSH_PAUSE in r


# ---------------------------------------------------------------------------
# Which models get which switch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", ["OCLEANY3P", "OCLEANY3PD", "OCLEANY3PB", "OCLEANY3X"])
def test_all_three_on_g_e_g_g_and_g_i_mode_0(model):
    assert device_switch_keys(model, None) == ALL


@pytest.mark.parametrize("code", ["0001", "0003", "0004", "000A", "000B"])
def test_all_three_by_hh_hardware_revision(code):
    hw = "HH" + chr(int(code[:2], 16)) + chr(int(code[2:], 16)) + "\x00\x01"
    assert device_switch_keys("OCLEANNEW", hw) == ALL


@pytest.mark.parametrize(
    "model",
    ["OCLEANY3M", "OCLEANY3MH", "OCLEANY3", "OCLEANY3S", "OCLEANY3D", "OCLEANR3L", "OCLEANA1", "OCLEANA1a", "OCLEANY5"],
)
def test_only_wake_up_mode_on_g_i_mode_1_and_g_f(model):
    assert device_switch_keys(model, None) == {DATA_WAKE_UP_MODE}


@pytest.mark.parametrize("model", ["OCLEANA1e", "OCLEANA1f", "OCLEANX20", "OCLEANV1a", "OCLEANV20", "OCLEANY2", None])
def test_none_on_other_or_unknown_models(model):
    assert device_switch_keys(model, None) == frozenset()


# ---------------------------------------------------------------------------
# Writes against the fake brush
# ---------------------------------------------------------------------------


def _coord(model: str):
    coord = make_known_coordinator(model)
    coord._protocol = protocol_for_model(model)
    return coord


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("key", "enabled", "frame"),
    [
        (DATA_BRUSH_PAUSE, True, "022201"),
        (DATA_BRUSH_PAUSE, False, "022200"),
        (DATA_RAISE_WAKE, True, "022301"),
        (DATA_RAISE_WAKE, False, "022300"),
        (DATA_WAKE_UP_MODE, True, "020901"),
        (DATA_WAKE_UP_MODE, False, "0209ec"),
    ],
)
async def test_write_frames(key, enabled, frame):
    brush = FakeOcleanBrush(PROFILES["OCLEANY3P"])
    coord = _coord("OCLEANY3P")

    await run_fake_action(coord, brush, lambda c: c.async_set_device_switch(key, enabled))

    writes = [w for w in brush.command_log if w.data[:2] == bytes.fromhex(frame[:4])]
    assert [w.data for w in writes] == [bytes.fromhex(frame)]
    assert writes[0].uuid == WRITE_CHAR_UUID
    assert writes[0].outcome == "handled"
    assert coord.device_switch(key) is enabled


@pytest.mark.asyncio
async def test_unknown_key_raises():
    coord = _coord("OCLEANY3P")
    with pytest.raises(ValueError, match="unknown device switch"):
        await coord.async_set_device_switch("bogus", True)


def test_readback_sets_state_and_is_consumed():
    coord = _coord("OCLEANY3P")
    collected = {DATA_BRUSH_PAUSE: True, DATA_RAISE_WAKE: False, DATA_WAKE_UP_MODE: True}
    coord._apply_settings_readback(collected)
    assert coord.device_switch(DATA_BRUSH_PAUSE) is True
    assert coord.device_switch(DATA_RAISE_WAKE) is False
    assert coord.device_switch(DATA_WAKE_UP_MODE) is True
    assert not ALL & collected.keys()


@pytest.mark.asyncio
async def test_state_survives_restart():
    saved: dict = {}

    async def _fake_save(data):
        saved.update(data)

    coord = _coord("OCLEANY3P")
    coord._store.async_save = _fake_save
    coord._apply_settings_readback({DATA_BRUSH_PAUSE: True})
    await coord._save_store()

    fresh = _coord("OCLEANY3P")
    fresh._store.async_load = AsyncMock(return_value=saved)
    await fresh._load_store()
    assert fresh.device_switch(DATA_BRUSH_PAUSE) is True
    assert fresh.device_switch(DATA_RAISE_WAKE) is None


# ---------------------------------------------------------------------------
# Switch entities
# ---------------------------------------------------------------------------


def _entity(key: str, model: str | None, hw: str | None = None, state: bool | None = None):
    coord = MagicMock()
    coord.last_update_success = True
    coord.data = MagicMock(model_id=model, hw_revision=hw)
    coord.device_switch = MagicMock(return_value=state)
    coord.async_set_device_switch = AsyncMock()
    desc = next(d for d in DEVICE_SWITCH_DESCRIPTIONS if d.key == key)
    return OcleanDeviceSwitch(coord, desc, "AA:BB:CC:DD:EE:FF", "Oclean"), coord


def test_descriptions_cover_the_three_keys():
    assert {d.key for d in DEVICE_SWITCH_DESCRIPTIONS} == ALL


def test_available_only_where_the_handler_sends_it():
    assert _entity(DATA_BRUSH_PAUSE, "OCLEANY3P")[0].available is True
    assert _entity(DATA_BRUSH_PAUSE, "OCLEANY3M")[0].available is False
    assert _entity(DATA_WAKE_UP_MODE, "OCLEANY3M")[0].available is True
    assert _entity(DATA_WAKE_UP_MODE, "OCLEANX20")[0].available is False


def test_is_on_reads_the_coordinator_state():
    entity, coord = _entity(DATA_RAISE_WAKE, "OCLEANY3P", state=True)
    assert entity.is_on is True
    coord.device_switch.assert_called_with(DATA_RAISE_WAKE)


@pytest.mark.asyncio
async def test_turn_on_and_off_call_the_setter():
    entity, coord = _entity(DATA_WAKE_UP_MODE, "OCLEANY3M")
    await entity.async_turn_on()
    await entity.async_turn_off()
    assert [c.args for c in coord.async_set_device_switch.await_args_list] == [
        (DATA_WAKE_UP_MODE, True),
        (DATA_WAKE_UP_MODE, False),
    ]
