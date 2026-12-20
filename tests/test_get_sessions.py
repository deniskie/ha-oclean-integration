"""Recent-session list and the get_sessions action (#214)."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError

from custom_components.oclean_ble import GET_SESSIONS_SCHEMA, async_setup_entry
from custom_components.oclean_ble import session_history as sh
from custom_components.oclean_ble.const import (
    CONF_DEVICE_NAME,
    CONF_MAC_ADDRESS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_PNUM,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    SERVICE_GET_SESSIONS,
    SESSION_HISTORY_DAYS,
    SESSION_HISTORY_MAX,
)
from custom_components.oclean_ble.coordinator import OcleanCoordinator, _is_plausible_session_ts
from tests.fake_brush.harness import make_known_coordinator, run_fake_poll
from tests.test_fake_brush_scenarios import fake

NOW = 1_766_000_000  # fixed "now" for the pure-function tests
DAY = 86400


def _s(ts, **kw):
    return {DATA_LAST_BRUSH_TIME: ts, DATA_LAST_BRUSH_DURATION: 120, **kw}


class _MemStore:
    """Store stand-in that keeps what was saved."""

    def __init__(self, data=None):
        self.data = data

    async def async_load(self):
        return self.data

    async def async_save(self, data):
        self.data = data


# ---------------------------------------------------------------------------
# session_history (pure)
# ---------------------------------------------------------------------------


class TestMerge:
    def test_only_sessions_above_threshold(self):
        h = sh.merge_new_sessions([], [_s(NOW - 300), _s(NOW - 200), _s(NOW - 100)], NOW - 200, now=NOW)
        assert [e["ts"] for e in h] == [NOW - 100]

    def test_known_timestamp_not_added_twice(self):
        h = sh.merge_new_sessions([], [_s(NOW - 100)], 0, now=NOW)
        h = sh.merge_new_sessions(h, [_s(NOW - 100)], 0, now=NOW)
        assert len(h) == 1

    def test_same_timestamp_in_one_poll_keeps_most_complete(self):
        short = _s(NOW - 100)
        full = _s(NOW - 100, **{DATA_LAST_BRUSH_SCORE: 88, DATA_LAST_BRUSH_COVERAGE: 75})
        h = sh.merge_new_sessions([], [full, short], 0, now=NOW)
        assert h == [{"ts": NOW - 100, "duration": 120, "score": 88, "coverage": 75}]

    def test_fields_and_none_dropped(self):
        s = _s(
            NOW - 50,
            **{
                DATA_LAST_BRUSH_DURATION_SCHEDULED: 150,
                DATA_LAST_BRUSH_SCORE: None,
                DATA_LAST_BRUSH_PNUM: 72,
                "last_brush_areas": {"x": 1},  # not part of the list
            },
        )
        assert sh.merge_new_sessions([], [s], 0, now=NOW) == [
            {"ts": NOW - 50, "duration": 120, "duration_scheduled": 150, "pnum": 72}
        ]

    def test_sorted_oldest_first(self):
        h = sh.merge_new_sessions([], [_s(NOW - 10), _s(NOW - 30), _s(NOW - 20)], 0, now=NOW)
        assert [e["ts"] for e in h] == [NOW - 30, NOW - 20, NOW - 10]

    def test_no_new_sessions_returns_same_list(self):
        h = [{"ts": NOW - 10}]
        assert sh.merge_new_sessions(h, [], 0, now=NOW) is h


class TestMergeFillsKnownSessions:
    """A later, more complete report of a known session fills in its missing fields (review #224)."""

    def test_full_record_after_inline_record(self):
        ts = int(NOW) - 100
        h = sh.merge_new_sessions([], [_s(ts)], threshold_ts=0, now=NOW)
        assert h == [{"ts": ts, "duration": 120}]
        # Next poll: _last_session_ts moved to ts, the full record arrives.
        h = sh.merge_new_sessions(h, [_s(ts, **{DATA_LAST_BRUSH_SCORE: 88})], threshold_ts=ts, now=NOW)
        assert h == [{"ts": ts, "duration": 120, "score": 88}]

    def test_existing_fields_are_not_overwritten(self):
        ts = int(NOW) - 100
        h = [{"ts": ts, "duration": 120, "score": 88}]
        out = sh.merge_new_sessions(h, [_s(ts, **{DATA_LAST_BRUSH_DURATION: 95, DATA_LAST_BRUSH_SCORE: 1})], ts, NOW)
        assert out is h

    def test_nothing_missing_returns_same_list(self):
        ts = int(NOW) - 100
        h = [{"ts": ts, "duration": 120}]
        assert sh.merge_new_sessions(h, [_s(ts)], threshold_ts=ts, now=NOW) is h


class TestTimeZone:
    """start/end and started_at use HA's time zone, not the process's (review #224)."""

    def test_ha_time_zone(self):
        assert sh.ha_time_zone(SimpleNamespace(config=SimpleNamespace(time_zone="Europe/Berlin"))) == ZoneInfo(
            "Europe/Berlin"
        )
        assert sh.ha_time_zone(SimpleNamespace(config=SimpleNamespace(time_zone="Not/AZone"))) is None
        assert sh.ha_time_zone(MagicMock()) is None

    def test_naive_bound_is_read_in_ha_zone(self):
        berlin = ZoneInfo("Europe/Berlin")
        # 2026-12-14 00:30 Berlin = 2026-12-13 23:30 UTC
        ts = int(datetime(2026, 12, 14, 0, 30, tzinfo=berlin).timestamp())
        start = sh.localize(datetime(2026, 12, 14), berlin)
        end = sh.localize(datetime(2026, 12, 14, 23, 59, 59), berlin)
        out = sh.to_response([{"ts": ts, "duration": 120}], start, end, berlin)
        assert out == [{"started_at": "2026-12-14T00:30:00+01:00", "duration": 120}]

    def test_aware_bound_is_kept(self):
        aware = datetime(2026, 12, 14, tzinfo=UTC)
        assert sh.localize(aware, ZoneInfo("Europe/Berlin")) is aware
        assert sh.localize(None, None) is None


class TestPrune:
    def test_drops_sessions_older_than_the_window(self):
        old = NOW - SESSION_HISTORY_DAYS * DAY - 1
        edge = NOW - SESSION_HISTORY_DAYS * DAY
        h = sh.merge_new_sessions([], [_s(old), _s(edge), _s(NOW)], 0, now=NOW)
        assert [e["ts"] for e in h] == [edge, NOW]

    def test_keeps_at_most_max_newest(self):
        sessions = [_s(NOW - i * 60) for i in range(SESSION_HISTORY_MAX + 20)]
        h = sh.merge_new_sessions([], sessions, 0, now=NOW)
        assert len(h) == SESSION_HISTORY_MAX
        assert h[-1]["ts"] == NOW
        assert h[0]["ts"] == NOW - (SESSION_HISTORY_MAX - 1) * 60


class TestLoad:
    def test_drops_malformed_and_implausible_entries(self):
        now = time.time()
        good = {"ts": int(now) - 100, "duration": 120}
        stored = [good, {"ts": "x"}, {"ts": True}, {"ts": 0}, "junk", {"ts": int(now) + 10 * DAY}, {}]
        assert sh.load(stored, _is_plausible_session_ts) == [good]

    def test_not_a_list(self):
        assert sh.load({"ts": 1}, _is_plausible_session_ts) == []

    def test_seed_from_last_session(self):
        ts = int(time.time()) - 3600
        last = {DATA_LAST_BRUSH_TIME: ts, DATA_LAST_BRUSH_DURATION: 95, DATA_LAST_BRUSH_SCORE: 70}
        assert sh.seed_from_last_session(last) == [{"ts": ts, "duration": 95, "score": 70}]
        assert sh.seed_from_last_session({}) == []


class TestResponse:
    def test_started_at_is_local_iso_with_offset(self):
        out = sh.to_response([{"ts": NOW, "duration": 120, "score": 90}])
        assert out == [
            {"started_at": datetime.fromtimestamp(NOW).astimezone().isoformat(), "duration": 120, "score": 90}
        ]
        assert datetime.fromisoformat(out[0]["started_at"]).timestamp() == NOW

    def test_start_end_filter_inclusive(self):
        h = [{"ts": NOW - 200}, {"ts": NOW - 100}, {"ts": NOW}]
        start = datetime.fromtimestamp(NOW - 100).astimezone()
        end = datetime.fromtimestamp(NOW - 100).astimezone()
        assert [r["started_at"] for r in sh.to_response(h, start, end)] == [
            datetime.fromtimestamp(NOW - 100).astimezone().isoformat()
        ]
        assert len(sh.to_response(h, start=start)) == 2
        assert len(sh.to_response(h, end=end)) == 2

    def test_routine_length_mirrors_duration_scheduled(self):
        """toothbrush-card reads the target length as routine_length (philips_sonicare_ble/quip_ble name)."""
        out = sh.to_response([{"ts": NOW, "duration": 128, "duration_scheduled": 150}, {"ts": NOW + 1}])
        assert out[0]["routine_length"] == 150
        assert "routine_length" not in out[1]


# ---------------------------------------------------------------------------
# Coordinator against the fake brush
# ---------------------------------------------------------------------------


async def test_poll_fills_the_list_and_a_second_poll_adds_nothing():
    b = fake("OCLEANY3M")
    first = b.brush(duration=120, score=90)
    second = b.brush(duration=95, score=70)  # one minute later: same hour
    coord = make_known_coordinator("OCLEANY3M")
    await run_fake_poll(coord, b)
    sessions = await coord.async_recent_sessions()
    assert [datetime.fromisoformat(s["started_at"]).timestamp() for s in sessions] == [
        int(first.when.timestamp()),
        int(second.when.timestamp()),
    ]
    assert [s["duration"] for s in sessions] == [120, 95]
    assert [s["score"] for s in sessions] == [90, 70]

    await run_fake_poll(coord, b)
    assert len(await coord.async_recent_sessions()) == 2

    b.brush(duration=130)
    await run_fake_poll(coord, b)
    assert len(await coord.async_recent_sessions()) == 3


async def test_list_survives_a_restart():
    b = fake("OCLEANY3M")
    b.brush(duration=120, score=90)
    store = _MemStore()
    coord = make_known_coordinator("OCLEANY3M")
    coord._store = store
    await run_fake_poll(coord, b)
    assert len(store.data["sessions"]) == 1

    restarted = OcleanCoordinator(MagicMock(), "AA:BB:CC:DD:EE:FF", "Fake", 300)
    restarted._store = store
    # Asked before the first poll: the store is loaded on demand.
    assert await restarted.async_recent_sessions() == await coord.async_recent_sessions()


async def test_store_without_list_is_seeded_with_last_session():
    ts = int(time.time()) - 3600
    store = _MemStore(
        {"last_session_ts": ts, "last_session": {DATA_LAST_BRUSH_TIME: ts, DATA_LAST_BRUSH_DURATION: 110}}
    )
    coord = OcleanCoordinator(MagicMock(), "AA:BB:CC:DD:EE:FF", "Fake", 300)
    coord._store = store
    sessions = await coord.async_recent_sessions()
    assert [s["duration"] for s in sessions] == [110]


async def test_concurrent_requests_load_the_store_once():
    async def _slow_load():
        await asyncio.sleep(0)
        return {"sessions": []}

    store = _MemStore()
    store.async_load = AsyncMock(side_effect=_slow_load)
    coord = OcleanCoordinator(MagicMock(), "AA:BB:CC:DD:EE:FF", "Fake", 300)
    coord._store = store
    await asyncio.gather(coord.async_recent_sessions(), coord.async_recent_sessions())
    assert store.async_load.await_count == 1


# ---------------------------------------------------------------------------
# The action
# ---------------------------------------------------------------------------


def _setup_with_coordinators(*entry_ids):
    """Run async_setup_entry for each entry id; return hass and the registered handler."""
    from homeassistant.config_entries import ConfigEntry

    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    registered = {}
    hass.services.has_service = lambda _d, name: name in registered
    hass.services.async_register = lambda _d, name, handler, **kw: registered.setdefault(name, (handler, kw))
    coords = {}
    with (
        patch("custom_components.oclean_ble._attach_file_handler", new_callable=AsyncMock),
        patch("custom_components.oclean_ble.OcleanCoordinator") as cls,
    ):
        for entry_id in entry_ids:
            coord = MagicMock(spec=OcleanCoordinator)
            coord.async_refresh = AsyncMock()
            coord.async_recent_sessions = AsyncMock(return_value=[{"started_at": entry_id}])
            cls.return_value = coord
            coords[entry_id] = coord
            entry = ConfigEntry(
                data={CONF_MAC_ADDRESS: "AA:BB:CC:DD:EE:FF", CONF_DEVICE_NAME: "Oclean"},
                options={},
                entry_id=entry_id,
            )
            asyncio.run(async_setup_entry(hass, entry))
    return hass, registered, coords


def _call(handler, data, devices=None, entities=None, selected=None):
    """Run the handler; *selected* is what HA's target helper resolves the call to."""
    dev_reg = MagicMock()
    dev_reg.async_get = (devices or {}).get
    ent_reg = MagicMock()
    ent_reg.async_get = (entities or {}).get
    sel = SimpleNamespace(referenced=set(), indirectly_referenced=set(), referenced_devices=set())
    for key, value in (selected or {}).items():
        setattr(sel, key, set(value))
    with (
        patch("custom_components.oclean_ble.dr.async_get", return_value=dev_reg, create=True),
        patch("custom_components.oclean_ble.er.async_get", return_value=ent_reg, create=True),
        patch("custom_components.oclean_ble._referenced_entity_ids", return_value=sel),
    ):
        return asyncio.run(handler(SimpleNamespace(data=GET_SESSIONS_SCHEMA(data))))


def test_registered_as_response_only():
    from homeassistant.core import SupportsResponse

    _hass, registered, _ = _setup_with_coordinators("e1")
    _handler, kw = registered[SERVICE_GET_SESSIONS]
    assert kw["supports_response"] == SupportsResponse.ONLY


def test_device_target_resolves_to_its_entry():
    _hass, registered, coords = _setup_with_coordinators("e1", "e2")
    handler = registered[SERVICE_GET_SESSIONS][0]
    devices = {"dev2": SimpleNamespace(config_entries={"other_integration", "e2"})}
    result = _call(handler, {"device_id": ["dev2"]}, devices, selected={"referenced_devices": ["dev2"]})
    assert result == {"status": "ok", "sessions": [{"started_at": "e2"}]}
    coords["e2"].async_recent_sessions.assert_awaited_once_with(None, None)


def test_entity_target_resolves_to_its_entry():
    """toothbrush-card calls the action with one of the brush's sensors as entity_id."""
    _hass, registered, coords = _setup_with_coordinators("e1", "e2")
    handler = registered[SERVICE_GET_SESSIONS][0]
    entities = {"sensor.oclean_last_brush_duration": SimpleNamespace(config_entry_id="e1")}
    result = _call(
        handler,
        {"entity_id": "sensor.oclean_last_brush_duration", "start": "2026-12-14T00:00:00.000Z"},
        entities=entities,
        selected={"referenced": ["sensor.oclean_last_brush_duration"]},
    )
    assert result == {"status": "ok", "sessions": [{"started_at": "e1"}]}
    start, _end = coords["e1"].async_recent_sessions.await_args.args
    assert start.utcoffset() == timedelta(0)


def test_area_target_ignores_other_integrations():
    """An area with one brush and unrelated devices/entities resolves to the brush."""
    _hass, registered, coords = _setup_with_coordinators("e1", "e2")
    handler = registered[SERVICE_GET_SESSIONS][0]
    devices = {"brush": SimpleNamespace(config_entries={"e2"}), "lamp": SimpleNamespace(config_entries={"hue"})}
    entities = {
        "sensor.oclean_score": SimpleNamespace(config_entry_id="e2"),
        "light.mirror": SimpleNamespace(config_entry_id="hue"),
        "input_boolean.x": SimpleNamespace(config_entry_id=None),
    }
    result = _call(
        handler,
        {"area_id": "bathroom"},
        devices,
        entities,
        selected={
            "referenced_devices": ["brush", "lamp"],
            "indirectly_referenced": ["sensor.oclean_score", "light.mirror", "input_boolean.x"],
        },
    )
    assert result == {"status": "ok", "sessions": [{"started_at": "e2"}]}


def test_entry_id_and_filters_are_passed():
    _hass, registered, coords = _setup_with_coordinators("e1")
    handler = registered[SERVICE_GET_SESSIONS][0]
    _call(handler, {"entry_id": "e1", "start": "2026-12-14 00:00:00", "end": "2026-12-15T00:00:00+00:00"})
    start, end = coords["e1"].async_recent_sessions.await_args.args
    assert start == datetime(2026, 12, 14)  # naive stays naive; the coordinator applies HA's zone
    assert end.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    ("data", "selected", "devices"),
    [
        ({}, None, None),  # no target
        ({"entry_id": ["e1", "e2"]}, None, None),  # two brushes
        ({"entry_id": "nope"}, None, None),
        ({"device_id": "missing"}, {"referenced_devices": ["missing"]}, {}),
        (
            {"device_id": "foreign"},
            {"referenced_devices": ["foreign"]},
            {"foreign": SimpleNamespace(config_entries={"other_integration"})},
        ),
        (  # an area with both brushes
            {"area_id": "bathroom"},
            {"referenced_devices": ["b1", "b2"]},
            {"b1": SimpleNamespace(config_entries={"e1"}), "b2": SimpleNamespace(config_entries={"e2"})},
        ),
    ],
)
def test_bad_targets_raise(data, selected, devices):
    _hass, registered, _ = _setup_with_coordinators("e1", "e2")
    handler = registered[SERVICE_GET_SESSIONS][0]
    with pytest.raises(ServiceValidationError):
        _call(handler, data, devices, selected=selected)


