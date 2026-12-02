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
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import time as _dtime
from datetime import timedelta
from typing import Any

from bleak import BleakClient, BleakError
from bleak.backends.device import BLEDevice
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .ble_utils import is_genuine_cancellation
from .commands import PROBE_COMMANDS, OcleanCommand, char_short, resolve_char
from .const import (
    AREA_COVERAGE_NORM_THRESHOLD,
    AREA_COVERAGE_Y3PD_THRESHOLD,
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
    BLE_PROBE_DRAIN,
    BLE_PROBE_POLL_BUDGET,
    BLE_PROBE_TOTAL_TIMEOUT,
    BLE_PROBE_WAIT,
    BLE_READ_FALLBACK_DELAY,
    BLE_SCHEME_ACK_WAIT,
    BLE_SUBSCRIBE_FIRST_TIMEOUT,
    BLE_SUBSCRIBE_RETRY_TIMEOUT,
    BLE_WRITE_TIMEOUT,
    BRUSH_HEAD_MAX_DAYS_MAX,
    BRUSH_HEAD_MAX_DAYS_MIN,
    BRUSH_HEAD_RESET_ACK_TIMEOUT,
    CMD_AREA_REMIND,
    CMD_BRUSH_HEAD_MAX_DAYS,
    CMD_CALIBRATE_TIME_PREFIX,
    CMD_CALIBRATE_TIME_T1_PREFIX,
    CMD_CLEAR_BRUSH_HEAD,
    CMD_OVER_PRESSURE,
    CMD_QUERY_RUNNING_DATA_NEXT,
    CMD_SET_BINDING_SUCCESS,
    CMD_SET_BRUSH_SCHEME,
    CMD_SET_BRUSH_SCHEME_CONT,
    DATA_AREA_REMIND,
    DATA_BATTERY,
    DATA_BATTERY_VOLTAGE,
    DATA_BRUSH_HEAD_MAX_DAYS,
    DATA_BRUSH_HEAD_USAGE,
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
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_POLL,
    DATA_MODEL_ID,
    DATA_OVER_PRESSURE,
    DATA_SW_VERSION,
    DIS_HW_REV_UUID,
    DIS_MODEL_UUID,
    DIS_SW_REV_UUID,
    DOMAIN,
    MAX_SESSION_PAGES,
    OCLEANY3M_SCHEMES,
    RAW_FRAME_BUFFER_SIZE,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
    RESP_DEVICE_SETTINGS,
    SCHEMES_BY_MODEL,
    STORAGE_VERSION,
    WRITE_CHAR_UUID,
)
from .models import OcleanDeviceData
from .parser import (
    T1_C3352G_RECORD_SIZE,
    is_known_frame,
    parse_a1_record,
    parse_battery,
    parse_device_settings_frame,
    parse_notification,
    parse_t1_c3352g_record,
    parse_t1_c3385w0_record,
    parse_y3p_stream_record,
    split_t1_records,
)
from .program_utils import validate_program_steps
from .protocol import (
    A1_RECORD_MODELS,
    UNKNOWN,
    DeviceProtocol,
    allows_short_records,
    format_hw_revision,
    has_device_brush_head,
    has_gesture_power,
    is_known_model,
    needs_binding_confirmation,
    protocol_for_model,
    uses_raw_area_seconds,
)
from .statistics import import_new_sessions

_LOGGER = logging.getLogger(__name__)

# Standard BLE CCCD descriptor UUID (Client Characteristic Configuration Descriptor).
# Writing 0x0000 disables notifications/indications on the device side, clearing any
# stale subscription state left over from a previous bonded or crashed connection.
_CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"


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


# Gear-byte encoding table used by m28p() for TYPE1 SetBrushScheme (0206).
# Gears 1-12 map to specific encoded values; all others (13-41) encode as 0x00.
_GEAR_ENCODE: dict[int, int] = {1: 5, 2: 6, 3: 7, 4: 8, 5: 17, 6: 18, 7: 19, 8: 20, 9: 21, 10: 22, 11: 23, 12: 24}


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


def _build_scheme_packets(pnum: int, steps: list[tuple[int, int]]) -> list[bytes]:
    """Build TYPE1 SetBrushScheme BLE packet(s) following APK AbstractC0002b.m28p() logic.

    Single packet: [0x02, 0x06, pnum, stepCount, (enc_gear, gear, dur)*N, 0x00, 0x05]

    If the payload exceeds 20 bytes (conservative threshold for ATT_MTU=23), the
    APK splits it into two GATT writes:
      Packet 1: payload[0:16] + [0x2A, 0x2B]
      Packet 2: CMD_SET_BRUSH_SCHEME_CONT (0x020B) + payload[16:]
    """
    payload = bytearray(CMD_SET_BRUSH_SCHEME) + bytearray([pnum & 0xFF, len(steps) & 0xFF])
    for gear, dur in steps:
        payload.append(_GEAR_ENCODE.get(gear, 0))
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
    DATA_BATTERY_VOLTAGE,
    DATA_BRUSH_HEAD_USAGE,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_PRESSURE,
    DATA_LAST_BRUSH_TIME,
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_PNUM,
    DATA_MODEL_ID,
    DATA_OVER_PRESSURE,
    DATA_HW_REVISION,
    DATA_SW_VERSION,
)

# Fields delivered by enrichment notifications (0000/2604) that carry no timestamp.
# These arrive AFTER the session-creating notification (5a00/0307) and must be
# merged back into the session snapshot for correct statistics import.
_ENRICHMENT_KEYS: tuple[str, ...] = (
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_AREAS,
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
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_PRESSURE,
    DATA_LAST_BRUSH_PRESSURE_RATIO,
    DATA_LAST_BRUSH_PRESSURE_CODE,
    DATA_LAST_BRUSH_GESTURE_CODE,
    DATA_LAST_BRUSH_GESTURE_ARRAY,
    DATA_LAST_BRUSH_POWER_ARRAY,
)

