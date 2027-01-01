"""Sensor entities for the Oclean Toothbrush integration."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_DEVICE_NAME,
    CONF_MAC_ADDRESS,
    DATA_BATTERY,
    DATA_BATTERY_UPDATED,
    DATA_BATTERY_VOLTAGE,
    DATA_BRUSH_HEAD_DAYS,
    DATA_BRUSH_HEAD_USAGE,
    DATA_BRUSH_MODE,
    DATA_DURATION_RATIO,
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
    DATA_STORED_SESSIONS,
    DATA_SW_VERSION,
    DOMAIN,
    SCHEME_NAMES,
    TOOTH_AREA_NAMES,
    ZONE_LEVEL_COVERED,
    ZONE_LEVEL_NONE,
    ZONE_LEVEL_SHORT,
)
from .coordinator import OcleanCoordinator
from .entity import OcleanEntity
from .protocol import format_hw_revision

_ZONE_LEVEL_NAMES: dict[int, str] = {
    ZONE_LEVEL_NONE: "not_brushed",
    ZONE_LEVEL_SHORT: "too_short",
    ZONE_LEVEL_COVERED: "covered",
}


def _get_areas(coordinator_data: dict | None) -> dict[str, int] | None:
    """Return the last_brush_areas dict, or None if unavailable or wrong type."""
    if coordinator_data is None:
        return None
    areas = coordinator_data.get(DATA_LAST_BRUSH_AREAS)
    return areas if isinstance(areas, dict) else None


# Session-derived keys: only populated from parsed brush session notifications.
# After the first session is received (DATA_LAST_BRUSH_TIME is set), any of
# these keys that remain None are structurally unsupported by the device protocol.
_SESSION_DERIVED_KEYS: frozenset[str] = frozenset(
    {
        DATA_LAST_BRUSH_DURATION,
        DATA_LAST_BRUSH_PRESSURE,
        DATA_LAST_BRUSH_AREAS,
        DATA_LAST_BRUSH_COVERAGE,
        DATA_LAST_BRUSH_PNUM,
        DATA_LAST_BRUSH_GESTURE_CODE,
        DATA_LAST_BRUSH_PRESSURE_RATIO,
        DATA_LAST_BRUSH_POWER_ARRAY,
    }
)

# APK target brushing duration in seconds (MineReportModel: timeLongRatio = timeLong / 240.0)
_TARGET_DURATION_S = 240


SENSOR_DESCRIPTIONS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key=DATA_BATTERY,
        translation_key=DATA_BATTERY,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:battery",
    ),
    SensorEntityDescription(
        key=DATA_LAST_BRUSH_SCORE,
        translation_key=DATA_LAST_BRUSH_SCORE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:star",
        # 0–100 dimensionless
    ),
    SensorEntityDescription(
        key=DATA_LAST_BRUSH_COVERAGE,
        translation_key=DATA_LAST_BRUSH_COVERAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:tooth",
        # Primary sensor (not diagnostic): coverage is a user-facing brushing-quality
        # metric alongside the score. 0–100 %: covered zones / 8 (per-zone share-based).
    ),
    # NOTE: DATA_LAST_BRUSH_DURATION is handled by OcleanDurationSensor below
    # (same description/unique_id, adds the scheduled programme length attribute).
    SensorEntityDescription(
        key=DATA_LAST_BRUSH_PRESSURE,
        translation_key=DATA_LAST_BRUSH_PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:gauge",
        entity_category=EntityCategory.DIAGNOSTIC,
        # 0–255 raw ADC value
    ),
    SensorEntityDescription(
        key=DATA_LAST_BRUSH_TIME,
        translation_key=DATA_LAST_BRUSH_TIME,
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-outline",
    ),
    SensorEntityDescription(
        key=DATA_BRUSH_HEAD_USAGE,
        translation_key=DATA_BRUSH_HEAD_USAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:toothbrush",
        # headUsedTimes from 0302 response: number of brushing sessions since last reset.
    ),
    SensorEntityDescription(
        key=DATA_BRUSH_HEAD_DAYS,
        translation_key=DATA_BRUSH_HEAD_DAYS,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="d",
        icon="mdi:calendar-sync",
        entity_category=EntityCategory.DIAGNOSTIC,
        # headUsedDays from 0302 response: calendar days since last brush-head reset.
    ),
    # Device settings – read from 0302 device-settings response
    SensorEntityDescription(
        key=DATA_BRUSH_MODE,
        translation_key=DATA_BRUSH_MODE,
        icon="mdi:tune",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Device information (diagnostic) – read from BLE Device Information Service (0x180A)
    SensorEntityDescription(
        key=DATA_MODEL_ID,
        translation_key=DATA_MODEL_ID,
        icon="mdi:identifier",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key=DATA_HW_REVISION,
        translation_key=DATA_HW_REVISION,
        icon="mdi:wrench",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key=DATA_SW_VERSION,
        translation_key=DATA_SW_VERSION,
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # NOTE: MAC Address is handled by OcleanMacSensor below (needs self._mac).
    SensorEntityDescription(
        key=DATA_LAST_POLL,
        translation_key=DATA_LAST_POLL,
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-check-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # 0303 STATE bytes 1-2 (not read by the app; meaning taken from logs).
    SensorEntityDescription(
        key=DATA_BATTERY_VOLTAGE,
        translation_key=DATA_BATTERY_VOLTAGE,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.MILLIVOLT,
        icon="mdi:battery-charging-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Record count from the 0307 *B# header: sessions the brush still stores.
    # The app clears them after each cloud upload (0202); the integration does not.
    SensorEntityDescription(
        key=DATA_STORED_SESSIONS,
        translation_key=DATA_STORED_SESSIONS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:database-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Gesture code: raw 0-3 value (APK: BrushRecordEntity.gesture). Disabled by
    # default — an exhaustive APK search found no 0-3 → meaning mapping, so the raw
    # value is not useful to most users (kept for research; enable manually if needed).
    SensorEntityDescription(
        key=DATA_LAST_BRUSH_GESTURE_CODE,
        translation_key=DATA_LAST_BRUSH_GESTURE_CODE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:hand-wave",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        # 0-3 raw value from 42-byte 0307 records (byte 30, 2-bit)
    ),
    # Pressure code: dominant-pressure-bucket level 0/50/60/70/80/90, replicating the
    # APK routine a.b.m14b over the pressureRatio buckets (higher = heavier pressure;
    # 0 = predominantly light). Diagnostic — the exact app label is unconfirmed.
    SensorEntityDescription(
        key=DATA_LAST_BRUSH_PRESSURE_CODE,
        translation_key=DATA_LAST_BRUSH_PRESSURE_CODE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:gauge",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # NOTE: DATA_LAST_BRUSH_PNUM is handled by OcleanSchemeSensor below (custom class).
    # NOTE: Duration Rating, Pressure Detail, and Power Distribution are custom sensors below.
)

# Description for the duration sensor (instantiated as OcleanDurationSensor so it
# can expose the scheduled programme length as an attribute).
_DURATION_DESCRIPTION = SensorEntityDescription(
    key=DATA_LAST_BRUSH_DURATION,
    translation_key=DATA_LAST_BRUSH_DURATION,
    device_class=SensorDeviceClass.DURATION,
    state_class=SensorStateClass.MEASUREMENT,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    suggested_unit_of_measurement=UnitOfTime.MINUTES,
    icon="mdi:timer",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Oclean sensor entities."""
    coordinator: OcleanCoordinator = hass.data[DOMAIN][entry.entry_id]
    mac = entry.data[CONF_MAC_ADDRESS]
    device_name = entry.data.get(CONF_DEVICE_NAME, "Oclean")

    entities: list[Any] = [
        _SENSOR_CLASSES.get(description.key, OcleanSensor)(coordinator, description, mac, device_name)
        for description in SENSOR_DESCRIPTIONS
    ]
    entities.append(OcleanBrushAreasSensor(coordinator, mac, device_name))
    entities.append(OcleanSchemeSensor(coordinator, mac, device_name))
    entities.extend(OcleanToothAreaSensor(coordinator, mac, device_name, zone_name) for zone_name in TOOTH_AREA_NAMES)
    entities.append(OcleanMacSensor(coordinator, mac, device_name))
    entities.append(OcleanRssiSensor(coordinator, mac, device_name))
    entities.append(OcleanDurationSensor(coordinator, mac, device_name))
    entities.append(OcleanDurationRatingSensor(coordinator, mac, device_name))
    entities.append(OcleanPressureDetailSensor(coordinator, mac, device_name))
    entities.append(OcleanPowerDistributionSensor(coordinator, mac, device_name))
    async_add_entities(entities)