def test_schema_rejects_bad_datetime():
    with pytest.raises(vol.Invalid):
        GET_SESSIONS_SCHEMA({"entry_id": "e1", "start": "yesterday"})


class TestReferencedEntityIds:
    """#225: HA 2026.8 removed helpers.service.async_extract_referenced_entity_ids."""

    def test_uses_target_helper_with_target_selection(self):
        import custom_components.oclean_ble as integration

        hass = MagicMock()
        call = SimpleNamespace(data={"device_id": ["dev1"]})
        sel = SimpleNamespace(referenced=set())
        with patch.object(integration, "_extract_target", return_value=sel) as extract:
            assert integration._referenced_entity_ids(hass, call) is sel
        (called_hass, selection), _ = extract.call_args
        assert called_hass is hass
        assert isinstance(selection, integration.TargetSelection)
        assert selection.config == call.data

    def test_falls_back_to_service_helper_on_old_ha(self):
        import custom_components.oclean_ble as integration

        hass = MagicMock()
        call = SimpleNamespace(data={})
        sel = SimpleNamespace(referenced=set())
        extract = MagicMock(return_value=sel)
        with (
            patch.object(integration, "TargetSelection", None),
            patch.object(integration, "_extract_call", extract, create=True),
        ):
            assert integration._referenced_entity_ids(hass, call) is sel
        extract.assert_called_once_with(hass, call)

    def test_does_not_import_removed_service_helper(self):
        import pathlib

        import custom_components.oclean_ble as integration

        source = pathlib.Path(integration.__file__).read_text()
        assert "from homeassistant.helpers.target import" in source
        assert "from homeassistant.helpers.service import" in source.split("except ImportError")[1]
