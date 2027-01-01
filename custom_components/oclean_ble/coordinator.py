"""DataUpdateCoordinator for the Oclean integration."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime
import logging
import struct
import time
import traceback
from collections.abc import Awaitable, Callable
from datetime import time as _dtime
from datetime import timedelta
from typing import Any

import bleak_retry_connector
from bleak import BleakClient, BleakError
from bleak.backends.device import BLEDevice
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import session_history
from .ble_utils import is_genuine_cancellation
from .const import (
    BATTERY_CHAR_UUID,
    BLE_ACTION_TOTAL_TIMEOUT,
    BLE_COMMAND_REPLY_WAIT,
    BLE_ENRICHMENT_WAIT,
    BLE_NOTIFICATION_WAIT,
    BLE_NOTIFICATION_WAIT_NO_SUB,
    BLE_PAGINATION_TIMEOUT,
    BLE_POLL_FALLBACK_ATTEMPTS,
    BLE_POLL_FALLBACK_INTERVAL,
    BLE_POLL_TOTAL_TIMEOUT,
    BLE_POST_CONNECT_DELAY,
    BLE_READ_FALLBACK_DELAY,
    BLE_SCHEME_ACK_WAIT,
    BLE_STREAM_RESERVE,
    BLE_SUBSCRIBE_FIRST_TIMEOUT,
    BLE_SUBSCRIBE_RETRY_TIMEOUT,
    BLE_WRITE_TIMEOUT,
    BRUSH_HEAD_MAX_MINUTES_MAX,
    BRUSH_HEAD_MAX_MINUTES_MIN,
    BRUSH_HEAD_RESET_ACK_TIMEOUT,
    CLEAR_RUNNING_DATA_ACK_TIMEOUT,
    CMD_AREA_REMIND,
    CMD_BRUSH_HEAD_MAX,
    CMD_BRUSH_PAUSE,
    CMD_CALIBRATE_TIME_PREFIX,
    CMD_CALIBRATE_TIME_T1_PREFIX,
    CMD_CLEAR_BRUSH_HEAD,
    CMD_CLEAR_RUNNING_DATA,
    CMD_OVER_PRESSURE,
    CMD_QUERY_DEVICE_SETTINGS,
    CMD_QUERY_RUNNING_DATA_NEXT,
    CMD_QUERY_RUNNING_DATA_T1,
    CMD_RAISE_WAKE,
    CMD_SET_BINDING_SUCCESS,
    CMD_SET_BRUSH_SCHEME,
    CMD_SET_BRUSH_SCHEME_CONT,
    CMD_WAKE_UP_MODE,
    DAILY_POLL_MAX_RETRIES,
    DAILY_POLL_RETRY_INTERVAL_S,
    DATA_AREA_REMIND,
    DATA_BATTERY,
    DATA_BATTERY_UPDATED,
    DATA_BATTERY_VOLTAGE,
    DATA_BRUSH_HEAD_MAX_MINUTES,
    DATA_BRUSH_HEAD_USAGE,
    DATA_BRUSH_PAUSE,
    DATA_HW_REVISION,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_GESTURE_ARRAY,
    DATA_LAST_BRUSH_GESTURE_CODE,
    DATA_LAST_BRUSH_PNUM,
    DATA_LAST_BRUSH_POWER_ARRAY,
    DATA_LAST_BRUSH_PRESSURE,
    DATA_LAST_BRUSH_PRESSURE_CODE,
    DATA_LAST_BRUSH_PRESSURE_RATIO,
    DATA_LAST_BRUSH_QUADRANTS,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_BRUSH_ZONE_LEVELS,
    DATA_LAST_POLL,
    DATA_MODEL_ID,
    DATA_OVER_PRESSURE,
    DATA_RAISE_WAKE,
    DATA_SE_CLOCK,
    DATA_SESSION_LOCAL_TS,
    DATA_STORED_SESSIONS,
    DATA_SW_VERSION,
    DATA_WAKE_UP_MODE,
    DIS_HW_REV_UUID,
    DIS_MODEL_UUID,
    DIS_SW_REV_UUID,
    DOMAIN,
    EVENT_BRUSH_SESSION,
    INLINE_STORE_CLEAR_MODELS,
    MAX_SESSION_PAGES,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
    SCHEMES_BY_MODEL,
    STORAGE_VERSION,
    WAKE_UP_MODE_OFF,
    WRITE_CHAR_UUID,
)
from .models import OcleanDeviceData
from .parser import (
    is_undated_record,
    oclean_tz_index,
    parse_battery,
    parse_device_settings_frame,
    parse_notification,
    parse_se_clock,
    parse_y3p_stream_record,
)
from .program_utils import validate_program_steps
from .protocol import (
    SE_CLOCK_METHODS,
    UNKNOWN,
    DeviceProtocol,
    allows_short_records,
    coverage_rule,
    format_hw_revision,
    has_device_brush_head,
    has_gesture_power,
    has_length_prefixed_records,
    has_unix_records,
    is_known_model,
    is_se_model,
    needs_binding_confirmation,
    needs_clock_probe,
    protocol_for_model,
)
from .reassembly import (
    SettingsFrameAssembler,
    T1StreamAssembler,
    is_t1_header,
    record_size_for_model,
    resolve_undated_parser,
    select_t1_parser,
)
from .statistics import StatisticsImportError, import_new_sessions

_LOGGER = logging.getLogger(__name__)

# Device switch key -> write command (value byte appended in async_set_device_switch).
_DEVICE_SWITCH_COMMANDS: dict[str, bytes] = {
    DATA_BRUSH_PAUSE: CMD_BRUSH_PAUSE,
    DATA_RAISE_WAKE: CMD_RAISE_WAKE,
    DATA_WAKE_UP_MODE: CMD_WAKE_UP_MODE,
}

# Standard BLE CCCD descriptor UUID (Client Characteristic Configuration Descriptor).
# Writing 0x0000 disables notifications/indications on the device side, clearing any
# stale subscription state left over from a previous bonded or crashed connection.
_CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"


def _is_char_not_found(err: Exception) -> bool:
    """True for bleak's BleakCharacteristicNotFoundError (or its message)."""
    return type(err).__name__ == "BleakCharacteristicNotFoundError" or "not found" in str(err).lower()


def _short_uuids(uuids: set[str]) -> str:
    """'fbb89, fbb90' – the last five hex digits of each Oclean UUID."""
    return ", ".join(sorted(u[-5:] for u in uuids))


async def _clear_cccd(client: BleakClient, char_uuid: str) -> None:
    """Write 0x0000 to the CCCD descriptor of *char_uuid*, suppressing all errors.

    BlueZ keeps per-bond CCCD state on the device.  After a crashed or proxy-
    disconnected session the device may still have notifications enabled, causing
    the next ``start_notify`` to fail with "Notify acquired" or a TimeoutError.
    Explicitly clearing the CCCD resets that state before retrying.
    """
    try:
        char = client.services.get_characteristic(char_uuid)
        if char is None:
            return
        cccd = char.get_descriptor(_CCCD_UUID)
        if cccd is None:
            return
        await client.write_gatt_descriptor(cccd.handle, b"\x00\x00")
    except Exception:  # noqa: BLE001
        pass


def _esphome_backend(client: BleakClient) -> Any | None:
    """Return the bleak-esphome ``ESPHomeClient`` backend of *client*, or None.

    Matched by class name so bleak-esphome stays an optional dependency.
    """
    backend = getattr(client, "_backend", None)
    if type(backend).__name__ != "ESPHomeClient":
        return None
    if not all(hasattr(backend, attr) for attr in ("_client", "_notify_cancels", "_address_as_int")):
        return None
    return backend


async def _try_subscribe_no_cccd_esphome(
    client: BleakClient,
    backend: Any,
    char_uuid: str,
    handler: Callable[[Any, bytearray], None],
    log: logging.Logger | logging.LoggerAdapter[Any],
) -> bool:
    """Enable notifications on a no-CCCD characteristic via an ESPHome proxy.

    Calls ``bluetooth_gatt_start_notify`` directly, which makes the proxy
    register for notifications without writing any descriptor.  The returned
    cancel callbacks are stored in ``_notify_cancels`` exactly like
    bleak-esphome's own ``start_notify`` does, so ``client.stop_notify()``
    tears the subscription down normally.
    """
    char = client.services.get_characteristic(char_uuid)
    if char is None or char.handle in backend._notify_cancels:
        return False
    try:
        backend._notify_cancels[char.handle] = await backend._client.bluetooth_gatt_start_notify(
            backend._address_as_int,
            char.handle,
            lambda _handle, data: handler(char, bytearray(data)),
            BLE_SUBSCRIBE_FIRST_TIMEOUT,
        )
    except Exception as err:  # noqa: BLE001
        log.debug(
            "ESPHome direct notify failed for %s: %s (%s)",
            char_uuid,
            err,
            type(err).__name__,
        )
        return False
    log.debug("subscribed to %s via ESPHome proxy without CCCD write (handle=%s)", char_uuid, char.handle)
    return True


async def _try_subscribe_no_cccd(
    client: BleakClient,
    char_uuid: str,
    handler: Callable[[Any, bytearray], None],
    log: logging.Logger | logging.LoggerAdapter[Any],
) -> bool:
    """Subscribe to a notify-only characteristic that has no CCCD descriptor.

    Some BLE firmware (e.g. OCLEANA1) sends unsolicited notifications on a
    characteristic without advertising a CCCD descriptor.  Android handles
    this by calling setCharacteristicNotification() locally; BlueZ also
    accepts StartNotify() without CCCD.  Bleak's Python layer adds an extra
    check and raises when no CCCD is found.

    Workaround: inject a synthetic CCCD descriptor into the Bleak char object
    so the pre-flight check passes, call start_notify, then remove it.

    ESPHome Bluetooth proxies need a different path: on REMOTE_CACHING (v3)
    connections bleak-esphome writes the CCCD itself, so the synthetic
    descriptor would be written over the air and the proxy rejects it with
    "Invalid handle" (65534).  See _try_subscribe_no_cccd_esphome().
    """
    esphome_backend = _esphome_backend(client)
    if esphome_backend is not None:
        return await _try_subscribe_no_cccd_esphome(client, esphome_backend, char_uuid, handler, log)

    injected_handle: int | None = None
    char = None
    try:
        char = client.services.get_characteristic(char_uuid)
        if char is not None and char.get_descriptor(_CCCD_UUID) is None:
            from bleak.backends.descriptor import BleakGATTDescriptor

            fake = BleakGATTDescriptor(obj=None, handle=0xFFFE, uuid=_CCCD_UUID, characteristic=char)
            char.add_descriptor(fake)
            injected_handle = 0xFFFE
            log.debug("injected fake CCCD for %s – retrying start_notify", char_uuid)
    except Exception:  # noqa: BLE001
        pass  # injection failed – try start_notify anyway, it may still succeed

    try:
        await client.start_notify(char_uuid, handler)
        log.debug("subscribed to %s (no-CCCD path)", char_uuid)
        return True
    except Exception as err:  # noqa: BLE001
        log.debug(
            "no-CCCD subscribe also failed for %s: %s (%s)",
            char_uuid,
            err,
            type(err).__name__,
        )
        return False
    finally:
        if char is not None and injected_handle is not None:
            char._descriptors.pop(injected_handle, None)


# First byte of each SetBrushScheme (0206) step, APK 4.0.8 q.x() (schemeType != 0).
# With hintType 1 the app writes 32 into every step; any other hintType uses the
# gear table below (gears 1-12 map to specific values, 13-41 encode as 0x00).
_GEAR_ENCODE: dict[int, int] = {1: 5, 2: 6, 3: 7, 4: 8, 5: 17, 6: 18, 7: 19, 8: 20, 9: 21, 10: 22, 11: 23, 12: 24}
SCHEME_HINT_PRESET = 1
SCHEME_HINT_GEAR_TABLE = 2
_PRESET_STEP_HINT_BYTE = 32


def preset_hint_type(pnum: int) -> int:
    """hintType the app uses for a preset: the cloud plan's ``toastType``.

    GetAllResources: toastType is 1 for every preset of every TYPE1 / Z1 model
    except pnum 0 (Standard Clean), which has toastType 2 (issue #172).
    """
    return SCHEME_HINT_GEAR_TABLE if pnum == 0 else SCHEME_HINT_PRESET


def _sender_uuid(sender: Any) -> str | None:
    """Lower-case UUID of a notification sender, or None if unknown.

    bleak passes a ``BleakGATTCharacteristic``; the READ fallbacks pass the
    characteristic UUID as a string; ``None`` means "unknown source".
    """
    if sender is None:
        return None
    if isinstance(sender, str):
        return sender.lower()
    uuid = getattr(sender, "uuid", None)
    return str(uuid).lower() if isinstance(uuid, str) else None


def _build_scheme_packets(
    pnum: int, steps: list[tuple[int, int]], hint_type: int = SCHEME_HINT_GEAR_TABLE
) -> list[bytes]:
    """Build TYPE1 SetBrushScheme BLE packet(s) following APK 4.0.8 q.x() (schemeType 1).

    Single packet: [0x02, 0x06, pnum, stepCount, (hint, gear, dur)*N, 0x00, 0x05]
    ``hint`` is 32 for ``hint_type == SCHEME_HINT_PRESET``, else the gear table.

    If the payload exceeds 20 bytes (conservative threshold for ATT_MTU=23), the
    APK splits it into two GATT writes:
      Packet 1: payload[0:16] + [0x2A, 0x2B]
      Packet 2: CMD_SET_BRUSH_SCHEME_CONT (0x020B) + payload[16:]
    """
    payload = bytearray(CMD_SET_BRUSH_SCHEME) + bytearray([pnum & 0xFF, len(steps) & 0xFF])
    for gear, dur in steps:
        payload.append(_PRESET_STEP_HINT_BYTE if hint_type == SCHEME_HINT_PRESET else _GEAR_ENCODE.get(gear, 0))
        payload.append(gear & 0xFF)
        payload.append(dur & 0xFF)
    payload += bytes([0x00, 0x05])
    if len(payload) > 20:
        pkt1 = bytes(payload[:16]) + bytes([0x2A, 0x2B])
        pkt2 = CMD_SET_BRUSH_SCHEME_CONT + bytes(payload[16:])
        return [pkt1, pkt2]
    return [bytes(payload)]


class _CoordLoggerAdapter(logging.LoggerAdapter):
    """Logger adapter that prepends [MODEL/XX] to every log message.

    MODEL is the device model ID (e.g. OCLEANY3P) or '?' before the first DIS
    read.  XX are the last two hex characters of the MAC address so that log
    entries from multiple devices can be told apart at a glance.
    """

    def process(self, msg: str, kwargs: dict) -> tuple[str, dict]:  # type: ignore[override]
        coord: OcleanCoordinator = self.extra["coord"]  # type: ignore[index, assignment]
        model = coord._last_raw.get(DATA_MODEL_ID) or "?"
        suffix = coord._mac.replace(":", "")[-2:].upper()
        return f"[{model}/{suffix}] {msg}", kwargs


def _patch_aioesphomeapi_uuid_parser() -> None:
    """Patch aioesphomeapi to handle GATT descriptors with empty UUIDs.

    The Oclean toothbrush firmware sends some GATT descriptors with a
    zero-element UUID list. aioesphomeapi._join_split_uuid() assumes at
    least 2 elements and raises IndexError: list index out of range.

    This one-time patch replaces the empty list with a null-UUID string
    so service discovery completes normally.
    """
    try:
        import aioesphomeapi.model as _model  # only present in proxy setups

        _orig_join = _model._join_split_uuid

        def _safe_join_split_uuid(value: list) -> str:
            if len(value) < 2:
                # Oclean sends malformed descriptors with 0 or 1 UUID parts.
                # Return a null UUID so service parsing can continue.
                return "00000000-0000-0000-0000-000000000000"
            return _orig_join(value)

        _model._join_split_uuid = _safe_join_split_uuid
        _LOGGER.debug("aioesphomeapi UUID parser patched for Oclean BLE compatibility")
    except Exception:  # noqa: BLE001
        # aioesphomeapi not installed (no proxy / standalone bleak) – nothing to do
        pass