# All notify characteristics across all device types (used as fallback set for
# the UNKNOWN protocol and referenced in tests via _NOTIFY_CHARS).
_NOTIFY_CHARS: tuple[str, ...] = UNKNOWN.notify_chars

# DIS re-read interval: 24 h in seconds. Info only changes after firmware updates.
_DIS_REFRESH_INTERVAL = 86_400

# Oclean GMT offset table (1-based, 33 entries) – from DateUtils.java / C3352g.java.
# Used to map the local UTC offset to the tzIndex byte in the 0201 calibration command.
_TZ_OFFSETS_MIN: tuple[int, ...] = (
    -720,
    -660,
    -600,
    -540,
    -480,
    -420,
    -360,
    -300,
    -240,
    -210,
    -180,
    -120,
    -60,
    0,
    60,
    120,
    180,
    210,
    240,
    270,
    300,
    330,
    345,
    360,
    390,
    420,
    480,
    540,
    570,
    600,
    660,
    720,
    780,
)


#: Tolerance for session timestamps ahead of the HA clock (device clock drift,
#: timezone handling). Anything beyond this is a mis-parsed record (issue #172).
MAX_SESSION_TS_FUTURE_SKEW_S = 86400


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


def _oclean_tz_index(offset_minutes: int) -> int:
    """Return the 1-based Oclean timezone index closest to *offset_minutes*."""
    return min(range(len(_TZ_OFFSETS_MIN)), key=lambda i: abs(_TZ_OFFSETS_MIN[i] - offset_minutes)) + 1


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
        auto_probe: bool = False,
    ) -> None:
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
        self._store_loaded: bool = False

        # User-controlled device settings (write-only; state persisted locally).
        self._area_remind: bool | None = None
        self._over_pressure: bool | None = None
        self._brush_head_max_days: int | None = None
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

        # Command probe: which known queries this device answers.  Persisted in
        # the store and re-run when the model or firmware changes.
        self._probe_report: dict[str, Any] | None = None
        # Run the probe automatically inside a poll when it is due (set by setup).
        self._auto_probe: bool = auto_probe
        # While True, the poll notification handler only records frames and does
        # not parse them, so probe answers never turn into sessions.
        self._probing: bool = False
        # One GATT connection at a time: polls, entity actions and the research
        # services all connect on their own and must not overlap.
        self._ble_lock = asyncio.Lock()
        # Last raw notification frames (in memory only) for the diagnostics download.
        self._raw_frames: deque[dict[str, Any]] = deque(maxlen=RAW_FRAME_BUFFER_SIZE)
        # Extra per-exchange frame collectors used by the probe and send_command.
        self._frame_sinks: list[list[dict[str, Any]]] = []

    # ------------------------------------------------------------------
    # DataUpdateCoordinator interface
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> OcleanDeviceData:
        """Fetch the latest data from the device."""
        # Load persisted session timestamp on first poll
        if not self._store_loaded:
            await self._load_store()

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
        total_timeout: float | None = None,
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
        if total_timeout is None:
            total_timeout = BLE_ACTION_TOTAL_TIMEOUT
        try:
            async with self._ble_lock:
                await asyncio.wait_for(
                    self._connect_and_run(action),
                    timeout=total_timeout,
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
            raise BleakError(f"{description} timed out after {total_timeout}s") from err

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
            ack: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

            def _ack_handler(_sender: Any, raw: bytearray) -> None:
                data = bytes(raw)
                self._log.debug("reset brush head notification: %s", data.hex())
                if data.startswith(CMD_CLEAR_BRUSH_HEAD) and not ack.done():
                    ack.set_result(data[len(CMD_CLEAR_BRUSH_HEAD) :])

            subscribed_ack: list[str] = []
            for char_uuid in (READ_NOTIFY_CHAR_UUID, RECEIVE_BRUSH_UUID):
                try:
                    await client.start_notify(char_uuid, _ack_handler)
                    subscribed_ack.append(char_uuid)
                except Exception:  # noqa: BLE001
                    pass

            try:
                await client.write_gatt_char(self._protocol.write_char, CMD_CLEAR_BRUSH_HEAD, response=True)
                if not subscribed_ack:
                    self._log.warning("brush head reset sent, but no notify channel to confirm it")
                    return
                try:
                    reply = await asyncio.wait_for(ack, BRUSH_HEAD_RESET_ACK_TIMEOUT)
                except TimeoutError as err:
                    raise HomeAssistantError("The brush did not confirm the brush head reset") from err
            finally:
                for char_uuid in subscribed_ack:
                    with contextlib.suppress(Exception):
                        await client.stop_notify(char_uuid)
            if reply[-2:] != b"OK":
                raise HomeAssistantError(f"The brush rejected the brush head reset (reply {reply.hex()})")
            self._log.info("brush head reset confirmed by the brush")

        await self._run_ble_action("reset brush head", _action)
        await self._reset_brush_head_counter()

    async def _reset_brush_head_counter(self) -> None:
        """Reset the software brush-head counter and publish it."""
        self._brush_head_sw_count = 0
        await self._save_store()
        if self.data is not None:
            self.async_set_updated_data(dataclasses.replace(self.data, brush_head_usage=0))

    def _apply_settings_readback(self, collected: dict[str, Any]) -> None:
        """Take write-entity states reported by the brush's 0302 settings frame.

        Area reminder and over-pressure come from data bytes 22/23 (issue #154).
        headMaxTimeLong (bytes 25-26) is the value 0217 writes; its unit is not
        stated in the APK, so it is only taken when it fits the number entity's
        day range – anything else is logged and ignored.
        """
        if DATA_AREA_REMIND in collected:
            self._area_remind = collected.pop(DATA_AREA_REMIND)
        if DATA_OVER_PRESSURE in collected:
            self._over_pressure = collected.pop(DATA_OVER_PRESSURE)
        if DATA_BRUSH_HEAD_MAX_DAYS in collected:
            raw = collected.pop(DATA_BRUSH_HEAD_MAX_DAYS)
            if BRUSH_HEAD_MAX_DAYS_MIN <= raw <= BRUSH_HEAD_MAX_DAYS_MAX:
                self._brush_head_max_days = raw
            else:
                self._log.debug(
                    "0302 headMaxTimeLong=%d outside %d-%d, ignored",
                    raw,
                    BRUSH_HEAD_MAX_DAYS_MIN,
                    BRUSH_HEAD_MAX_DAYS_MAX,
                )

    async def async_sync_time(self) -> None:
        """Connect to the device and sync the current time (see _calibrate_time).

        Called by the "Sync Time" button entity.
        Raises BleakError if the device cannot be reached.
        """

        async def _action(client: BleakClient) -> None:
            subscribed: list[str] = []
            for char_uuid in self._protocol.notify_chars:
                try:
                    await client.start_notify(char_uuid, lambda _s, _r: None)
                    subscribed.append(char_uuid)
                except Exception:  # noqa: BLE001
                    pass
            await self._calibrate_time(client)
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
    def brush_head_max_days(self) -> int | None:
        """Return the last-written brush-head max-lifetime in days, or None if never set."""
        return self._brush_head_max_days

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

    async def async_set_brush_head_max_days(self, days: int) -> None:
        """Connect and write CMD_BRUSH_HEAD_MAX_DAYS (0217) to the device.

        Called by the Brush Head Max Lifetime number entity.  State is persisted
        so the number shows the correct value after HA restarts.
        """
        if self._protocol.brush_head_max_little_endian:
            cmd = CMD_BRUSH_HEAD_MAX_DAYS + days.to_bytes(2, "little")
        else:
            cmd = CMD_BRUSH_HEAD_MAX_DAYS + days.to_bytes(2, "big")

        async def _action(client: BleakClient) -> None:
            await self._write_standalone(client, cmd)
            self._log.info("brush head max days set to %d", days)

        await self._run_ble_action("brush head max days write", _action)
        self._brush_head_max_days = days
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
        scheme_dict = SCHEMES_BY_MODEL.get(model_id or "", OCLEANY3M_SCHEMES)
        scheme = scheme_dict.get(pnum)
        if scheme is None:
            raise ValueError(f"Unknown scheme pnum {pnum} for model {model_id}")
        name, steps = scheme
        await self._async_write_scheme(pnum, name, steps)

    async def async_set_custom_scheme(self, pnum: int, steps: list[tuple[int, int]]) -> None:
        """Send a user-defined brush scheme (arbitrary pnum + step list).

        Unlike async_set_brush_scheme this does NOT require *pnum* to exist in a
        preset dict — it writes whatever (gear, duration) steps are given, which
        is what enables custom programmes.  Validates ranges and the 1-8 step
        ceiling.  Raises ValueError on invalid input, BleakError on connection
        failure.
        """
        validate_program_steps(steps)
        await self._async_write_scheme(pnum, f"custom-{pnum}", steps)

    async def _async_write_scheme(self, pnum: int, name: str, steps: list[tuple[int, int]]) -> None:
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
        packets = _build_scheme_packets(pnum, steps)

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
    # Command probe, raw commands and diagnostics
    # ------------------------------------------------------------------

    @property
    def probe_report(self) -> dict[str, Any] | None:
        """Last stored command-probe report, or None if the probe never ran."""
        return self._probe_report

    @property
    def raw_frames(self) -> list[dict[str, Any]]:
        """Most recent raw notification frames (oldest first)."""
        return list(self._raw_frames)

    @property
    def default_command_char(self) -> str:
        """Characteristic the model's first query (0303) is written to (fbb85, APK 4.0.8)."""
        return protocol_for_model(self._last_raw.get(DATA_MODEL_ID)).query_commands[0][0]

    @property
    def protocol_name(self) -> str:
        """Name of the active device protocol profile."""
        return self._protocol.name

    def command_supported(self, key: str) -> bool | None:
        """Whether the device answered command *key* in the last probe.

        None means unknown: no probe has run yet, or the command was not probed.
        """
        # A probe in which nothing answered at all (brush asleep, slow proxy,
        # notify char not subscribable) says nothing about single commands.
        if not self._probe_report or not self._probe_report.get("supported"):
            return None
        result = self._probe_report.get("results", {}).get(key)
        if result is None or result.get("answered") is None:
            return None
        return bool(result["answered"])

    def _record_frame(self, sender: Any, raw: bytearray | bytes) -> None:
        """Keep a raw notification frame for diagnostics and active collectors."""
        data = bytes(raw)
        uuid = getattr(sender, "uuid", None)
        frame = {
            "t": round(time.time(), 3),
            "char": char_short(uuid) if isinstance(uuid, str) else str(sender),
            "hex": data.hex(),
            "known": is_known_frame(data),
        }
        self._raw_frames.append(frame)
        for sink in self._frame_sinks:
            sink.append(frame)

    async def _listen_all(self, client: BleakClient) -> list[str]:
        """Subscribe every candidate notify characteristic with the frame recorder."""
        subscribed: list[str] = []
        # Only the model's own notify characteristics: subscribing to one the
        # device does not offer (e.g. fbb89, write-only) can drop the connection
        # through an ESPHome proxy.
        for char_uuid in self._protocol.notify_chars:
            try:
                await asyncio.wait_for(
                    client.start_notify(char_uuid, self._record_frame),
                    timeout=BLE_SUBSCRIBE_FIRST_TIMEOUT,
                )
                subscribed.append(char_uuid)
            except Exception as err:  # noqa: BLE001
                # Characteristics without a CCCD (OCLEANA1 fbb86) need the same
                # workaround as the poll path, or every answer is missed.
                if await _try_subscribe_no_cccd(client, char_uuid, self._record_frame, self._log):
                    subscribed.append(char_uuid)
                else:
                    self._log.debug("listen %s: not subscribed (%s)", char_short(char_uuid), err)
        return subscribed

    async def _exchange(self, client: BleakClient, char_uuid: str, payload: bytes, wait: float) -> dict[str, Any]:
        """Write *payload* to *char_uuid* and collect every frame for *wait* seconds."""
        sink: list[dict[str, Any]] = []
        self._frame_sinks.append(sink)
        error: str | None = None
        try:
            await asyncio.wait_for(
                client.write_gatt_char(char_uuid, payload, response=True),
                timeout=BLE_WRITE_TIMEOUT,
            )
            await asyncio.sleep(wait)
        except Exception as err:  # noqa: BLE001
            error = f"{type(err).__name__}: {err}"
        finally:
            self._frame_sinks.remove(sink)
        return {"char": char_short(char_uuid), "sent": payload.hex(), "error": error, "frames": sink}

    async def _run_probe(
        self, client: BleakClient, commands: tuple[OcleanCommand, ...] = PROBE_COMMANDS
    ) -> dict[str, Any]:
        """Send read-only known *commands* on each candidate characteristic.

        A command counts as answered when a frame starting with its expected
        response prefix arrives inside its listening window.  Every frame is kept
        so unsolicited or unknown frames can be studied afterwards.
        """
        results: dict[str, Any] = {}
        unknown: list[str] = []
        self._probing = True
        try:
            for cmd in commands:
                attempts = []
                answered_on: list[str] = []
                for char_uuid in cmd.chars:
                    attempt = await self._exchange(client, char_uuid, cmd.payload, BLE_PROBE_WAIT)
                    attempts.append(attempt)
                    prefix = cmd.response.hex() if cmd.response else None
                    if any(prefix and f["hex"].startswith(prefix) for f in attempt["frames"]):
                        answered_on.append(attempt["char"])
                    unknown.extend(f["hex"] for f in attempt["frames"] if not f["known"])
                tested = any(a["error"] is None for a in attempts)
                results[cmd.key] = {
                    "payload": cmd.payload.hex(),
                    # None = every write failed, so the device was not actually tested
                    "answered": bool(answered_on) if tested else None,
                    "answered_on": answered_on,
                    "attempts": attempts,
                }
                self._log.debug("probe %s (%s): answered_on=%s", cmd.key, cmd.payload.hex(), answered_on or "none")
            # Late answers (e.g. *B# fragments of the last 0307) must still be
            # treated as probe frames, not as session data of this poll.
            await asyncio.sleep(BLE_PROBE_DRAIN)
        finally:
            self._probing = False
        return {
            "time": int(time.time()),
            "model_id": self._last_raw.get(DATA_MODEL_ID),
            "sw_version": self._last_raw.get(DATA_SW_VERSION),
            "protocol": self._protocol.name,
            "supported": [key for key, res in results.items() if res["answered"]],
            "tested": any(res["answered"] is not None for res in results.values()),
            "unknown_frames": sorted(set(unknown)),
            "results": results,
        }

    def _probe_due(self, model: str | None = None, sw_version: str | None = None) -> bool:
        """True when the probe has not run for the current model and firmware.

        *model* / *sw_version* are this poll's fresh DIS values; the stored ones
        are used when they are not given.  Without a known model the probe waits.
        """
        model = model or self._last_raw.get(DATA_MODEL_ID)
        sw_version = sw_version or self._last_raw.get(DATA_SW_VERSION)
        if not model:
            return self._probe_report is None
        report = self._probe_report
        return report is None or (report.get("model_id"), report.get("sw_version")) != (model, sw_version)

    async def async_probe_commands(self) -> dict[str, Any]:
        """Connect, probe every read-only command and store the report."""
        report: dict[str, Any] = {}

        async def _action(client: BleakClient) -> None:
            self._protocol = protocol_for_model(self._last_raw.get(DATA_MODEL_ID))
            await self._listen_all(client)
            report.update(await self._run_probe(client))

        await self._run_ble_action("command probe", _action, total_timeout=BLE_PROBE_TOTAL_TIMEOUT)
        if not report.get("tested"):
            raise BleakError("probe could not write to the device (connection dropped?); nothing stored")
        # Without a single answer the report is kept out of the store so it
        # cannot hide entities; it is still returned for inspection.
        report["stored"] = bool(report.get("supported"))
        if report["stored"]:
            self._probe_report = report
            await self._save_store()
        return report

    async def async_send_command(self, payload: bytes, char_uuid: str, wait: float) -> dict[str, Any]:
        """Write raw *payload* to *char_uuid* and return every frame received.

        Frames are decoded with the regular parser for convenience; the device
        data shown by the entities is not changed.
        """
        return (await self.async_send_commands([payload], char_uuid, wait))[0]

    async def async_send_commands(self, payloads: list[bytes], char_uuid: str, wait: float) -> list[dict[str, Any]]:
        """Send several raw commands over ONE connection, one exchange per command.

        A sleeping brush only stays reachable for a few seconds, so research
        sweeps cannot afford a reconnect per command.
        """
        exchanges: list[dict[str, Any]] = []

        async def _action(client: BleakClient) -> None:
            await self._listen_all(client)
            # Sequential on purpose: one exchange must finish listening before the next write.
            exchanges.extend([await self._exchange(client, char_uuid, payload, wait) for payload in payloads])

        await self._run_ble_action(
            "send_command", _action, total_timeout=BLE_ACTION_TOTAL_TIMEOUT + wait * len(payloads)
        )
        for exchange in exchanges:
            exchange["frames"] = [
                {**frame, "decoded": parse_notification(bytes.fromhex(frame["hex"]))} for frame in exchange["frames"]
            ]
        return exchanges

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

    async def async_load_store(self) -> None:
        """Load persisted state once (setup uses it to decide which entities exist)."""
        if not self._store_loaded:
            await self._load_store()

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
            self._area_remind = stored.get("area_remind")
            self._over_pressure = stored.get("over_pressure")
            self._brush_head_max_days = stored.get("brush_head_max_days")
            self._daily_brush_date = stored.get("daily_brush_date")
            self._daily_brush_seconds = stored.get("daily_brush_seconds", 0)
            self._brush_head_sw_count = stored.get("brush_head_sw_count", 0)
            self._active_scheme_pnum = stored.get("active_scheme_pnum")
            # Reports without "tested" come from an early build that stored a failed
            # probe as "device answers nothing"; discard them so the probe re-runs.
            report = stored.get("probe_report")
            self._probe_report = report if report and report.get("tested") else None
            if last_session:
                self._last_raw.update(last_session)
            self._log.debug(
                "loaded store: last_session_ts=%d",
                self._last_session_ts,
            )
        self._store_loaded = True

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
                "area_remind": self._area_remind,
                "over_pressure": self._over_pressure,
                "brush_head_max_days": self._brush_head_max_days,
                "daily_brush_date": self._daily_brush_date,
                "daily_brush_seconds": self._daily_brush_seconds,
                "brush_head_sw_count": self._brush_head_sw_count,
                "active_scheme_pnum": self._active_scheme_pnum,
                "last_session": last_session,
                "probe_report": self._probe_report,
            }
        )

    async def _poll_device(self) -> dict[str, Any]:
        """Connect to the device, read data, then disconnect (serialised with actions)."""
        async with self._ble_lock:
            return await self._poll_device_locked()

    async def _poll_device_locked(self) -> dict[str, Any]:
        """Connect to the device, read data, then disconnect."""
        collected: dict[str, Any] = {}

        # Resolve a BLEDevice through HA's bluetooth layer (covers local adapters
        # AND active ESPHome proxies).
        ble_device = self._resolve_ble_device()
        # The command probe may run inside this poll (first poll per firmware).
        poll_timeout = BLE_POLL_TOTAL_TIMEOUT + (BLE_PROBE_POLL_BUDGET if self._auto_probe and self._probe_due() else 0)

        client = await establish_connection(
            BleakClient,
            ble_device,
            self._device_name,
            max_attempts=3,
        )

        all_sessions: list[dict[str, Any]] = []
        try:
            all_sessions = await asyncio.wait_for(
                self._setup_and_read(client, collected),
                timeout=poll_timeout,
            )
        except asyncio.TimeoutError:
            self._log.warning(
                "poll exceeded total timeout of %ds – aborting",
                BLE_POLL_TOTAL_TIMEOUT,
            )
            raise
        finally:
            with contextlib.suppress(Exception):
                await client.disconnect()

        # Disconnect+reconnect retry: when notification subscription failed on
        # all data characteristics (persistent "Notify acquired" / stale BlueZ
        # state), a fresh BLE connection may clear the host-side CCCD state that
        # the device-side CCCD clear could not fix.  Retry once.  (issue #78)
        if not self._last_subscribe_ok and not all_sessions:
            self._log.info("subscription failed and no sessions received – retrying with fresh BLE connection")
            collected.clear()
            ble_device = self._resolve_ble_device()
            client = await establish_connection(
                BleakClient,
                ble_device,
                self._device_name,
                max_attempts=3,
            )
            try:
                all_sessions = await asyncio.wait_for(
                    self._setup_and_read(client, collected),
                    timeout=poll_timeout,
                )
            except asyncio.TimeoutError:
                self._log.warning("reconnect retry also timed out")
                raise
            finally:
                with contextlib.suppress(Exception):
                    await client.disconnect()

        self.last_poll_successful = True
        collected[DATA_LAST_POLL] = int(time.time())

        # Count new sessions before _import_new_sessions updates _last_session_ts
        count_threshold = max(self._last_session_ts, self._new_session_baseline_ts)
        new_session_count = sum(1 for s in all_sessions if s.get(DATA_LAST_BRUSH_TIME, 0) > count_threshold)
        self._add_daily_brush_time(all_sessions, count_threshold)

        # Import new sessions into HA long-term statistics
        if all_sessions:
            mac_slug = self._mac.replace(":", "_").lower()
            new_ts = await import_new_sessions(
                self.hass, mac_slug, self._device_name, all_sessions, self._last_session_ts
            )
            if new_ts > self._last_session_ts:
                self._last_session_ts = new_ts
                self._log.debug("updated last_session_ts to %d", self._last_session_ts)

        # Post-brush cooldown: pause polling for N hours after a new session
        if new_session_count > 0 and self._post_brush_cooldown_s > 0:
            self._cooldown_until = time.time() + self._post_brush_cooldown_s
            self._log.info(
                "post-brush cooldown: %d new session(s) detected, pausing polls for %.1f h",
                new_session_count,
                self._post_brush_cooldown_s / 3600,
            )

        # Software brush-head counter: fallback when device does not report headUsedTimes
        # via 0302. Incremented per new session; hardware value from 0302 takes priority
        # and keeps the SW counter in sync so switching between HW/SW is seamless.
        # Area reminder read back from the 0302 record keeps the switch in sync
        # with the device (it was write-only state before).
        if "area_remind" in collected:
            self._area_remind = collected.pop("area_remind")

        if DATA_BRUSH_HEAD_USAGE in collected:
            self._brush_head_sw_count = collected[DATA_BRUSH_HEAD_USAGE]
        else:
            if new_session_count > 0:
                self._brush_head_sw_count += new_session_count
                self._log.debug(
                    "sw brush-head count incremented by %d → %d", new_session_count, self._brush_head_sw_count
                )
            collected[DATA_BRUSH_HEAD_USAGE] = self._brush_head_sw_count

        self._apply_settings_readback(collected)

        # Merge with last known persistent data, then overwrite with fresh values
        merged = {**{k: self._last_raw.get(k) for k in _PERSISTENT_KEYS}, **collected}

        # Clear stale enrichment fields (score/areas/pressure) when a NEW session is
        # detected but the current poll did not deliver enrichment data.  This prevents
        # showing a previous session's score/areas alongside the current session's
        # timestamp (e.g. OCLEANY3P inline mode where session_count=0 omits enrichment).
        new_ts = collected.get(DATA_LAST_BRUSH_TIME, 0)
        prev_ts = self._last_raw.get(DATA_LAST_BRUSH_TIME) or 0
        if new_ts and new_ts > prev_ts:
            # The real duration belongs to one session too: never show the
            # previous session's value next to a new timestamp (inline records
            # without a real duration only carry the scheduled length).
            for key in (*_ENRICHMENT_KEYS, DATA_LAST_BRUSH_DURATION):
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

        self._last_raw = merged

        # Persist after every successful poll so that battery, model, and session
        # fields survive an HA restart even when no new sessions were imported.
        await self._save_store()

        return merged

    async def _setup_and_read(
        self,
        client: BleakClient,
        collected: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Perform GATT operations and return all fetched brush session records."""
        cached_model = self._last_raw.get(DATA_MODEL_ID)
        self._protocol = protocol_for_model(cached_model)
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

    def _make_notification_handler(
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

        *flush_pending* flushes any complete 42-byte records already accumulated
        in the *B# reassembly buffer.  Call it after the session-wait timeout to
        recover records that arrived before the BLE connection is torn down.

        Multi-packet reassembly (*B# format):
        OCLEANY3 sends session records split across multiple BLE packets: a
        0307 *B# header packet with record_count + inline data, followed by
        raw continuation packets until all record_count × 42 bytes are received.
        The handler detects the header, accumulates continuation chunks, and
        flushes complete records through the appropriate parse function when the
        buffer is full.  OCLEANY3M/OCLEANY3 encode year_base (year−2000) at byte 0
        and use ``parse_t1_c3385w0_record`` (tooth-zone areas at bytes 11-19).
        OCLEANY3P with non-zero year_base uses ``parse_t1_c3352g_record`` (bytes 11-19
        are pressureRatio, not areas; area data comes from 021f push notifications).
        OCLEANY3P with year_base=0x00 uses ``parse_y3p_stream_record``.

        Routing (issue #172, APK g/e.java: ``uuid.compareTo(this.B)``): only
        packets from the characteristic that delivered the *B# header are
        appended to the stream; a 0302/0303 reply on another characteristic is
        dispatched normally instead of shifting the records. A new *B# header
        restarts the reassembly, as ``w/b.e()`` does.

        *reply_received* (optional) is set on every notification so
        ``_send_query_commands`` can wait for one reply per command.
        """
        _log = self._log  # capture for use in the closure

        # Mutable reassembly state – use a dict to avoid 'nonlocal' for primitives.
        _t1: dict[str, Any] = {
            "in_progress": False,
            "buf": bytearray(),
            "expected": 0,
            "count": 0,
            "parse_fn": parse_t1_c3385w0_record,
            "src": None,  # UUID of the characteristic that sent the header
            "allow_short": True,
        }

        # '#'-framed 0302 settings reply (all APK handlers, w/a.java): first packet
        # 0302 '#' LL + data, continuation packets 0302 + data, LL - 2 data bytes.
        _s302: dict[str, Any] = {"in_progress": False, "buf": bytearray(), "expected": 0}

        def _finish_settings() -> None:
            buf = bytes(_s302["buf"])
            _s302["in_progress"] = False
            _s302["buf"] = bytearray()
            _accept(parse_device_settings_frame(buf))

        # Magic header bytes for the *B# multi-packet format (after 0307 prefix).
        _T1_MAGIC = b"\x2a\x42\x23"  # '*B#'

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
            if incoming_ts is None or incoming_ts > collected.get(DATA_LAST_BRUSH_TIME, 0):
                collected.update(parsed)
            if incoming_ts and incoming_ts not in seen_ts:
                seen_ts.add(incoming_ts)
                all_sessions.append(dict(parsed))
                session_received.set()

        def _flush_t1_buffer() -> None:
            """Parse all complete 42-byte records from the reassembly buffer."""
            buf = bytes(_t1["buf"])
            parse_fn = _t1["parse_fn"]
            _t1["in_progress"] = False
            _t1["buf"] = bytearray()
            _t1["expected"] = 0
            _t1["parse_fn"] = parse_t1_c3385w0_record
            records = split_t1_records(buf, allow_short=_t1["allow_short"])
            num_records = len(records)
            # OCLEANY3PD uses the APK Y3PD coverage threshold (10) instead of the
            # default (9); all other TYPE1 models use the default.
            _model = collected.get(DATA_MODEL_ID) or (self.data.model_id if self.data else None) or ""
            norm_thr = AREA_COVERAGE_Y3PD_THRESHOLD if _model == "OCLEANY3PD" else AREA_COVERAGE_NORM_THRESHOLD
            # Devices the app identifies by an "HH" hardware revision (issue #154).
            _hw = collected.get(DATA_HW_REVISION) or (self.data.hw_revision if self.data else None)
            raw_secs = uses_raw_area_seconds(_hw)
            gesture_power = has_gesture_power(_hw)
            _log.debug("*B# reassembly complete: parsing %d record(s)", num_records)
            for chunk in records:
                _accept(
                    parse_fn(
                        chunk,
                        coverage_norm_threshold=norm_thr,
                        raw_area_seconds=raw_secs,
                        include_gesture_power=gesture_power,
                    )
                )

        def _is_t1_header(data: bytes) -> bool:
            return len(data) >= 8 and data[:2] == b"\x03\x07" and data[2:5] == _T1_MAGIC

        def handler(_sender: Any, raw: bytearray) -> None:
            data = bytes(raw)
            src = _sender_uuid(_sender)
            _log.debug("notification raw: %s", data.hex())
            self._record_frame(_sender, data)
            if reply_received is not None:
                reply_received.set()
            if self._probing:
                # Probe answers are only recorded, never merged into session data.
                return

            # --- Continuation packet for active *B# reassembly ---
            # While reassembly is active, every packet from the stream's
            # characteristic is treated as continuation data regardless of its
            # first two bytes: continuation chunks contain raw record bytes that
            # can coincidentally match any known prefix.  Packets from another
            # characteristic (e.g. a late 0302 reply on fbb86) are not part of
            # the stream (issue #172).
            from_other_char = src is not None and _t1["src"] is not None and src != _t1["src"]
            if _t1["in_progress"] and not from_other_char and _is_t1_header(data):
                _log.debug(
                    "*B# new header during reassembly (%d/%d bytes) – restarting",
                    len(_t1["buf"]),
                    _t1["expected"],
                )
                _t1["in_progress"] = False
                _t1["buf"] = bytearray()
            if _t1["in_progress"] and not from_other_char:
                _t1["buf"].extend(data)
                _log.debug(
                    "*B# continuation: +%d bytes (%d/%d)",
                    len(data),
                    len(_t1["buf"]),
                    _t1["expected"],
                )
                # Short records (issue #154) make the stream shorter than
                # count × 42, so also finish once all records are present.
                if (
                    len(_t1["buf"]) >= _t1["expected"]
                    or len(split_t1_records(bytes(_t1["buf"]), allow_short=_t1["allow_short"])) >= _t1["count"]
                ):
                    _flush_t1_buffer()
                return

            # --- '#'-framed 0302 settings reply (issue #154) ---
            if data[:2] == RESP_DEVICE_SETTINGS:
                if _s302["in_progress"]:
                    _s302["buf"].extend(data[2:])
                    if len(_s302["buf"]) >= _s302["expected"]:
                        _finish_settings()
                    return
                if len(data) >= 4 and data[2] == 0x23 and data[3] >= 4:
                    _s302["buf"] = bytearray(data[4:])
                    _s302["expected"] = data[3] - 2
                    _s302["in_progress"] = True
                    _log.debug("0302 '#' frame: expecting %d data bytes", _s302["expected"])
                    if len(_s302["buf"]) >= _s302["expected"]:
                        _finish_settings()
                    return

            # --- Normal notification dispatch ---
            parsed = parse_notification(data)
            _log.debug("notification parsed: %s", parsed)

            # --- Check for *B# multi-packet header (0307 + *B# magic + count) ---
            # payload[3:5] = record_count (2-byte BE).
            # payload[5] = record byte 0 (year_base for OCLEANY3; 0x00 for OCLEANY3P).
            # Both devices use the same *B# format; year_base=0x00 selects the Y3P parser.
            if len(data) >= 8 and data[2:5] == _T1_MAGIC:
                payload = data[2:]  # strip 0307 prefix
                record_count = (payload[3] << 8) | payload[4]
                if record_count > 0:
                    total_expected = record_count * T1_C3352G_RECORD_SIZE
                    inline = bytearray(payload[5:])  # bytes already in this packet (from record byte 0)
                    _model_id = collected.get(DATA_MODEL_ID) or (self.data.model_id if self.data else None)
                    _t1["buf"] = inline
                    _t1["expected"] = total_expected
                    _t1["count"] = record_count
                    _t1["src"] = src
                    _t1["allow_short"] = allows_short_records(_model_id)
                    _t1["in_progress"] = True
                    if _model_id in A1_RECORD_MODELS:
                        # Air 1 family: own record layout (APK g/f mode 1, issue #162)
                        _t1["parse_fn"] = parse_a1_record
                        _parser_name = "A1"
                    elif payload[5] == 0x00:
                        _t1["parse_fn"] = parse_y3p_stream_record
                        _parser_name = "Y3P-stream"
                    elif (collected.get(DATA_MODEL_ID) or "").startswith("OCLEANY3P"):
                        _t1["parse_fn"] = parse_t1_c3352g_record
                        _parser_name = "C3352g (Y3P)"
                    else:
                        _t1["parse_fn"] = parse_t1_c3385w0_record
                        _parser_name = "C3385w0 (Y3M/Y3)"
                    _log.debug(
                        "*B# header: count=%d, expected=%d bytes, inline=%d bytes, parser=%s",
                        record_count,
                        total_expected,
                        len(inline),
                        _parser_name,
                    )
                    if (
                        len(inline) >= total_expected
                        or len(split_t1_records(bytes(inline), allow_short=_t1["allow_short"])) >= record_count
                    ):
                        _flush_t1_buffer()
                    # parse_notification returned {} for this case (deferred branch);
                    # do not call _accept – reassembly handles the data.
                    return

            _accept(parsed)

        def flush_pending() -> None:
            """Flush any complete 42-byte records buffered so far.

            Called after the BLE session-wait timeout to recover records that
            arrived before the connection is torn down but before the full
            expected byte count was reached (e.g. slow ESPHome BLE proxy).
            """
            if _s302["in_progress"]:
                _log.debug("0302 partial flush: %d/%d bytes", len(_s302["buf"]), _s302["expected"])
                _finish_settings()
            if _t1["in_progress"] and _t1["buf"]:
                # split_t1_records drops an incomplete trailing fragment itself.
                _log.debug(
                    "*B# partial flush: %d/%d bytes, flushing %d complete record(s)",
                    len(_t1["buf"]),
                    _t1["expected"],
                    len(split_t1_records(bytes(_t1["buf"]), allow_short=_t1["allow_short"])),
                )
                _flush_t1_buffer()

        return handler, flush_pending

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
        await self._calibrate_time(client)
        await self._read_device_info_service(client, collected)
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

        # Command probe: once per model/firmware, reusing this connection after
        # the sessions have been read so probed queries cannot swallow them.
        if self._auto_probe and self._probe_due(collected.get(DATA_MODEL_ID), collected.get(DATA_SW_VERSION)):
            with contextlib.suppress(Exception):
                # Automatic probe: only the model's own queries, on both write
                # characteristics.  The full sweep (Type-0 / extended queries on
                # every model) stays behind the manual probe_commands service.
                own = {cmd for _char, cmd in self._protocol.query_commands}
                report = await self._run_probe(client, tuple(c for c in PROBE_COMMANDS if c.payload in own))
                # A probe whose writes all failed, or that got no answer at all,
                # says nothing about the device.
                if report["tested"] and report["supported"]:
                    self._probe_report = report
                    # The queries above went out before the probe knew the
                    # routing (OCLEANV1a ignores 0303/0302 on fbb89): ask again.
                    await self._send_query_commands(client, session_received)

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
        for key, uuid in dis_chars.items():
            try:
                raw = await client.read_gatt_char(uuid)
                collected[key] = raw.decode("utf-8").strip("\x00").strip()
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

        # Only advance the refresh timestamp once we freshly read the MODEL ID –
        # the field that selects the protocol profile.  Advancing on a partial
        # read (HW/SW only) would lock the protocol to UNKNOWN for 24 h when the
        # MODEL characteristic is flaky (issue #102); leaving the timer unchanged
        # makes the next poll retry the read.
        if got_fresh_model:
            self._dis_last_read_ts = time.time()

        # Update protocol profile based on the freshly read model ID.
        model_id = collected.get(DATA_MODEL_ID)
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

    async def _calibrate_time(self, client: BleakClient) -> None:
        """Send time-calibration command appropriate for the active protocol.

        Type-0 / Unknown:  020E + 4-byte big-endian Unix timestamp  (mo5289B, C3335a.java)
        Type-1:            0201 + 8-byte datetime payload            (mo5292L, C3352g.java)

        The Type-1 payload encodes [year-2000, month, day, hour, min, sec, weekday, tzIndex]
        as plain decimal byte values, where weekday is 0=Sunday..6=Saturday and tzIndex is
        a 1-based index into the Oclean GMT offset table (GMT-12 … GMT+13, 33 entries).
        """
        if self._protocol.uses_t1_calibration:
            now = datetime.datetime.now().astimezone()
            utc_offset = now.utcoffset()
            offset_min = int(utc_offset.total_seconds() / 60) if utc_offset is not None else 0
            tz_idx = _oclean_tz_index(offset_min)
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

    async def _write_calibration(self, client: BleakClient, cal_cmd: bytes) -> None:
        try:
            await client.write_gatt_char(self._protocol.write_char, cal_cmd, response=True)
        except Exception as err:  # noqa: BLE001
            self._log.warning("time calibration failed: %s (%s)", err, type(err).__name__)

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
        except the last waits up to BLE_COMMAND_REPLY_WAIT for a reply before
        the next one is written, as the APK does (g/b.java).  Without the wait
        a late 0302 packet can interleave with the 0307 *B# stream (issue #172).
        """
        commands = self._protocol.query_commands
        for idx, (default_char, cmd) in enumerate(commands):
            char_uuid = self._query_char(default_char, cmd)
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
        # Wait for first session notification (or timeout if device has no records)
        try:
            await asyncio.wait_for(session_received.wait(), timeout=wait)
        except asyncio.TimeoutError:
            self._log.debug(
                "no session notification within %.1f s (device may have no records)",
                wait,
            )

    def preferred_char(self, default_char: str, cmd: bytes) -> str:
        """Public form of _query_char, used by the send_command service."""
        return self._query_char(default_char, cmd)

    def _query_char(self, default_char: str, cmd: bytes) -> str:
        """Characteristic to send query *cmd* on, preferring what the probe learned.

        Some models answer a query only on the other write characteristic (an
        OCLEANV1a answers 0303/0202/0302 on fbb85 although Type-1 sends them on
        fbb89).  When the stored probe saw *cmd* answered, but not on
        *default_char*, use the characteristic it was answered on.
        """
        for result in (self._probe_report or {}).get("results", {}).values():
            if result.get("payload") != cmd.hex() or not result.get("answered"):
                continue
            answered_on = result.get("answered_on") or []
            if answered_on and char_short(default_char) not in answered_on:
                with contextlib.suppress(ValueError):
                    return resolve_char(answered_on[0], default_char)
        return default_char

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
