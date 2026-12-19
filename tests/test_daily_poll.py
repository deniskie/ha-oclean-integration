"""Tests for the optional once-a-day poll (options flow → coordinator schedule)."""

from __future__ import annotations

import pytest

from tests.test_coordinator import _make_coordinator


def test_daily_poll_time_disables_interval():
    from custom_components.oclean_ble.coordinator import OcleanCoordinator
    from tests.test_coordinator import _make_hass

    coord = OcleanCoordinator(_make_hass(), "AA:BB:CC:DD:EE:FF", "Oclean", 300, daily_poll_time="23:00:00")
    assert coord.update_interval is None
    assert coord.daily_poll_time.hour == 23
    assert coord.daily_poll_time.minute == 0


def test_invalid_daily_poll_time_keeps_interval():
    from custom_components.oclean_ble.coordinator import OcleanCoordinator
    from tests.test_coordinator import _make_hass

    coord = OcleanCoordinator(_make_hass(), "AA:BB:CC:DD:EE:FF", "Oclean", 300, daily_poll_time="25:99")
    assert coord.daily_poll_time is None
    assert coord.update_interval.total_seconds() == 300


def test_daily_poll_accepts_hh_mm():
    from custom_components.oclean_ble.coordinator import _parse_daily_poll_time

    assert _parse_daily_poll_time("07:30").minute == 30
    assert _parse_daily_poll_time("") is None


@pytest.mark.asyncio
async def test_daily_poll_success_schedules_no_retry(monkeypatch):
    import custom_components.oclean_ble.coordinator as mod

    scheduled = []
    monkeypatch.setattr(mod, "async_call_later", lambda _h, delay, cb: scheduled.append(delay) or (lambda: None))
    coord = _make_coordinator()

    async def _ok():
        coord.last_poll_successful = True

    coord.async_poll_now = _ok
    await coord.async_daily_poll()
    assert scheduled == []


@pytest.mark.asyncio
async def test_daily_poll_failure_retries_up_to_limit(monkeypatch):
    import custom_components.oclean_ble.coordinator as mod
    from custom_components.oclean_ble.const import DAILY_POLL_MAX_RETRIES, DAILY_POLL_RETRY_INTERVAL_S

    callbacks = []
    monkeypatch.setattr(mod, "async_call_later", lambda _h, delay, cb: callbacks.append((delay, cb)) or (lambda: None))
    coord = _make_coordinator()
    calls = 0

    async def _fail():
        nonlocal calls
        calls += 1
        coord.last_poll_successful = False

    coord.async_poll_now = _fail
    await coord.async_daily_poll()
    # run each scheduled retry until none is left
    while callbacks:
        delay, cb = callbacks.pop(0)
        assert delay == DAILY_POLL_RETRY_INTERVAL_S
        await cb(None)
    assert calls == DAILY_POLL_MAX_RETRIES + 1
    assert coord._daily_retries == 0


@pytest.mark.asyncio
async def test_daily_retry_stops_after_success(monkeypatch):
    import custom_components.oclean_ble.coordinator as mod

    callbacks = []
    monkeypatch.setattr(mod, "async_call_later", lambda _h, delay, cb: callbacks.append(cb) or (lambda: None))
    coord = _make_coordinator()
    results = iter([False, False, True])

    async def _poll():
        coord.last_poll_successful = next(results)

    coord.async_poll_now = _poll
    await coord.async_daily_poll()
    while callbacks:
        await callbacks.pop(0)(None)
    assert coord._daily_retries == 0


@pytest.mark.asyncio
async def test_no_retry_after_unload_during_poll(monkeypatch):
    """An options change reloads the entry while the daily poll runs: the old
    coordinator must not schedule a retry that outlives the unload."""
    import custom_components.oclean_ble.coordinator as mod

    scheduled = []
    monkeypatch.setattr(mod, "async_call_later", lambda _h, delay, cb: scheduled.append(cb) or (lambda: None))
    coord = _make_coordinator()

    async def _fail_after_unload():
        coord.async_shutdown_daily()  # entry unloaded while the poll is in flight
        coord.last_poll_successful = False

    coord.async_poll_now = _fail_after_unload
    await coord.async_daily_poll()
    assert scheduled == []