_patch_aioesphomeapi_uuid_parser()


# ---------------------------------------------------------------------------
# Poll-window helpers
# ---------------------------------------------------------------------------


def _parse_poll_windows(windows_str: str) -> list[tuple[_dtime, _dtime]]:
    """Parse 'HH:MM-HH:MM[, HH:MM-HH:MM, ...]' into (start, end) time pairs.

    Accepts up to 3 windows.  Windows where start == end are skipped.
    Invalid entries are silently ignored.
    """
    result: list[tuple[_dtime, _dtime]] = []
    for part in (windows_str or "").split(","):
        part = part.strip()
        if "-" not in part:
            continue
        try:
            s, e = part.split("-", 1)
            sh, sm = s.strip().split(":")
            eh, em = e.strip().split(":")
            start = _dtime(int(sh), int(sm))
            end = _dtime(int(eh), int(em))
        except (ValueError, AttributeError):
            continue
        if start != end:
            result.append((start, end))
    return result[:3]  # honour the "up to 3 windows" promise


def _parse_daily_poll_time(value: str | None) -> _dtime | None:
    """Parse "HH:MM" / "HH:MM:SS" into a time; empty or invalid -> None."""
    value = (value or "").strip()
    if not value:
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.datetime.strptime(value, fmt).time()
        except ValueError:
            continue
    _LOGGER.warning("Oclean: invalid daily poll time %r – using the poll interval", value)
    return None


def _in_window(start: _dtime, end: _dtime, now: _dtime) -> bool:
    """Return True if *now* falls within [start, end].

    Supports overnight windows (e.g. 23:00–01:00) where start > end.
    """
    if start < end:
        return start <= now <= end
    # overnight window
    return now >= start or now <= end


# Keys that persist from previous poll when the device is unreachable
_PERSISTENT_KEYS = (
    DATA_AREA_REMIND,
    DATA_BATTERY,
    DATA_BATTERY_UPDATED,
    DATA_BRUSH_HEAD_USAGE,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_PRESSURE,
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_ZONE_LEVELS,
    DATA_LAST_BRUSH_QUADRANTS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_PRESSURE_RATIO,
    DATA_LAST_BRUSH_PRESSURE_CODE,
    DATA_LAST_BRUSH_GESTURE_CODE,
    DATA_LAST_BRUSH_GESTURE_ARRAY,
    DATA_LAST_BRUSH_POWER_ARRAY,
    DATA_LAST_BRUSH_PNUM,
    DATA_MODEL_ID,
    DATA_OVER_PRESSURE,
    DATA_HW_REVISION,
    DATA_SW_VERSION,
    DATA_BATTERY_VOLTAGE,
    DATA_STORED_SESSIONS,
)

# Transient key in the per-poll ``collected`` dict (never persisted): True when the
# *B# stream arrived without a gap, delivered every record its header announced, all
# of them could be read (or carry no date) and none was dropped for a future date.
_STORED_STREAM_COMPLETE = "_stored_stream_complete"

# Fields delivered by enrichment notifications (0000/2604) that carry no timestamp.
# These arrive AFTER the session-creating notification (5a00/0307) and must be
# merged back into the session snapshot for correct statistics import.
_ENRICHMENT_KEYS: tuple[str, ...] = (
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_ZONE_LEVELS,
    DATA_LAST_BRUSH_PRESSURE,
)

# All fields that belong to one brushing session. Used to keep the displayed
# session coherent and monotonic: a poll that only retrieves OLDER sessions (e.g.
# a truncated *B# stream that missed the newest records) must not regress these to
# an older timestamp's values (issue #109).
_SESSION_SNAPSHOT_KEYS: tuple[str, ...] = (
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_BRUSH_PNUM,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_ZONE_LEVELS,
    DATA_LAST_BRUSH_QUADRANTS,
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_PRESSURE,
    DATA_LAST_BRUSH_PRESSURE_RATIO,
    DATA_LAST_BRUSH_PRESSURE_CODE,
    DATA_LAST_BRUSH_GESTURE_CODE,
    DATA_LAST_BRUSH_GESTURE_ARRAY,
    DATA_LAST_BRUSH_POWER_ARRAY,
)

# Imported session times kept in the store; a brush holds far fewer sessions.
_IMPORTED_TS_MAX = 500

# All notify characteristics across all device types (used as fallback set for
# the UNKNOWN protocol and referenced in tests via _NOTIFY_CHARS).
_NOTIFY_CHARS: tuple[str, ...] = UNKNOWN.notify_chars

# DIS re-read interval: 24 h in seconds. Info only changes after firmware updates.
_DIS_REFRESH_INTERVAL = 86_400

#: Tolerance for session timestamps ahead of the HA clock (device clock drift,
#: timezone handling). Anything beyond this is a mis-parsed record (issue #172).
MAX_SESSION_TS_FUTURE_SKEW_S = 86400

#: Oclean SE: largest difference between the brush clock read from 0302 and HA's
#: time that still counts as "set" (the reply follows the calibration by < 1 s).
SE_CLOCK_TOLERANCE_S = 120


def _is_plausible_session_ts(ts: Any, now: float | None = None) -> bool:
    """Return False when *ts* lies more than a day in the future.

    Missing/zero timestamps count as plausible (they simply carry no session);
    non-numeric values (e.g. a hand-edited store) count as implausible.
    """
    if not ts:
        return True
    if isinstance(ts, bool) or not isinstance(ts, int | float):
        return False
    if now is None:
        now = time.time()
    return ts <= now + MAX_SESSION_TS_FUTURE_SKEW_S


def _decode_dis_value(raw: bytes) -> str:
    """Text of a Device Information characteristic.

    An "HH" hardware revision is binary behind the prefix and is kept byte for
    byte: 0x0B and 0x0C count as whitespace and 0x00 as padding otherwise, so
    ``HH 000C 0000`` lost its code (issue #37).
    """
    if raw[:2] == b"HH":
        return raw.decode("latin-1")
    return raw.decode("utf-8").strip("\x00").strip()


class _SessionReply:
    """Progress of the 0307 reply on the current connection."""

    def __init__(self, started: float | None = None) -> None:
        self.started = started  # loop time of the connection
        self.active = False  # a *B# stream is being received
        self.last_packet = 0.0  # loop time of its last packet
        self.done = asyncio.Event()  # the whole reply arrived


