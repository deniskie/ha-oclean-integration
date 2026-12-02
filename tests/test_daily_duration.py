"""Duration Rating = today's total brushing time / 240 s (issue #154).

APK 4.0.8 MineReportModel.java:83-97: per day, timeLongRatio = sum of every
session's timeLong / 240 (a daily aggregate next to timesRatio = count / 2).
It is not a per-session value: 115 s of one session is 48 % of the day.
"""

from __future__ import annotations

import datetime
from unittest.mock import MagicMock

import pytest

from custom_components.oclean_ble.const import DATA_LAST_BRUSH_DURATION, DATA_LAST_BRUSH_TIME
from custom_components.oclean_ble.sensor import OcleanDurationRatingSensor
from tests.test_coordinator import _make_coordinator


def _ts(dt: datetime.datetime) -> int:
    return int(dt.timestamp())


def _session(dt, duration):
    return {DATA_LAST_BRUSH_TIME: _ts(dt), DATA_LAST_BRUSH_DURATION: duration}


NOW = datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)


def test_sums_new_sessions_of_today_only():
    coord = _make_coordinator()
    sessions = [
        _session(NOW - datetime.timedelta(hours=4), 115),
        _session(NOW - datetime.timedelta(hours=1), 120),
        _session(NOW - datetime.timedelta(days=1), 180),  # yesterday
    ]
    coord._add_daily_brush_time(sessions, threshold_ts=0, now=NOW)
    assert coord.daily_brush_seconds(now=NOW) == 235


def test_already_imported_sessions_do_not_count_twice():
    coord = _make_coordinator()
    s = _session(NOW - datetime.timedelta(hours=1), 120)
    coord._add_daily_brush_time([s], threshold_ts=0, now=NOW)
    coord._add_daily_brush_time([s], threshold_ts=s[DATA_LAST_BRUSH_TIME], now=NOW)
    assert coord.daily_brush_seconds(now=NOW) == 120


def test_total_resets_on_a_new_day():
    coord = _make_coordinator()
    coord._add_daily_brush_time([_session(NOW, 120)], threshold_ts=0, now=NOW)
    assert coord.daily_brush_seconds(now=NOW + datetime.timedelta(days=1)) == 0


@pytest.mark.parametrize(("seconds", "pct"), [(115, 48), (235, 98), (300, 100), (0, 0)])
def test_rating_sensor_uses_daily_total(seconds, pct):
    coord = MagicMock()
    coord.data = MagicMock()
    coord.daily_brush_seconds.return_value = seconds
    sensor = OcleanDurationRatingSensor(coord, "AA:BB:CC:DD:EE:FF", "Oclean")
    assert sensor.native_value == pct


async def test_daily_total_survives_restart():
    coord = _make_coordinator()
    coord._add_daily_brush_time([_session(datetime.datetime.now(), 90)], threshold_ts=0)
    saved = {}

    async def _save(data):
        saved.update(data)

    coord._store = MagicMock()
    coord._store.async_save = _save
    await coord._save_store()
    assert saved["daily_brush_seconds"] == 90
    assert saved["daily_brush_date"] == datetime.date.today().isoformat()
