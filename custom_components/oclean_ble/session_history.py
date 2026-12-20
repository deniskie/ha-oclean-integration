"""Bounded list of recent brushing sessions, kept in the per-MAC store.

Backs the ``oclean_ble.get_sessions`` action. Pure functions: the coordinator
owns the list and persists it with the rest of its store.
"""

from __future__ import annotations

import datetime
import time
from collections.abc import Iterable
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .const import (
    DATA_LAST_BRUSH_COVERAGE,
    DATA_LAST_BRUSH_DURATION,
    DATA_LAST_BRUSH_DURATION_SCHEDULED,
    DATA_LAST_BRUSH_PNUM,
    DATA_LAST_BRUSH_SCORE,
    DATA_LAST_BRUSH_TIME,
    SESSION_HISTORY_DAYS,
    SESSION_HISTORY_MAX,
)

# Session field (DATA_* key) → key in the stored entry and in the response.
_FIELDS = {
    DATA_LAST_BRUSH_DURATION: "duration",
    DATA_LAST_BRUSH_DURATION_SCHEDULED: "duration_scheduled",
    DATA_LAST_BRUSH_SCORE: "score",
    DATA_LAST_BRUSH_COVERAGE: "coverage",
    DATA_LAST_BRUSH_PNUM: "pnum",
}


def _entry(session: dict[str, Any]) -> dict[str, Any]:
    """Stored form of a parsed session: its start ``ts`` plus the known fields."""
    entry: dict[str, Any] = {"ts": int(session[DATA_LAST_BRUSH_TIME])}
    for key, name in _FIELDS.items():
        value = session.get(key)
        if value is not None:
            entry[name] = value
    return entry


def prune(history: list[dict[str, Any]], now: float | None = None) -> list[dict[str, Any]]:
    """Oldest first, at most SESSION_HISTORY_DAYS old and SESSION_HISTORY_MAX long."""
    cutoff = (time.time() if now is None else now) - SESSION_HISTORY_DAYS * 86400
    kept = sorted((e for e in history if e["ts"] >= cutoff), key=lambda e: e["ts"])
    return kept[-SESSION_HISTORY_MAX:]


def merge_new_sessions(
    history: list[dict[str, Any]],
    sessions: Iterable[dict[str, Any]],
    threshold_ts: int,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Add the sessions newer than *threshold_ts* that the list does not hold yet.

    *threshold_ts* is the poll's ``count_threshold``, so a session counts here
    exactly when it counts as new brushing and is imported into statistics.
    A timestamp reported twice in one poll keeps its most complete record.

    A session already in the list gets the fields it lacks from a later, more
    complete report of the same timestamp, whatever the threshold: e.g. the
    full ``*B#`` record after a 13-byte inline record, or a late score push.
    """
    by_ts_known = {e["ts"]: e for e in history}
    by_ts: dict[int, dict[str, Any]] = {}
    filled: dict[int, dict[str, Any]] = {}
    for s in sessions:
        ts = int(s.get(DATA_LAST_BRUSH_TIME) or 0)
        if ts in by_ts_known:
            current = filled.get(ts, by_ts_known[ts])
            extra = {k: v for k, v in _entry(s).items() if k not in current}
            if extra:
                filled[ts] = {**current, **extra}
            continue
        if ts <= threshold_ts:
            continue
        if len(s) >= len(by_ts.get(ts, {})):
            by_ts[ts] = s
    if not by_ts and not filled:
        return history
    merged = [filled.get(e["ts"], e) for e in history]
    return prune(merged + [_entry(s) for s in by_ts.values()], now)


def load(stored: Any, plausible: Any) -> list[dict[str, Any]]:
    """Entries from the store that have a plausible integer ``ts``; others are dropped."""
    if not isinstance(stored, list):
        return []
    out = []
    for e in stored:
        if not isinstance(e, dict):
            continue
        ts = e.get("ts")
        if isinstance(ts, int) and not isinstance(ts, bool) and ts > 0 and plausible(ts):
            out.append(e)
    return prune(out)


def seed_from_last_session(last_session: dict[str, Any]) -> list[dict[str, Any]]:
    """Start the list from the stored last session (store written before the list existed)."""
    ts = last_session.get(DATA_LAST_BRUSH_TIME)
    if not isinstance(ts, int) or isinstance(ts, bool) or ts <= 0:
        return []
    return prune([_entry(last_session)])


def ha_time_zone(hass: Any) -> datetime.tzinfo | None:
    """Home Assistant's configured time zone; None (process local time) if unset or unknown.

    Read from ``hass.config.time_zone`` instead of ``dt_util.get_default_time_zone``
    (HA 2024.6+), because hacs.json still allows HA 2023.4.
    """
    name = getattr(getattr(hass, "config", None), "time_zone", None)
    if not isinstance(name, str) or not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def localize(value: datetime.datetime | None, tz: datetime.tzinfo | None) -> datetime.datetime | None:
    """A naive *value* read as wall-clock time in *tz* (process local time when None)."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=tz) if tz is not None else value.astimezone()


def to_response(
    history: list[dict[str, Any]],
    start: datetime.datetime | None = None,
    end: datetime.datetime | None = None,
    tz: datetime.tzinfo | None = None,
) -> list[dict[str, Any]]:
    """The sessions that started within [start, end], oldest first.

    ``started_at`` is in *tz* (HA's time zone), or process local time when None.
    """
    lo = start.timestamp() if start else None
    hi = end.timestamp() if end else None
    out = []
    for e in history:
        ts = e["ts"]
        if (lo is not None and ts < lo) or (hi is not None and ts > hi):
            continue
        item: dict[str, Any] = {"started_at": datetime.datetime.fromtimestamp(ts, tz).astimezone(tz).isoformat()}
        item.update({name: e[name] for name in _FIELDS.values() if name in e})
        if "duration_scheduled" in item:
            # Same value under the name philips_sonicare_ble and quip_ble use,
            # which toothbrush-card reads as the session's target length.
            item["routine_length"] = item["duration_scheduled"]
        out.append(item)
    return out