class OcleanCoordinator(DataUpdateCoordinator[OcleanDeviceData]):
    """Coordinator that polls the Oclean toothbrush via BLE every N seconds."""

    def __init__(
        self,
        hass: HomeAssistant,
        mac_address: str,
        device_name: str,
        update_interval: int,
        poll_windows: str = "",
        post_brush_cooldown_h: int = 0,
        clear_after_import: bool = False,
        daily_poll_time: str = "",
    ) -> None:
        # Daily mode: no interval; polls are triggered by async_daily_poll().
        self._daily_poll_time: _dtime | None = _parse_daily_poll_time(daily_poll_time)
        if self._daily_poll_time is not None:
            update_interval = 0
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval) if update_interval > 0 else None,
        )
        self._mac = mac_address
        self._device_name = device_name
        # Carries raw dict across polls so sensors keep their last value on failure
        self._last_raw: dict[str, Any] = {}
        # Track whether the last poll succeeded
        self.last_poll_successful: bool = False

        # Per-instance logger that automatically prepends [MODEL/XX] to every
        # message so multi-device log files can be filtered per entity.
        self._log: logging.LoggerAdapter = _CoordLoggerAdapter(_LOGGER, {"coord": self})

        # Persistent storage: tracks last imported session timestamp per device.
        # Storage key is unique per MAC so multi-device setups don't conflict.
        _mac_slug = mac_address.replace(":", "_").lower()
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{_mac_slug}")
        # Unix timestamp (seconds) of the newest session already imported into HA statistics.
        # Sessions with last_brush_time > this value are considered new.
        self._last_session_ts: int = 0
        # Sessions at or below this timestamp are never counted as *new* brushing
        # (cooldown, SW brush-head counter). Normally 0; set when a poisoned
        # last_session_ts is reset on load so the device's backlog is re-imported
        # into statistics without being counted again (issue #172).
        self._new_session_baseline_ts: int = 0
        # Sessions on the brush that are in the statistics. Newer than _last_session_ts
        # is not enough to tell: an older record may have been unreadable or cut off
        # when a newer one was imported. None: store from a version without the list.
        self._imported_ts: set[int] | None = None
        # Time of the newest session in HA's zone when its record names another zone.
        self._last_session_local_ts: int | None = None
        # X Ultra 20: session of the last confirmed 0202; the reply may keep showing it.
        self._inline_cleared_ts: int = 0
        self._statistics_failed = False  # log a persistent failure once
        self._warned_records: set[str] = set()  # unreadable records already reported
        self._session_reply = _SessionReply()
        # Newest session already announced via EVENT_BRUSH_SESSION. Own cursor:
        # _last_session_ts only advances when the statistics import works, and
        # events must not repeat when it does not. None = never set (fresh
        # install): the first poll only sets it, so stored history is not replayed.
        self._last_event_ts: int | None = None
        self._store_loaded: bool = False
        # get_sessions can arrive before the first poll has loaded the store.
        self._store_load_lock = asyncio.Lock()
        # Recent sessions for the get_sessions action (session_history.py), oldest first.
        self._session_history: list[dict[str, Any]] = []

        # User-controlled device settings (write-only; state persisted locally).
        self._area_remind: bool | None = None
        # Brush pause / lift to wake / wake-up mode: last written or read-back state.
        self._device_switches: dict[str, bool | None] = dict.fromkeys(_DEVICE_SWITCH_COMMANDS)
        self._over_pressure: bool | None = None
        self._brush_head_max_minutes: int | None = None
        # Today's total brushing time for the Duration Rating (APK daily timeLongRatio).
        self._daily_brush_date: str | None = None
        self._daily_brush_seconds: int = 0
        # Software brush-head session counter: counts new sessions since the last
        # brush-head reset when the device does not expose a hardware counter via 0302.
        self._brush_head_sw_count: int = 0
        # Last-applied brush scheme pnum (OCLEANY3M only); None = never set.
        self._active_scheme_pnum: int | None = None

        # Active device protocol profile – selected after the first DIS read.
        # UNKNOWN is the safe fallback: subscribes all chars, sends all commands.
        self._protocol: DeviceProtocol = UNKNOWN
        # Query characteristics the host GATT cache lacked in this poll (issue #216).
        self._missing_query_chars: set[str] = set()

        # Tracks whether the last subscription attempt succeeded.
        # Used by _poll_device to decide if a disconnect+reconnect retry is warranted.
        self._last_subscribe_ok: bool = True

        # Set by async_poll_now(): the next update bypasses window/cooldown
        # gating - smart-polling restrictions target SCHEDULED polls, an
        # explicit user action must always attempt a connection.
        self._force_poll_once: bool = False

        # Unix timestamp of the last successful DIS read.  0.0 = never read.
        # DIS values (model, firmware, hw revision) are stable but could change
        # after a firmware update, so we re-read them every 24 hours.
        self._dis_last_read_ts: float = 0.0

        # Smart polling: optional time windows + post-brush cooldown.
        self._poll_windows: list[tuple[_dtime, _dtime]] = _parse_poll_windows(poll_windows)
        self._post_brush_cooldown_s: int = post_brush_cooldown_h * 3600
        # Unix timestamp until which polls are suppressed after a new session.
        self._cooldown_until: float = 0.0
        # Send 0202 (clearRunningDate) once the brush's stored sessions are imported.
        self._clear_after_import: bool = clear_after_import
        # Daily mode retry state (cancel callback of the pending retry, attempts so far).
        self._daily_retry_unsub: Callable[[], None] | None = None
        self._daily_retries: int = 0
        # Set on entry unload: an attempt still running must not schedule a retry.
        self._daily_stopped: bool = False
        # Oclean SE: index into SE_CLOCK_METHODS (calibration command in use) and
        # whether the clock read back from 0302 has ever matched HA's time with it.
        self._se_clock_method_idx: int = 0
        self._se_clock_ok: bool = False
        # Oclean SE: method whose calibration write succeeded in the current poll.
        # Only that method may be judged by the 0302 clock read-back.
        self._se_calibration_sent: str | None = None
        # Model ID read from DIS in the current poll. _last_raw has no model before
        # the first successful poll; calibration needs it to pick the SE command.
        self._dis_model_id: str | None = None

    # ------------------------------------------------------------------
    # DataUpdateCoordinator interface
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> OcleanDeviceData:
        """Fetch the latest data from the device."""
        # Load persisted session timestamp on first poll
        await self._ensure_store_loaded()

        # Smart polling: skip BLE connection when outside a configured time window
        # or while the post-brush cooldown is active.
        # Exception: always poll when no cached data exists so that the initial
        # setup (or first poll after a restart with no persisted store) completes
        # regardless of configured windows.
        skip_reason = None if self._force_poll_once else self._poll_skip_reason()
        if skip_reason and self._last_raw:
            self._log.debug("poll skipped: %s", skip_reason)
            return OcleanDeviceData.from_dict(self._last_raw)
        if skip_reason:
            self._log.debug(
                "poll restriction '%s' bypassed – no cached data, polling anyway",
                skip_reason,
            )

        try:
            raw = await self._poll_device()
            return OcleanDeviceData.from_dict(raw)
        except asyncio.CancelledError as err:
            # The ESPHome BLE-proxy connect path leaks a *spurious* CancelledError
            # when a connection to a sleeping device times out (its internal
            # disconnect-guard cancels an await). CancelledError is a
            # BaseException, so the `except Exception` below never catches it and
            # it would otherwise abort async_setup_entry ("config entry cancelled").
            # A *genuine* task cancellation (HA shutdown / entry reload) sets
            # current_task().cancelling() > 0 and MUST propagate – only translate
            # the spurious proxy cancellation into a retryable UpdateFailed.
            # Same decision as the write-action path (_run_ble_action).
            task = asyncio.current_task()
            if is_genuine_cancellation(task.cancelling() if task is not None else 0):
                raise
            self._log.debug("poll cancelled by BLE proxy (device likely asleep): %s", err)
            self.last_poll_successful = False
            if self._last_raw:
                return OcleanDeviceData.from_dict(self._last_raw)
            raise UpdateFailed(f"Oclean device not reachable (proxy cancelled): {err}") from err
        except Exception as err:
            # Catch all exceptions (BleakError, TimeoutError, IndexError from
            # habluetooth proxy backend, etc.) so HA can keep retrying rather
            # than crashing the integration.
            self._log.debug(
                "poll failed: %s (%s)\n%s",
                err,
                type(err).__name__,
                traceback.format_exc(),
            )
            self.last_poll_successful = False
            if self._last_raw:
                # Return stale data; sensors will remain available with old values
                return OcleanDeviceData.from_dict(self._last_raw)
            raise UpdateFailed(f"Oclean device not reachable: {err}") from err

    # ------------------------------------------------------------------
    # Public API for button entities
    # ------------------------------------------------------------------

    async def _run_ble_action(
        self,
        description: str,
        action: Callable[[BleakClient], Awaitable[None]],
    ) -> None:
        """Run *action* against a freshly connected client, fully protected.

        Gives the write-action entities (buttons, switches, numbers, selects)
        the same safeguards the poll path (_poll_device) already has:

        * one total ``asyncio.wait_for`` ceiling over connect + action +
          disconnect, so a hung GATT operation can never stall an entity
          action indefinitely,
        * the spurious ``CancelledError`` leaked by the ESPHome BLE-proxy
          connect path when a sleeping device times out (its internal
          disconnect-guard cancels an await) is translated into a
          ``BleakError`` – a genuine task cancellation (HA shutdown / entry
          reload, ``current_task().cancelling() > 0``) still propagates,
        * the client is always disconnected via ``finally``.

        Raises BleakError if the device cannot be reached, matching the
        documented behaviour of all public write methods.
        """
        try:
            await asyncio.wait_for(
                self._connect_and_run(action),
                timeout=BLE_ACTION_TOTAL_TIMEOUT,
            )
        except asyncio.CancelledError as err:
            task = asyncio.current_task()
            if is_genuine_cancellation(task.cancelling() if task is not None else 0):
                raise
            self._log.debug(
                "%s cancelled by BLE proxy (device likely asleep): %s",
                description,
                err,
            )
            raise BleakError(f"device not reachable (proxy cancelled during {description})") from err
        except TimeoutError as err:
            raise BleakError(f"{description} timed out after {BLE_ACTION_TOTAL_TIMEOUT}s") from err

    async def _connect_and_run(self, action: Callable[[BleakClient], Awaitable[None]]) -> None:
        """Connect, wait for the GATT table, run *action*, always disconnect."""
        ble_device = self._resolve_ble_device()
        client = await establish_connection(
            BleakClient,
            ble_device,
            self._device_name,
            max_attempts=3,
        )
        try:
            await asyncio.sleep(BLE_POST_CONNECT_DELAY)
            await action(client)
        finally:
            with contextlib.suppress(Exception):
                await client.disconnect()

    async def async_reset_brush_head(self) -> None:
        """Connect to the device, send CMD_CLEAR_BRUSH_HEAD (020F) and await its ACK.

        Like the app (APK 4.0.8 g/b.java:71-96) the reset only counts once the
        brush answers ``020F`` + ``"OK"``; the local counter is reset only then.
        When no notify characteristic can be subscribed (Air 1 without CCCD) the
        reply cannot be seen, so the reset is accepted unverified with a warning.
        Called by the "Reset Brush Head" button entity.
        Raises BleakError if the device cannot be reached, HomeAssistantError if
        the brush rejects the reset or does not answer.

        The Air 1 family keeps no brush-head counter on the brush and has no
        020F (``has_device_brush_head``); there only the integration's software
        counter is reset, without connecting.
        """
        model_id = self.data.model_id if self.data else self._last_raw.get(DATA_MODEL_ID)
        if not has_device_brush_head(model_id):
            self._log.info(
                "brush head reset: %s has no brush-head counter on the brush, resetting HA counter", model_id
            )
            await self._reset_brush_head_counter()
            return

        async def _action(client: BleakClient) -> None:
            try:
                reply = await self._write_and_await_reply(
                    client, CMD_CLEAR_BRUSH_HEAD, BRUSH_HEAD_RESET_ACK_TIMEOUT, "brush head reset"
                )
            except TimeoutError as err:
                raise HomeAssistantError("The brush did not confirm the brush head reset") from err
            if reply is None:
                return
            if reply[-2:] != b"OK":
                raise HomeAssistantError(f"The brush rejected the brush head reset (reply {reply.hex()})")
            self._log.info("brush head reset confirmed by the brush")

        await self._run_ble_action("reset brush head", _action)
        await self._reset_brush_head_counter()

    async def _write_and_await_reply(
        self, client: BleakClient, cmd: bytes, ack_timeout: float, description: str
    ) -> bytes | None:
        """Write *cmd* to write_char and return the reply payload after the *cmd* prefix.

        Listens on fbb86 and fbb90 (the app reads these replies on fbb86, g/b.java).
        Returns None when no notify characteristic can be subscribed (Air 1 without
        CCCD): the command is sent, but its reply cannot be seen. Raises TimeoutError
        when no reply arrives within *ack_timeout* seconds.
        """
        ack: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

        def _ack_handler(_sender: Any, raw: bytearray) -> None:
            data = bytes(raw)
            self._log.debug("%s notification: %s", description, data.hex())
            if data.startswith(cmd) and not ack.done():
                ack.set_result(data[len(cmd) :])

        subscribed_ack: list[str] = []
        for char_uuid in (READ_NOTIFY_CHAR_UUID, RECEIVE_BRUSH_UUID):
            try:
                await client.start_notify(char_uuid, _ack_handler)
                subscribed_ack.append(char_uuid)
            except Exception:  # noqa: BLE001
                pass

        try:
            await client.write_gatt_char(self._protocol.write_char, cmd, response=True)
            if not subscribed_ack:
                self._log.warning("%s sent, but no notify channel to confirm it", description)
                return None
            return await asyncio.wait_for(ack, ack_timeout)
        finally:
            for char_uuid in subscribed_ack:
                with contextlib.suppress(Exception):
                    await client.stop_notify(char_uuid)

    async def _reset_brush_head_counter(self) -> None:
        """Reset the software brush-head counter and publish it."""
        self._brush_head_sw_count = 0
        await self._save_store()
        if self.data is not None:
            self.async_set_updated_data(dataclasses.replace(self.data, brush_head_usage=0))

    def _apply_settings_readback(self, collected: dict[str, Any]) -> None:
        """Take write-entity states reported by the brush's 0302 settings frame.

        Area reminder and over-pressure come from data bytes 22/23 (issue #154).
        headMaxTimeLong (bytes 25-26) is the value 0217 writes, in minutes of
        brushing; 0 (no limit reported) is logged and ignored.
        """
        if DATA_AREA_REMIND in collected:
            self._area_remind = collected.pop(DATA_AREA_REMIND)
        if DATA_OVER_PRESSURE in collected:
            self._over_pressure = collected.pop(DATA_OVER_PRESSURE)
        for key in _DEVICE_SWITCH_COMMANDS:
            if key in collected:
                self._device_switches[key] = collected.pop(key)
        if DATA_BRUSH_HEAD_MAX_MINUTES in collected:
            raw = collected.pop(DATA_BRUSH_HEAD_MAX_MINUTES)
            if BRUSH_HEAD_MAX_MINUTES_MIN <= raw <= BRUSH_HEAD_MAX_MINUTES_MAX:
                self._brush_head_max_minutes = raw
            else:
                self._log.debug(
                    "0302 headMaxTimeLong=%d outside %d-%d, ignored",
                    raw,
                    BRUSH_HEAD_MAX_MINUTES_MIN,
                    BRUSH_HEAD_MAX_MINUTES_MAX,
                )

    async def async_sync_time(self) -> None:
        """Connect to the device and sync the current time (see _calibrate_time).

        Called by the "Sync Time" button entity.
        Raises BleakError if the device cannot be reached, ValueError if the model
        (and thus the correct clock command) is not known yet.
        """
        model_id = self.data.model_id if self.data else self._last_raw.get(DATA_MODEL_ID)
        if not model_id:
            # Don't guess the clock command before the model is known (HACS review
            # #15726); the next poll reads the model and syncs the time anyway.
            raise ValueError("Cannot sync time: device model not known yet")

        async def _action(client: BleakClient) -> None:
            subscribed: list[str] = []
            for char_uuid in self._protocol.notify_chars:
                try:
                    await client.start_notify(char_uuid, lambda _s, _r: None)
                    subscribed.append(char_uuid)
                except Exception:  # noqa: BLE001
                    pass
            await self._calibrate_time(client, force=True)
            for char_uuid in subscribed:
                with contextlib.suppress(Exception):
                    await client.stop_notify(char_uuid)

        await self._run_ble_action("sync time", _action)

    @property
    def area_remind(self) -> bool | None:
        """Return the last-written area-reminder state, or None if never set."""
        return self._area_remind

    @property
    def over_pressure(self) -> bool | None:
        """Return the last-written over-pressure alert state, or None if never set."""
        return self._over_pressure

    @property
    def brush_head_max_minutes(self) -> int | None:
        """Return the last-written brush-head max-lifetime in days, or None if never set."""
        return self._brush_head_max_minutes

    async def async_set_area_remind(self, enabled: bool) -> None:
        """Connect and write CMD_AREA_REMIND (020D) to the device.

        Called by the Area Reminder switch entity.  State is persisted so the
        switch shows the correct value after HA restarts.
        """
        cmd = CMD_AREA_REMIND + bytes([0x01 if enabled else 0x00])

        async def _action(client: BleakClient) -> None:
            await self._write_standalone(client, cmd)
            self._log.info("area remind set to %s", enabled)

        await self._run_ble_action("area remind write", _action)
        self._area_remind = enabled
        await self._save_store()

    def device_switch(self, key: str) -> bool | None:
        """State of a device switch (brush pause / lift to wake / wake-up mode), None if unknown."""
        return self._device_switches.get(key)

    async def async_set_device_switch(self, key: str, enabled: bool) -> None:
        """Connect and write a device switch (0222 / 0223 / 0209) to the brush.

        Frames as the app builds them (APK 4.0.8 g/e, g/g, g/i, g/f): 0222 and
        0223 take 01/00; 0209 takes 01 for on and 0xEC (236) for off. The state
        is persisted and corrected by the next 0302 readback.
        """
        if key not in _DEVICE_SWITCH_COMMANDS:
            raise ValueError(f"unknown device switch {key!r}")
        off = WAKE_UP_MODE_OFF if key == DATA_WAKE_UP_MODE else 0x00
        cmd = _DEVICE_SWITCH_COMMANDS[key] + bytes([0x01 if enabled else off])

        async def _action(client: BleakClient) -> None:
            await self._write_standalone(client, cmd)
            self._log.info("%s set to %s", key, enabled)

        await self._run_ble_action(f"{key} write", _action)
        self._device_switches[key] = enabled
        await self._save_store()

    async def async_set_over_pressure(self, enabled: bool) -> None:
        """Connect and write CMD_OVER_PRESSURE (0212) to the device.

        Called by the Over-Pressure Alert switch entity.  State is persisted so
        the switch shows the correct value after HA restarts.
        """
        cmd = CMD_OVER_PRESSURE + bytes([0x01 if enabled else 0x00])

        async def _action(client: BleakClient) -> None:
            await self._write_standalone(client, cmd)
            self._log.info("over pressure set to %s", enabled)

        await self._run_ble_action("over pressure write", _action)
        self._over_pressure = enabled
        await self._save_store()

    async def async_set_brush_head_max_minutes(self, minutes: int) -> None:
        """Connect and write CMD_BRUSH_HEAD_MAX (0217) to the device.

        The limit counts minutes of brushing. Called by the brush-head limit
        number entity. State is persisted so the number shows the correct value
        after HA restarts.
        """
        if self._protocol.brush_head_max_little_endian:
            cmd = CMD_BRUSH_HEAD_MAX + minutes.to_bytes(2, "little")
        else:
            cmd = CMD_BRUSH_HEAD_MAX + minutes.to_bytes(2, "big")

        async def _action(client: BleakClient) -> None:
            await self._write_standalone(client, cmd)
            self._log.info("brush head limit set to %d min of brushing", minutes)

        await self._run_ble_action("brush head limit write", _action)
        self._brush_head_max_minutes = minutes
        await self._save_store()

    @property
    def active_scheme_pnum(self) -> int | None:
        """Return the pnum of the last-applied brush scheme, or None if never set."""
        return self._active_scheme_pnum

    async def async_set_brush_scheme(self, pnum: int) -> None:
        """Connect and send a preset SetBrushScheme command (0206) to the device.

        Looks up the preset steps for *pnum* from the model's scheme dict and
        writes them.  Called by the Brush Scheme select entity.
        Raises ValueError for unknown pnums, BleakError on connection failure.
        """
        model_id = self.data.model_id if self.data else None
        scheme_dict = SCHEMES_BY_MODEL.get(model_id or "")
        if scheme_dict is None:
            # No confirmed scheme list for this model — never guess another
            # family's presets (HACS review #15726).
            raise ValueError(f"Brush schemes are not supported for model {model_id}")
        scheme = scheme_dict.get(pnum)
        if scheme is None:
            raise ValueError(f"Unknown scheme pnum {pnum} for model {model_id}")
        name, steps = scheme
        await self._async_write_scheme(pnum, name, steps, preset_hint_type(pnum))

    async def async_set_custom_scheme(self, pnum: int, steps: list[tuple[int, int]]) -> None:
        """Send a user-defined brush scheme (arbitrary pnum + step list).

        Unlike async_set_brush_scheme this does NOT require *pnum* to exist in a
        preset dict — it writes whatever (gear, duration) steps are given, which
        is what enables custom programmes.  Validates ranges and the 1-8 step
        ceiling.  Raises ValueError on invalid input, BleakError on connection
        failure.
        """
        model_id = self.data.model_id if self.data else None
        if SCHEMES_BY_MODEL.get(model_id or "") is None:
            # Only models with a confirmed scheme list accept programme writes;
            # don't write to Air 1 / unrecognised brushes (HACS review #15726).
            raise ValueError(f"Custom brush schemes are not supported for model {model_id}")
        validate_program_steps(steps)
        await self._async_write_scheme(pnum, f"custom-{pnum}", steps)

    async def _async_write_scheme(
        self, pnum: int, name: str, steps: list[tuple[int, int]], hint_type: int = SCHEME_HINT_GEAR_TABLE
    ) -> None:
        """Build the 0206 SetBrushScheme packet(s) for *steps* and write them.

        Follows APK AbstractC0002b.m28p(); payloads over 20 bytes are split into
        two GATT writes.  Subscribes to the notify chars first so the ACKs are
        seen.  Like the APK (g/b.java), the 020B continuation is only written
        after the device acknowledged the 0206 packet with "OK"; sent blindly
        after 50 ms it was sometimes dropped, leaving the new pNum with the
        old program's remaining steps (issue #172).  A rejected packet raises
        BleakError; a missing ACK (not observable on every setup) falls back
        to sending the next packet.
        """
        packets = _build_scheme_packets(pnum, steps, hint_type)

        async def _action(client: BleakClient) -> None:
            acks: dict[bytes, bytes] = {}
            ack_event = asyncio.Event()

            def _ack_handler(_sender: Any, raw: bytearray) -> None:
                data = bytes(raw)
                self._log.debug("brush scheme ACK notification: raw=%s", data.hex())
                if data[:2] in (CMD_SET_BRUSH_SCHEME, CMD_SET_BRUSH_SCHEME_CONT):
                    # APK g/e.java: bytesToAscii(data, len - 2, 2) must equal "OK"
                    acks[data[:2]] = data[-2:]
                    ack_event.set()

            subscribed: list[str] = []
            for char_uuid in (READ_NOTIFY_CHAR_UUID, RECEIVE_BRUSH_UUID):
                try:
                    await client.start_notify(char_uuid, _ack_handler)
                    subscribed.append(char_uuid)
                except Exception:  # noqa: BLE001
                    pass
            for i, pkt in enumerate(packets):
                ack_event.clear()
                await client.write_gatt_char(self._protocol.write_char, pkt, response=True)
                if i == len(packets) - 1:
                    break
                try:
                    await asyncio.wait_for(ack_event.wait(), timeout=BLE_SCHEME_ACK_WAIT)
                except asyncio.TimeoutError:
                    self._log.warning(
                        "brush scheme: no ACK for packet %d within %.1f s, sending the next packet anyway",
                        i + 1,
                        BLE_SCHEME_ACK_WAIT,
                    )
                    continue
                ack = acks.get(pkt[:2])
                if ack is not None and ack != b"OK":
                    raise BleakError(
                        f"brush rejected brush scheme packet {i + 1} (reply {ack.hex()}); scheme not changed"
                    )
            self._log.info(
                "brush scheme set to pnum=%d (%s), %d packet(s): %s",
                pnum,
                name,
                len(packets),
                " ".join(p.hex() for p in packets),
            )
            # Wait for the device to process the command and send an ACK
            # notification before disconnecting.  The APK (C3344d) blocks until
            # a notification arrives; without this wait the device may discard
            # the in-flight command when the connection drops.
            await asyncio.sleep(2.0)
            for char_uuid in subscribed:
                with contextlib.suppress(Exception):
                    await client.stop_notify(char_uuid)

        await self._run_ble_action("brush scheme write", _action)
        self._active_scheme_pnum = pnum
        await self._save_store()

    async def _write_standalone(self, client: BleakClient, cmd: bytes) -> None:
        """Subscribe to notify chars, write *cmd* to write_char, then unsubscribe.

        On TYPE1 devices the standalone write_char is fbb85 (APK C3376s f12501k).
        Subscribing to fbb90/fbb86 first mirrors the poll setup and ensures the
        device is ready to accept writes on all protocols.
        """
        subscribed: list[str] = []
        for char_uuid in self._protocol.notify_chars:
            try:
                await client.start_notify(char_uuid, lambda _s, _r: None)
                subscribed.append(char_uuid)
            except Exception:  # noqa: BLE001
                pass
        await client.write_gatt_char(self._protocol.write_char, cmd, response=True)
        for char_uuid in subscribed:
            with contextlib.suppress(Exception):
                await client.stop_notify(char_uuid)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _poll_skip_reason(self) -> str | None:
        """Return a human-readable reason to skip this poll, or None to proceed.

        Checks (in order):
          1. Post-brush cooldown: skip for N hours after the last new session.
          2. Time windows: skip if the current time is outside all configured windows.
        """
        now_ts = time.time()
        if self._cooldown_until and now_ts < self._cooldown_until:
            remaining_h = (self._cooldown_until - now_ts) / 3600
            return f"post-brush cooldown active ({remaining_h:.1f} h remaining)"

        if self._poll_windows:
            now_t = datetime.datetime.now().time()
            if not any(_in_window(s, e, now_t) for s, e in self._poll_windows):
                windows_str = ", ".join(f"{s.strftime('%H:%M')}-{e.strftime('%H:%M')}" for s, e in self._poll_windows)
                return f"outside poll windows ({windows_str})"

        return None

    @property
    def daily_poll_time(self) -> _dtime | None:
        """Time of the scheduled daily poll, or None when the interval is used."""
        return self._daily_poll_time

    async def async_daily_poll(self, _now: Any = None) -> None:
        """Scheduled daily poll (time-change listener); starts a fresh retry cycle."""
        self._cancel_daily_retry()
        self._daily_retries = 0
        await self._daily_attempt()

    async def _daily_retry(self, _now: Any) -> None:
        self._daily_retry_unsub = None
        await self._daily_attempt()

    async def _daily_attempt(self) -> None:
        """Poll once; if the brush is not reachable, retry every 15 min (8x)."""
        if self._daily_stopped:
            return
        await self.async_poll_now()
        # The entry can be unloaded (e.g. reloaded by an options change) while the
        # poll runs; a retry scheduled now would outlive it and poll the brush again.
        if self._daily_stopped:
            return
        if self.last_poll_successful:
            self._daily_retries = 0
            return
        if self._daily_retries >= DAILY_POLL_MAX_RETRIES:
            self._log.warning(
                "daily poll failed %d times – next attempt at the scheduled time tomorrow",
                self._daily_retries + 1,
            )
            self._daily_retries = 0
            return
        self._daily_retries += 1
        self._log.info(
            "daily poll failed (brush not reachable) – retry %d/%d in %d min",
            self._daily_retries,
            DAILY_POLL_MAX_RETRIES,
            DAILY_POLL_RETRY_INTERVAL_S // 60,
        )
        self._daily_retry_unsub = async_call_later(self.hass, DAILY_POLL_RETRY_INTERVAL_S, self._daily_retry)

    def _cancel_daily_retry(self) -> None:
        if self._daily_retry_unsub is not None:
            self._daily_retry_unsub()
            self._daily_retry_unsub = None

    def async_shutdown_daily(self) -> None:
        """Cancel a pending daily retry and stop scheduling new ones (entry unload)."""
        self._daily_stopped = True
        self._cancel_daily_retry()

    async def async_poll_now(self) -> None:
        """User-requested poll: bypass window/cooldown restrictions once.

        Used by the poll button and the oclean_ble.poll service. Scheduled
        polls keep honouring the smart-polling gates (_poll_skip_reason).
        """
        self._force_poll_once = True
        try:
            await self.async_refresh()
        finally:
            self._force_poll_once = False

    def _resolve_ble_device(self) -> BLEDevice:
        """BLEDevice from HA Bluetooth registry; raises BleakError if not found."""
        service_info = bluetooth.async_last_service_info(self.hass, self._mac, connectable=True)
        if service_info is not None:
            return service_info.device
        device = bluetooth.async_ble_device_from_address(self.hass, self._mac, connectable=True)
        if device is None:
            raise BleakError(
                f"Oclean {self._mac} not found in HA bluetooth registry. "
                "Turn on the toothbrush and wait ~30 s for the proxy to see it, "
                "then the next poll will connect automatically."
            )
        return device

    async def _load_store(self) -> None:
        """Load persisted data from HA storage."""
        stored = await self._store.async_load()
        if stored:
            last_session = stored.get("last_session", {})
            if last_session and not _is_plausible_session_ts(last_session.get(DATA_LAST_BRUSH_TIME)):
                self._log.warning(
                    "discarding stored last session with implausible ts=%s (in the future)",
                    last_session.get(DATA_LAST_BRUSH_TIME),
                )
                last_session = {}
            stored_ts = stored.get("last_session_ts", 0)
            if _is_plausible_session_ts(stored_ts):
                self._last_session_ts = stored_ts
            else:
                # A far-future value (e.g. a mis-parsed record) would mark every
                # real session as "known" forever (issue #172). Fall back to the
                # newest plausible stored session; sessions up to that point (or up
                # to now) are re-imported into statistics (idempotent upsert) but
                # not counted as new brushing.
                fallback = last_session.get(DATA_LAST_BRUSH_TIME) or 0
                self._log.warning(
                    "discarding implausible stored last_session_ts=%s (in the future), falling back to %d",
                    stored_ts,
                    fallback,
                )
                self._last_session_ts = fallback
                self._new_session_baseline_ts = fallback or int(time.time())
            imported = stored.get("imported_ts")
            if isinstance(imported, list):
                self._imported_ts = {ts for ts in imported if isinstance(ts, int)}
            self._last_session_local_ts = stored.get("last_session_local_ts")
            self._inline_cleared_ts = stored.get("inline_cleared_ts") or 0
            self._area_remind = stored.get("area_remind")
            self._over_pressure = stored.get("over_pressure")
            stored_switches = stored.get("device_switches") or {}
            for key in _DEVICE_SWITCH_COMMANDS:
                self._device_switches[key] = stored_switches.get(key)
            self._brush_head_max_minutes = stored.get("brush_head_max_days")
            self._daily_brush_date = stored.get("daily_brush_date")
            self._daily_brush_seconds = stored.get("daily_brush_seconds", 0)
            self._brush_head_sw_count = stored.get("brush_head_sw_count", 0)
            self._active_scheme_pnum = stored.get("active_scheme_pnum")
            se_idx = stored.get("se_clock_method_idx", 0)
            if isinstance(se_idx, int) and 0 <= se_idx < len(SE_CLOCK_METHODS):
                self._se_clock_method_idx = se_idx
            self._se_clock_ok = bool(stored.get("se_clock_ok", False))
            # Upgrade from a version without events: sessions already imported
            # into statistics are not announced again.
            if "last_event_ts" not in stored:
                self._last_event_ts = self._last_session_ts
            elif stored["last_event_ts"] is None:
                self._last_event_ts = None  # saved before the first poll: still a fresh install
            elif _is_plausible_session_ts(stored["last_event_ts"]):
                self._last_event_ts = int(stored["last_event_ts"])
            else:
                self._last_event_ts = self._last_session_ts
            if last_session:
                self._last_raw.update(last_session)
            if "sessions" in stored:
                self._session_history = session_history.load(stored["sessions"], _is_plausible_session_ts)
            else:
                # Store from a version without the list: start it with the last session.
                self._session_history = session_history.seed_from_last_session(last_session)
            self._log.debug(
                "loaded store: last_session_ts=%d",
                self._last_session_ts,
            )
        self._store_loaded = True

    async def _ensure_store_loaded(self) -> None:
        """Load the store once, also when an action asks before the first poll."""
        if self._store_loaded:
            return
        async with self._store_load_lock:
            if not self._store_loaded:
                await self._load_store()

    async def async_recent_sessions(
        self,
        start: datetime.datetime | None = None,
        end: datetime.datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Stored recent sessions that started within [start, end], oldest first.

        A naive *start*/*end* is wall-clock time in Home Assistant's time zone.
        """
        await self._ensure_store_loaded()
        tz = session_history.ha_time_zone(self.hass)
        return session_history.to_response(
            self._session_history,
            session_history.localize(start, tz),
            session_history.localize(end, tz),
            tz,
        )

    def daily_brush_seconds(self, now: datetime.datetime | None = None) -> int:
        """Total brushing time of today's sessions (0 once the day has changed)."""
        today = (now or datetime.datetime.now()).date().isoformat()
        return self._daily_brush_seconds if self._daily_brush_date == today else 0

    def _add_daily_brush_time(
        self,
        sessions: list[dict[str, Any]],
        threshold_ts: int,
        now: datetime.datetime | None = None,
    ) -> None:
        """Add the duration of every new session from today to the daily total.

        APK 4.0.8 MineReportModel: timeLongRatio = sum of the day's timeLong / 240
        (issue #154). Only sessions newer than *threshold_ts* count, so a session
        reported again by a later poll is not added twice.
        """
        today = (now or datetime.datetime.now()).date().isoformat()
        if self._daily_brush_date != today:
            self._daily_brush_date = today
            self._daily_brush_seconds = 0
        for s in sessions:
            ts = s.get(DATA_LAST_BRUSH_TIME, 0)
            duration = s.get(DATA_LAST_BRUSH_DURATION)
            if ts <= threshold_ts or not duration:
                continue
            if datetime.datetime.fromtimestamp(ts).date().isoformat() == today:
                self._daily_brush_seconds += int(duration)

    async def _save_store(self) -> None:
        """Persist coordinator state to HA storage."""
        last_session = {
            k: self._last_raw[k] for k in _PERSISTENT_KEYS if k in self._last_raw and self._last_raw[k] is not None
        }
        await self._store.async_save(
            {
                "last_session_ts": self._last_session_ts,
                "imported_ts": None if self._imported_ts is None else sorted(self._imported_ts),
                "last_session_local_ts": self._last_session_local_ts,
                "inline_cleared_ts": self._inline_cleared_ts,
                "area_remind": self._area_remind,
                "over_pressure": self._over_pressure,
                "device_switches": self._device_switches,
                "brush_head_max_days": self._brush_head_max_minutes,
                "daily_brush_date": self._daily_brush_date,
                "daily_brush_seconds": self._daily_brush_seconds,
                "brush_head_sw_count": self._brush_head_sw_count,
                "active_scheme_pnum": self._active_scheme_pnum,
                "se_clock_method_idx": self._se_clock_method_idx,
                "se_clock_ok": self._se_clock_ok,
                "last_event_ts": self._last_event_ts,
                "last_session": last_session,
                "sessions": self._session_history,
            }
        )

    async def _poll_device(self) -> dict[str, Any]:
        """Connect to the device, read data, then disconnect."""
        collected: dict[str, Any] = {}

        all_sessions = await self._connect_and_read(collected)

        # Incomplete host GATT cache (issue #216): BlueZ kept a service table
        # without fbb89/fbb90, so 0307 could not be written.  _connect_and_read
        # already cleared the cache; reconnect once so services are re-discovered.
        # If they are still missing, fail the poll instead of reporting success
        # with 0 sessions.
        if self._missing_query_chars:
            self._log.info(
                "GATT cache lacks %s – cache cleared, retrying with fresh BLE connection",
                _short_uuids(self._missing_query_chars),
            )
            collected.clear()
            all_sessions = await self._connect_and_read(collected, retry=True)
            if self._missing_query_chars:
                missing = _short_uuids(self._missing_query_chars)
                self._log.warning(
                    "characteristics %s still missing after clearing the GATT cache – "
                    "sessions cannot be read; restart Bluetooth or Home Assistant if this persists",
                    missing,
                )
                raise BleakError(f"GATT characteristics {missing} not found")
        # Disconnect+reconnect retry: when notification subscription failed on
        # all data characteristics (persistent "Notify acquired" / stale BlueZ
        # state), a fresh BLE connection may clear the host-side CCCD state that
        # the device-side CCCD clear could not fix.  Retry once.  (issue #78)
        elif not self._last_subscribe_ok and not all_sessions:
            self._log.info("subscription failed and no sessions received – retrying with fresh BLE connection")
            collected.clear()
            all_sessions = await self._connect_and_read(collected, retry=True)

        self.last_poll_successful = True
        stream_complete = bool(collected.pop(_STORED_STREAM_COMPLETE, False))
        self._check_se_clock(collected)
        collected[DATA_LAST_POLL] = int(time.time())
        if DATA_BATTERY in collected:
            collected[DATA_BATTERY_UPDATED] = collected[DATA_LAST_POLL]

        all_sessions = self._resolve_record_zones(collected, all_sessions)

        # Count new sessions before _import_sessions updates _last_session_ts
        count_threshold = max(self._last_session_ts, self._new_session_baseline_ts)
        new_session_count = sum(1 for s in all_sessions if s.get(DATA_LAST_BRUSH_TIME, 0) > count_threshold)
        self._add_daily_brush_time(all_sessions, count_threshold)
        self._fire_session_events(all_sessions, count_threshold)
        self._session_history = session_history.merge_new_sessions(self._session_history, all_sessions, count_threshold)

        # Import new sessions into HA long-term statistics
        if all_sessions:
            await self._import_sessions(all_sessions)

        # Post-brush cooldown: pause polling for N hours after a new session
        if new_session_count > 0 and self._post_brush_cooldown_s > 0:
            self._cooldown_until = time.time() + self._post_brush_cooldown_s
            self._log.info(
                "post-brush cooldown: %d new session(s) detected, pausing polls for %.1f h",
                new_session_count,
                self._post_brush_cooldown_s / 3600,
            )

        self._update_brush_head_count(collected, new_session_count)
        self._apply_settings_readback(collected)
        merged = self._merge_with_last(collected)
        self._last_raw = merged

        # Persist after every successful poll so that battery, model, and session
        # fields survive an HA restart even when no new sessions were imported.
        await self._save_store()

        if self._clear_after_import and await self._clear_stored_sessions(collected, all_sessions, stream_complete):
            merged[DATA_STORED_SESSIONS] = 0
            await self._save_store()

        return merged

    def _resolve_record_zones(
        self, collected: dict[str, Any], all_sessions: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Recognise sessions already known under their time in HA's zone.

        A record from another time zone (or from before a DST change) is now dated
        with its own zone. The same session is known under the local time from an
        older version, and the 13-byte inline form of a record has no zone byte.
        """
        collected.pop(DATA_SESSION_LOCAL_TS, None)
        local_ts = {s[DATA_LAST_BRUSH_TIME]: s.pop(DATA_SESSION_LOCAL_TS, None) for s in all_sessions}
        if self._imported_ts is None:
            for ts, local in local_ts.items():
                if local is not None and local <= self._last_session_ts:
                    self._last_session_ts = max(self._last_session_ts, ts)

        inline_copy = self._last_session_local_ts
        if inline_copy is not None and not collected.get(DATA_STORED_SESSIONS):
            all_sessions = [s for s in all_sessions if s[DATA_LAST_BRUSH_TIME] != inline_copy]
            if collected.get(DATA_LAST_BRUSH_TIME) == inline_copy:
                for key in _SESSION_SNAPSHOT_KEYS:
                    collected.pop(key, None)
        newest = max(local_ts, default=0)
        if newest >= self._last_session_ts and newest != inline_copy and newest:
            self._last_session_local_ts = local_ts[newest]
        return all_sessions

    async def _import_sessions(self, all_sessions: list[dict[str, Any]]) -> None:
        """Import the sessions that are not in the statistics yet.

        Besides the sessions newer than ``_last_session_ts`` these are older ones
        that an earlier poll could not read or write. They go into the statistics
        and the history, but do not count as new brushing.
        """
        previous_ts = self._last_session_ts
        known = self._imported_ts
        if known is None:
            # First poll with this list: the history tells which sessions were read.
            # Importing one again is harmless (same row), deleting it unread is not.
            known = {e["ts"] for e in self._session_history if e["ts"] <= previous_ts}
        late = [
            s for s in all_sessions if s[DATA_LAST_BRUSH_TIME] <= previous_ts and s[DATA_LAST_BRUSH_TIME] not in known
        ]
        imported = set(known)
        late_ts: int | None = previous_ts

        new_ts = await self._write_statistics(all_sessions, previous_ts)
        if new_ts is not None:
            imported.update(
                s[DATA_LAST_BRUSH_TIME] for s in all_sessions if previous_ts < s[DATA_LAST_BRUSH_TIME] <= new_ts
            )
        if late:
            # A statistics row covers one hour and the last session in it wins.
            newest_in_hour: dict[int, int] = {}
            for s in all_sessions:
                hour = s[DATA_LAST_BRUSH_TIME] // 3600
                newest_in_hour[hour] = max(newest_in_hour.get(hour, 0), s[DATA_LAST_BRUSH_TIME])
            rows = [s for s in late if newest_in_hour[s[DATA_LAST_BRUSH_TIME] // 3600] == s[DATA_LAST_BRUSH_TIME]]
            late_ts = await self._write_statistics(rows, 0) if rows else previous_ts
            if late_ts is not None:
                imported.update(s[DATA_LAST_BRUSH_TIME] for s in late if s[DATA_LAST_BRUSH_TIME] <= late_ts)
                self._session_history = session_history.merge_new_sessions(self._session_history, late, 0)
                self._log.debug("imported %d older session(s) missed before", len(late))
        if new_ts is not None and late_ts is not None:
            self._statistics_failed = False
        self._imported_ts = set(sorted(imported)[-_IMPORTED_TS_MAX:])

    async def _write_statistics(self, sessions: list[dict[str, Any]], last_ts: int) -> int | None:
        """Run the statistics import; None when the recorder rejected it.

        ``_last_session_ts`` moves on either way, so a broken recorder does not
        make the same sessions count as new brushing on every poll. The import is
        tried again as long as the sessions are on the brush.
        """
        mac_slug = self._mac.replace(":", "_").lower()
        result: int | None
        try:
            new_ts = result = await import_new_sessions(self.hass, mac_slug, self._device_name, sessions, last_ts)
        except StatisticsImportError as err:
            new_ts, result = err.new_ts, None
            self._log.log(
                logging.DEBUG if self._statistics_failed else logging.WARNING,
                "statistics import failed, the sessions stay on the brush: %s",
                err,
            )
            self._statistics_failed = True
        if new_ts > self._last_session_ts:
            self._last_session_ts = new_ts
            self._log.debug("updated last_session_ts to %d", self._last_session_ts)
        return result

    def _is_imported(self, session: dict[str, Any]) -> bool:
        ts = int(session.get(DATA_LAST_BRUSH_TIME) or 0)
        return ts <= self._last_session_ts if self._imported_ts is None else ts in self._imported_ts

    async def _connect_and_read(self, collected: dict[str, Any], retry: bool = False) -> list[dict[str, Any]]:
        """Open one BLE connection, run the poll sequence, always disconnect."""
        # Resolve a BLEDevice through HA's bluetooth layer (covers local adapters
        # AND active ESPHome proxies).
        ble_device = self._resolve_ble_device()
        client = await establish_connection(
            BleakClient,
            ble_device,
            self._device_name,
            max_attempts=3,
        )
        self._missing_query_chars = set()
        try:
            sessions = await asyncio.wait_for(
                self._setup_and_read(client, collected),
                timeout=BLE_POLL_TOTAL_TIMEOUT,
            )
            if self._missing_query_chars:
                await self._clear_gatt_cache(client)
            return sessions
        except asyncio.TimeoutError:
            if retry:
                self._log.warning("reconnect retry also timed out")
            else:
                self._log.warning("poll exceeded total timeout of %ds – aborting", BLE_POLL_TOTAL_TIMEOUT)
            raise
        finally:
            with contextlib.suppress(Exception):
                await client.disconnect()

    def _is_stale_gatt_cache_error(self, client: BleakClient, err: Exception) -> bool:
        """True when *err* means the host GATT cache lacks a characteristic (issue #216).

        Only for an explicitly mapped model on a live connection: UNKNOWN tries
        every characteristic on purpose, an unmapped model (TYPE1 fallback) may
        really not have it, and after a disconnect bleak reports every
        characteristic as "not found" because the service table is gone.
        """
        if self._protocol is UNKNOWN or not client.is_connected:
            return False
        model_id = self._dis_model_id or self._last_raw.get(DATA_MODEL_ID)
        return is_known_model(model_id) and _is_char_not_found(err)

    async def _clear_gatt_cache(self, client: BleakClient) -> None:
        """Drop the host's cached GATT table so the next connect re-discovers it.

        HA's client wrapper clears the cache of whichever backend holds the
        connection (local BlueZ or ESPHome proxy); bleak_retry_connector's
        module function covers a plain local BlueZ client.
        """
        cleared = False
        try:
            client_clear = getattr(client, "clear_cache", None)
            if client_clear is not None:
                cleared = bool(await client_clear())
            if not cleared and hasattr(bleak_retry_connector, "clear_cache"):
                cleared = bool(await bleak_retry_connector.clear_cache(self._mac))
        except Exception as err:  # noqa: BLE001
            self._log.debug("GATT cache clear failed: %s (%s)", err, type(err).__name__)
        self._log.debug("GATT cache cleared: %s", cleared)

    def _update_brush_head_count(self, collected: dict[str, Any], new_session_count: int) -> None:
        """Software brush-head counter: fallback when the device does not report headUsedTimes.

        Incremented per new session; the hardware value from 0302 takes priority
        and keeps the SW counter in sync so switching between HW/SW is seamless.
        """
        if DATA_BRUSH_HEAD_USAGE in collected:
            self._brush_head_sw_count = collected[DATA_BRUSH_HEAD_USAGE]
            return
        if new_session_count > 0:
            self._brush_head_sw_count += new_session_count
            self._log.debug("sw brush-head count incremented by %d → %d", new_session_count, self._brush_head_sw_count)
        collected[DATA_BRUSH_HEAD_USAGE] = self._brush_head_sw_count

    def _merge_with_last(self, collected: dict[str, Any]) -> dict[str, Any]:
        """Merge this poll's values over the last known persistent data."""
        merged = {**{k: self._last_raw.get(k) for k in _PERSISTENT_KEYS}, **collected}

        # Clear stale enrichment fields (score/areas/pressure) when a NEW session is
        # detected but the current poll did not deliver enrichment data.  This prevents
        # showing a previous session's score/areas alongside the current session's
        # timestamp (e.g. OCLEANY3P inline mode where session_count=0 omits enrichment).
        new_ts = collected.get(DATA_LAST_BRUSH_TIME, 0)
        prev_ts = self._last_raw.get(DATA_LAST_BRUSH_TIME) or 0
        if new_ts and new_ts > prev_ts:
            # Some inline records also lack the duration (OCLEANX20/V1a): never show
            # any value of the previous session.
            for key in _SESSION_SNAPSHOT_KEYS:
                if key not in collected:
                    merged.pop(key, None)

        # No-regress: if this poll only retrieved an OLDER session than the one we
        # already have (e.g. a truncated *B# stream that missed the newest records),
        # keep the newer stored session snapshot — a brushing timestamp can never go
        # backwards (issue #109). Non-session fields (battery, model, …) still update.
        if new_ts and prev_ts and new_ts < prev_ts:
            for key in _SESSION_SNAPSHOT_KEYS:
                if key in self._last_raw:
                    merged[key] = self._last_raw[key]
                else:
                    merged.pop(key, None)
            self._log.debug("kept newer stored session (ts=%d) over older polled ts=%d", prev_ts, new_ts)
        return merged

    def _inline_store_clear_due(self, collected: dict[str, Any], all_sessions: list[dict[str, Any]]) -> bool:
        """True when an X Ultra 20 count-0 reply carried a session that is not cleared yet.

        The reply may keep showing the last session after 0202.
        """
        model_id = str(self._last_raw.get(DATA_MODEL_ID) or collected.get(DATA_MODEL_ID) or "")
        newest = max((int(s.get(DATA_LAST_BRUSH_TIME) or 0) for s in all_sessions), default=0)
        return model_id in INLINE_STORE_CLEAR_MODELS and newest > 0 and newest != self._inline_cleared_ts

    async def _clear_stored_sessions(
        self,
        collected: dict[str, Any],
        all_sessions: list[dict[str, Any]],
        stream_complete: bool,
    ) -> bool:
        """Send 0202 (clearRunningDate) after the stored sessions are safely imported.

        The app does this after every successful cloud upload (APK 4.0.8
        OcleanDataService.java:349-369). It runs on a second, short connection,
        after the statistics import and the store save, and only when:

        * the brush reported stored sessions (*B# header count > 0),
        * every announced record arrived (a stream with missing bytes is kept) and
          could be read (records without a brush clock do not count, they can
          never be imported),
        * at least one session was read, and
        * every received session is in the statistics (``_imported_ts``).

        X Ultra 20 (``INLINE_STORE_CLEAR_MODELS``): the header count is always 0
        and the reply carries the oldest stored session. It is cleared when that
        session is imported and was not cleared before (``_inline_cleared_ts``).

        0202 deletes every stored session, so one finished in the few seconds
        between the two connections would be lost.

        Returns True when the brush confirmed the deletion (or could not confirm
        it: no notify channel, Air 1). Errors only log: the sessions stay on the
        brush and the next poll tries again.
        """
        stored = int(collected.get(DATA_STORED_SESSIONS) or 0)
        if stored <= 0:
            if not self._inline_store_clear_due(collected, all_sessions):
                return False
            stored = 1
        elif not stream_complete:
            self._log.info("clear stored sessions: skipped, not all of the %d record(s) arrived and were read", stored)
            return False
        elif not all_sessions:
            self._log.info("clear stored sessions: skipped, no session could be read from %d record(s)", stored)
            return False
        missing = [s.get(DATA_LAST_BRUSH_TIME) for s in all_sessions if not self._is_imported(s)]
        if missing:
            self._log.info("clear stored sessions: skipped, not in the statistics: %s", missing)
            return False

        async def _action(client: BleakClient) -> None:
            reply = await self._write_and_await_reply(
                client, CMD_CLEAR_RUNNING_DATA, CLEAR_RUNNING_DATA_ACK_TIMEOUT, "clear stored sessions"
            )
            if reply is not None and reply[-2:] != b"OK":
                raise HomeAssistantError(f"The brush rejected 0202 (reply {reply.hex()})")

        try:
            await self._run_ble_action("clear stored sessions", _action)
        except Exception as err:  # noqa: BLE001 – the poll itself succeeded; proxies also raise IndexError
            self._log.warning("clear stored sessions: failed, the sessions stay on the brush: %r", err)
            return False
        if not int(collected.get(DATA_STORED_SESSIONS) or 0):
            self._inline_cleared_ts = max(int(s.get(DATA_LAST_BRUSH_TIME) or 0) for s in all_sessions)
        self._log.info("clear stored sessions: the brush deleted %d imported session(s)", stored)
        return True

    async def _setup_and_read(
        self,
        client: BleakClient,
        collected: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Perform GATT operations and return all fetched brush session records."""
        cached_model = self._last_raw.get(DATA_MODEL_ID)
        self._protocol = protocol_for_model(cached_model)
        self._se_calibration_sent = None
        self._session_reply = _SessionReply(asyncio.get_running_loop().time())
        self._log.debug(
            "poll start: mac=%s ts=%d protocol=%s (model=%s)",
            self._mac,
            int(time.time()),
            self._protocol.name,
            cached_model or "unknown",
        )
        # Delay after connect: gives habluetooth's proxy backend time to finish
        # processing the GATT service table before we start issuing commands.
        await asyncio.sleep(BLE_POST_CONNECT_DELAY)

        all_sessions: list[dict[str, Any]] = []
        seen_ts: set[int] = set()
        session_received = asyncio.Event()
        reply_received = asyncio.Event()
        handler, flush_pending = self._make_notification_handler(
            collected, all_sessions, seen_ts, session_received, reply_received
        )

        await self._run_ble_queries(
            client, collected, all_sessions, session_received, handler, flush_pending, reply_received
        )
        # Drop sessions dated in the future BEFORE enrichment is merged into the
        # newest session: a mis-parsed record must never become the "newest"
        # session, or it swallows the score/areas pushes, poisons last_session_ts
        # and the no-regress guard keeps it forever (issue #172).
        all_sessions = self._drop_future_sessions(all_sessions, collected)
        self._finalize_sessions(collected, all_sessions)
        return all_sessions

    def _make_notification_handler(  # noqa: C901 – mccabe counts the nested closures
        self,
        collected: dict[str, Any],
        all_sessions: list[dict[str, Any]],
        seen_ts: set[int],
        session_received: asyncio.Event,
        reply_received: asyncio.Event | None = None,
    ) -> tuple[Callable[[Any, bytearray], None], Callable[[], None]]:
        """Return a (handler, flush_pending) pair for BLE notification processing.

        *handler* is the BLE notification callback that accumulates session data.
        It parses each notification, applies the "newer timestamp wins" policy to
        prevent a stale 5a00 push from overwriting a more-recent 0307 timestamp,
        merges fields into *collected*, and appends new sessions to *all_sessions*.

        *flush_pending* flushes the records already accumulated in the *B#
        reassembly buffer that are certainly complete.  Call it after the
        session-wait timeout to recover records that arrived before the BLE
        connection is torn down.  Later packets of that stream are ignored.

        Multi-packet reassembly (*B# format):
        OCLEANY3 sends session records split across multiple BLE packets: a
        0307 *B# header packet with record_count + inline data, followed by
        raw continuation packets until all record_count × 42 bytes are received.
        The handler detects the header, accumulates continuation chunks, and
        flushes complete records through the appropriate parse function when the
        buffer is full.  The buffers live in ``reassembly.py``; the record parser
        is picked by ``select_t1_parser``.  All TYPE1 parsers read score (byte 33)
        and per-zone areas (gestureArray, bytes 23-30) inline from the record;
        bytes 11-15 are pressureRatio (issue #109).

        Routing (issue #172, APK g/e.java: ``uuid.compareTo(this.B)``): only
        packets from the characteristic that delivered the *B# header are
        appended to the stream; a 0302/0303 reply on another characteristic is
        dispatched normally instead of shifting the records. A new *B# header
        restarts the reassembly, as ``w/b.e()`` does.

        *reply_received* (optional) is set once a reply is complete so
        ``_send_query_commands`` can wait for one reply per command. Like the
        app (g/b.java keeps waiting while a packet posts ``state=false``), a
        multi-packet '#' 0302 frame or *B# stream counts only once its last
        packet arrived.
        """
        log = self._log  # capture for use in the closure
        stream = T1StreamAssembler()
        settings = SettingsFrameAssembler()
        reply = self._session_reply
        pushed: dict[str, Any] = {}  # session values from pushes without a timestamp (0000/2604)

        def _accept_settings(frame: bytes) -> None:
            """Merge a reassembled 0302 frame; the Oclean SE frame also carries its clock."""
            _accept(parse_device_settings_frame(frame))
            model_id = collected.get(DATA_MODEL_ID) or (self.data.model_id if self.data else None)
            if not is_se_model(model_id):
                return
            se_clock = parse_se_clock(frame)
            if se_clock is not None:
                collected[DATA_SE_CLOCK] = se_clock
                log.debug(
                    "SE brush clock: %s (host %s)",
                    datetime.datetime.fromtimestamp(se_clock).strftime("%Y-%m-%d %H:%M:%S"),
                    datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                )

        def _accept(parsed: dict[str, Any]) -> None:
            """Merge one parsed dict into collected/all_sessions (shared logic)."""
            if not parsed:
                return
            incoming_ts = parsed.get(DATA_LAST_BRUSH_TIME)
            # Only update collected when the incoming data is strictly newer than
            # what we already have.  Older timestamped sessions (e.g. from *B#
            # pagination) are appended to all_sessions for stats import but must
            # not overwrite score/areas/pressure of the most-recent session in
            # collected.  Strict ">" (not ">=") ensures a later record with the SAME
            # timestamp — e.g. a misaligned duplicate from a truncated stream — cannot
            # clobber the first, correctly-parsed record.  Enrichment notifications
            # (0000, 2604) carry no timestamp (incoming_ts = None) so always update.
            if incoming_ts is None:
                pushed.update({k: v for k, v in parsed.items() if k in _SESSION_SNAPSHOT_KEYS})
                collected.update(parsed)
            elif incoming_ts > collected.get(DATA_LAST_BRUSH_TIME, 0):
                # A record without a score or zones must not keep the previous record's.
                for key in (*_SESSION_SNAPSHOT_KEYS, DATA_SESSION_LOCAL_TS):
                    collected.pop(key, None)
                collected.update({**pushed, **parsed})
            if incoming_ts and incoming_ts not in seen_ts:
                seen_ts.add(incoming_ts)
                all_sessions.append(dict(parsed))
                session_received.set()

        def _flush_stream() -> None:
            """Parse all complete records from the *B# buffer."""
            records, parse_fn, count, complete = stream.take()
            reply.active = False
            if parse_fn is None:
                parse_fn = resolve_undated_parser(records)
                log.debug("*B# undated first record: using %s", parse_fn.__name__)
            parse_kwargs = self._record_parse_kwargs(collected)
            log.debug("*B# reassembly %s: parsing %d record(s)", "complete" if complete else "cut off", len(records))
            model_id = collected.get(DATA_MODEL_ID) or (self.data.model_id if self.data else None)
            unreadable = 0
            for chunk in records:
                try:
                    parsed = parse_fn(chunk, **parse_kwargs)
                except Exception:
                    log.debug("*B# record parser failed", exc_info=True)
                    parsed = {}
                if not parsed.get(DATA_LAST_BRUSH_TIME) and not is_undated_record(
                    chunk, has_unix_records(model_id), year_optional=parse_fn is parse_y3p_stream_record
                ):
                    unreadable += 1
                    log.debug("*B# record could not be read: %s", chunk.hex())
                    self._warn_record_once(
                        chunk.hex(),
                        "a session stored on the brush could not be read and is not imported; "
                        "enable debug logging to see its data",
                    )
                _accept(parsed)
            if complete and len(records) < count:
                self._warn_record_once(
                    f"{len(records)}/{count}",
                    "the brush announced %d stored session(s), but only %d could be told apart; "
                    "enable debug logging and report the log",
                    count,
                    len(records),
                )
            # Gates 0202: a session this version cannot read must stay on the brush.
            collected[_STORED_STREAM_COMPLETE] = complete and len(records) >= count and not unreadable

        def _start_stream(data: bytes, src: str | None, parsed: dict[str, Any]) -> None:
            """Handle a 0307 *B# header (payload[3:5] = record count, BE)."""
            payload = data[2:]  # strip 0307 prefix
            record_count = (payload[3] << 8) | payload[4]
            # Sessions the brush still holds (it only clears them on 0202).
            collected[DATA_STORED_SESSIONS] = record_count
            model_id = collected.get(DATA_MODEL_ID) or (self.data.model_id if self.data else None)
            hw = collected.get(DATA_HW_REVISION) or (self.data.hw_revision if self.data else None)
            if has_length_prefixed_records(model_id, hw):
                if record_count == 0:
                    # Filler, or the newest session behind its length (issue #37);
                    # the parser drops filler because it has no plausible date.
                    if payload[5] == 0:
                        _accept(parsed)
                    return
                stream.start_length_prefixed(payload[5:], record_count, src)
                log.debug("*B# header: count=%d, expected=%d bytes, length-prefixed", record_count, stream.expected)
                if stream.is_complete():
                    _flush_stream()
                return
            if record_count == 0:
                # Count 0 comes with the 13-byte last-session record or 0xFF
                # filler, which parse_notification already handled.
                _accept(parsed)
                return
            inline = payload[5:]  # bytes already in this packet (from record byte 0)
            parse_fn, parser_name = select_t1_parser(model_id, inline)
            stream.start(
                inline,
                record_count,
                src,
                allows_short_records(model_id),
                parse_fn,
                record_size=record_size_for_model(model_id),
            )
            log.debug(
                "*B# header: count=%d, expected=%d bytes, inline=%d bytes, parser=%s",
                record_count,
                stream.expected,
                len(inline),
                parser_name,
            )
            if stream.is_complete():
                _flush_stream()

        def _stream_progress() -> None:
            """Tell _wait_for_sessions how far the 0307 reply is."""
            reply.active = stream.in_progress
            if reply.active:
                with contextlib.suppress(RuntimeError):  # no running loop in synchronous tests
                    reply.last_packet = asyncio.get_running_loop().time()
            else:
                reply.done.set()

        def _reply_complete() -> None:
            if reply_received is not None:
                reply_received.set()

        def handler(_sender: Any, raw: bytearray) -> None:
            data = bytes(raw)
            src = _sender_uuid(_sender)
            log.debug("notification raw: %s", data.hex())

            # --- Continuation packet for active *B# reassembly ---
            # While reassembly is active, every packet from the stream's
            # characteristic is treated as continuation data regardless of its
            # first two bytes: continuation chunks contain raw record bytes that
            # can coincidentally match any known prefix.  Packets from another
            # characteristic (e.g. a late 0302 reply on fbb86) are not part of
            # the stream (issue #172).
            if stream.owns(src) and is_t1_header(data):
                log.debug(
                    "*B# new header during reassembly (%d/%d bytes) – restarting", len(stream.buf), stream.expected
                )
                stream.abort()
            if stream.owns(src):
                stream.extend(data)
                log.debug("*B# continuation: +%d bytes (%d/%d)", len(data), len(stream.buf), stream.expected)
                if stream.is_complete():
                    _flush_stream()
                    _reply_complete()
                _stream_progress()
                return
            if stream.is_late(src) and not is_t1_header(data):
                log.debug("*B# packet after the partial flush ignored")
                return

            # --- '#'-framed 0302 settings reply (issue #154) ---
            was_framing = settings.in_progress
            consumed, frame = settings.feed(data)
            if consumed:
                if not was_framing:
                    log.debug("0302 '#' frame: expecting %d data bytes", settings.expected)
                if frame is not None:
                    _accept_settings(frame)
                    _reply_complete()
                return

            # --- Normal notification dispatch ---
            parsed = parse_notification(data)
            log.debug("notification parsed: %s", parsed)

            # --- *B# multi-packet header (0307 + *B# magic + count) ---
            # For count > 0 parse_notification returned {} (deferred): the
            # reassembly handles the data.
            if is_t1_header(data):
                _start_stream(data, src, parsed)
                _stream_progress()
                if not stream.in_progress:
                    _reply_complete()
                return
            _accept(parsed)
            _reply_complete()

        def flush_pending() -> None:
            """Flush the records buffered so far that are certainly complete.

            Called after the BLE session-wait timeout to recover records that
            arrived before the connection is torn down but before the full
            expected byte count was reached (e.g. slow ESPHome BLE proxy).
            """
            if settings.in_progress:
                log.debug("0302 partial flush: %d/%d bytes", len(settings.buf), settings.expected)
                _accept_settings(settings.take())
            if stream.in_progress and stream.buf:
                log.debug("*B# partial flush: %d/%d bytes", len(stream.buf), stream.expected)
                _flush_stream()

        return handler, flush_pending

    def _record_parse_kwargs(self, collected: dict[str, Any]) -> dict[str, Any]:
        """Per-device options for the *B# record parsers."""
        model = collected.get(DATA_MODEL_ID) or (self.data.model_id if self.data else None) or ""
        # Devices the app identifies by an "HH" hardware revision (issue #154).
        hw = collected.get(DATA_HW_REVISION) or (self.data.hw_revision if self.data else None)
        threshold, raw_seconds = coverage_rule(model, hw)
        return {
            "coverage_norm_threshold": threshold,
            "raw_area_seconds": raw_seconds,
            "include_gesture_power": not has_length_prefixed_records(model, hw) and has_gesture_power(hw),
        }

    def _warn_record_once(self, key: str, message: str, *args: Any) -> None:
        """The brush sends its whole store on every poll, so report each record only once."""
        if key not in self._warned_records:
            self._warned_records.add(key)
            self._log.warning(message, *args)

    async def _run_ble_queries(
        self,
        client: BleakClient,
        collected: dict[str, Any],
        all_sessions: list[dict[str, Any]],
        session_received: asyncio.Event,
        handler: Callable[[Any, bytearray], None],
        flush_pending: Callable[[], None],
        reply_received: asyncio.Event | None = None,
    ) -> None:
        """Execute the full GATT operation sequence for one poll.

        Mirrors the Java SDK order (C3335a / C3340b1):
          1. Time calibration  (0201 datetime / 020E timestamp, see _calibrate_time)
          2. DIS read / cache
          3. Subscribe to notification characteristics
          3b. Subscribe to 0x2A19 battery notifications (captures push before step 8)
          4. Status + running-data query commands
          5. READ fallback for devices without CCCD (e.g. OCLEANA1)
          6. Session pagination (0309)
          7. Enrichment wait if sessions were received
          8. Battery read (skipped if notification already delivered the value)
        """
        # Diagnostic (issue #155): read the clock before calibrating it, so the log
        # shows whether the brush kept the time set by the previous poll.
        clock_probe = needs_clock_probe(self._last_raw.get(DATA_MODEL_ID))
        if clock_probe:
            # Clock-probe models are always explicitly mapped, so the model/protocol
            # is already known here and calibration uses the right command.
            subscribed = await self._subscribe_notifications(client, handler)
            await self._probe_device_clock(client, reply_received)
            await self._calibrate_time(client)
            await self._read_device_info_service(client, collected)
        else:
            # Read the model BEFORE calibrating so the protocol is known and we never
            # send a Type-0 clock command (020E) to a Type-1 brush on the first poll
            # (HACS review #15726).  Skip calibration entirely while the model is
            # still unknown.
            await self._read_device_info_service(client, collected)
            if collected.get(DATA_MODEL_ID) or self._last_raw.get(DATA_MODEL_ID):
                await self._calibrate_time(client)
            else:
                self._log.debug("model still unknown – skipping time calibration this poll")
            subscribed = await self._subscribe_notifications(client, handler)
        await self._subscribe_battery_notifications(client, collected)

        # Determine if notification subscriptions for data characteristics failed.
        # When none of the protocol's notify chars could be subscribed (persistent
        # "Notify acquired" on BlueZ), shorten the notification wait and use a
        # polling loop instead — the device still processes commands sent via fbb85/fbb89
        # and updates the characteristic values even without active subscriptions.
        notify_chars_ok = any(c in subscribed for c in self._protocol.notify_chars)
        self._last_subscribe_ok = notify_chars_ok
        if notify_chars_ok:
            await self._send_query_commands(client, session_received, reply_received=reply_received)
        else:
            self._log.debug("no data characteristics subscribed – using shortened wait + polling fallback")
            await self._send_query_commands(client, session_received, notify_wait=BLE_NOTIFICATION_WAIT_NO_SUB)

        # If the session-wait timed out while a *B# stream was mid-flight (e.g.
        # slow ESPHome proxy), flush whatever complete records arrived so far.
        flush_pending()
        # Fallback for devices (e.g. OCLEANA1) where READ_NOTIFY_CHAR_UUID has no
        # CCCD and cannot be subscribed; poll the characteristic directly instead.
        if READ_NOTIFY_CHAR_UUID not in subscribed:
            await self._read_response_char_fallback(client, handler)
        # Polling fallback for TYPE1 devices where RECEIVE_BRUSH_UUID subscription
        # failed (e.g. BlueZ "Notify acquired" that persists even after CCCD clear).
        # Poll fbb90 in a loop to catch the response the device writes after
        # processing the 0307 command.
        if RECEIVE_BRUSH_UUID in self._protocol.notify_chars and RECEIVE_BRUSH_UUID not in subscribed:
            await self._poll_receive_brush_fallback(client, handler, session_received)
        await self._paginate_sessions(client, all_sessions, session_received)
        # Allow the device extra time to push enrichment notifications
        # (0000 score, 2604 zone pressures) that arrive unsolicited after
        # the session response.  Wait when ANY session data was received –
        # including inline-mode 0307 responses that update *collected* but
        # may not add new entries to all_sessions (e.g. repeat polls with
        # the same timestamp on OCLEANV1a / OCLEANX20).  (issues #37, #81)
        has_session_data = bool(all_sessions) or DATA_LAST_BRUSH_TIME in collected
        if has_session_data:
            await asyncio.sleep(BLE_ENRICHMENT_WAIT)

            model_id = str(collected.get(DATA_MODEL_ID) or self._last_raw.get(DATA_MODEL_ID) or "")
            new_ts = int(collected.get(DATA_LAST_BRUSH_TIME, 0) or 0)
            prev_ts = int(self._last_raw.get(DATA_LAST_BRUSH_TIME, 0) or 0)
            has_core_inline_only = (
                model_id == "OCLEANV1a"
                and new_ts > prev_ts
                and DATA_LAST_BRUSH_PNUM in collected
                and (DATA_LAST_BRUSH_DURATION in collected or DATA_LAST_BRUSH_DURATION_SCHEDULED in collected)
                and not any(key in collected for key in _ENRICHMENT_KEYS)
            )

            if has_core_inline_only:
                self._log.debug(
                    "OCLEANV1a new inline-only session detected after enrichment wait; "
                    "retrying receive-brush probe for possible follow-up packets"
                )
                if RECEIVE_BRUSH_UUID in self._protocol.notify_chars:
                    session_received.clear()
                    with contextlib.suppress(Exception):
                        await self._poll_receive_brush_fallback(client, handler, session_received)
                await asyncio.sleep(BLE_ENRICHMENT_WAIT)

                seen = [key for key in _ENRICHMENT_KEYS if key in collected]
                self._log.debug(
                    "OCLEANV1a enrichment retry complete; enrichment keys present: %s",
                    seen or ["none"],
                )

        await self._read_battery_and_unsubscribe(client, collected)

    def _finalize_sessions(
        self,
        collected: dict[str, Any],
        all_sessions: list[dict[str, Any]],
    ) -> None:
        """Merge enrichment fields into the newest session and log session summary.

        Enrichment notifications (0000 → score, 2604 → areas/pressure) carry no
        timestamp so they land in *collected* but are not captured in all_sessions.
        We merge them into the newest session so stats import receives complete data.
        """
        if all_sessions:
            latest = max(all_sessions, key=lambda s: s.get(DATA_LAST_BRUSH_TIME, 0))
            enriched = {k: collected[k] for k in _ENRICHMENT_KEYS if k in collected and k not in latest}
            if enriched:
                latest.update(enriched)
                self._log.debug("session snapshot enriched: %s", list(enriched.keys()))

        self._log.debug(
            "fetched %d session(s) total from device (last_known_ts=%d)",
            len(all_sessions),
            self._last_session_ts,
        )
        for i, s in enumerate(all_sessions):
            ts = s.get(DATA_LAST_BRUSH_TIME, 0)
            status = "NEW" if ts > self._last_session_ts else "known"
            self._log.debug(
                " session[%d]: ts=%d (%s)  %s",
                i,
                ts,
                datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "n/a",
                status,
            )

    async def _read_device_info_service(self, client: BleakClient, collected: dict[str, Any]) -> None:
        """Read BLE Device Information Service (0x180A) characteristics.

        Populates model_id, hw_revision, and sw_version in collected.
        Also updates the HA device registry so the info panel shows the
        firmware version without needing a dedicated sensor.
        """
        # Firmware/model info rarely changes (only after a firmware update).
        # Re-read from the device at most once every 24 h; use the cached values
        # from _last_raw for all other polls to keep the BLE session short.
        dis_keys = (DATA_MODEL_ID, DATA_HW_REVISION, DATA_SW_VERSION)
        age = time.time() - self._dis_last_read_ts
        cached_model = self._last_raw.get(DATA_MODEL_ID)
        # Only honour the 24 h cache once we have actually identified the device
        # (a cached model_id).  A flaky GATT table can let HW/SW read while the
        # MODEL characteristic fails (issue #102, OCLEANY3S "Invalid handle");
        # without this guard the protocol would stay UNKNOWN for 24 h.
        if self._dis_last_read_ts > 0 and age < _DIS_REFRESH_INTERVAL and cached_model:
            for key in dis_keys:
                cached = self._last_raw.get(key)
                if cached:
                    collected[key] = cached
            self._log.debug(
                "DIS skipped (cached, %.0f h until refresh: model=%s sw=%s)",
                (_DIS_REFRESH_INTERVAL - age) / 3600,
                cached_model,
                self._last_raw.get(DATA_SW_VERSION),
            )
            return

        dis_chars = {
            DATA_MODEL_ID: DIS_MODEL_UUID,
            DATA_HW_REVISION: DIS_HW_REV_UUID,
            DATA_SW_VERSION: DIS_SW_REV_UUID,
        }
        got_fresh_model = False
        hw_settled = True
        for key, uuid in dis_chars.items():
            try:
                raw = await client.read_gatt_char(uuid)
                collected[key] = _decode_dis_value(bytes(raw))
                self._log.debug("DIS %s: %s", key, collected[key])
                if key == DATA_MODEL_ID and collected[key]:
                    got_fresh_model = True
            except Exception as err:  # noqa: BLE001
                self._log.debug("DIS read skipped for %s: %s", uuid[-8:], err)
                # Fall back to cached value so a transient BLE error (e.g.
                # "Insufficient authorization") does not reset the protocol
                # profile to UNKNOWN and break the rest of the poll.
                cached = self._last_raw.get(key)
                if cached:
                    collected[key] = cached
                elif key == DATA_HW_REVISION and not _is_char_not_found(err):
                    hw_settled = False

        # Only advance the refresh timestamp once we freshly read the MODEL ID –
        # the field that selects the protocol profile.  Advancing on a partial
        # read (HW/SW only) would lock the protocol to UNKNOWN for 24 h when the
        # MODEL characteristic is flaky (issue #102); leaving the timer unchanged
        # makes the next poll retry the read.  The same goes for a failed read of the
        # HW revision (unless the brush has none): it selects the record format.
        if got_fresh_model and hw_settled:
            self._dis_last_read_ts = time.time()

        # Update protocol profile based on the freshly read model ID.
        model_id = collected.get(DATA_MODEL_ID)
        self._dis_model_id = model_id or None
        new_protocol = protocol_for_model(model_id)
        if new_protocol is not self._protocol:
            self._log.debug(
                "protocol updated: %s → %s (model=%s)",
                self._protocol.name,
                new_protocol.name,
                model_id,
            )
            self._protocol = new_protocol
        if model_id and not is_known_model(model_id):
            self._log.warning(
                "unrecognised model ID '%s' on %s – using the TYPE1 fallback protocol. "
                "Basic polling (battery, last brush time, and usually session details) "
                "should work, but model-specific features (e.g. brush-scheme selection) "
                "are disabled and some details may be missing. "
                "Please open an issue at https://github.com/deniskie/ha-oclean-integration "
                "with this model ID so explicit support can be added.",
                model_id,
                self._mac,
            )

        # Mirror model/firmware into the HA device registry so the device
        # info panel shows the values without requiring a dedicated sensor.
        sw_version = collected.get(DATA_SW_VERSION)
        hw_revision = collected.get(DATA_HW_REVISION)
        model_id = collected.get(DATA_MODEL_ID)
        if sw_version or model_id:
            try:
                device_registry = dr.async_get(self.hass)
                device_entry = self._lookup_device_entry(device_registry)
                if device_entry:
                    device_registry.async_update_device(
                        device_entry.id,
                        sw_version=sw_version,
                        hw_version=format_hw_revision(hw_revision),
                        model=model_id,
                    )
                    self._log.debug(
                        "device registry updated: model=%s sw=%s hw=%s",
                        model_id,
                        sw_version,
                        hw_revision,
                    )
            except Exception as err:  # noqa: BLE001
                self._log.debug("device registry update skipped: %s", err)

    def _drop_future_sessions(
        self, all_sessions: list[dict[str, Any]], collected: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Remove sessions with an implausible future timestamp (issue #172).

        When the polled snapshot in *collected* came from such a session, it is
        rebuilt from the newest plausible session. Enrichment values (score/areas/
        pressure) that differ from the bogus record's own values came from a
        timestamp-less push (0000/2604) and are kept, so _finalize_sessions can
        still attach them to the real latest session.
        """
        kept: list[dict[str, Any]] = []
        dropped: list[dict[str, Any]] = []
        for session in all_sessions:
            ts = session.get(DATA_LAST_BRUSH_TIME)
            if _is_plausible_session_ts(ts):
                kept.append(session)
            else:
                dropped.append(session)
                self._log.warning("dropped session with implausible future ts=%s", ts)

        if dropped:
            collected[_STORED_STREAM_COMPLETE] = False  # not imported, so 0202 must not delete it

        if not _is_plausible_session_ts(collected.get(DATA_LAST_BRUSH_TIME)):
            self._log.warning(
                "ignoring polled session snapshot with implausible future ts=%s",
                collected.get(DATA_LAST_BRUSH_TIME),
            )
            bogus = max(dropped, key=lambda s: s.get(DATA_LAST_BRUSH_TIME, 0)) if dropped else {}
            pushed = {
                k: collected[k]
                for k in _ENRICHMENT_KEYS
                if k in collected and (k not in bogus or collected[k] != bogus[k])
            }
            for key in _SESSION_SNAPSHOT_KEYS:
                collected.pop(key, None)
            if kept:
                latest = max(kept, key=lambda s: s.get(DATA_LAST_BRUSH_TIME, 0))
                collected.update({k: latest[k] for k in _SESSION_SNAPSHOT_KEYS if k in latest})
            collected.update(pushed)
        return kept

    def _fire_session_events(self, sessions: list[dict[str, Any]], count_threshold: int) -> None:
        """Fire EVENT_BRUSH_SESSION once per new session, oldest first."""
        newest = max((int(s.get(DATA_LAST_BRUSH_TIME) or 0) for s in sessions), default=0)
        if self._last_event_ts is None:
            # Fresh install: start after what the brush already stores, and not
            # before now, so a later poll that reads the history does not replay it.
            self._last_event_ts = max(newest, count_threshold, int(time.time()))
            self._log.debug("session events: cursor initialised to %d", self._last_event_ts)
            return
        threshold = max(self._last_event_ts, count_threshold)
        # One event per timestamp; keep the most complete record if one repeats.
        by_ts: dict[int, dict[str, Any]] = {}
        for s in sessions:
            ts = int(s.get(DATA_LAST_BRUSH_TIME) or 0)
            if ts > threshold and len(s) >= len(by_ts.get(ts, {})):
                by_ts[ts] = s
        if not by_ts:
            return
        new = [by_ts[ts] for ts in sorted(by_ts)]
        device_id = None
        with contextlib.suppress(Exception):
            entry = self._lookup_device_entry(dr.async_get(self.hass))
            device_id = entry.id if entry else None
        for s in new:
            ts = int(s[DATA_LAST_BRUSH_TIME])
            self.hass.bus.async_fire(
                EVENT_BRUSH_SESSION,
                {
                    "device_id": device_id,
                    "mac": self._mac,
                    "device_name": self._device_name,
                    "timestamp": datetime.datetime.fromtimestamp(ts).astimezone().isoformat(),
                    "unix_ts": ts,
                    "duration": s.get(DATA_LAST_BRUSH_DURATION),
                    "duration_scheduled": s.get(DATA_LAST_BRUSH_DURATION_SCHEDULED),
                    "score": s.get(DATA_LAST_BRUSH_SCORE),
                    "coverage": s.get(DATA_LAST_BRUSH_COVERAGE),
                    "pnum": s.get(DATA_LAST_BRUSH_PNUM),
                },
            )
        self._last_event_ts = int(new[-1][DATA_LAST_BRUSH_TIME])
        self._log.debug("session events: fired %d, cursor now %d", len(new), self._last_event_ts)

    def _lookup_device_entry(self, device_registry: Any) -> Any:
        """Return this device's registry entry.

        HA 2026.9 deprecated ``async_get_device(identifiers=...)`` because
        identifiers are only unique per config entry (issue #170); the
        replacement takes the identifier plus the config entry id.  Older cores
        lack it, so fall back to the old lookup there.
        """
        identifier = (DOMAIN, self._mac)
        entry = getattr(self, "config_entry", None)
        by_identifier = getattr(device_registry, "async_get_device_by_identifier", None)
        if entry is not None and callable(by_identifier):
            return by_identifier(identifier, entry.entry_id)
        return device_registry.async_get_device(identifiers={identifier})

    async def _probe_device_clock(self, client: BleakClient, reply_received: asyncio.Event | None) -> None:
        """Send 0302 before 0201 and wait for the reply (issue #155, diagnostic).

        The parser logs the device clock from the reply ("0302 device clock").
        Compared with the host time logged here, it shows whether the brush kept
        the time from the previous poll's calibration.
        """
        self._log.debug(
            "clock probe (#155): reading device clock before calibration, host time %s",
            datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
        )
        if reply_received is not None:
            reply_received.clear()
        try:
            await asyncio.wait_for(
                client.write_gatt_char(WRITE_CHAR_UUID, CMD_QUERY_DEVICE_SETTINGS, response=True),
                timeout=BLE_WRITE_TIMEOUT,
            )
        except Exception as err:  # noqa: BLE001
            self._log.debug("clock probe: 0302 not sent: %s (%s)", err, type(err).__name__)
            return
        if reply_received is not None:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(reply_received.wait(), timeout=BLE_COMMAND_REPLY_WAIT)
        # The reply spans two packets; give the second one time to arrive.
        await asyncio.sleep(BLE_COMMAND_REPLY_WAIT)
        self._log.debug("clock probe done, calibrating now")

    def _se_calibration_cmd(self, force: bool) -> tuple[str, bytes] | None:
        """``(method, command)`` to calibrate the Oclean SE, or None to skip calibrating.

        TYPE1's ``0201`` + datetime resets the SE clock to its factory default
        (device logs), so the SE gets a Unix timestamp. Which command takes it is
        found at run time (``_check_se_clock``): SE_CLOCK_METHODS in order.
        *force* (Sync Time button) uses the method in use as well, and the first
        method when every method failed ("none"), so the button always sends one.
        """
        method = SE_CLOCK_METHODS[self._se_clock_method_idx]
        if force and method == "none":
            method = SE_CLOCK_METHODS[0]
        timestamp = int(time.time())
        if method == "020e_unix":
            prefix = CMD_CALIBRATE_TIME_PREFIX
        elif method == "0201_unix":
            prefix = CMD_CALIBRATE_TIME_T1_PREFIX
        else:
            self._log.debug("SE time calibration skipped (no method sets the brush clock)")
            return None
        self._log.debug("SE time calibration (%s, ts=%d)", method, timestamp)
        return method, prefix + struct.pack(">I", timestamp)

    def _check_se_clock(self, collected: dict[str, Any]) -> None:
        """Compare the SE clock from 0302 with HA's time; switch method if it is off.

        The 0302 reply comes ~0.5 s after the calibration, so a working method
        reads back HA's time. A clock still at the factory default means the
        command did not set it: try the next one on the next poll. Once a method
        has worked it is kept (a later bad reading is only logged).

        A method is judged only when its write succeeded in this poll: a failed
        write, or a poll that calibrated before the model was known, says nothing
        about the method.
        """
        if not is_se_model(collected.get(DATA_MODEL_ID) or self._last_raw.get(DATA_MODEL_ID)):
            return
        se_clock = collected.pop(DATA_SE_CLOCK, None)
        if se_clock is None:
            return
        offset = int(se_clock - time.time())
        method = SE_CLOCK_METHODS[self._se_clock_method_idx]
        if method not in ("none", self._se_calibration_sent):
            self._log.debug(
                "SE brush clock offset %+d s not judged: %s was not sent in this poll (sent: %s)",
                offset,
                method,
                self._se_calibration_sent,
            )
            return
        if abs(offset) <= SE_CLOCK_TOLERANCE_S:
            if not self._se_clock_ok:
                self._log.info("SE brush clock set correctly with %s (offset %+d s)", method, offset)
            self._se_clock_ok = True
            return
        if self._se_clock_ok or method == "none":
            self._log.warning(
                "SE brush clock is off by %+d s (method %s). Sessions brushed now get a wrong date; "
                "press Sync Time or set the clock with the Oclean app.",
                offset,
                method,
            )
            return
        self._se_clock_method_idx = min(self._se_clock_method_idx + 1, len(SE_CLOCK_METHODS) - 1)
        self._log.warning(
            "SE brush clock is off by %+d s after calibration with %s – trying %s on the next poll",
            offset,
            method,
            SE_CLOCK_METHODS[self._se_clock_method_idx],
        )

    async def _calibrate_time(self, client: BleakClient, force: bool = False) -> None:
        """Send time-calibration command appropriate for the active protocol.

        Type-0 / Unknown:  020E + 4-byte big-endian Unix timestamp  (mo5289B, C3335a.java)
        Type-1:            0201 + 8-byte datetime payload            (mo5292L, C3352g.java)

        The Type-1 payload encodes [year-2000, month, day, hour, min, sec, weekday, tzIndex]
        as plain decimal byte values, where weekday is 0=Sunday..6=Saturday and tzIndex is
        a 1-based index into the Oclean GMT offset table (GMT-12 … GMT+13, 33 entries).

        Oclean SE: Unix timestamp, see _se_calibration_cmd. The model comes from
        this poll's DIS read when _last_raw has none yet (first poll), so a new SE
        never gets the TYPE1 ``0201`` + datetime that resets its clock.
        """
        if is_se_model(self._last_raw.get(DATA_MODEL_ID) or self._dis_model_id):
            se = self._se_calibration_cmd(force)
            if se is not None:
                method, se_cmd = se
                if await self._write_calibration(client, se_cmd) and not force:
                    self._se_calibration_sent = method
            return
        if self._protocol.uses_t1_calibration:
            now = datetime.datetime.now().astimezone()
            utc_offset = now.utcoffset()
            offset_min = int(utc_offset.total_seconds() / 60) if utc_offset is not None else 0
            tz_idx = oclean_tz_index(offset_min)
            weekday = (now.weekday() + 1) % 7  # Python Mon=0..Sun=6 → Oclean Sun=0..Sat=6
            payload = bytes(
                [
                    now.year - 2000,
                    now.month,
                    now.day,
                    now.hour,
                    now.minute,
                    now.second,
                    weekday,
                    tz_idx,
                ]
            )
            cal_cmd = CMD_CALIBRATE_TIME_T1_PREFIX + payload
            self._log.debug(
                "time calibration sent (Type-1): %04d-%02d-%02d %02d:%02d:%02d wday=%d tz_idx=%d",
                now.year,
                now.month,
                now.day,
                now.hour,
                now.minute,
                now.second,
                weekday,
                tz_idx,
            )
        else:
            cal_cmd = self._timestamp_calibration_cmd()
        await self._write_calibration(client, cal_cmd)

        # OCLEANY3PB: the app follows 0201 with setBindingSuccess (0213 02) on every
        # connection (APK g/g.java); sessions otherwise keep month=0 (issue #155).
        model_id = self._last_raw.get(DATA_MODEL_ID)
        if self._protocol.uses_t1_calibration and needs_binding_confirmation(model_id):
            self._log.debug("binding confirmation 0213 02 sent for %s", model_id)
            await self._write_calibration(client, CMD_SET_BINDING_SUCCESS)

    def _timestamp_calibration_cmd(self) -> bytes:
        """Return 020E + 4-byte big-endian Unix timestamp (mo5289B / m25m)."""
        timestamp = int(time.time())
        self._log.debug("time calibration sent (ts=%d)", timestamp)
        return CMD_CALIBRATE_TIME_PREFIX + struct.pack(">I", timestamp)

    async def _write_calibration(self, client: BleakClient, cal_cmd: bytes) -> bool:
        """Write a calibration command; return False (and log) when the write failed."""
        try:
            await client.write_gatt_char(self._protocol.write_char, cal_cmd, response=True)
        except Exception as err:  # noqa: BLE001
            self._log.warning("time calibration failed: %s (%s)", err, type(err).__name__)
            return False
        return True

    async def _subscribe_notifications(
        self, client: BleakClient, handler: Callable[[Any, bytearray], None]
    ) -> frozenset[str]:
        """Subscribe to notification characteristics for the active device protocol.

        Returns the set of UUIDs successfully subscribed.  Callers use this to
        detect devices (e.g. OCLEANA1) that don't support CCCD-based notifications
        on READ_NOTIFY_CHAR_UUID and must be polled via direct READ instead.

        Strategy for stale CCCD state ("Notify acquired" / TimeoutError):
          1. Proactively clear all CCCDs before the first subscribe attempt.
          2. On failure: stop_notify + CCCD clear + retry.
          3. On persistent failure: log actionable warning for the user.
        """
        # --- Proactive CCCD clear ---
        # Some firmware (e.g. OCLEANY3 FW 1.0.0.23) retains stale CCCD state
        # in device NVRAM across connections.  Pre-clearing before the first
        # start_notify avoids the "Notify acquired" error in many cases.
        for char_uuid in self._protocol.notify_chars:
            await _clear_cccd(client, char_uuid)

        subscribed: set[str] = set()
        for char_uuid in self._protocol.notify_chars:
            try:
                await asyncio.wait_for(
                    client.start_notify(char_uuid, handler),
                    timeout=BLE_SUBSCRIBE_FIRST_TIMEOUT,
                )
                subscribed.add(char_uuid)
                self._log.debug("subscribed to %s", char_uuid)
            except Exception as err:  # noqa: BLE001
                is_timeout = isinstance(err, asyncio.TimeoutError)
                is_stale = "Notify acquired" in str(err)
                if is_timeout or is_stale:
                    # Both TimeoutError and "Notify acquired" indicate a stale CCCD
                    # state on the device.  Release the local handler, clear the CCCD
                    # descriptor (write 0x0000) to force the device to accept a fresh
                    # subscription, then retry with a longer timeout.
                    if is_timeout:
                        self._log.debug(
                            "subscribe timeout on %s – clearing CCCD and retrying",
                            char_uuid,
                        )
                    else:
                        self._log.debug(
                            "Notify acquired on %s – releasing stale subscription and retrying",
                            char_uuid,
                        )
                    with contextlib.suppress(Exception):
                        await client.stop_notify(char_uuid)
                    await _clear_cccd(client, char_uuid)
                    await asyncio.sleep(0.3)
                    try:
                        await asyncio.wait_for(
                            client.start_notify(char_uuid, handler),
                            timeout=BLE_SUBSCRIBE_RETRY_TIMEOUT,
                        )
                        subscribed.add(char_uuid)
                        self._log.debug("subscribed to %s (after CCCD clear)", char_uuid)
                    except Exception as retry_err:  # noqa: BLE001
                        self._log.warning(
                            "could not subscribe to %s after CCCD clear: %s"
                            " – persistent stale BLE state detected."
                            " Try: (1) close the Oclean app on your phone,"
                            " (2) run 'systemctl restart bluetooth' on the host,"
                            " (3) if the problem persists, factory-reset the toothbrush"
                            " to clear its internal bond state",
                            char_uuid,
                            retry_err,
                        )
                else:
                    is_no_cccd = "does not have a characteristic client config descriptor" in str(err)
                    if is_no_cccd:
                        self._log.debug("no CCCD on %s – trying no-CCCD subscribe path", char_uuid)
                        if await _try_subscribe_no_cccd(
                            client,
                            char_uuid,
                            handler,
                            self._log,
                        ):
                            subscribed.add(char_uuid)
                    else:
                        self._log.debug(
                            "could not subscribe to %s: %s (%s)",
                            char_uuid,
                            err,
                            type(err).__name__,
                        )
        return frozenset(subscribed)

    async def _read_response_char_fallback(
        self, client: BleakClient, handler: Callable[[Any, bytearray], None]
    ) -> None:
        """Directly READ READ_NOTIFY_CHAR_UUID for devices without CCCD support.

        Devices like OCLEANA1 (Protocol 6) place their response data in
        READ_NOTIFY_CHAR_UUID as a readable value rather than pushing it via
        BLE notifications.  When subscription fails (no CCCD descriptor), we
        poll the characteristic multiple times and feed any non-empty result
        through the same notification_handler as if it had arrived as a notify
        event.  Multiple reads catch responses to different commands (e.g.
        0303 status + battery) that the device may write sequentially.
        """
        last_hex = ""
        for attempt in range(3):
            await asyncio.sleep(BLE_READ_FALLBACK_DELAY)
            try:
                raw = await client.read_gatt_char(READ_NOTIFY_CHAR_UUID)
                data = bytes(raw)
                current_hex = data.hex()
                self._log.debug("READ fallback attempt %d: %s", attempt + 1, current_hex)
                if len(data) > 2 and current_hex != last_hex:
                    handler(READ_NOTIFY_CHAR_UUID, bytearray(data))
                    last_hex = current_hex
                elif current_hex == last_hex:
                    self._log.debug("READ fallback: same data as previous read, stopping")
                    break
            except Exception as err:  # noqa: BLE001
                self._log.debug("READ fallback attempt %d failed: %s (%s)", attempt + 1, err, type(err).__name__)
                break

    async def _poll_receive_brush_fallback(
        self,
        client: BleakClient,
        handler: Callable[[Any, bytearray], None],
        session_received: asyncio.Event,
    ) -> None:
        """Poll RECEIVE_BRUSH_UUID in a loop when notification subscription failed.

        On TYPE1 devices (Oclean X / X Pro) the device pushes session data as
        BLE notifications on RECEIVE_BRUSH_UUID (fbb90).  When BlueZ reports
        "Notify acquired" persistently (e.g. stale bond state that survives
        reboots), notifications never arrive.

        This fallback reads fbb90 repeatedly after the query commands have been
        sent.  The device firmware updates the characteristic value when it has
        data — polling catches it even without an active notification subscription.
        Reading also covers fbb86 (READ_NOTIFY_CHAR_UUID) on each iteration since
        some devices place status responses there.

        Stops early if the notification handler signals a session was received
        (e.g. via a successful READ that the handler parsed).
        """
        seen_hex: set[str] = set()
        for attempt in range(BLE_POLL_FALLBACK_ATTEMPTS):
            if session_received.is_set():
                self._log.debug("poll fallback: session received, stopping early")
                break
            await asyncio.sleep(BLE_POLL_FALLBACK_INTERVAL)
            # Poll fbb90
            try:
                raw = await client.read_gatt_char(RECEIVE_BRUSH_UUID)
                data = bytes(raw)
                hex_str = data.hex()
                if len(data) > 2 and hex_str not in seen_hex:
                    seen_hex.add(hex_str)
                    self._log.debug(
                        "poll fallback fbb90 [%d/%d]: %s",
                        attempt + 1,
                        BLE_POLL_FALLBACK_ATTEMPTS,
                        hex_str,
                    )
                    handler(RECEIVE_BRUSH_UUID, bytearray(data))
                elif len(data) <= 2:
                    self._log.debug(
                        "poll fallback fbb90 [%d/%d]: too short (%d B)",
                        attempt + 1,
                        BLE_POLL_FALLBACK_ATTEMPTS,
                        len(data),
                    )
            except Exception as err:  # noqa: BLE001
                self._log.debug(
                    "poll fallback fbb90 [%d/%d] failed: %s (%s)",
                    attempt + 1,
                    BLE_POLL_FALLBACK_ATTEMPTS,
                    err,
                    type(err).__name__,
                )
            # Also poll fbb86 — some devices place status/settings responses there
            try:
                raw86 = await client.read_gatt_char(READ_NOTIFY_CHAR_UUID)
                data86 = bytes(raw86)
                hex86 = data86.hex()
                if len(data86) > 2 and hex86 not in seen_hex:
                    seen_hex.add(hex86)
                    self._log.debug(
                        "poll fallback fbb86 [%d/%d]: %s",
                        attempt + 1,
                        BLE_POLL_FALLBACK_ATTEMPTS,
                        hex86,
                    )
                    handler(READ_NOTIFY_CHAR_UUID, bytearray(data86))
            except Exception:  # noqa: BLE001
                pass  # fbb86 READ failures are expected on some devices

    async def _send_query_commands(
        self,
        client: BleakClient,
        session_received: asyncio.Event,
        notify_wait: float | None = None,
        reply_received: asyncio.Event | None = None,
    ) -> None:
        """Send query commands for the active device protocol; wait for first session.

        Commands are defined by the protocol profile so only appropriate commands
        are sent for the connected device.  Failures are logged at DEBUG level
        since unexpected commands are simply ignored by the firmware.

        *notify_wait* overrides the default notification timeout (used when
        subscriptions failed and a polling fallback will follow).

        With *reply_received* (set by the notification handler) each command
        except the last waits up to BLE_COMMAND_REPLY_WAIT for its complete
        reply (all packets of a '#' 0302 frame) before the next one is written,
        as the APK does (g/b.java).  Without the wait
        a late 0302 packet can interleave with the 0307 *B# stream (issue #172).
        """
        commands = self._protocol.query_commands
        for idx, (char_uuid, cmd) in enumerate(commands):
            if reply_received is not None:
                reply_received.clear()
            try:
                await asyncio.wait_for(
                    client.write_gatt_char(char_uuid, cmd, response=True),
                    timeout=BLE_WRITE_TIMEOUT,
                )
                self._log.debug("command 0x%s sent to ...%s", cmd.hex(), char_uuid[-8:])
            except Exception as err:  # noqa: BLE001
                self._log.debug(
                    "command 0x%s skipped: %s (%s)",
                    cmd.hex(),
                    err,
                    type(err).__name__,
                )
                if self._is_stale_gatt_cache_error(client, err):
                    self._missing_query_chars.add(char_uuid)
                continue
            if reply_received is not None and idx < len(commands) - 1:
                try:
                    await asyncio.wait_for(reply_received.wait(), timeout=BLE_COMMAND_REPLY_WAIT)
                except asyncio.TimeoutError:
                    self._log.debug(
                        "no reply to 0x%s within %.1f s, sending next command",
                        cmd.hex(),
                        BLE_COMMAND_REPLY_WAIT,
                    )

        wait = notify_wait if notify_wait is not None else float(BLE_NOTIFICATION_WAIT)
        ends_with_0307 = bool(commands) and commands[-1][1] == CMD_QUERY_RUNNING_DATA_T1
        await self._wait_for_sessions(session_received, wait, ends_with_0307)

    async def _wait_for_sessions(self, session_received: asyncio.Event, wait: float, ends_with_0307: bool) -> None:
        """Wait for the first session, or for the whole 0307 reply once it started.

        Every packet of a *B# stream starts *wait* again (APK g/b.java), within the
        poll's total timeout. With *ends_with_0307* a complete 0307 reply without a
        session ends the wait too; other profiles ask for sessions in several ways.
        """
        reply = self._session_reply
        loop = asyncio.get_running_loop()
        start = loop.time()
        limit = (start if reply.started is None else reply.started) + BLE_POLL_TOTAL_TIMEOUT - BLE_STREAM_RESERVE
        while True:
            if not reply.active and (session_received.is_set() or (ends_with_0307 and reply.done.is_set())):
                return
            remaining = min((reply.last_packet if reply.active else start) + wait, limit) - loop.time()
            if remaining <= 0:
                self._log.debug("no complete session reply within %.1f s (device may have no records)", wait)
                return
            events = [reply.done] if reply.active else [session_received]
            if ends_with_0307 and not reply.active:
                events.append(reply.done)
            waiters = [asyncio.ensure_future(e.wait()) for e in events]
            try:
                await asyncio.wait(waiters, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for waiter in waiters:
                    waiter.cancel()

    async def _paginate_sessions(
        self,
        client: BleakClient,
        all_sessions: list[dict[str, Any]],
        session_received: asyncio.Event,
    ) -> None:
        """Fetch older sessions via 0309 pagination until done or safety limit reached."""
        if not self._protocol.supports_pagination:
            self._log.debug("pagination skipped (%s protocol)", self._protocol.name)
            return

        for page in range(MAX_SESSION_PAGES - 1):
            if not all_sessions:
                break
            last_ts = all_sessions[-1].get(DATA_LAST_BRUSH_TIME, 0)
            if last_ts and last_ts <= self._last_session_ts:
                self._log.debug(
                    "pagination stopped: reached already-known session (ts=%d) at page %d",
                    last_ts,
                    page,
                )
                break

            session_received.clear()
            try:
                await asyncio.wait_for(
                    client.write_gatt_char(WRITE_CHAR_UUID, CMD_QUERY_RUNNING_DATA_NEXT, response=True),
                    timeout=BLE_WRITE_TIMEOUT,
                )
            except BaseException as err:  # noqa: BLE001  # must catch CancelledError (issue #9)
                self._log.debug("0309 write failed at page %d: %s", page, err)
                break

            try:
                await asyncio.wait_for(session_received.wait(), timeout=BLE_PAGINATION_TIMEOUT)
            except asyncio.TimeoutError:
                self._log.debug("no more sessions after page %d", page)
                break

    async def _subscribe_battery_notifications(self, client: BleakClient, collected: dict[str, Any]) -> None:
        """Subscribe to 0x2A19 battery-level notifications (APK: m5371W on all devices).

        The Oclean firmware pushes an updated battery value on 0x2A19 shortly
        after connect (confirmed via APK: C3385w0 / C3335a both call m5371W on
        BATTERY_SERVICE_UUID + BATTERY_CHARACTER_UUID).  Subscribing here – before
        the query commands – ensures any push that arrives during the poll window
        is captured in *collected*.  _read_battery_and_unsubscribe then skips the
        explicit read_gatt_char if the notification already delivered a value.
        """

        def _batt_notify(_sender: Any, raw: bytearray) -> None:
            val = parse_battery(bytes(raw))
            if val is not None:
                collected[DATA_BATTERY] = val
                self._log.debug("battery notification: %d%%", val)

        try:
            await asyncio.wait_for(
                client.start_notify(BATTERY_CHAR_UUID, _batt_notify),
                timeout=BLE_SUBSCRIBE_FIRST_TIMEOUT,
            )
            self._log.debug("subscribed to battery notifications (0x2A19)")
        except Exception as err:  # noqa: BLE001
            if "not found" in str(err).lower():
                # ESPHome BLE proxies cache the remote GATT table and may not
                # include the Battery Service (0x180F / 0x2A19) when the cache
                # is stale.  A fresh DIS read forces the proxy to redo full GATT
                # discovery, after which 0x2A19 becomes visible.
                self._log.debug("0x2A19 not found – invalidating DIS cache to force GATT re-discovery, retrying")
                self._dis_last_read_ts = 0.0
                await self._read_device_info_service(client, collected)
                try:
                    await asyncio.wait_for(
                        client.start_notify(BATTERY_CHAR_UUID, _batt_notify),
                        timeout=BLE_SUBSCRIBE_RETRY_TIMEOUT,
                    )
                    self._log.debug("subscribed to battery notifications (0x2A19) after GATT re-discovery")
                except Exception as retry_err:  # noqa: BLE001
                    self._log.debug(
                        "battery notify subscribe failed after retry: %s (%s)",
                        retry_err,
                        type(retry_err).__name__,
                    )
            else:
                self._log.debug("battery notify subscribe failed: %s (%s)", err, type(err).__name__)

    async def _read_battery_and_unsubscribe(self, client: BleakClient, collected: dict[str, Any]) -> None:
        """Read battery level via GATT, unless a notification already delivered it.

        If _subscribe_battery_notifications captured a 0x2A19 push during the poll
        window, DATA_BATTERY is already in *collected* and the explicit read is
        skipped.  The read_gatt_char fallback covers devices that support the
        characteristic but do not push notifications proactively.

        stop_notify is intentionally omitted: the BLE disconnect in _poll_device's
        finally block tears down all subscriptions automatically, saving 4 extra
        GATT round-trips (~0.4 s) per poll.
        """
        self._log.debug("poll collected so far: %s", collected)
        if DATA_BATTERY in collected:
            self._log.debug("battery already set from notification: %d%%", collected[DATA_BATTERY])
            return
        try:
            batt_raw = await client.read_gatt_char(BATTERY_CHAR_UUID)
            self._log.debug("battery raw: %s", bytes(batt_raw).hex())
            batt = parse_battery(bytes(batt_raw))
            if batt is not None:
                collected[DATA_BATTERY] = batt
        except Exception as err:  # noqa: BLE001
            self._log.warning("battery read failed: %s (%s)", err, type(err).__name__)
