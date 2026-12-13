"""Tests for switch.py – the Oclean switch entities."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.switch import SwitchEntityDescription

from custom_components.oclean_ble.switch import SWITCH_DESCRIPTIONS, OcleanSwitch

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_coordinator(**props):
    """Create a mock coordinator with configurable property values."""
    coord = MagicMock()
    coord.data = MagicMock()
    coord.last_update_success = True
    # Default all properties to None
    coord.area_remind = props.get("area_remind")
    coord.over_pressure = props.get("over_pressure")
    # Async setters
    coord.async_set_area_remind = AsyncMock()
    coord.async_set_over_pressure = AsyncMock()
    return coord


def _make_switch(key, **coord_props):
    coord = _make_coordinator(**coord_props)
    desc = next(d for d in SWITCH_DESCRIPTIONS if d.key == key)
    return OcleanSwitch(coord, desc, "AA:BB:CC:DD:EE:FF", "Oclean"), coord


# ---------------------------------------------------------------------------
# SWITCH_DESCRIPTIONS
# ---------------------------------------------------------------------------


class TestSwitchDescriptions:
    def test_all_keys(self):
        """0239/0240 are gone: the app sends them only to BAIYAO_W1 (APK 4.0.8 g/i.java:481,537)."""
        keys = {d.key for d in SWITCH_DESCRIPTIONS}
        assert keys == {"area_remind", "over_pressure"}


# ---------------------------------------------------------------------------
# OcleanSwitch.is_on
# ---------------------------------------------------------------------------


class TestOcleanSwitchIsOn:
    @pytest.mark.parametrize("key", ["area_remind", "over_pressure"])
    def test_is_on_none_by_default(self, key):
        switch, _ = _make_switch(key)
        assert switch.is_on is None

    @pytest.mark.parametrize("key", ["area_remind", "over_pressure"])
    def test_is_on_true(self, key):
        switch, _ = _make_switch(key, **{key: True})
        assert switch.is_on is True

    @pytest.mark.parametrize("key", ["area_remind", "over_pressure"])
    def test_is_on_false(self, key):
        switch, _ = _make_switch(key, **{key: False})
        assert switch.is_on is False


# ---------------------------------------------------------------------------
# OcleanSwitch.async_turn_on / async_turn_off
# ---------------------------------------------------------------------------


class TestOcleanSwitchTurnOnOff:
    @pytest.mark.parametrize(
        ("key", "setter"),
        [
            ("area_remind", "async_set_area_remind"),
            ("over_pressure", "async_set_over_pressure"),
        ],
    )
    @pytest.mark.asyncio
    async def test_turn_on_calls_setter(self, key, setter):
        switch, coord = _make_switch(key)
        await switch.async_turn_on()
        getattr(coord, setter).assert_awaited_once_with(True)

    @pytest.mark.parametrize(
        ("key", "setter"),
        [
            ("area_remind", "async_set_area_remind"),
            ("over_pressure", "async_set_over_pressure"),
        ],
    )
    @pytest.mark.asyncio
    async def test_turn_off_calls_setter(self, key, setter):
        switch, coord = _make_switch(key)
        await switch.async_turn_off()
        getattr(coord, setter).assert_awaited_once_with(False)


# ---------------------------------------------------------------------------
# OcleanSwitch – assumed state
# ---------------------------------------------------------------------------


class TestOcleanSwitchAssumedState:
    def test_assumed_state_is_true(self):
        switch, _ = _make_switch("area_remind")
        assert switch._attr_assumed_state is True


# ---------------------------------------------------------------------------
# OcleanSwitch – unknown key (defensive)
# ---------------------------------------------------------------------------


class TestOcleanSwitchUnknownKey:
    def test_is_on_returns_none_for_unknown_key(self):
        coord = _make_coordinator()
        desc = SwitchEntityDescription(key="nonexistent")
        switch = OcleanSwitch(coord, desc, "AA:BB:CC:DD:EE:FF", "Oclean")
        assert switch.is_on is None

    @pytest.mark.asyncio
    async def test_turn_on_noop_for_unknown_key(self):
        coord = _make_coordinator()
        desc = SwitchEntityDescription(key="nonexistent")
        switch = OcleanSwitch(coord, desc, "AA:BB:CC:DD:EE:FF", "Oclean")
        # Should not raise
        await switch.async_turn_on()

    @pytest.mark.asyncio
    async def test_turn_off_noop_for_unknown_key(self):
        coord = _make_coordinator()
        desc = SwitchEntityDescription(key="nonexistent")
        switch = OcleanSwitch(coord, desc, "AA:BB:CC:DD:EE:FF", "Oclean")
        await switch.async_turn_off()


def test_parallel_updates_serialises_ble_actions():
    """The brush accepts one GATT connection; entity actions must be serialised."""
    from custom_components.oclean_ble import switch as platform_module

    assert platform_module.PARALLEL_UPDATES == 1


# ---------------------------------------------------------------------------
# async_setup_entry – removes the retired 0239/0240 switches from the registry
# ---------------------------------------------------------------------------


class TestRetiredSwitchCleanup:
    @pytest.mark.asyncio
    async def test_setup_removes_retired_switch_entities(self, monkeypatch):
        from custom_components.oclean_ble import switch as switch_mod
        from custom_components.oclean_ble.const import CONF_MAC_ADDRESS, DOMAIN

        mac = "AA:BB:CC:DD:EE:FF"
        registry = MagicMock()
        registry.async_get_entity_id.side_effect = lambda platform, domain, uid: (
            f"switch.{uid}" if uid in {f"{mac}_remind_switch", f"{mac}_running_switch"} else None
        )
        monkeypatch.setattr(switch_mod.er, "async_get", lambda hass: registry)
        hass = MagicMock()
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {CONF_MAC_ADDRESS: mac}
        hass.data = {DOMAIN: {"e1": _make_coordinator()}}
        added = []

        await switch_mod.async_setup_entry(hass, entry, added.extend)

        removed = {c.args[0] for c in registry.async_remove.call_args_list}
        assert removed == {f"switch.{mac}_remind_switch", f"switch.{mac}_running_switch"}
        assert {e.entity_description.key for e in added} == {
            "area_remind",
            "over_pressure",
            "brush_pause",
            "raise_wake",
            "wake_up_mode",
        }
