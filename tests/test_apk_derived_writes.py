"""Write features checked against APK 4.0.8: brush-head reset ACK, 0217 format, custom pnums."""

from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.oclean_ble.const import (
    CMD_BRUSH_HEAD_MAX,
    CMD_CLEAR_BRUSH_HEAD,
    DATA_BRUSH_HEAD_MAX_MINUTES,
    WRITE_CHAR_UUID,
)
from custom_components.oclean_ble.parser import parse_device_settings_frame
from custom_components.oclean_ble.program_utils import APP_DIY_MIN_PNUM, next_free_pnum
from custom_components.oclean_ble.protocol import protocol_for_model, supports_brush_head_max
from tests.fake_brush.device import FakeOcleanBrush
from tests.fake_brush.harness import make_known_coordinator, run_fake_action
from tests.fake_brush.profiles import PROFILES


def _coord(model: str):
    coord = make_known_coordinator(model)
    coord._protocol = protocol_for_model(model)
    coord._brush_head_sw_count = 7
    return coord


async def _fail_if_called(*_args, **_kwargs):
    raise AssertionError("no BLE connection expected")


def _writes(brush: FakeOcleanBrush, prefix: bytes) -> list[bytes]:
    return [w.data for w in brush.command_log if w.data.startswith(prefix)]


# ---------------------------------------------------------------------------
# 020F reset – APK g/b.java:71-96 waits for the reply and requires "OK"
# ---------------------------------------------------------------------------


class TestBrushHeadResetAck:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("model", ["OCLEANA1", "OCLEANA1a", "OCLEANA1f"])
    async def test_air1_resets_only_ha_counter(self, model):
        """Air 1 family: hasHead = false, no 020F in the app (issue #162)."""
        coord = _coord(model)
        coord.data = None
        coord._last_raw = {"model_id": model}
        coord._run_ble_action = _fail_if_called

        await coord.async_reset_brush_head()

        assert coord._brush_head_sw_count == 0

    @pytest.mark.asyncio
    async def test_ok_reply_resets_counter(self):
        brush = FakeOcleanBrush(PROFILES["OCLEANY3P"])
        coord = _coord("OCLEANY3P")

        await run_fake_action(coord, brush, lambda c: c.async_reset_brush_head())

        assert _writes(brush, CMD_CLEAR_BRUSH_HEAD) == [CMD_CLEAR_BRUSH_HEAD]
        assert brush.command_log[-1].uuid == WRITE_CHAR_UUID
        assert coord._brush_head_sw_count == 0

    @pytest.mark.asyncio
    async def test_rejected_reply_raises_and_keeps_counter(self):
        brush = FakeOcleanBrush(PROFILES["OCLEANY3P"])
        brush.head_reset_reply = b"NO"
        coord = _coord("OCLEANY3P")

        with pytest.raises(HomeAssistantError, match="rejected"):
            await run_fake_action(coord, brush, lambda c: c.async_reset_brush_head())

        assert coord._brush_head_sw_count == 7

    @pytest.mark.asyncio
    async def test_no_reply_raises_and_keeps_counter(self, monkeypatch):
        from custom_components.oclean_ble import coordinator as coord_mod

        monkeypatch.setattr(coord_mod, "BRUSH_HEAD_RESET_ACK_TIMEOUT", 0.05)
        brush = FakeOcleanBrush(PROFILES["OCLEANY3P"])
        brush.head_reset_reply = None
        coord = _coord("OCLEANY3P")

        with pytest.raises(HomeAssistantError, match="did not confirm"):
            await run_fake_action(coord, brush, lambda c: c.async_reset_brush_head())

        assert coord._brush_head_sw_count == 7


# ---------------------------------------------------------------------------
# 0217 brush-head max lifetime
# ---------------------------------------------------------------------------


