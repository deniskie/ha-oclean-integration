"""HA long-term statistics import for Oclean brush sessions."""

from __future__ import annotations

import datetime
import logging
from typing import TYPE_CHECKING, Any

from .const import (
    DATA_LAST_BRUSH_AREAS,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_PRESSURE,
    DATA_LAST_BRUSH_SCORE,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# Metrics exported to HA long-term statistics
# (data_key, statistic_name_suffix, unit_of_measurement)
_STAT_METRICS: tuple[tuple[str, str, str | None], ...] = (
    (DATA_LAST_BRUSH_SCORE, "brush_score", "%"),
    (DATA_LAST_BRUSH_DURATION, "brush_duration", "s"),
    (DATA_LAST_BRUSH_PRESSURE, "brush_pressure", None),
)


def _mean_metadata_kwargs() -> dict[str, Any]:
    """Return the StatisticMetaData kwargs describing how the mean is computed.

    HA 2025.8 replaced the boolean ``has_mean`` with ``mean_type``; passing the
    old flag logs a deprecation warning and stops working in HA 2026.11
    (issue #124). ``StatisticMeanType`` is absent on older cores, so fall back
    to ``has_mean`` there — all our series are plain arithmetic means.
    """
    try:
        from homeassistant.components.recorder.models import StatisticMeanType

        return {"mean_type": StatisticMeanType.ARITHMETIC}
    except ImportError:
        return {"has_mean": True}


def _unit_class(unit: str | None) -> str | None:
    """Return the recorder unit class for *unit* (issue #171).

    HA 2025.11 requires ``unit_class`` in StatisticMetaData and warns when it
    is missing. Derive it the way the recorder itself does: via the unit
    converter registered for the statistic unit (``s`` → duration, ``%``/None
    → unitless). Unknown units, or cores without the mapping, yield None.
    """
    try:
        from homeassistant.components.recorder.statistics import STATISTIC_UNIT_TO_UNIT_CONVERTER
    except ImportError:
        return None
    converter = STATISTIC_UNIT_TO_UNIT_CONVERTER.get(unit)
    return getattr(converter, "UNIT_CLASS", None) if converter is not None else None


def _unit_class_kwargs(metadata_cls: Any, unit: str | None) -> dict[str, Any]:
    """Return ``{"unit_class": ...}`` only on cores whose metadata schema knows it.

    ``STATISTIC_UNIT_TO_UNIT_CONVERTER`` predates the ``unit_class`` metadata
    key by years, so its presence says nothing about whether the recorder
    accepts the key. Older cores reject unknown StatisticMetaData keys, which
    would fail every import — check the TypedDict's own keys instead.
    """
    if "unit_class" not in getattr(metadata_cls, "__annotations__", {}):
        return {}
    return {"unit_class": _unit_class(unit)}


def _load_recorder_api():
    """Load recorder statistics API lazily (absent on some HA setups).

    Returns (StatisticData, StatisticMetaData, async_add_external_statistics)
    or None if the recorder component is unavailable.
    """
    try:
        from homeassistant.components.recorder.statistics import (
            StatisticData,
            StatisticMetaData,
            async_add_external_statistics,
        )

        return StatisticData, StatisticMetaData, async_add_external_statistics
    except ImportError:
        pass
    try:
        from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
        from homeassistant.components.recorder.statistics import async_add_external_statistics

        return StatisticData, StatisticMetaData, async_add_external_statistics
    except ImportError:
        return None


class StatisticsImportError(Exception):
    """The recorder rejected rows. *new_ts*: newest session of the failed import."""

    def __init__(self, message: str, new_ts: int) -> None:
        super().__init__(message)
        self.new_ts = new_ts


async def import_new_sessions(
    hass: HomeAssistant,
    mac_slug: str,
    device_name: str,
    sessions: list[dict[str, Any]],
    last_session_ts: int,
) -> int:
    """Import brush sessions newer than *last_session_ts* into HA long-term statistics.

    Uses recorder.statistics.async_add_external_statistics so that historical
    sessions (e.g. recorded while HA was offline) appear with their actual
    timestamps in HA energy/statistics graphs.

    Returns the updated last_session_ts (unchanged when no new sessions exist).
    Raises StatisticsImportError after trying every statistic when the recorder
    rejected any of them, so the caller does not delete the sessions on the brush.
    """
    errors: list[str] = []
    new_sessions = [s for s in sessions if s.get("last_brush_time", 0) > last_session_ts]
    if not new_sessions:
        _LOGGER.debug("Oclean no new sessions to import into statistics")
        return last_session_ts

    _LOGGER.debug("Oclean importing %d new session(s) into HA statistics:", len(new_sessions))
    for s in new_sessions:
        ts = s.get("last_brush_time", 0)
        _LOGGER.debug(
            "Oclean  → import ts=%d (%s)",
            ts,
            datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "n/a",
        )

    recorder_api = _load_recorder_api()
    if recorder_api is None:
        _LOGGER.debug("Oclean recorder statistics API not available; skipping history import")
        return last_session_ts
    StatisticData, StatisticMetaData, async_add_external_statistics = recorder_api

    from homeassistant.util import dt as dt_util

    for data_key, stat_suffix, unit in _STAT_METRICS:
        stat_rows: list[Any] = []
        for session in new_sessions:
            value = session.get(data_key)
            if value is None:
                continue
            ts = session["last_brush_time"]
            start_dt = datetime.datetime.fromtimestamp(ts, tz=dt_util.UTC).replace(minute=0, second=0, microsecond=0)
            stat_rows.append(StatisticData(start=start_dt, mean=float(value), state=float(value)))

        if not stat_rows:
            continue

        metadata = StatisticMetaData(
            **_mean_metadata_kwargs(),
            has_sum=False,
            name=f"Oclean {device_name} {stat_suffix.replace('_', ' ').title()}",
            source=DOMAIN,
            statistic_id=f"{DOMAIN}:{mac_slug}_{stat_suffix}",
            unit_of_measurement=unit,
            **_unit_class_kwargs(StatisticMetaData, unit),
        )
        try:
            async_add_external_statistics(hass, metadata, stat_rows)
        except Exception as err:  # noqa: BLE001
            errors.append(f"{stat_suffix}: {err!r}")
            continue
        _LOGGER.debug(
            "Oclean imported %d row(s) for statistic '%s:%s_%s'",
            len(stat_rows),
            DOMAIN,
            mac_slug,
            stat_suffix,
        )

    # Per-zone area pressures as individual statistics
    area_stats_by_zone: dict[str, list[Any]] = {}
    for session in new_sessions:
        areas = session.get(DATA_LAST_BRUSH_AREAS)
        if not isinstance(areas, dict):
            continue
        ts = session["last_brush_time"]
        start_dt = datetime.datetime.fromtimestamp(ts, tz=dt_util.UTC).replace(minute=0, second=0, microsecond=0)
        for zone_name, pressure in areas.items():
            area_stats_by_zone.setdefault(zone_name, []).append(
                StatisticData(start=start_dt, mean=float(pressure), state=float(pressure))
            )

    for zone_name, stat_rows in area_stats_by_zone.items():
        metadata = StatisticMetaData(
            **_mean_metadata_kwargs(),
            has_sum=False,
            name=f"Oclean {device_name} Area {zone_name.replace('_', ' ').title()}",
            source=DOMAIN,
            statistic_id=f"{DOMAIN}:{mac_slug}_area_{zone_name}",
            unit_of_measurement=None,
            **_unit_class_kwargs(StatisticMetaData, None),
        )
        try:
            async_add_external_statistics(hass, metadata, stat_rows)
        except Exception as err:  # noqa: BLE001
            errors.append(f"area {zone_name}: {err!r}")
            continue
        _LOGGER.debug(
            "Oclean imported %d row(s) for area statistic '%s:%s_area_%s'",
            len(stat_rows),
            DOMAIN,
            mac_slug,
            zone_name,
        )

    max_ts = max(s.get("last_brush_time", 0) for s in new_sessions)
    new_ts = max(max_ts, last_session_ts)
    if errors:
        raise StatisticsImportError("; ".join(errors), new_ts)
    return new_ts
