"""Devices the app identifies by an 'HH' DIS hardware revision (issue #154).

APK 4.0.8: bytes 2-3 of the hardware revision give the DeviceType code
(``HH 00 0B 00 01`` -> OCLEAN_000B, protocol 51 -> profile YD000B). Profiles
with ``isNewValidBrushTime`` (fc/a.java: YD0001/3/4/5/6, YD000A-YD0014) count
a zone as covered when its raw value is >= 9 s (a2/b.java), without the
duration normalisation older models use. Handler g/i (codes 0004, 000B) has no
gestureCode/powerArray in its record (androidx/fragment/app/q.java:295-394).
"""

from __future__ import annotations

import asyncio

import pytest

from custom_components.oclean_ble.const import (
    DATA_HW_REVISION,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_GESTURE_CODE,
    DATA_LAST_BRUSH_POWER_ARRAY,
)
from custom_components.oclean_ble.parser import parse_t1_c3385w0_record
from custom_components.oclean_ble.protocol import (
    format_hw_revision,
    has_gesture_power,
    hh_device_code,
    uses_raw_area_seconds,
)
from tests.fake_brush.records import packetize_0307
from tests.test_coordinator import _make_coordinator

Y3X_HW = "HH\x00\x0b\x00\x01"
# issue #154: latest OCLEANY3X record; the app shows 6/8 zones (lli=5, uri=7 < 9 s)
Y3X_RECORD = bytes.fromhex("1a0a130f2f150000b4007303035c0000001b00211a1019110f130509070a0e00006300ffffffffffffff")


@pytest.mark.parametrize(
    ("hw", "code"),
    [(Y3X_HW, "000B"), ("HH\x00\x03\x00\x04", "0003"), ("Rev.D", None), (None, None), ("HH", None)],
)
def test_hh_device_code(hw, code):
    assert hh_device_code(hw) == code


@pytest.mark.parametrize(
    ("hw", "raw"), [(Y3X_HW, True), ("HH\x00\x03\x00\x04", True), ("HH\x00\x02\x00\x01", False), ("Rev.D", False)]
)
def test_raw_area_seconds_follows_app_profile(hw, raw):
    assert uses_raw_area_seconds(hw) is raw


@pytest.mark.parametrize(
    ("hw", "has"), [(Y3X_HW, False), ("HH\x00\x04\x00\x01", False), ("HH\x00\x03\x00\x04", True), ("Rev.D", True)]
)
def test_gesture_power_only_outside_g_i_handler(hw, has):
    assert has_gesture_power(hw) is has


def test_format_hw_revision():
    assert format_hw_revision(Y3X_HW) == "HH 000B 0001"
    assert format_hw_revision("Rev.D") == "Rev.D"
    assert format_hw_revision(None) is None


def test_raw_coverage_matches_app_for_y3x_record():
    r = parse_t1_c3385w0_record(Y3X_RECORD, raw_area_seconds=True)
    assert r[DATA_LAST_BRUSH_COVERAGE] == 75
    # Normalised by validDuration (115 s, not the 180 s programme): lli 5 and uri 7
    # scale to 6.0 and 8.4 < 9, so this path also gives the app's 6/8.
    assert parse_t1_c3385w0_record(Y3X_RECORD)[DATA_LAST_BRUSH_COVERAGE] == 75


@pytest.mark.parametrize(
    ("model", "hw", "threshold"),
    [
        ("OCLEANY3PB", "HH\x00\x03\x00\x04", 8),  # YD0003: a2/b.java:326-333
        ("OCLEANY3PD", "Rev.D", 10),  # Y3PD: a2/b.java:318-325
        ("OCLEANY3X", Y3X_HW, 9),
        ("OCLEANY3M", None, 9),
    ],
)
def test_coverage_threshold_per_app_profile(model, hw, threshold):
    coordinator = _make_coordinator()
    kwargs = coordinator._record_parse_kwargs({"model_id": model, DATA_HW_REVISION: hw})
    assert kwargs["coverage_norm_threshold"] == threshold


def test_gesture_power_can_be_omitted():
    r = parse_t1_c3385w0_record(Y3X_RECORD, include_gesture_power=False)
    assert DATA_LAST_BRUSH_GESTURE_CODE not in r
    assert DATA_LAST_BRUSH_POWER_ARRAY not in r
    assert r[DATA_LAST_BRUSH_AREAS]["lower_left_in"] == 5


def test_coordinator_uses_hw_revision_for_y3x_records():
    coord = _make_coordinator()
    collected = {DATA_HW_REVISION: Y3X_HW, "model_id": "OCLEANY3X"}
    sessions = []
    handler, _flush = coord._make_notification_handler(collected, sessions, set(), asyncio.Event())
    for p in packetize_0307([Y3X_RECORD]):
        handler(None, bytearray(p))
    assert len(sessions) == 1
    assert sessions[0][DATA_LAST_BRUSH_COVERAGE] == 75
    assert DATA_LAST_BRUSH_POWER_ARRAY not in sessions[0]


def test_hw_revision_sensor_is_readable():
    from tests.test_sensor import _make_sensor

    sensor = _make_sensor(DATA_HW_REVISION, data={DATA_HW_REVISION: Y3X_HW})
    assert sensor.native_value == "HH 000B 0001"