class OcleanSensor(OcleanEntity, SensorEntity):
    """A single Oclean sensor entity."""

    def __init__(
        self,
        coordinator: OcleanCoordinator,
        description: SensorEntityDescription,
        mac: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator, mac, device_name, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the sensor value, or None if not yet available."""
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get(self.entity_description.key)
        if value is None:
            return None
        if self.entity_description.key == DATA_HW_REVISION:
            return format_hw_revision(value)  # "HH\x00\x0b\x00\x01" -> "HH 000B 0001" (issue #154)

        # Convert unix timestamp to datetime for timestamp sensors
        if self.entity_description.device_class == SensorDeviceClass.TIMESTAMP:
            try:
                return datetime.fromtimestamp(int(value)).astimezone()
            except (ValueError, TypeError, OSError):
                return None

        return value

    @property
    def available(self) -> bool:
        """Return True if coordinator is available or we have stale data."""
        data = self.coordinator.data
        if not self.coordinator.last_update_success:
            # Stay available if we have any cached value
            return data is not None and data.get(self.entity_description.key) is not None
        # If the device has reported at least one session but this session-derived
        # field is still None, the device protocol does not support it.
        return not (
            self.entity_description.key in _SESSION_DERIVED_KEYS
            and data is not None
            and data.get(DATA_LAST_BRUSH_TIME) is not None
            and data.get(self.entity_description.key) is None
        )


class OcleanBatterySensor(OcleanSensor):
    """Battery level plus ``last_updated``: when the level was last read from the brush.

    The brush sleeps most of the time and the sensor keeps its last value between
    polls, so the attribute shows how fresh the number is.
    """

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        ts = self.coordinator.data.get(DATA_BATTERY_UPDATED)
        if ts is None:
            return None
        try:
            return {"last_updated": datetime.fromtimestamp(int(ts)).astimezone().isoformat()}
        except (ValueError, TypeError, OSError):
            return None


class OcleanCoverageSensor(OcleanSensor):
    """Coverage sensor; on the Oclean One it also exposes the seconds per quadrant."""

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        quadrants = data.get(DATA_LAST_BRUSH_QUADRANTS) if data is not None else None
        return {"quadrant_seconds": quadrants} if isinstance(quadrants, dict) else None


#: Described sensors that add attributes; every other key uses OcleanSensor.
_SENSOR_CLASSES: dict[str, type[OcleanSensor]] = {
    DATA_BATTERY: OcleanBatterySensor,
    DATA_LAST_BRUSH_COVERAGE: OcleanCoverageSensor,
}


class OcleanBrushAreasSensor(OcleanEntity, SensorEntity):
    """Sensor showing how many tooth zones were cleaned in the last session.

    State: number of zones (0-8) with non-zero pressure during the last session.
    Attributes: per-zone pressure dict (zone_name → raw pressure 0-255) from the
      extended 0308 BLE record (bytes 20-27, BrushAreaType order), plus
      ``zone_levels`` (zone_name → covered / too_short / not_brushed), the same
      classification the coverage images use (#214).
    Zone names: upper_left_out/in, lower_left_out/in,
                upper_right_out/in, lower_right_out/in.
    """

    _attr_translation_key = "cleaned_zones"
    _attr_icon = "mdi:tooth-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: OcleanCoordinator,
        mac: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator, mac, device_name, DATA_LAST_BRUSH_AREAS)

    @property
    def native_value(self) -> int | None:
        """Return the number of zones with non-zero pressure."""
        areas = _get_areas(self.coordinator.data)
        if areas is None:
            return None
        return sum(1 for v in areas.values() if v > 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return per-zone values and their coverage level as state attributes."""
        areas = _get_areas(self.coordinator.data)
        if areas is None:
            return None
        levels = self.coordinator.data.get(DATA_LAST_BRUSH_ZONE_LEVELS)
        if not isinstance(levels, dict):
            return areas
        return {
            **areas,
            "zone_levels": {zone: _ZONE_LEVEL_NAMES.get(level, "not_brushed") for zone, level in levels.items()},
        }

    @property
    def available(self) -> bool:
        """Return True if coordinator is available or we have stale area data."""
        return self._session_field_available(_get_areas(self.coordinator.data))


class OcleanSchemeSensor(OcleanEntity, SensorEntity):
    """Sensor showing the brush scheme (programme) used in the last session.

    State: human-readable scheme name from SCHEME_NAMES, or the pNum as string
    if the programme ID is not in the lookup table.
    """

    _attr_translation_key = "last_scheme"
    _attr_icon = "mdi:clipboard-list"

    def __init__(
        self,
        coordinator: OcleanCoordinator,
        mac: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator, mac, device_name, DATA_LAST_BRUSH_PNUM)

    def _get_pnum(self) -> int | None:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get(DATA_LAST_BRUSH_PNUM)
        return int(value) if value is not None else None

    @property
    def native_value(self) -> str | None:
        """Return scheme name, or pNum as string if not in lookup table."""
        pnum = self._get_pnum()
        if pnum is None:
            return None
        return SCHEME_NAMES.get(pnum, str(pnum))

    @property
    def available(self) -> bool:
        """Return True if coordinator is available or we have stale pNum data."""
        return self._session_field_available(self._get_pnum())


class OcleanToothAreaSensor(OcleanEntity, SensorEntity):
    """Individual sensor for one tooth-zone pressure value from the last session.

    One instance is created per entry in TOOTH_AREA_NAMES (8 total).
    State: raw pressure value 0-255 for that zone (0 = not cleaned / no data).
    Source: last_brush_areas dict populated from 2604 BLE notifications.
    """

    _attr_icon = "mdi:tooth"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: OcleanCoordinator,
        mac: str,
        device_name: str,
        zone_name: str,
    ) -> None:
        super().__init__(coordinator, mac, device_name, f"tooth_area_{zone_name}")
        self._zone_name = zone_name
        self._attr_translation_key = f"zone_{zone_name}"

    @property
    def native_value(self) -> int | None:
        """Return the pressure value for this zone, or None if unavailable."""
        areas = _get_areas(self.coordinator.data)
        if areas is None:
            return None
        return areas.get(self._zone_name)

    @property
    def available(self) -> bool:
        """Return True if coordinator is available or we have stale area data."""
        return self._session_field_available(_get_areas(self.coordinator.data))


class OcleanDurationRatingSensor(OcleanEntity, SensorEntity):
    """Today's brushing time against the app's daily target of 240 s.

    State: percentage 0-100 (capped), round(today's total / 240 * 100).
    Source: APK 4.0.8 MineReportModel.java:83-97 — per day, timeLongRatio =
    sum of all sessions' timeLong / 240 (issue #154). Not a per-session value.
    """

    _attr_translation_key = DATA_DURATION_RATIO
    _attr_icon = "mdi:timer-check"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator: OcleanCoordinator, mac: str, device_name: str) -> None:
        super().__init__(coordinator, mac, device_name, DATA_DURATION_RATIO)

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return min(100, round(self.coordinator.daily_brush_seconds() / _TARGET_DURATION_S * 100))

    @property
    def available(self) -> bool:
        return self.coordinator.data is not None


