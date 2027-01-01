"""Data models for the Oclean BLE integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class OcleanDeviceData:
    """Typed value object representing one coordinator data snapshot.

    Field names are intentionally identical to the DATA_* string constants in
    const.py so that the generic ``get()`` accessor can use ``getattr``
    without an extra mapping table.
    """

    battery: int | None = None
    battery_updated: int | None = None
    last_brush_score: int | None = None
    last_brush_duration: int | None = None
    last_brush_duration_scheduled: int | None = None
    last_brush_pressure: float | None = None
    last_brush_time: int | None = None
    brush_head_usage: int | None = None
    brush_head_days: int | None = None
    last_brush_areas: dict[str, int] | None = None
    last_brush_coverage: int | None = None
    last_brush_zone_levels: dict[str, int] | None = None
    last_brush_quadrants: dict[str, float] | None = None
    last_brush_pnum: int | None = None
    brush_mode: int | None = None
    model_id: str | None = None
    hw_revision: str | None = None
    sw_version: str | None = None
    last_brush_gesture_code: int | None = None
    last_brush_pressure_ratio: list[int] | None = None
    last_brush_pressure_code: int | None = None
    last_brush_gesture_array: list[int] | None = None
    last_brush_power_array: list[int] | None = None
    battery_voltage: int | None = None
    charging: bool | None = None
    stored_sessions: int | None = None
    last_poll: int | None = None

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        """Return the field value for *key*, or *default* when it is None.

        Allows generic sensor code to look up values by the same string
        constants (DATA_BATTERY = "battery", etc.) used throughout the
        integration, without knowing the concrete field names.
        """
        value = getattr(self, key, None)
        return value if value is not None else default

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OcleanDeviceData:
        """Construct an instance from the raw dict produced by the coordinator."""
        return cls(
            battery=data.get("battery"),
            battery_updated=data.get("battery_updated"),
            last_brush_score=data.get("last_brush_score"),
            last_brush_duration=data.get("last_brush_duration"),
            last_brush_duration_scheduled=data.get("last_brush_duration_scheduled"),
            last_brush_pressure=data.get("last_brush_pressure"),
            last_brush_time=data.get("last_brush_time"),
            brush_head_usage=data.get("brush_head_usage"),
            brush_head_days=data.get("brush_head_days"),
            last_brush_areas=data.get("last_brush_areas"),
            last_brush_coverage=data.get("last_brush_coverage"),
            last_brush_zone_levels=data.get("last_brush_zone_levels"),
            last_brush_quadrants=data.get("last_brush_quadrants"),
            last_brush_pnum=data.get("last_brush_pnum"),
            brush_mode=data.get("brush_mode"),
            model_id=data.get("model_id"),
            hw_revision=data.get("hw_revision"),
            sw_version=data.get("sw_version"),
            last_brush_gesture_code=data.get("last_brush_gesture_code"),
            last_brush_pressure_ratio=data.get("last_brush_pressure_ratio"),
            last_brush_pressure_code=data.get("last_brush_pressure_code"),
            last_brush_gesture_array=data.get("last_brush_gesture_array"),
            last_brush_power_array=data.get("last_brush_power_array"),
            battery_voltage=data.get("battery_voltage"),
            charging=data.get("charging"),
            stored_sessions=data.get("stored_sessions"),
            last_poll=data.get("last_poll"),
        )