class TestBrushHeadMaxDays:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("model", ["OCLEANY3P", "OCLEANY3PB", "OCLEANY3M"])
    async def test_big_endian_on_type1(self, model):
        """g/e mode 0, g/g and g/i modes 0/1 all use putShort big-endian."""
        brush = FakeOcleanBrush(PROFILES[model])
        coord = _coord(model)

        await run_fake_action(coord, brush, lambda c: c.async_set_brush_head_max_minutes(90))

        assert _writes(brush, CMD_BRUSH_HEAD_MAX) == [bytes.fromhex("0217005a")]

    @pytest.mark.asyncio
    async def test_little_endian_on_z1(self):
        """APK g/f.java:1612-1617 (mode 2 = OCLEAN_Y5) uses ByteOrder.LITTLE_ENDIAN."""
        brush = FakeOcleanBrush(PROFILES["OCLEANY5"])
        coord = _coord("OCLEANY5")

        await run_fake_action(coord, brush, lambda c: c.async_set_brush_head_max_minutes(90))

        assert _writes(brush, CMD_BRUSH_HEAD_MAX) == [bytes.fromhex("02175a00")]

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("OCLEANA1", False),  # g/f mode 1: no 0217
            ("OCLEANA1d", False),
            ("OCLEANA1e", False),  # g/e mode 1: no 0217
            ("OCLEANY3P", True),
            ("OCLEANY3M", True),
            ("OCLEANY5", True),
            (None, True),  # not known yet: keep offering it
            ("OCLEANNEW1", True),
        ],
    )
    def test_supported_models(self, model, expected):
        assert supports_brush_head_max(model) is expected

    def test_settings_frame_reads_head_max_value(self):
        data = bytearray(32)
        data[25:27] = (90).to_bytes(2, "big")
        assert parse_device_settings_frame(bytes(data))[DATA_BRUSH_HEAD_MAX_MINUTES] == 90

    def test_short_settings_frame_has_no_head_max_value(self):
        assert DATA_BRUSH_HEAD_MAX_MINUTES not in parse_device_settings_frame(bytes(26))

    @pytest.mark.parametrize(("raw", "expected"), [(90, 90), (240, 240), (7200, 7200), (65535, 65535), (0, None)])
    def test_coordinator_accepts_only_plausible_readback(self, raw, expected):
        coord = _coord("OCLEANY3P")
        coord._brush_head_max_minutes = None
        coord._apply_settings_readback({DATA_BRUSH_HEAD_MAX_MINUTES: raw})
        assert coord.brush_head_max_minutes == expected


# ---------------------------------------------------------------------------
# Custom programme numbers – APK og/a.java:110: pNum < 230 is a preset
# ---------------------------------------------------------------------------


class TestCustomPnumRange:
    def test_new_programmes_start_at_app_diy_range(self):
        assert APP_DIY_MIN_PNUM == 230
        assert next_free_pnum([]) == 230

    def test_legacy_programmes_do_not_block_new_slots(self):
        assert next_free_pnum([120, 121, 230]) == 231

    def test_exhausted_raises(self):
        with pytest.raises(ValueError, match="no free custom programme slot"):
            next_free_pnum(range(230, 256))


class TestCustomProgramStorePnum:
    def _store(self, programs=None):
        from unittest.mock import AsyncMock, MagicMock

        from custom_components.oclean_ble.programs import CustomProgramStore

        store = CustomProgramStore(MagicMock())
        store._programs = dict(programs or {})
        store._async_persist = AsyncMock()
        return store

    @pytest.mark.asyncio
    async def test_explicit_pnum_below_app_range_is_rejected(self):
        store = self._store()
        with pytest.raises(ValueError, match=">= 230"):
            await store.async_save("X", [(8, 30)], 150)

    @pytest.mark.asyncio
    async def test_existing_legacy_programme_can_be_overwritten(self):
        store = self._store({120: {"name": "Old", "steps": [(8, 30)]}})
        assert await store.async_save("Old2", [(9, 30)], 120) == 120
        assert store.get(120)["name"] == "Old2"

    @pytest.mark.asyncio
    async def test_new_programme_gets_app_diy_pnum(self):
        store = self._store({120: {"name": "Old", "steps": [(8, 30)]}})
        assert await store.async_save("New", [(8, 30)]) == 230