class OcleanPressureDetailSensor(OcleanEntity, SensorEntity):
    """Sensor exposing the 5-segment pressure ratio from 42-byte session records.

    State: average of the 5 pressure-ratio values.
    Attributes: per-segment values (segment_1 through segment_5).
    Source: APK BrushRecordEntity.pressureRatio — bytes 11-15 of 0307 record.
    """

    _attr_translation_key = DATA_LAST_BRUSH_PRESSURE_RATIO
    _attr_icon = "mdi:gauge-low"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Disabled by default: raw 5-bucket detail, superseded by the Pressure Level sensor.
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: OcleanCoordinator, mac: str, device_name: str) -> None:
        super().__init__(coordinator, mac, device_name, DATA_LAST_BRUSH_PRESSURE_RATIO)

    def _get_ratio(self) -> list[int] | None:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get(DATA_LAST_BRUSH_PRESSURE_RATIO)
        return value if isinstance(value, list) and len(value) == 5 else None

    @property
    def native_value(self) -> int | None:
        ratio = self._get_ratio()
        if ratio is None:
            return None
        return round(sum(ratio) / len(ratio))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        ratio = self._get_ratio()
        if ratio is None:
            return None
        return {f"segment_{i + 1}": v for i, v in enumerate(ratio)}

    @property
    def available(self) -> bool:
        return self._session_field_available(self._get_ratio())


