"""Oclean Smart Toothbrush Home Assistant integration."""

from __future__ import annotations

import datetime
import json
import logging
import logging.handlers
import pathlib
import queue

import voluptuous as vol
from bleak import BleakError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_change

try:  # HA 2025.8+; helpers.service.async_extract_referenced_entity_ids is gone since 2026.8 (#225)
    from homeassistant.helpers.target import TargetSelection
    from homeassistant.helpers.target import async_extract_referenced_entity_ids as _extract_target
except ImportError:  # older HA
    TargetSelection = None
    from homeassistant.helpers.service import async_extract_referenced_entity_ids as _extract_call

from .const import (
    CONF_CLEAR_AFTER_IMPORT,
    CONF_DAILY_POLL,
    CONF_DAILY_POLL_TIME,
    CONF_DEVICE_NAME,
    CONF_MAC_ADDRESS,
    CONF_POLL_INTERVAL,
    CONF_POLL_WINDOWS,
    CONF_POST_BRUSH_COOLDOWN,
    DEFAULT_DAILY_POLL_TIME,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_POST_BRUSH_COOLDOWN,
    DOMAIN,
    SERVICE_DELETE_CUSTOM_PROGRAM,
    SERVICE_GET_SESSIONS,
    SERVICE_POLL,
    SERVICE_SAVE_CUSTOM_PROGRAM,
    SERVICE_SET_CUSTOM_SCHEME,
)
from .coordinator import OcleanCoordinator
from .program_utils import LEGACY_MIN_CUSTOM_PNUM, MAX_CUSTOM_PNUM
from .programs import CustomProgramStore

_LOGGER = logging.getLogger(__name__)
_MANIFEST = json.loads((pathlib.Path(__file__).parent / "manifest.json").read_text())
_INTEGRATION_VERSION = _MANIFEST.get("version", "unknown")

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.IMAGE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

# Key under hass.data[DOMAIN] where the shared (queue) log handler is stored
_FILE_HANDLER_KEY = "_file_handler"
# Key for the QueueListener thread that owns the RotatingFileHandler
_LOG_LISTENER_KEY = "_log_listener"


def _build_file_handler(log_path: pathlib.Path) -> logging.handlers.RotatingFileHandler:
    """Create the RotatingFileHandler (blocking I/O – must run in executor)."""
    handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=1 * 1024 * 1024,  # 1 MB per file
        backupCount=2,  # keep oclean_ble.log + .1 + .2
        encoding="utf-8",
    )
    # No handler-level filter: the integration logger's effective level (set
    # via HA's `logger:` config or the UI debug toggle) decides what is
    # written.  The handler is only attached at all when debug logging is
    # enabled for this integration – see _attach_file_handler().
    handler.setLevel(logging.NOTSET)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s  %(levelname)-8s  [%(name)s]  %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    return handler


async def _attach_file_handler(hass: HomeAssistant) -> None:
    """Attach a rotating file handler to the oclean_ble logger (once per HA session).

    Log file: <config_dir>/oclean_ble.log
    Max size:  1 MB, 2 rotated backups (≤ 3 MB total)

    Opt-in: the file is only written while debug logging is enabled for this
    integration (``logger:`` YAML config or the UI "enable debug logging"
    toggle, followed by an integration reload).  Without debug enabled no file
    handler is attached and no log file is created, so raw hex payloads and
    session data never end up on disk (or in backups) by default.

    The handler is shared across multiple config entries (multiple devices).
    It is removed when the last entry is unloaded.
    """
    domain_data = hass.data.setdefault(DOMAIN, {})
    if _FILE_HANDLER_KEY in domain_data:
        return  # already attached (or attachment in progress)

    oclean_logger = logging.getLogger("custom_components.oclean_ble")
    if not oclean_logger.isEnabledFor(logging.DEBUG):
        # Debug logging not enabled for this integration – skip the file log.
        # Deliberately no sentinel here: a later reload with debug enabled
        # must be able to attach the handler.
        return

    # Set sentinel *before* the async gap so that a second config entry being
    # set up concurrently also sees the key and skips duplicate attachment.
    domain_data[_FILE_HANDLER_KEY] = None

    log_path = pathlib.Path(hass.config.config_dir) / "oclean_ble.log"
    # open() is blocking – run in the default executor to avoid loop warnings
    file_handler = await hass.async_add_executor_job(_build_file_handler, log_path)

    # All file I/O happens on the listener thread, never on the event loop.
    # The logger itself only gets a QueueHandler, whose emit() is a queue put.
    # Without this, a log call made from the loop performs the write – and on
    # rollover also a close()/open() pair – inline, which HA reports as a
    # blocking call inside the event loop (issue #124).
    log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    listener = logging.handlers.QueueListener(log_queue, file_handler, respect_handler_level=True)
    listener.start()
    queue_handler = logging.handlers.QueueHandler(log_queue)
    queue_handler.setLevel(logging.NOTSET)

    oclean_logger.addHandler(queue_handler)
    domain_data[_FILE_HANDLER_KEY] = queue_handler
    domain_data[_LOG_LISTENER_KEY] = listener
    _LOGGER.info("Oclean log file: %s", log_path)


