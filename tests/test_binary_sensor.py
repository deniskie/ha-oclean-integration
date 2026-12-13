"""Tests for binary_sensor.py – the Oclean charging binary sensor."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from custom_components.oclean_ble.binary_sensor import (
    BINARY_SENSOR_DESCRIPTIONS,
    OcleanBinarySensor,
)
from custom_components.oclean_ble.models import OcleanDeviceData


def _make_binary_sensor(key, data=None, last_update_success=True):
    coord = MagicMock()
    coord.data = OcleanDeviceData.from_dict(data) if data is not None else None
    coord.last_update_success = last_update_success
    desc = next(d for d in BINARY_SENSOR_DESCRIPTIONS if d.key == key)
    return OcleanBinarySensor(coord, desc, "AA:BB:CC:DD:EE:FF", "Oclean")


class TestDescriptions:
    def test_charging_description(self):
        desc = next(d for d in BINARY_SENSOR_DESCRIPTIONS if d.key == "charging")
        assert desc.device_class == BinarySensorDeviceClass.BATTERY_CHARGING
        assert desc.translation_key == "charging"


class TestChargingSensor:
    @pytest.mark.parametrize("value", [True, False])
    def test_is_on_reflects_coordinator(self, value):
        sensor = _make_binary_sensor("charging", data={"charging": value})
        assert sensor.is_on is value

    def test_is_on_none_when_not_reported(self):
        sensor = _make_binary_sensor("charging", data={"battery": 50})
        assert sensor.is_on is None

    def test_unique_id(self):
        sensor = _make_binary_sensor("charging", data={})
        assert sensor._attr_unique_id == "AA:BB:CC:DD:EE:FF_charging"

    def test_unavailable_without_data(self):
        sensor = _make_binary_sensor("charging", data=None)
        assert sensor.available is False
        assert sensor.is_on is None