class OcleanPowerDistributionSensor(OcleanEntity, SensorEntity):
    """Sensor exposing per-zone power levels (0-3) from 42-byte session records.

    State: number of zones with power > 0.
    Attributes: per-zone power values using TOOTH_AREA_NAMES, plus gesture_array.
    Source: APK BrushRecordEntity.gesture / powerArray — nibbles from bytes 30-32.
    """

    _attr_translation_key = DATA_LAST_BRUSH_POWER_ARRAY
    _attr_icon = "mdi:flash"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Disabled by default: per-zone 0-3 values whose meaning is unconfirmed in the APK.
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: OcleanCoordinator, mac: str, device_name: str) -> None:
        super().__init__(coordinator, mac, device_name, DATA_LAST_BRUSH_POWER_ARRAY)

    def _get_power(self) -> list[int] | None:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get(DATA_LAST_BRUSH_POWER_ARRAY)
        return value if isinstance(value, list) else None

    @property
    def native_value(self) -> int | None:
        power = self._get_power()
        if power is None:
            return None
        return sum(1 for v in power if v > 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        attrs: dict[str, Any] = {}
        power = self._get_power()
        if power is not None:
            # Map first 8 values to zone names, remaining as indexed
            for i, v in enumerate(power):
                if i < len(TOOTH_AREA_NAMES):
                    attrs[TOOTH_AREA_NAMES[i]] = v
                else:
                    attrs[f"zone_{i + 1}"] = v
        gesture_array = data.get(DATA_LAST_BRUSH_GESTURE_ARRAY)
        if isinstance(gesture_array, list):
            attrs["gesture_array"] = gesture_array
        return attrs if attrs else None

    @property
    def available(self) -> bool:
        return self._session_field_available(self._get_power())


class OcleanDurationSensor(OcleanSensor):
    """Duration sensor whose state is the REAL brushed time of the last session.

    Session records carry two durations: the scheduled programme length and the
    actually-brushed seconds (validDuration). The state holds the real time; the
    scheduled length is exposed as the `scheduled_duration_s` attribute so
    dashboards can render e.g. "31 s of 3:00 min".
    """

    def __init__(self, coordinator: OcleanCoordinator, mac: str, device_name: str) -> None:
        super().__init__(coordinator, _DURATION_DESCRIPTION, mac, device_name)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        scheduled = self.coordinator.data.get(DATA_LAST_BRUSH_DURATION_SCHEDULED)
        return {"scheduled_duration_s": scheduled} if scheduled is not None else None


class OcleanMacSensor(OcleanEntity, SensorEntity):
    """Diagnostic sensor exposing the device Bluetooth MAC address."""

    _attr_translation_key = "mac_address"
    _attr_icon = "mdi:bluetooth"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: OcleanCoordinator, mac: str, device_name: str) -> None:
        super().__init__(coordinator, mac, device_name, "mac_address")

    @property
    def native_value(self) -> str:
        return self._mac

    @property
    def available(self) -> bool:
        return True