async def _detach_file_handler(hass: HomeAssistant) -> None:
    """Remove the log handler when the last entry is unloaded."""
    domain_data = hass.data.get(DOMAIN, {})
    handler = domain_data.pop(_FILE_HANDLER_KEY, None)
    listener = domain_data.pop(_LOG_LISTENER_KEY, None)
    if handler is None:
        return
    oclean_logger = logging.getLogger("custom_components.oclean_ble")
    oclean_logger.removeHandler(handler)
    if listener is not None:
        # stop() drains the queue and closes the file – both blocking.
        await hass.async_add_executor_job(_stop_listener, listener)
    await hass.async_add_executor_job(handler.close)
    _LOGGER.debug("Oclean file log handler detached")


def _stop_listener(listener: logging.handlers.QueueListener) -> None:
    """Drain the queue, then close the file handlers it owns (blocking)."""
    listener.stop()
    for handler in listener.handlers:
        handler.close()


def _local_datetime(value: object) -> datetime.datetime:
    """Voluptuous validator: ISO string or datetime.

    A naive value stays naive; the coordinator reads it in HA's time zone.
    """
    if isinstance(value, datetime.datetime):
        parsed = value
    else:
        try:
            parsed = datetime.datetime.fromisoformat(str(value))
        except ValueError as err:
            raise vol.Invalid(f"invalid date/time: {value!r}") from err
    return parsed


def _id_list(value: object) -> list[str]:
    """A single id or a list of ids, as service targets deliver them."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    raise vol.Invalid("expected an id or a list of ids")


GET_SESSIONS_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): _id_list,
        vol.Optional("start"): _local_datetime,
        vol.Optional("end"): _local_datetime,
    },
    # Target keys (device_id, entity_id, area_id, floor_id, label_id) are
    # resolved by Home Assistant's target helper in _coordinator_for_call.
    extra=vol.ALLOW_EXTRA,
)


def _referenced_entity_ids(hass: HomeAssistant, call: ServiceCall):
    """Resolve a call's target with whichever helper this HA version has (#225)."""
    if TargetSelection is not None:
        return _extract_target(hass, TargetSelection(call.data))
    return _extract_call(hass, call)


def _coordinator_for_call(hass: HomeAssistant, call: ServiceCall) -> OcleanCoordinator:
    """The one Oclean coordinator a call targets.

    Any target kind works: device, entity (e.g. a sensor of the brush), area,
    floor or label, plus ``entry_id``. Entities and devices of other
    integrations in the target are ignored, so an area holding one brush and
    a lamp still resolves to that brush.
    """
    domain_data = hass.data.get(DOMAIN, {})
    candidates = set(call.data.get("entry_id", []))
    selected = _referenced_entity_ids(hass, call)
    ent_reg = er.async_get(hass)
    for entity_id in selected.referenced | selected.indirectly_referenced:
        entity = ent_reg.async_get(entity_id)
        if entity is not None and entity.config_entry_id:
            candidates.add(entity.config_entry_id)
    dev_reg = dr.async_get(hass)
    for device_id in selected.referenced_devices:
        device = dev_reg.async_get(device_id)
        if device is not None:
            candidates.update(device.config_entries)
    entry_ids = {e for e in candidates if isinstance(domain_data.get(e), OcleanCoordinator)}
    if not entry_ids:
        raise ServiceValidationError("No Oclean toothbrush in the target")
    if len(entry_ids) > 1:
        raise ServiceValidationError("Target exactly one Oclean toothbrush, the target holds several")
    return domain_data[entry_ids.pop()]


def _register_get_sessions(hass: HomeAssistant) -> None:
    """Register oclean_ble.get_sessions once per domain."""
    if hass.services.has_service(DOMAIN, SERVICE_GET_SESSIONS):
        return

    async def _handle_get_sessions(call: ServiceCall) -> dict[str, object]:
        """Return the recent sessions the integration has read from one brush."""
        coordinator = _coordinator_for_call(hass, call)
        sessions = await coordinator.async_recent_sessions(call.data.get("start"), call.data.get("end"))
        return {"status": "ok", "sessions": sessions}

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SESSIONS,
        _handle_get_sessions,
        schema=GET_SESSIONS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


def _daily_poll_time_option(entry: ConfigEntry) -> str:
    """Configured daily poll time ("HH:MM:SS"), or "" when the interval is used."""
    if not entry.options.get(CONF_DAILY_POLL):
        return ""
    return str(entry.options.get(CONF_DAILY_POLL_TIME, DEFAULT_DAILY_POLL_TIME))


def _schedule_daily_poll(hass: HomeAssistant, entry: ConfigEntry, coordinator: OcleanCoordinator) -> None:
    """Daily mode: one scheduled poll per day (plus retries) instead of the interval."""
    t = coordinator.daily_poll_time
    if t is None:
        return
    entry.async_on_unload(
        async_track_time_change(hass, coordinator.async_daily_poll, hour=t.hour, minute=t.minute, second=t.second)
    )
    entry.async_on_unload(coordinator.async_shutdown_daily)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Oclean from a config entry."""
    await _attach_file_handler(hass)

    mac = entry.data[CONF_MAC_ADDRESS]
    device_name = entry.data.get(CONF_DEVICE_NAME, "Oclean")
    poll_interval = entry.options.get(
        CONF_POLL_INTERVAL,
        entry.data.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
    )

    poll_windows = entry.options.get(CONF_POLL_WINDOWS, "")
    post_brush_cooldown_h = int(entry.options.get(CONF_POST_BRUSH_COOLDOWN, DEFAULT_POST_BRUSH_COOLDOWN))
    # New entries carry True in entry.data; older ones lack the key and stay off.
    clear_after_import = bool(
        entry.options.get(CONF_CLEAR_AFTER_IMPORT, entry.data.get(CONF_CLEAR_AFTER_IMPORT, False))
    )
    daily_poll_time = _daily_poll_time_option(entry)

    _LOGGER.info(
        "Oclean integration v%s starting: mac=%s name=%s (HA %s)",
        _INTEGRATION_VERSION,
        mac,
        device_name,
        HA_VERSION,
    )
    _LOGGER.debug(
        "Oclean config: poll_interval=%s poll_windows=%r post_brush_cooldown_h=%d clear_after_import=%s daily_poll=%s",
        f"{poll_interval}s" if poll_interval > 0 else "manual (disabled)",
        poll_windows or "(none)",
        post_brush_cooldown_h,
        clear_after_import,
        daily_poll_time or "off",
    )

    coordinator = OcleanCoordinator(
        hass,
        mac,
        device_name,
        poll_interval,
        poll_windows=poll_windows,
        post_brush_cooldown_h=post_brush_cooldown_h,
        clear_after_import=clear_after_import,
        daily_poll_time=daily_poll_time,
    )

    _schedule_daily_poll(hass, entry, coordinator)

    # Register coordinator and set up platforms *before* the first poll so that
    # the poll service and all entities always exist, even when the device is
    # sleeping on HA startup.  Entities will show as unavailable until the first
    # successful poll.
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    # Global, cross-device custom-programme store (one per HA, shared by all
    # entries). Created + loaded on the first entry's setup.
    domain_data = hass.data.setdefault(DOMAIN, {})
    if "_programs" not in domain_data:
        program_store = CustomProgramStore(hass)
        await program_store.async_load()
        domain_data["_programs"] = program_store

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Listen for option updates (e.g. changed poll interval)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # Register the poll service once per domain (shared across all config entries)
    if not hass.services.has_service(DOMAIN, SERVICE_POLL):

        async def _handle_poll(call: ServiceCall) -> None:
            """Trigger an immediate BLE poll for one or all Oclean devices."""
            entry_id: str | None = call.data.get("entry_id")
            domain_data = hass.data.get(DOMAIN, {})
            if entry_id:
                coordinator = domain_data.get(entry_id)
                if coordinator and isinstance(coordinator, OcleanCoordinator):
                    await coordinator.async_poll_now()
            else:
                for key, value in domain_data.items():
                    if not key.startswith("_") and isinstance(value, OcleanCoordinator):
                        await value.async_poll_now()

        hass.services.async_register(
            DOMAIN,
            SERVICE_POLL,
            _handle_poll,
            schema=vol.Schema({vol.Optional("entry_id"): str}),
        )

        async def _handle_set_custom_scheme(call: ServiceCall) -> None:
            """Write a user-defined brush scheme (arbitrary pnum + steps)."""
            entry_id: str = call.data["entry_id"]
            pnum: int = call.data["pnum"]
            steps: list[tuple[int, int]] = [(s["gear"], s["duration"]) for s in call.data["steps"]]
            coordinator = hass.data.get(DOMAIN, {}).get(entry_id)
            if not isinstance(coordinator, OcleanCoordinator):
                raise ServiceValidationError(f"No Oclean device for entry_id {entry_id!r}")
            try:
                await coordinator.async_set_custom_scheme(pnum, steps)
            except ValueError as err:
                raise ServiceValidationError(str(err)) from err
            except BleakError as err:
                raise HomeAssistantError(f"Oclean device not reachable: {err}") from err

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_CUSTOM_SCHEME,
            _handle_set_custom_scheme,
            schema=vol.Schema(
                {
                    vol.Required("entry_id"): str,
                    vol.Required("pnum"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                    vol.Required("steps"): [
                        vol.Schema(
                            {
                                vol.Required("gear"): vol.All(vol.Coerce(int), vol.Range(min=1, max=41)),
                                vol.Required("duration"): vol.All(vol.Coerce(int), vol.Range(min=1, max=255)),
                            }
                        )
                    ],
                }
            ),
        )

        async def _handle_save_custom_program(call: ServiceCall) -> dict[str, int]:
            """Create/overwrite a global custom programme; return its pnum."""
            store: CustomProgramStore = hass.data[DOMAIN]["_programs"]
            name: str = call.data["name"]
            steps: list[tuple[int, int]] = [(s["gear"], s["duration"]) for s in call.data["steps"]]
            pnum: int | None = call.data.get("pnum")
            try:
                assigned = await store.async_save(name, steps, pnum)
            except ValueError as err:
                raise ServiceValidationError(str(err)) from err
            return {"pnum": assigned}

        hass.services.async_register(
            DOMAIN,
            SERVICE_SAVE_CUSTOM_PROGRAM,
            _handle_save_custom_program,
            schema=vol.Schema(
                {
                    vol.Required("name"): str,
                    vol.Required("steps"): [
                        vol.Schema(
                            {
                                vol.Required("gear"): vol.All(vol.Coerce(int), vol.Range(min=1, max=41)),
                                vol.Required("duration"): vol.All(vol.Coerce(int), vol.Range(min=1, max=255)),
                            }
                        )
                    ],
                    vol.Optional("pnum"): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                }
            ),
            supports_response=SupportsResponse.OPTIONAL,
        )

        async def _handle_delete_custom_program(call: ServiceCall) -> None:
            """Delete a global custom programme by pnum."""
            store: CustomProgramStore = hass.data[DOMAIN]["_programs"]
            await store.async_delete(call.data["pnum"])

        hass.services.async_register(
            DOMAIN,
            SERVICE_DELETE_CUSTOM_PROGRAM,
            _handle_delete_custom_program,
            schema=vol.Schema(
                {
                    vol.Required("pnum"): vol.All(
                        vol.Coerce(int), vol.Range(min=LEGACY_MIN_CUSTOM_PNUM, max=MAX_CUSTOM_PNUM)
                    )
                }
            ),
        )

    _register_get_sessions(hass)

    # Initial poll: best-effort and NON-BLOCKING.  Awaiting async_refresh() here
    # would stall HA startup by up to BLE_POLL_TOTAL_TIMEOUT + several connect
    # attempts while the BLE stack waits for a possibly-sleeping toothbrush,
    # triggering HA's "still starting / not everything available" warning.
    # Run it as a background task tied to the entry lifecycle instead so setup
    # returns immediately; entities stay unavailable until the poll succeeds
    # (on the configured interval or via a manual service call).  The task is
    # cancelled automatically on unload.
    entry.async_create_background_task(
        hass,
        coordinator.async_refresh(),
        name=f"{DOMAIN}_initial_refresh_{entry.entry_id}",
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        # Remove file handler and poll service only when no more entries remain
        remaining = [k for k in hass.data.get(DOMAIN, {}) if not k.startswith("_")]
        if not remaining:
            await _detach_file_handler(hass)
            hass.services.async_remove(DOMAIN, SERVICE_POLL)
            hass.services.async_remove(DOMAIN, SERVICE_SET_CUSTOM_SCHEME)
            hass.services.async_remove(DOMAIN, SERVICE_SAVE_CUSTOM_PROGRAM)
            hass.services.async_remove(DOMAIN, SERVICE_DELETE_CUSTOM_PROGRAM)
            hass.services.async_remove(DOMAIN, SERVICE_GET_SESSIONS)
            hass.data.get(DOMAIN, {}).pop("_programs", None)
    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update (e.g. poll interval change)."""
    await hass.config_entries.async_reload(entry.entry_id)