class OcleanRssiSensor(OcleanEntity, SensorEntity):
    """Diagnostic sensor exposing the latest advertisement RSSI (signal strength).

    Read live from Home Assistant's Bluetooth registry (local adapter or ESPHome
    proxy) rather than from a BLE poll, so the value is available even between
    polls. Home Assistant already keeps the strongest recent advertisement across
    all scanners, so the state reflects the best-reachable proxy.

    Updates are event-driven: a passive Bluetooth callback refreshes the entity on
    every advertisement (no GATT connection, no extra battery cost — the brush
    broadcasts these anyway) in addition to coordinator updates. Attributes expose
    the chosen source proxy and the per-proxy RSSI, which is useful for placing a
    proxy and diagnosing weak-signal issues.
    """

    _attr_translation_key = "rssi"
    _attr_icon = "mdi:bluetooth-audio"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: OcleanCoordinator, mac: str, device_name: str) -> None:
        super().__init__(coordinator, mac, device_name, "rssi")

    async def async_added_to_hass(self) -> None:
        """Refresh live on every advertisement for this device (passive listen)."""
        await super().async_added_to_hass()
        self.async_on_remove(
            bluetooth.async_register_callback(
                self.hass,
                self._advertisement_callback,
                bluetooth.BluetoothCallbackMatcher(address=self._mac, connectable=False),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )

    @callback
    def _advertisement_callback(self, service_info: Any, change: Any) -> None:
        """Push a fresh state whenever a new advertisement arrives."""
        self.async_write_ha_state()

    @property
    def native_value(self) -> int | None:
        """Return the strongest recent advertisement RSSI, or None if unknown."""
        service_info = bluetooth.async_last_service_info(self.hass, self._mac, connectable=False)
        return service_info.rssi if service_info is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose the chosen source proxy and the RSSI seen by each proxy."""
        attrs: dict[str, Any] = {}
        info = bluetooth.async_last_service_info(self.hass, self._mac, connectable=False)
        if info is not None:
            attrs["source"] = info.source
        by_scanner: dict[str, int] = {}
        for device in bluetooth.async_scanner_devices_by_address(self.hass, self._mac, connectable=False):
            adv = device.advertisement
            if adv is None or adv.rssi is None:
                continue
            # Scanner objects expose either a friendly name or a source id;
            # fall back to "?" so the attribute key is always a string.
            name = getattr(device.scanner, "name", None) or getattr(device.scanner, "source", None)
            by_scanner[str(name) if name else "?"] = adv.rssi
        if by_scanner:
            attrs["by_scanner"] = by_scanner
        return attrs or None

    @property
    def available(self) -> bool:
        """Available whenever an advertisement has been seen for this MAC."""
        return bluetooth.async_last_service_info(self.hass, self._mac, connectable=False) is not None
