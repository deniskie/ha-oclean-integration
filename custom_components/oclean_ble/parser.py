"""Parser for Oclean BLE notification data."""

from __future__ import annotations

import calendar
import datetime
import json
import logging
import struct
import time
from collections.abc import Callable, Iterator
from typing import Any

from .const import (
    A1_PRESET_PLANS,
    AREA_COVERAGE_NORM_THRESHOLD,
    AREA_COVERAGE_ONE_THRESHOLD,
    BATTERY_VOLTAGE_MAX_MV,
    BATTERY_VOLTAGE_MIN_MV,
    COVERAGE_PRESSURE_THRESHOLD,
    DATA_AREA_REMIND,
    DATA_BATTERY,
    DATA_BATTERY_VOLTAGE,
    DATA_BRUSH_HEAD_DAYS,
    DATA_BRUSH_HEAD_MAX_MINUTES,
    DATA_BRUSH_HEAD_USAGE,
    DATA_BRUSH_MODE,
    DATA_BRUSH_PAUSE,
    DATA_CHARGING,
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
    DATA_OVER_PRESSURE,
    DATA_RAISE_WAKE,
    DATA_SESSION_LOCAL_TS,
    DATA_WAKE_UP_MODE,
    ONE_QUADRANTS,
    RESP_BRUSH_AREAS_T1,
    RESP_BRUSH_AREAS_Y3P,
    RESP_DEVICE_INFO,
    RESP_DEVICE_SETTINGS,
    RESP_EXTENDED_T1,
    RESP_INFO,
    RESP_INFO_T1,
    RESP_K3GUIDE,
    RESP_SCORE_T1,
    RESP_SESSION_META_T1,
    RESP_SESSION_META_Y3P,
    RESP_STATE,
    RESP_UNKNOWN_4B00,
    RESP_UNKNOWN_5400,
    STATE_BYTE0_CHARGING,
    STATE_BYTE0_DOCKED_FULL,
    STATE_BYTE0_NOT_CHARGING,
    TOOTH_AREA_NAMES,
    WAKE_UP_MODE_OFF,
    ZONE_LEVEL_COVERED,
    ZONE_LEVEL_NONE,
    ZONE_LEVEL_SHORT,
)

_LOGGER = logging.getLogger(__name__)

# Earliest plausible session year for any Oclean device.
_MIN_YEAR = 2015
#: Length of the full 0302 device-settings layout (APK C3367n0); shorter 0302
#: frames reuse byte 0 for other data (issue #161).
_DEVICE_SETTINGS_FULL_LEN = 32
# Base year used in Oclean's year encoding (device stores year - 2000).
_YEAR_2000 = 2000
# Minimum payload sizes for each binary record format.
_RUNNING_DATA_MIN_RECORD_SIZE = 18  # 0308 simple format (m5348m1)
_T1_MIN_SIZE = 12  # 0307 Type-1 push (need through byte 11 for pNum)
_T1_FULL_RECORD_SIZE = 42  # 0307 paginated m18f record (C3385w0_fallback.java)

# Public alias used by the coordinator for *B# multi-packet reassembly.
# Both C3385w0 (OCLEANY3M) and C3352g (OCLEANY3/OCLEANY3P) use 42-byte records.
T1_C3352G_RECORD_SIZE: int = _T1_FULL_RECORD_SIZE
#: Oclean SE (OCLEANY2) *B# record: 4-byte Unix timestamp instead of the 6-byte
#: date, otherwise the Air 1 layout – 2 bytes shorter (device logs, FW 1.0.0.7).
SE_RECORD_SIZE: int = 40
#: SE sessions dated before this year were stamped by a reset brush clock
#: (factory default 2016-05-27) and carry no usable date.
_SE_MIN_YEAR = 2020
_EXT_MIN_SIZE = 32  # 0308 extended format (AbstractC0002b.m37y)


def _parse_signed_byte(value: int) -> int:
    """Interpret a single byte as a signed int8 (-128..127)."""
    return value if value < 128 else value - 256


def _extract_nibbles(byte_val: int) -> list[int]:
    """Extract 4 × 2-bit values from one byte (APK: a.b.a / m13a).

    Index 0 = MSBits 7-6, index 3 = LSBits 1-0.  Each value is 0-3.
    Used to decode powerArray from bytes 30-32 of 42-byte 0307 records.
    """
    return [(byte_val >> (6 - 2 * i)) & 0x3 for i in range(4)]


def _build_utc_timestamp(device_dt: datetime.datetime, tz_offset_quarters: int) -> int:
    """Convert a device-local datetime and timezone offset to a UTC Unix timestamp.

    Args:
        device_dt: Device-local datetime (no tzinfo).
        tz_offset_quarters: Signed offset from UTC in 15-minute steps.
    """
    utc_dt = device_dt - datetime.timedelta(minutes=tz_offset_quarters * 15)
    return int(calendar.timegm(utc_dt.timetuple()))


def _build_area_stats(
    area_pressures: bytes,
    coverage_threshold: int = COVERAGE_PRESSURE_THRESHOLD,
    share_threshold: float | None = None,
) -> tuple[dict[str, int], int, int, int, dict[str, int]]:
    """Build per-zone dict, cleaned-zone count, average value, coverage % and zone levels.

    Two coverage modes:

    * **Absolute** (default): a zone counts as covered when its value exceeds
      ``coverage_threshold``.  Used by the raw-pressure paths (2604/021f/0308
      enrichment) with ``COVERAGE_PRESSURE_THRESHOLD`` (100, APK C2928q.java).
    * **Share-based**: when ``share_threshold`` is given, a zone counts as covered
      when its SHARE of the total (``value / sum``) is at least ``share_threshold``.
      Used by the gestureArray per-zone path (TYPE1 *B# records); callers pass
      ``AREA_COVERAGE_NORM_THRESHOLD / duration`` so this reproduces the official
      app's on-device formula ``norm = raw/sum * duration >= 9`` (APK C1793b.m3804z,
      i10 = getTimeLong).  See ``AREA_COVERAGE_NORM_THRESHOLD`` in const.py — the
      app's displayed % is a separate cloud field that cannot be reproduced offline.

    The zone levels (``ZONE_LEVEL_*``) use the same rule as the coverage, so the
    coverage diagram and the coverage sensor always agree: a zone is
    ``ZONE_LEVEL_COVERED`` exactly when it counts towards ``coverage_pct``.

    Returns:
        (area_dict, zones_cleaned, avg_value, coverage_pct, zone_levels)
    """
    area_dict: dict[str, int] = {name: int(area_pressures[i]) for i, name in enumerate(TOOTH_AREA_NAMES)}
    zones_cleaned = sum(1 for v in area_pressures if v > 0)
    total = sum(area_pressures)

    def _covered(v: int) -> bool:
        if share_threshold is not None:
            return total > 0 and v / total >= share_threshold
        return v > coverage_threshold

    zone_levels: dict[str, int] = {
        name: ZONE_LEVEL_COVERED if _covered(v) else (ZONE_LEVEL_SHORT if v > 0 else ZONE_LEVEL_NONE)
        for name, v in zip(TOOTH_AREA_NAMES, area_pressures, strict=True)
    }
    zones_covered = sum(1 for lvl in zone_levels.values() if lvl == ZONE_LEVEL_COVERED)
    avg_value = round(total / len(area_pressures))
    coverage_pct = round(zones_covered / len(area_pressures) * 100)
    return area_dict, zones_cleaned, avg_value, coverage_pct, zone_levels


# pressureCode output codes keyed by the dominant pressure bucket, replicating the
# APK routine a.b.m14b (smali a/b.smali). The 5 pressureRatio values are brushing
# amounts at 5 increasing pressure buckets (index 0 = lightest … 4 = heaviest).
_PRESSURE_CODE_SINGLE = {0: 60, 1: 60, 2: 70, 3: 80, 4: 90}  # unique dominant bucket
_PRESSURE_CODE_PAIR = {1: 50, 2: 50, 3: 60, 4: 60, 5: 70, 6: 70, 7: 80}  # two tied buckets, by index sum


def _pressure_code(values: list[int]) -> int:
    """Replicate the APK pressureCode algorithm (a.b.m14b) over the 5 pressureRatio
    values (bytes 11-15). Returns 0/50/60/70/80/90.

    The code summarises the *dominant* pressure bucket: a heavier dominant bucket
    yields a higher code. If the lightest bucket dominates strongly
    (``values[0] >= 85``) the code is 0 (predominantly light pressure). The exact
    user-facing label is not present in the APK; this faithfully reproduces the
    app's internal derivation from the pressure distribution.
    """
    if len(values) < 5 or values[0] >= 85:
        return 0
    # Indices of the maximum value (argmax; ties accumulate in ascending order).
    max_idx = [0]
    cur_max = values[0]
    for i in range(1, 5):
        if values[i] == cur_max:
            max_idx.append(i)
        elif values[i] > cur_max:
            max_idx = [i]
            cur_max = values[i]
    size = len(max_idx)
    if size == 1:
        return _PRESSURE_CODE_SINGLE.get(max_idx[0], 0)
    if size == 2:
        return _PRESSURE_CODE_PAIR.get(max_idx[0] + max_idx[1], 0)
    if size == 3:
        return 80
    return 90  # size 4 or 5


def _apply_m18f_metrics(
    result: dict[str, Any],
    record: bytes,
    duration_s: int,
    coverage_norm_threshold: int,
    raw_area_seconds: bool = False,
    include_gesture_power: bool = True,
) -> None:
    """Populate the per-session metrics shared by all three TYPE1 *B# record parsers.

    Same 42-byte m18f layout for OCLEANY3M / OCLEANY3 (C3385w0) and OCLEANY3P (C3352g):
      * gestureCode  – 2-bit value at byte 30 (APK a.b.a(byte30, 2))
      * pressureRatio – bytes 11-15, plus the derived pressureCode (APK a.b.m14b)
      * gestureArray – bytes 23-30 (8 per-zone values, padded to 12)
      * powerArray   – 2-bit nibbles of bytes 30-32 (APK m13a / a.b.a)
      * tooth-area coverage – share-based over bytes 23-30: a zone counts when
        ``raw / sum * duration >= coverage_norm_threshold`` (the on-device formula;
        ``duration`` = validDuration, see const.py). Bytes 11-15 are pressure, NOT areas (issue #109).
        With ``raw_area_seconds`` (app profiles with ``isNewValidBrushTime``) a
        zone counts when its raw value is >= ``coverage_norm_threshold`` seconds.
      * ``include_gesture_power=False``: handler g/i records have no gestureCode
        or powerArray (issue #154), so they are not reported.
    """
    pressure_ratio = list(record[11:16])
    result[DATA_LAST_BRUSH_PRESSURE_RATIO] = pressure_ratio
    result[DATA_LAST_BRUSH_PRESSURE_CODE] = _pressure_code(pressure_ratio)

    area_bytes = bytes(record[23:31])
    if 0xFF in area_bytes:
        # 0xFF is padding, not a zone time: short record (no gesture data) or a
        # misaligned record. Reporting it would show a 255 zone (issue #154).
        _LOGGER.debug("Oclean m18f: gesture bytes contain 0xFF padding, areas omitted: %s", area_bytes.hex())
        return

    if include_gesture_power:
        result[DATA_LAST_BRUSH_GESTURE_CODE] = (record[30] >> 2) & 0x3
        result[DATA_LAST_BRUSH_POWER_ARRAY] = (
            _extract_nibbles(record[30]) + _extract_nibbles(record[31]) + _extract_nibbles(record[32])
        )
    result[DATA_LAST_BRUSH_GESTURE_ARRAY] = list(record[23:31]) + [0, 0, 0, 0]

    if raw_area_seconds:
        share: float | None = None
        # a2/b.java: covered when raw >= threshold; _build_area_stats uses ">".
        area_dict, _zones_cleaned, _avg, coverage_pct, zone_levels = _build_area_stats(
            area_bytes, coverage_threshold=coverage_norm_threshold - 1
        )
    else:
        share = coverage_norm_threshold / duration_s if duration_s > 0 else None
        area_dict, _zones_cleaned, _avg, coverage_pct, zone_levels = _build_area_stats(
            area_bytes, share_threshold=share
        )
    if any(v > 0 for v in area_bytes):
        result[DATA_LAST_BRUSH_AREAS] = area_dict
        if share is not None or raw_area_seconds:
            result[DATA_LAST_BRUSH_COVERAGE] = coverage_pct
            result[DATA_LAST_BRUSH_ZONE_LEVELS] = zone_levels
        _LOGGER.debug(
            "Oclean m18f areas (8 zones, time/zone): %s coverage=%s",
            area_dict,
            coverage_pct if share is not None else "n/a",
        )


#: A run of at least this many 0xFF bytes terminates a *B# record (padding).
_T1_PAD_RUN = 7
#: Data bytes before the padding in a short record (date, pNum, durations, pressureRatio, 1 unused).
_T1_SHORT_RECORD_DATA = 17
_T1_SHORT_RECORD_SIZE = _T1_SHORT_RECORD_DATA + _T1_PAD_RUN


def _short_record_len(chunk: bytes) -> int | None:
    """Return the length of a short record at the start of *chunk*, else None.

    Full records are 42 bytes with the 0xFF padding at the very end (bytes
    35-41). Some sessions are stored as a short record (issue #154): 17 data
    bytes + 7× 0xFF = 24 bytes. A short record is recognised by a padding run
    that ends *before* byte 42 and is followed by a plausible year byte, i.e.
    the start of the next record. Only the known length counts: a full record
    that lost a packet also has its padding too early (22 bytes), and accepting
    it would hide the gap.
    """
    if chunk[_T1_SHORT_RECORD_DATA:_T1_SHORT_RECORD_SIZE] != b"\xff" * _T1_PAD_RUN:
        return None
    tail = chunk[_T1_SHORT_RECORD_SIZE:]
    if not tail.strip(b"\xff"):
        # Padding up to the end: a full record without gesture data, or the last
        # short record with filler behind it.
        return None if len(chunk) >= T1_C3352G_RECORD_SIZE else _T1_SHORT_RECORD_SIZE
    if tail[0] == 0xFF or tail[0] + _YEAR_2000 < _MIN_YEAR:
        return None  # next byte is no record start – keep the fixed layout
    return _T1_SHORT_RECORD_SIZE


def split_t1_records(buf: bytes, allow_short: bool = True, record_size: int = T1_C3352G_RECORD_SIZE) -> list[bytes]:
    """Split a reassembled *B# buffer into 42-byte records.

    Records are normally 42 bytes, but short records (24 bytes, no gesture /
    score data) occur in the same stream (issue #154). Fixed 42-byte slicing
    then shifts every following record. Short records are cut at their
    padding and right-padded with 0xFF to 42 bytes so the record parsers see
    their usual layout (score 0xFF = absent, gesture bytes 0xFF = absent).
    A trailing fragment that is neither a full nor a short record is dropped.

    *allow_short* = False slices fixed 42-byte records only. The short-record
    heuristic comes from OCLEANY3X (handler g/i, issue #154); the Y3P/Y3PD
    handler (g/e, ``w/b.e()``) always reads ``count × 42`` bytes, so a full
    record whose gesture bytes are 0xFF must not be cut there (issue #172).
    *record_size* is the fixed record length (40 for the Oclean SE); the
    short-record heuristic only applies to the 42-byte layout.
    """
    return [record for record, _end in iter_t1_records(buf, allow_short, record_size)]


def iter_t1_records(
    buf: bytes, allow_short: bool = True, record_size: int = T1_C3352G_RECORD_SIZE
) -> Iterator[tuple[bytes, int]]:
    """Yield ``(record, end offset in buf)``, see :func:`split_t1_records`."""
    pos = 0
    if record_size != T1_C3352G_RECORD_SIZE:
        allow_short = False
    while pos < len(buf):
        chunk = buf[pos : pos + record_size]
        short_len = _short_record_len(chunk) if allow_short else None
        if short_len is not None:
            pos += short_len
            yield chunk[:short_len] + b"\xff" * (T1_C3352G_RECORD_SIZE - short_len), pos
        elif len(chunk) == record_size:
            pos += record_size
            yield chunk, pos
        else:
            return


#: Length-prefixed record (APK g/v0) without its variable pressureProfile tail.
_LENGTH_PREFIXED_MIN_SIZE = 32


def split_length_prefixed_records(buf: bytes) -> list[bytes]:
    """Split a g/v0 session stream and rearrange each record into the 42-byte layout.

    Record layout (APK 4.0.8 androidx/fragment/app/q.java:542 ``H``; not yet
    confirmed from a device log, issue #233):

      bytes 0-1:   record length BE, including these two bytes
      bytes 2-19:  date, pNum, duration, validDuration, pressureRatio, unused,
                   time zone - same order as bytes 0-17 of the 42-byte record
      bytes 20-27: gestureArray (8 zones, seconds)
      byte  28:    score
      bytes 29-31: schemeType, busBrushing, crossNumber (not used)
      bytes 32-:   pressureProfile, variable length (not used)

    Returned records have the layout of :func:`parse_t1_c3385w0_record`; fields
    the device does not send are 0xFF. Splitting stops at an incomplete record
    or an impossible length, so fewer records than announced are returned.
    """
    return [record for record, _end in iter_length_prefixed_records(buf)]


def iter_length_prefixed_records(buf: bytes) -> Iterator[tuple[bytes, int]]:
    """Yield ``(record, end offset in buf)``, see :func:`split_length_prefixed_records`."""
    pos = 0
    while pos + 2 <= len(buf):
        size = int.from_bytes(buf[pos : pos + 2], "big")
        if size < _LENGTH_PREFIXED_MIN_SIZE or pos + size > len(buf):
            break
        raw = buf[pos : pos + size]
        record = bytearray(b"\xff" * T1_C3352G_RECORD_SIZE)
        record[0:18] = raw[2:20]
        record[23:31] = raw[20:28]
        record[33] = raw[28]
        pos += size
        yield bytes(record), pos


def is_undated_record(record: bytes, unix_time: bool = False, year_optional: bool = False) -> bool:
    """True for a record the brush stored without a valid clock.

    Such a session can never be imported, in contrast to a record this version
    fails to read. The brush keeps counting hours and days without a clock, so
    only month 0 or year 0 marks the record (issue #155: ``00 00 01 0d 1f 1e``).
    *unix_time*: 40-byte records of the Oclean SE / One. *year_optional*: stream
    layout without a year (``parse_y3p_stream_record``), where year 0 is normal.
    """
    if not unix_time:
        return record[1] == 0 or (record[0] == 0 and not year_optional)
    timestamp_s = int.from_bytes(record[0:4], "big")
    return timestamp_s == 0xFFFFFFFF or datetime.datetime.fromtimestamp(timestamp_s, datetime.UTC).year < _SE_MIN_YEAR


def starts_with_dated_record(data: bytes, unix_time: bool = False) -> bool:
    """True when *data* starts with a plausible record date (any layout without length prefix).

    Shows that the record before *data* ended where it should: after a lost
    packet the next record start is somewhere else. *unix_time*: see
    :func:`is_undated_record`.
    """
    if unix_time:
        if len(data) < 4:
            return False
        timestamp_s = int.from_bytes(data[:4], "big")
        return timestamp_s <= time.time() + 86400 and not is_undated_record(data, unix_time=True)
    if len(data) < 6:
        return False
    year, month, day, hour, minute, second = data[:6]
    if year != 0 and not _MIN_YEAR <= year + _YEAR_2000 <= datetime.datetime.now().year + 1:
        return False
    try:
        # 2000 (leap year) stands in for the year missing in the OCLEANY3P stream layout.
        datetime.datetime(year + _YEAR_2000, month, day, hour, minute, second)
    except ValueError:
        return False
    return True


#: Oclean GMT offset table in minutes (1-based index, APK DateUtils.java:18). The brush
#: gets the index with the 0201 calibration and stamps it into every record.
TZ_OFFSETS_MIN: tuple[int, ...] = (
    *(-720, -660, -600, -540, -480, -420, -360, -300, -240, -210, -180, -120, -60),
    *(0, 60, 120, 180, 210, 240, 270, 300, 330, 345, 360, 390, 420, 480, 540, 570, 600, 660, 720, 780),
)
#: The app sends this index (GMT+8) when the phone's zone is not in the table
#: (DateUtils.java:142-154), so it says nothing about the clock.
_TZ_INDEX_UNKNOWN = 27


def oclean_tz_index(offset_minutes: int) -> int:
    """Return the 1-based Oclean timezone index closest to *offset_minutes*."""
    return min(range(len(TZ_OFFSETS_MIN)), key=lambda i: abs(TZ_OFFSETS_MIN[i] - offset_minutes)) + 1


def _record_timestamp(device_dt: datetime.datetime, tz_index: int) -> int:
    """Unix time of a 42-byte record: local date plus the time zone index stored with it (byte 17).

    The app uses the same index (``androidx/fragment/app/q.java:377``). Without a
    usable one, or when it is the index the calibration sends for Home Assistant's
    zone on that date (rounded for zones missing in the table, e.g. UTC+10:30), the
    date is read in Home Assistant's zone.
    """
    offset = device_dt.astimezone().utcoffset()
    local_index = oclean_tz_index(int(offset.total_seconds() // 60) if offset is not None else 0)
    if tz_index not in (_TZ_INDEX_UNKNOWN, local_index) and 1 <= tz_index <= len(TZ_OFFSETS_MIN):
        return calendar.timegm(device_dt.timetuple()) - TZ_OFFSETS_MIN[tz_index - 1] * 60
    return local_timestamp(device_dt)


def local_timestamp(device_dt: datetime.datetime) -> int:
    """Unix time of a date without a time zone, read in Home Assistant's own zone."""
    return int(time.mktime(device_dt.timetuple()))


def _record_time(device_dt: datetime.datetime, tz_index: int) -> dict[str, Any]:
    """Session time of a 42-byte record.

    When the record's zone is not Home Assistant's, the time read in the local
    zone is added: older versions stored that one, and the 13-byte inline form
    of the same record has no zone, so the coordinator needs it to recognise
    the session.
    """
    timestamp_s = _record_timestamp(device_dt, tz_index)
    local = local_timestamp(device_dt)
    result: dict[str, Any] = {DATA_LAST_BRUSH_TIME: timestamp_s}
    if local != timestamp_s:
        result[DATA_SESSION_LOCAL_TS] = local
    return result


def _device_datetime(
    year_byte: int,
    month: int,
    day: int,
    hour: int,
    minute: int,
    second: int,
) -> datetime.datetime:
    """Build a device-local datetime from a year-2000-encoded byte.

    Raises ValueError if the resulting year predates the first Oclean devices,
    which is caught by each parser's existing except block.
    """
    year = year_byte + _YEAR_2000
    if year < _MIN_YEAR:
        raise ValueError(f"implausible year {year} (byte={year_byte:#04x})")
    return datetime.datetime(year, month, day, hour, minute, second)


def parse_notification(data: bytes) -> dict[str, Any]:
    """Parse a BLE notification from the Oclean device.

    Dispatches to the appropriate handler via the ``_PARSERS`` registry
    (Strategy pattern). Unknown data is logged as hex for empirical
    analysis during testing.
    """
    if len(data) < 2:
        _LOGGER.debug("Oclean notification too short: %s", data.hex())
        return {}

    handler = _PARSERS.get(data[:2])
    if handler is not None:
        return handler(data[2:])

    # Try JSON fallback (brush session data may arrive as JSON string)
    try:
        text = data.decode("utf-8").strip()
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            _LOGGER.debug("Oclean JSON notification: %s", parsed)
            return _map_json_brush_data(parsed)
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass

    # OCLEANY3MH score+session record: dynamic prefix where byte 0 = score.
    # Structural fingerprint: data[1:3] == 0x03 0x03, data[4:9] == ff×5.
    # data[3] varies (observed: 0x03 for older sessions, 0x00 for recent ones).
    # Confirmed format (empirical logs + APK C3385w0_fallback.java):
    #   byte  0:   score (0-100)
    #   bytes 1-3: 03 03 XX  (XX = session-age indicator, varies)
    #   bytes 4-8: ff×5  (separator)
    #   byte  9:   year_base (+2000)
    #   byte 10:   month
    #   byte 11:   day
    #   byte 12:   hour
    #   byte 13:   minute
    #   byte 14:   second
    #   byte 15:   pNum
    #   bytes 16-17: duration BE (seconds)
    #   bytes 18-19: validDuration BE (seconds)
    if len(data) >= 20 and data[1] == 0x03 and data[2] == 0x03 and data[4:9] == b"\xff\xff\xff\xff\xff":
        return _parse_xx03_session_record(data)

    # Unknown format – log raw hex for debugging/empirical analysis
    _LOGGER.debug(
        "Oclean unknown notification type 0x%s, raw: %s",
        data[:2].hex().upper(),
        data.hex(),
    )
    return {}


def _parse_xx03_session_record(data: bytes) -> dict[str, Any]:
    """Parse an OCLEANY3MH score+session record with a dynamic 2-byte prefix.

    Called from parse_notification() when the structural fingerprint matches
    (data[1:3] == 0x03 0x03, data[4:9] == ff×5).  The full raw notification
    is passed (not stripped), so byte indices here are absolute.

    Confirmed via empirical logs (issue #19):
      - 0x3A at byte 0 = score 58  (user-confirmed against Oclean app)
      - year_base 0x1A at byte 9 = 2026, M/D/H/Min/S at bytes 10-14

    Score of 0x00 or > 100 is omitted (not yet available or device placeholder).
    """
    try:
        year_base = data[9]
        year = year_base + _YEAR_2000
        if year < _MIN_YEAR:
            _LOGGER.debug("Oclean XX03 record: implausible year_base 0x%02x, raw: %s", year_base, data.hex())
            return {}

        month, day, hour, minute, second = data[10], data[11], data[12], data[13], data[14]
        device_dt = datetime.datetime(year, month, day, hour, minute, second)
        timestamp_s = int(time.mktime(device_dt.timetuple()))

        result: dict[str, Any] = {
            DATA_LAST_BRUSH_TIME: timestamp_s,
            DATA_LAST_BRUSH_PNUM: int(data[15]),
        }

        score = data[0]
        if 0 < score <= 100:
            result[DATA_LAST_BRUSH_SCORE] = score

        # NOTE: validDuration (the real brushed time) is only applied on the
        # verified m18f/C3385w0 layout – see _real_duration_s. This record's
        # field order is not confirmed, so bytes 16-17 stay the duration.
        duration = (data[16] << 8) | data[17]
        if duration > 0:
            result[DATA_LAST_BRUSH_DURATION] = duration

        _LOGGER.debug(
            "Oclean XX03 session record parsed: ts=%d score=%s pNum=%d duration=%s (raw: %s)",
            timestamp_s,
            result.get(DATA_LAST_BRUSH_SCORE, "n/a"),
            result[DATA_LAST_BRUSH_PNUM],
            result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
            data.hex(),
        )
        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean XX03 record parse error: %s (raw: %s)", err, data.hex())
        return {}


def _parse_state_response(payload: bytes) -> dict[str, Any]:
    """Parse a 0303 state response payload (bytes after the 2-byte type marker).

    Observed byte layout on Oclean X (response to CMD_QUERY_STATUS 0303):
      byte 0: charging state – 0x01 on the charger, 0x02 off it (APK 4.0.8
              g/i.java:1620 → onChargingStateChange; confirmed on OCLEANY3M),
              0x03 on the dock with a full battery → not charging.
              Like the app, it is only taken when byte 3 (capacity) is > 0.
      bytes 1-2: battery voltage in mV, big-endian. The app does not read them
                 (it takes only byte 0 = status and byte 3 = capacity); the meaning
                 comes from logs, where the value rises with byte 3 on every device
                 (0x0e30 = 3632 mV at 22 %, 0x109a = 4250 mV at 100 %).
      byte 3: battery % (confirmed: matches GATT Battery Characteristic read)
      bytes 4-5: unknown (observed: 0x00-0x0d 0x00)

    Note: last_brush_score and last_brush_duration are NOT available from the
    STATE (0303) notification. They arrive via the INFO response (0308) path
    when the device has completed brush sessions.
    """
    result: dict[str, Any] = {}

    if len(payload) < 1:
        _LOGGER.debug("Oclean STATE response too short: %s", payload.hex())
        return result

    # byte 3 = battery level (confirmed: matches GATT Battery Characteristic read).
    if len(payload) >= 4:
        batt = int(payload[3])
        if 0 <= batt <= 100:
            result[DATA_BATTERY] = batt
        # The app treats capacity <= 0 as an error, not as a charging state.
        if batt > 0:
            if payload[0] == STATE_BYTE0_CHARGING:
                result[DATA_CHARGING] = True
            elif payload[0] in (STATE_BYTE0_NOT_CHARGING, STATE_BYTE0_DOCKED_FULL):
                result[DATA_CHARGING] = False

    # bytes 1-2 = battery voltage in mV (big-endian). Values outside a Li-ion
    # cell's range mean a different layout and are dropped.
    if len(payload) >= 3:
        millivolts = (payload[1] << 8) | payload[2]
        if BATTERY_VOLTAGE_MIN_MV <= millivolts <= BATTERY_VOLTAGE_MAX_MV:
            result[DATA_BATTERY_VOLTAGE] = millivolts

    _LOGGER.debug("Oclean STATE parsed: %s (raw: %s)", result, payload.hex())

    # Log unknown bytes to help identify their purpose over time.
    # Enable via:  logger: logs: custom_components.oclean_ble: debug
    _LOGGER.debug(
        "Oclean STATE unknown bytes – b4-5=%s",
        payload[4:6].hex() if len(payload) >= 6 else "n/a",
    )

    return result


def _parse_info_response(payload: bytes) -> dict[str, Any]:
    """Parse a 0308 info response payload (CMD_QUERY_RUNNING_DATA).

    Two distinct record formats exist in the firmware:

    **Extended format** (AbstractC0002b.m37y – 32+ bytes):
      Identified by: payload[0] == 0 (high byte of BE uint16 length header)
      AND payload[1] >= 32 (minimum extended record size).
      Contains: timestamp, pNum, duration, validDuration, 5 pressure zones,
                tz offset, 8 tooth area pressures, score, schemeType, and more.

    **Simple format** (C3340b1.m5348m1 – 18 bytes):
      Identified by: payload[0] >= 1 (year-2000 for any date from 2001 onward).
      Contains: timestamp, tz offset, week, pNum, blunt-teeth count, pressure raw.
    """
    _LOGGER.debug("Oclean INFO response raw payload: %s", payload.hex())

    # Extended format: byte 0 is the high byte of a BE uint16 record-length field.
    # For BLE payloads (MTU < 256 bytes) this is always 0; byte 1 is the actual length.
    # The simple format has byte 0 = year-2000 which is ≥ 24 for any current date.
    if len(payload) >= 2 and payload[0] == 0 and payload[1] >= 32 and len(payload) >= payload[1]:
        # Extended format confirmed – do NOT fall back to simple parser on failure.
        # Simple parser would misread the length header as year=2000, producing a
        # plausible-but-wrong timestamp while all richer fields remain empty.
        record = _parse_extended_running_data_record(payload)
        if record:
            return record
        _LOGGER.debug("Oclean INFO: extended format detected but parsing failed, raw: %s", payload.hex())
        return {}

    if len(payload) >= 2 and payload[0] == 0:
        # Byte 0 == 0 marks the extended-format header but payload[1] < 32 means
        # the device sent a short status/ack packet (no session record embedded).
        # Cannot be interpreted as simple format (simple format has year ≥ 24 at
        # byte 0).  Return silently – not an error.
        _LOGGER.debug("Oclean INFO: short status packet (%d bytes), no session data", len(payload))
        return {}

    # Simple 18-byte format
    record = _parse_running_data_record(payload)
    if record:
        return record

    _LOGGER.debug("Oclean INFO: could not parse payload, raw: %s", payload.hex())
    return {}


def _is_real_score(score: int) -> bool:
    """Return True for a record score byte (33) that holds a real score.

    0xFF means no score. 1 marks a session the firmware voided (too short or
    brushed mostly without motion): both very short sessions in our data, 11 s
    (#49) and 8 s (#137), carry score 1, the next longer one (26 s) 47. Neither
    is shown as a score.
    """
    return 1 < score <= 100


def _real_duration_s(scheduled_s: int, valid_s: int) -> int | None:
    """Return the real brushing seconds from a session record's duration pair.

    Session records carry TWO duration fields: the SCHEDULED programme length
    (constant per pnum) and validDuration = the actually-brushed seconds.
    Verified live on OCLEANY3MH (2026-07-03): a 180 s programme aborted after
    ~31 s stores scheduled=180, valid=31 — the sensor must report 31.

    Prefers valid when plausible (0 < valid <= scheduled); falls back to the
    scheduled value when the device leaves validDuration empty. Returns None
    when both are 0.

    SCOPE: applied on every parser sharing the 42-byte m18f layout —
    _parse_m18f_record, parse_t1_c3385w0_record, parse_t1_c3352g_record and
    parse_y3p_stream_record.

    Evidence (issue #137, OCLEANY3M, whole 32-session device buffer): bytes
    7-8 take only two values and follow pNum (pNum 0 -> 120, pNum 83 -> 150),
    while bytes 9-10 differ per session and are always <= bytes 7-8. The score
    tracks bytes 9-10, not 7-8:

        7-8 / 9-10 / score:  120/8/1   120/26/47   120/100/88   150/150/97

    A controlled 8-second run stored 120 / 8. Issue #111 shows the same shape
    on a real OCLEANY3P log (120 / 74), which is why the C3352g and Y3P stream
    parsers are included.

    NOT applied to _parse_xx03_session_record or
    _parse_extended_running_data_record: those are different record layouts
    and no capture of an aborted session exists for them yet.
    """
    if valid_s > 0 and (scheduled_s == 0 or valid_s <= scheduled_s):
        return valid_s
    if scheduled_s > 0:
        return scheduled_s
    return None


def _parse_m18f_record(record: bytes) -> dict[str, Any]:
    """Parse one full 42-byte m18f session record (paginated 0307 response).

    Byte layout confirmed from C3385w0_fallback.java (APK, DeviceType OCLEANY3M,
    C3385w0 mode=1, lines 1558-1705).

      byte  0:  year - 2000
      byte  1:  month
      byte  2:  day
      byte  3:  hour
      byte  4:  minute
      byte  5:  second
      byte  6:  pNum              (brush-scheme ID)
      bytes 7-8:  duration        (2-byte BE, SCHEDULED programme seconds)
      bytes 9-10: validDuration   (2-byte BE, REAL brushed seconds -> sensor)
      bytes 11-16: area1..area6   (tooth-area pressure bytes 1-6)
      byte 17:  reserved
      bytes 18-19: area7..area8   (tooth-area pressure bytes 7-8)
      bytes 20-32: gesture/power/pressure bitfield data
      byte 33:  score             (brush coverage score 0-100)
      byte 34:  point             (score rating, not used)
      bytes 35-41: reserved
    """
    if len(record) < _T1_FULL_RECORD_SIZE:
        return {}

    try:
        device_dt = _device_datetime(record[0], record[1], record[2], record[3], record[4], record[5])
        result: dict[str, Any] = {
            **_record_time(device_dt, record[17]),
            DATA_LAST_BRUSH_PNUM: int(record[6]),
        }
        timestamp_s = result[DATA_LAST_BRUSH_TIME]

        # bytes 7-8 = scheduled programme length, bytes 9-10 = real brushed time
        scheduled_s = (record[7] << 8) | record[8]
        real_s = _real_duration_s(scheduled_s, (record[9] << 8) | record[10])
        if real_s is not None:
            result[DATA_LAST_BRUSH_DURATION] = real_s
        if scheduled_s > 0:
            result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s

        # Score at byte 33 (0xFF = no data)
        score = record[33]
        if _is_real_score(score):
            result[DATA_LAST_BRUSH_SCORE] = score

        # pressureRatio: bytes 11-15 are time-distribution percentages (sum ≈ 100)
        # across 5 zone groups – NOT per-tooth area pressures.
        # Confirmed via Oclean Cloud API: pressureDistribution is always empty for
        # OCLEANY3M; the app uploads these as pressureRatio "#"-delimited strings.
        # Coverage = zone groups with ratio > 0 / 5 total groups × 100%.
        pressure_ratio = list(record[11:16])
        zones_active = sum(1 for v in pressure_ratio if v > 0)
        coverage_pct = round(zones_active / len(pressure_ratio) * 100)
        result[DATA_LAST_BRUSH_COVERAGE] = coverage_pct

        # APK m18f format (AbstractC0002b lines 203-322):
        # gestureCode:  2-bit value at byte 30 position 2 (APK: a.b.a(byte30, 2))
        # gestureArray: bytes 23-30 (8 values, padded to 12 with zeros)
        # powerArray:   2-bit nibbles from bytes 30-32 (APK: m13a / a.b.a)
        result[DATA_LAST_BRUSH_GESTURE_CODE] = (record[30] >> 2) & 0x3
        result[DATA_LAST_BRUSH_PRESSURE_RATIO] = pressure_ratio
        result[DATA_LAST_BRUSH_PRESSURE_CODE] = _pressure_code(pressure_ratio)
        result[DATA_LAST_BRUSH_GESTURE_ARRAY] = list(record[23:31]) + [0, 0, 0, 0]
        result[DATA_LAST_BRUSH_POWER_ARRAY] = (
            _extract_nibbles(record[30]) + _extract_nibbles(record[31]) + _extract_nibbles(record[32])
        )
        _LOGGER.debug("Oclean 0307 m18f record point=%d (raw byte 34, APK: not used)", record[34])
        _LOGGER.debug(
            "Oclean 0307 m18f research: gestureCode=%d gestureArray=%s powerArray=%s",
            result[DATA_LAST_BRUSH_GESTURE_CODE],
            result[DATA_LAST_BRUSH_GESTURE_ARRAY],
            result[DATA_LAST_BRUSH_POWER_ARRAY],
        )

        _LOGGER.debug(
            "Oclean 0307 m18f parsed: ts=%d pNum=%d duration=%s score=%s gestureCode=%d (raw: %s)",
            timestamp_s,
            result[DATA_LAST_BRUSH_PNUM],
            result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
            result.get(DATA_LAST_BRUSH_SCORE, "n/a"),
            result[DATA_LAST_BRUSH_GESTURE_CODE],
            record[:_T1_FULL_RECORD_SIZE].hex(),
        )
        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug(
            "Oclean m18f record parse error: %s (raw: %s)",
            err,
            record[:_T1_FULL_RECORD_SIZE].hex() if len(record) >= _T1_FULL_RECORD_SIZE else record.hex(),
        )
        return {}


def parse_t1_c3385w0_record(
    record: bytes,
    coverage_norm_threshold: int = AREA_COVERAGE_NORM_THRESHOLD,
    *,
    raw_area_seconds: bool = False,
    include_gesture_power: bool = True,
) -> dict[str, Any]:
    """Parse one 42-byte session record for OCLEANY3M / OCLEANY3 (C3385w0 class).

    Used by OCLEANY3M (Oclean X) and OCLEANY3 (Oclean X Pro) when the coordinator
    reassembles the continuation packets from a ``0307 *B# count`` notification
    sequence with a non-zero year_base byte (byte 0 != 0x00).

    Byte layout (confirmed from real OCLEANY3MH device log + APK C3385w0_fallback.java):
      byte  0:   year_base (full_year − 2000)              ✓
      byte  1:   month (1-12)                              ✓
      byte  2:   day   (1-31)                              ✓
      byte  3:   hour  (0-23)                              ✓
      byte  4:   minute (0-59)                             ✓
      byte  5:   second (0-59)                             ✓
      byte  6:   pNum (brush-scheme ID)                    ✓
      bytes 7-8: duration BE uint16 (SCHEDULED programme seconds) ✓
      bytes 9-10: validDuration BE (REAL brushed seconds -> sensor) ✓ verified 2026-07-03
      bytes 11-15: pressureRatio[0..4] (5 pressure buckets) ✓ NOT tooth-zone areas
      byte 16:   discarded by APK (not an area byte)       ✓ APK L1620 result not assigned
      byte 17:   timezone index → getTimeZoneString()      ✓ APK L1638+L1812, see _record_timestamp
      bytes 23-30: gestureArray[0..7] (8 per-zone values)   ✓ APK m18f = getTime12()
                   the per-zone tooth-area source (raw values; see coverage note)
      byte 30:   gestureCode (2-bit value at a.b.a(·, 2))  ✓ APK-confirmed
                 + powerArray nibbles a.b.a(·, 0/1/3)
      bytes 31-32: powerArray nibble source                ✓ APK-confirmed
      byte 33:   score (0-100, 0xFF = absent)              ✓
      byte 34:   point (not used as sensor)                ✓ APK-confirmed
      bytes 35-41: reserved                                ?

    Identical layout to ``parse_t1_c3352g_record``. Earlier versions wrongly read
    the tooth-area coverage from bytes 11-15 (pressureRatio), which made a
    perfectly-scored session look unbalanced (issue #109). The real per-zone
    coverage is the 8-value gestureArray at bytes 23-30.

    All out-of-range values are silently omitted from the result.
    """
    if len(record) < T1_C3352G_RECORD_SIZE:
        _LOGGER.debug("Oclean C3385w0 record too short (%d bytes): %s", len(record), record.hex())
        return {}

    year_base = record[0]
    year = year_base + _YEAR_2000
    if year < _MIN_YEAR:
        _LOGGER.debug(
            "Oclean C3385w0 record: implausible year_base 0x%02x (year %d < %d), raw: %s",
            year_base,
            year,
            _MIN_YEAR,
            record[:T1_C3352G_RECORD_SIZE].hex(),
        )
        return {}

    try:
        month = record[1]
        day = record[2]
        hour = record[3]
        minute = record[4]
        second = record[5]

        device_dt = datetime.datetime(year, month, day, hour, minute, second)

        result: dict[str, Any] = _record_time(device_dt, record[17])
        timestamp_s = result[DATA_LAST_BRUSH_TIME]

        result[DATA_LAST_BRUSH_PNUM] = int(record[6])

        # bytes 7-8 = scheduled programme length, bytes 9-10 = real brushed time
        scheduled_s = (record[7] << 8) | record[8]
        real_s = _real_duration_s(scheduled_s, (record[9] << 8) | record[10])
        if real_s is not None:
            result[DATA_LAST_BRUSH_DURATION] = real_s
        if scheduled_s > 0:
            result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s

        score = record[33]
        if _is_real_score(score):
            result[DATA_LAST_BRUSH_SCORE] = score

        # The app normalises by timeLong = validDuration (og/a.java:379, a2/b.java:244-257).
        _apply_m18f_metrics(
            result, record, real_s or 0, coverage_norm_threshold, raw_area_seconds, include_gesture_power
        )

        _LOGGER.debug(
            "Oclean C3385w0 record parsed: ts=%d pNum=%d duration=%s score=%s (raw: %s)",
            timestamp_s,
            result[DATA_LAST_BRUSH_PNUM],
            result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
            result.get(DATA_LAST_BRUSH_SCORE, "n/a"),
            record[:T1_C3352G_RECORD_SIZE].hex(),
        )
        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug(
            "Oclean C3385w0 record parse error: %s (raw: %s)",
            err,
            record[:T1_C3352G_RECORD_SIZE].hex() if len(record) >= T1_C3352G_RECORD_SIZE else record.hex(),
        )
        return {}


# The app adds round(random() * 3) to the local score; we always take the maximum.
_A1_SCORE_RANDOM_MAX = 3


def _f32(value: float) -> float:
    """Round to IEEE single precision, as the app's float arithmetic does."""
    return struct.unpack("f", struct.pack("f", value))[0]


def _a1_level_offset(levels: str, p0: int) -> int:  # noqa: C901 – 1:1 port of APK og/b.java, kept branch-for-branch
    """Offset ``k`` from og/b.java c(): plan gear levels vs. light-pressure share p0."""
    has1, has2, has3 = "1" in levels, "2" in levels, "3" in levels
    k = 0
    if has1 and has2 and has3:
        if p0 > 21:
            k = 21
        elif 11 <= p0 < 21:
            k = 10
        elif 7 <= p0 < 10:
            k = 6
    elif has1 and has2:
        if 7 <= p0 < 21:
            k = 6
        elif p0 > 21:
            k = 21
    elif has1 and has3:
        if 7 <= p0 < 10:
            k = 6
        elif p0 > 10:
            k = 10
    elif has2 and has3:
        if 11 <= p0 < 21:
            k = 10
        elif p0 > 21:
            k = 21
    elif has1:
        k = 6 if p0 > 6 else 0
    elif has2:
        k = 21 if p0 > 21 else 0
    elif has3 and p0 > 10:
        k = 10
    return k


def a1_local_score(
    pnum: int, duration_s: int, valid_s: int, pressure_ratio: list[int], gesture_code: int
) -> int | None:
    """Session score the official app computes locally for the Air 1 family (issue #162).

    The A1 record carries no score. The app (APK 4.0.8 og/b.java ``c()``,
    called from og/a mode 0 for OCLEANA1-A1D; same code in 4.0.4 smali
    kg/b.smali) derives it from the duration share, the pressure buckets,
    the gestureCode and the gear levels of the programme. It adds
    ``round(random() * 3)``; we add the maximum 3, so the value is at most
    3 points above the app's. Returns None for a zero duration.
    """
    if duration_s <= 0:
        return None
    plan = A1_PRESET_PLANS.get(pnum) if pnum < 230 else None
    if pnum < 230:
        # app: h() falls back to plan 0 when the pNum has no plan
        times, gears = plan or A1_PRESET_PLANS[0]
        time_long = times if duration_s > 300 and duration_s != times else duration_s
        valid = min(valid_s, time_long)
        f_min = _f32(valid / time_long)
    else:
        # custom programme: the app uses its own plan length; the record's duration stands in
        gears = ()
        valid = min(valid_s, duration_s)
        f_min = _f32(min(valid, 120) / 120)
    if valid <= 5:
        return 1

    total = sum(pressure_ratio[:5])
    if total == 0:
        score = int(_f32(_f32(f_min * 100) * _f32(0.95)))
        return min(score, 100)
    p0, p1, _p2, p3, p4 = (v * 100 // total for v in pressure_ratio[:5])
    if p0 >= 85:
        return 1

    levels = "".join(dict.fromkeys(str((g - 1) // 4 + 1) for g in gears))
    k = _a1_level_offset(levels, p0)
    c015, c01, c02 = _f32(0.15), _f32(0.1), _f32(0.2)
    if k == 0:
        f3 = _f32(f_min * _f32(0.95))
        inner = _f32(_f32(100 - _f32(p1 * c015)) - _f32(p3 * c015))
        base = int(_f32(inner - _f32(_f32(p4 * c02) * f3)))
    else:
        inner = _f32(100 - _f32(p1 * c015))
        inner = _f32(inner - _f32(p3 * c01))
        inner = _f32(inner - _f32(p4 * c015))
        inner = _f32(inner - (p0 - k))
        base = int(inner * (f_min * 0.95))
    return min(base + gesture_code // 20 + _A1_SCORE_RANDOM_MAX, 100)


def parse_a1_record(
    record: bytes,
    coverage_norm_threshold: int = AREA_COVERAGE_NORM_THRESHOLD,
    *,
    raw_area_seconds: bool = False,
    include_gesture_power: bool = True,
) -> dict[str, Any]:
    """Parse one 42-byte *B# session record of the Oclean Air 1 family (issue #162).

    APK 4.0.8 handler g/f mode 1 (OCLEANA1, A1a-A1d; g/f.java:884-1023). The
    record arrives on fbb90 in the same ``0307*B#`` stream as on the X family,
    but the layout differs after byte 16:

      bytes 0-5:   year-2000, month, day, hour, minute, second
      byte  6:     pNum
      bytes 7-8:   duration (scheduled, BE)
      bytes 9-10:  validDuration (BE)
      bytes 11-15: pressureRatio[0..4]
      byte  16:    read but discarded by the app
      byte  17:    time-zone index
      byte  18:    gestureCode (whole byte)
      bytes 19-29: gestureArray (11 values; the app appends a 0 -> 12 zones)
      bytes 30-32: powerArray (12 x 2 bit)
      bytes 33-41: not read by the app – there is **no score**; the app
                   computes one locally, see ``a1_local_score``

    No areas or coverage are derived, as in the app: the profile of A1-A1D
    has ``dentalCast = 0`` and ``hasPoint = false`` (fc/a.java), so the app
    hides the tooth diagram (MineReportActivity.java:819) and never maps the
    gestureArray to zones (xg/a.java:36-40). The raw arrays are kept for
    debugging only.
    """
    if len(record) < T1_C3352G_RECORD_SIZE:
        _LOGGER.debug("Oclean A1 record too short (%d bytes): %s", len(record), record.hex())
        return {}
    raw_hex = record[:T1_C3352G_RECORD_SIZE].hex()
    try:
        device_dt = _device_datetime(record[0], record[1], record[2], record[3], record[4], record[5])
    except (ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean A1 record: invalid date (%s), raw: %s", err, raw_hex)
        return {}

    result: dict[str, Any] = {
        **_record_time(device_dt, record[17]),
        DATA_LAST_BRUSH_PNUM: int(record[6]),
    }
    timestamp_s = result[DATA_LAST_BRUSH_TIME]
    scheduled_s = (record[7] << 8) | record[8]
    real_s = _real_duration_s(scheduled_s, (record[9] << 8) | record[10])
    if real_s is not None:
        result[DATA_LAST_BRUSH_DURATION] = real_s
    if scheduled_s > 0:
        result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s

    pressure_ratio = list(record[11:16])
    result[DATA_LAST_BRUSH_PRESSURE_RATIO] = pressure_ratio
    result[DATA_LAST_BRUSH_PRESSURE_CODE] = _pressure_code(pressure_ratio)
    result[DATA_LAST_BRUSH_GESTURE_CODE] = int(record[18])
    result[DATA_LAST_BRUSH_GESTURE_ARRAY] = list(record[19:30]) + [0]
    result[DATA_LAST_BRUSH_POWER_ARRAY] = (
        _extract_nibbles(record[30]) + _extract_nibbles(record[31]) + _extract_nibbles(record[32])
    )
    score = a1_local_score(record[6], scheduled_s, (record[9] << 8) | record[10], pressure_ratio, record[18])
    if score is not None:
        result[DATA_LAST_BRUSH_SCORE] = score
    _LOGGER.debug(
        "Oclean A1 record parsed: ts=%d pNum=%d duration=%s scheduled=%d tz=%d gestureCode=%d score=%s "
        "gestureArray=%s powerArray=%s pressureRatio=%s (raw: %s)",
        timestamp_s,
        result[DATA_LAST_BRUSH_PNUM],
        result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
        scheduled_s,
        record[17],
        record[18],
        score,
        result[DATA_LAST_BRUSH_GESTURE_ARRAY],
        result[DATA_LAST_BRUSH_POWER_ARRAY],
        pressure_ratio,
        raw_hex,
    )
    return result


def parse_se_record(record: bytes, **_kwargs: Any) -> dict[str, Any]:
    """Parse one 40-byte *B# session record of the Oclean SE (OCLEANY2).

    Layout from device logs (FW 1.0.0.7, Rev.D; 5 records cross-checked
    against known brushing times and durations). It is the Air 1 record
    (``parse_a1_record``) with the 6-byte date replaced by a 4-byte Unix
    timestamp, so every later field sits 2 bytes earlier:

      bytes 0-3:   Unix timestamp (BE, UTC) of the session start
      byte  4:     pNum
      bytes 5-6:   duration (scheduled programme length, BE)
      bytes 7-8:   validDuration (actually brushed, BE)
      bytes 9-13:  pressureRatio[0..4] (percent, sums to ~100)
      byte  14:    unknown (0xFF)
      byte  15:    time-zone index (same table as the 0201 calibration)
      byte  16:    gestureCode in the Air 1 layout (constant 0x5A so far)
      bytes 17-30: gesture/power arrays in the Air 1 layout (0xFF: not tracked)
      bytes 31-39: not used

    There is no score in the record; like the app for the Air 1 family, the
    score is computed locally (``a1_local_score``). The gesture byte is not
    trusted for the score (it never changed, not even for a 1 s run in the
    air). The SE reports no tooth zones, so no zone/coverage values.

    Sessions dated before 2020 were stamped by a reset brush clock (factory
    default 2016-05-27) and are dropped.
    """
    return _parse_unix_record(record, "SE", use_gesture_code=False)


def parse_one_record(record: bytes, **_kwargs: Any) -> dict[str, Any]:
    """Parse one 40-byte *B# session record of the Oclean One (OCLEANX1, issue #221).

    APK 4.0.8 handler g/a1 reassembles with ``w.b.d()`` (fixed 40 bytes) and
    parses with ``androidx/fragment/app/q.java`` ``G()`` (lines 402-541), the
    same code as the Oclean SE (g/e1), so the layout is the one documented in
    :func:`parse_se_record`. Device log (FW 1.0.1.18, Rev.D) confirms it:
    plausible timestamps, pNum 32, 150 s, pressureRatio summing to ~100.

    Differences to the SE seen in that log: the brush clock is right (TYPE1's
    ``0201`` + datetime works, no SE calibration), and byte 16 (gestureCode,
    ``q.java:438``) varies (92, 100), so it enters the local score as on the
    Air 1. Bytes 17-20 are the four quadrants (gestureArray entries 1-4), the
    rest of the gestureArray is ``0xFF``; see :func:`_one_quadrant_levels`.
    """
    result = _parse_unix_record(record, "One", use_gesture_code=True)
    if result and len(record) >= SE_RECORD_SIZE:
        _one_quadrant_levels(result, record[17:21], result.get(DATA_LAST_BRUSH_DURATION))
    return result


def _one_quadrant_levels(result: dict[str, Any], raw: bytes, duration_s: int | None) -> None:
    """Rate the One's 4 quadrants like the app and map them onto the 8 zones.

    The app (dentalCast 4, ``a2/b.java:346-377``) scales each value to seconds,
    ``raw * timeLong / sum`` with timeLong = validDuration, and draws a quadrant
    white only from 20 s on (``xg/c.java:279-292``); its coverage % counts those
    quadrants (``xg/c.java:194-201``). Both faces of a quadrant get its level, so
    the 8-zone diagram and the coverage sensor show the app's view. The scaled
    seconds are kept per quadrant. No per-zone areas are reported: the values are quadrant shares, not 8-zone times.
    Issue #221: a session with 10/45/15/28 over 119 s gave UL+UR red, 50 %.
    """
    if 0xFF in raw or not duration_s or duration_s <= 0:
        return
    total = sum(raw)
    if total <= 0:
        return
    levels: dict[str, int] = {}
    covered = 0
    for quadrant, value in zip(ONE_QUADRANTS, raw, strict=True):
        if value * duration_s >= AREA_COVERAGE_ONE_THRESHOLD * total:
            level = ZONE_LEVEL_COVERED
            covered += 1
        else:
            level = ZONE_LEVEL_SHORT if value > 0 else ZONE_LEVEL_NONE
        levels[f"{quadrant}_out"] = level
        levels[f"{quadrant}_in"] = level
    result[DATA_LAST_BRUSH_ZONE_LEVELS] = {zone: levels[zone] for zone in TOOTH_AREA_NAMES}
    result[DATA_LAST_BRUSH_COVERAGE] = covered * 100 // len(ONE_QUADRANTS)
    result[DATA_LAST_BRUSH_QUADRANTS] = {
        quadrant: round(value * duration_s / total, 1) for quadrant, value in zip(ONE_QUADRANTS, raw, strict=True)
    }
    _LOGGER.debug(
        "Oclean One quadrants (UL, LL, UR, LR): raw=%s duration=%d s covered=%d/4",
        list(raw),
        duration_s,
        covered,
    )


def _parse_unix_record(record: bytes, label: str, *, use_gesture_code: bool) -> dict[str, Any]:
    """Parse one 40-byte *B# record with a Unix timestamp (APK ``q.G``), see the callers."""
    if len(record) < SE_RECORD_SIZE:
        _LOGGER.debug("Oclean %s record too short (%d bytes): %s", label, len(record), record.hex())
        return {}
    raw_hex = record[:SE_RECORD_SIZE].hex()
    timestamp_s = int.from_bytes(record[0:4], "big")
    if timestamp_s in (0, 0xFFFFFFFF):
        _LOGGER.debug("Oclean %s record without timestamp, raw: %s", label, raw_hex)
        return {}
    year = datetime.datetime.fromtimestamp(timestamp_s, datetime.UTC).year
    if year < _SE_MIN_YEAR:
        _LOGGER.debug(
            "Oclean %s session dated %s ignored: the brush clock was reset "
            "(sessions brushed before the clock is set again carry no real date). raw: %s",
            label,
            datetime.datetime.fromtimestamp(timestamp_s, datetime.UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
            raw_hex,
        )
        return {}

    pnum = int(record[4])
    scheduled_s = (record[5] << 8) | record[6]
    valid_s = (record[7] << 8) | record[8]
    result: dict[str, Any] = {
        DATA_LAST_BRUSH_TIME: timestamp_s,
        DATA_LAST_BRUSH_PNUM: pnum,
    }
    real_s = _real_duration_s(scheduled_s, valid_s)
    if real_s is not None:
        result[DATA_LAST_BRUSH_DURATION] = real_s
    if scheduled_s > 0:
        result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s

    pressure_ratio = list(record[9:14])
    if all(v <= 100 for v in pressure_ratio):
        result[DATA_LAST_BRUSH_PRESSURE_RATIO] = pressure_ratio
        result[DATA_LAST_BRUSH_PRESSURE_CODE] = _pressure_code(pressure_ratio)
        gesture_code = record[16] if use_gesture_code else 0
        score = a1_local_score(pnum, scheduled_s, valid_s, pressure_ratio, gesture_code)
        if score is not None:
            result[DATA_LAST_BRUSH_SCORE] = score

    _LOGGER.debug(
        "Oclean %s record parsed: ts=%d (%s UTC) pNum=%d duration=%s scheduled=%d tz=%d gestureCode=%d "
        "pressureRatio=%s score=%s (raw: %s)",
        label,
        timestamp_s,
        datetime.datetime.fromtimestamp(timestamp_s, datetime.UTC).strftime("%Y-%m-%d %H:%M:%S"),
        pnum,
        result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
        scheduled_s,
        record[15],
        record[16],
        pressure_ratio,
        result.get(DATA_LAST_BRUSH_SCORE, "n/a"),
        raw_hex,
    )
    return result


def parse_se_clock(settings_frame: bytes) -> int | None:
    """Brush clock (Unix seconds) from a reassembled Oclean SE 0302 frame.

    Bytes 0-3 of the 27-byte frame are the brush's own clock (device logs: it
    reads the factory default 2016-05-27 04:24:30 right after a 0201
    calibration, so it is not the echoed date at bytes 16-21).
    """
    if len(settings_frame) < 4:
        return None
    value = int.from_bytes(settings_frame[0:4], "big")
    return value if value not in (0, 0xFFFFFFFF) else None


def parse_t1_c3352g_record(
    record: bytes,
    coverage_norm_threshold: int = AREA_COVERAGE_NORM_THRESHOLD,
    *,
    raw_area_seconds: bool = False,
    include_gesture_power: bool = True,
) -> dict[str, Any]:
    """Parse one 42-byte session record from the C3352g *B# multi-packet stream.

    Used by OCLEANY3P (Oclean X Pro Elite) when the coordinator reassembles the
    continuation packets from a ``0307 *B# count`` notification sequence with a
    non-zero year_base byte.  OCLEANY3M / OCLEANY3 use ``parse_t1_c3385w0_record``
    instead.

    Byte layout confirmed via APK source analysis of C3352g_fallback.java
    (second code path, bytesToIntBe trace):

      byte  0:   year_base (full_year − 2000)   ✓
      byte  1:   month (1-12)                   ✓
      byte  2:   day   (1-31)                   ✓
      byte  3:   hour  (0-23)                   ✓
      byte  4:   minute (0-59)                  ✓
      byte  5:   second (0-59)                  ✓
      byte  6:   pNum (brush-scheme ID)         ✓
      bytes 7-8: duration BE uint16 (seconds)   ✓
      bytes 9-10: validDuration BE              ✓
      bytes 11-15: pressureRatio[0..4]          ✓ (5 pressure-bucket counts)
      byte 16:   unused                         ✓
      byte 17:   timezone index                 ✓ see _record_timestamp
      bytes 18-22: reserved
      bytes 23-30: gestureArray[0..7]           ✓ (8 values, padded to 12)
      byte 30:   also contains gestureCode      ✓ (2-bit at position 2)
      bytes 30-32: powerArray nibble source     ✓ (2-bit values via m13a)
      byte 33:   score (0-100, 0xFF = absent)   ✓
      byte 34:   point (not used)               ✓

    NOTE: bytes 11-15 are **pressureRatio** data, NOT tooth-zone area
    coverage.  Per-zone tooth-area coverage is the 8-value gestureArray at
    bytes 23-30 (APK m18f) – there is no separate 021f/2604 area push on the
    C3352g handler (empirically confirmed via issue #49 logs: 021f is a static
    constant, 5100 is 0xFF-filled, 2604 never appears on OCLEANY3P).

    All out-of-range values are silently omitted from the result.
    """
    if len(record) < T1_C3352G_RECORD_SIZE:
        _LOGGER.debug("Oclean C3352g record too short (%d bytes): %s", len(record), record.hex())
        return {}

    year_base = record[0]
    year = year_base + _YEAR_2000
    if year < _MIN_YEAR:
        _LOGGER.debug(
            "Oclean C3352g record: implausible year_base 0x%02x (year %d < %d), raw: %s",
            year_base,
            year,
            _MIN_YEAR,
            record[:T1_C3352G_RECORD_SIZE].hex(),
        )
        return {}

    try:
        month = record[1]
        day = record[2]
        hour = record[3]
        minute = record[4]
        second = record[5]

        device_dt = datetime.datetime(year, month, day, hour, minute, second)

        result: dict[str, Any] = _record_time(device_dt, record[17])
        timestamp_s = result[DATA_LAST_BRUSH_TIME]

        # pNum at byte 6 (uncertain offset – positional from C3385w0)
        result[DATA_LAST_BRUSH_PNUM] = int(record[6])

        # bytes 7-8 = scheduled programme length, bytes 9-10 = real brushed time
        scheduled_s = (record[7] << 8) | record[8]
        real_s = _real_duration_s(scheduled_s, (record[9] << 8) | record[10])
        if real_s is not None:
            result[DATA_LAST_BRUSH_DURATION] = real_s
        if scheduled_s > 0:
            result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s

        # Score at byte 33 (confirmed APK: C3352g_fallback.java r57=byte[33])
        score = record[33]
        if _is_real_score(score):
            result[DATA_LAST_BRUSH_SCORE] = score

        # The app normalises by timeLong = validDuration (og/a.java:379, a2/b.java:244-257).
        _apply_m18f_metrics(
            result, record, real_s or 0, coverage_norm_threshold, raw_area_seconds, include_gesture_power
        )

        _LOGGER.debug("Oclean C3352g record point=%d (raw byte 34, APK: not used)", record[34])
        _LOGGER.debug(
            "Oclean C3352g record research: gestureCode=%s gestureArray=%s powerArray=%s",
            result.get(DATA_LAST_BRUSH_GESTURE_CODE, "n/a"),
            result.get(DATA_LAST_BRUSH_GESTURE_ARRAY, "n/a"),
            result.get(DATA_LAST_BRUSH_POWER_ARRAY, "n/a"),
        )

        _LOGGER.debug(
            "Oclean C3352g record parsed: ts=%d pNum=%d duration=%s score=%s gestureCode=%s (raw: %s)",
            timestamp_s,
            result[DATA_LAST_BRUSH_PNUM],
            result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
            result.get(DATA_LAST_BRUSH_SCORE, "n/a"),
            result.get(DATA_LAST_BRUSH_GESTURE_CODE, "n/a"),
            record[:T1_C3352G_RECORD_SIZE].hex(),
        )
        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug(
            "Oclean C3352g record parse error: %s (raw: %s)",
            err,
            record[:T1_C3352G_RECORD_SIZE].hex() if len(record) >= T1_C3352G_RECORD_SIZE else record.hex(),
        )
        return {}


def parse_y3p_stream_record(
    record: bytes,
    coverage_norm_threshold: int = AREA_COVERAGE_NORM_THRESHOLD,
    *,
    raw_area_seconds: bool = False,
    include_gesture_power: bool = True,
) -> dict[str, Any]:
    """Parse one 42-byte session record from the OCLEANY3P *B# stream.

    OCLEANY3P uses the same *B# multi-packet reassembly as OCLEANY3, but encodes
    byte 0 as 0x00 (no year stored on device).  The year is inferred from the
    current wall clock, stepping back by one year if the resulting datetime lies
    in the future.

    Byte layout (confirmed 2026-03-15 from log analysis of issue #49, sw=1.0.0.41):
      byte  0:   0x00 – no year encoded
      byte  1:   month (1-12)
      byte  2:   day   (1-31)
      byte  3:   hour  (0-23)
      byte  4:   minute (0-59)
      byte  5:   second (0-59)
      bytes 7-8:  session duration, big-endian uint16 (seconds)
      bytes 23-30: 8 tooth-area / gestureArray values (BrushAreaType order, APK m18f)
      byte  33:  brushing score (0-100; 0xFF = absent)
    """
    if len(record) < T1_C3352G_RECORD_SIZE:
        _LOGGER.debug("Oclean Y3P stream record too short (%d bytes): %s", len(record), record.hex())
        return {}

    try:
        month = record[1]
        day = record[2]
        hour = record[3]
        minute = record[4]
        second = record[5]

        if month == 0:
            _LOGGER.debug(
                "Oclean Y3P stream record: device clock not synced (month=0), "
                "sync via the Oclean app to fix timestamps (raw: %s)",
                record[:T1_C3352G_RECORD_SIZE].hex(),
            )
            return {}

        now = datetime.datetime.now()
        year = now.year
        device_dt = datetime.datetime(year, month, day, hour, minute, second)
        if device_dt > now:
            year -= 1
            device_dt = datetime.datetime(year, month, day, hour, minute, second)

        result: dict[str, Any] = _record_time(device_dt, record[17])
        timestamp_s = result[DATA_LAST_BRUSH_TIME]

        # bytes 7-8 = scheduled programme length, bytes 9-10 = real brushed time
        scheduled_s = (record[7] << 8) | record[8]
        real_s = _real_duration_s(scheduled_s, (record[9] << 8) | record[10])
        if real_s is not None:
            result[DATA_LAST_BRUSH_DURATION] = real_s
        if scheduled_s > 0:
            result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s

        score = record[33]
        if _is_real_score(score):
            result[DATA_LAST_BRUSH_SCORE] = score

        # The app normalises by timeLong = validDuration (og/a.java:379, a2/b.java:244-257).
        _apply_m18f_metrics(
            result, record, real_s or 0, coverage_norm_threshold, raw_area_seconds, include_gesture_power
        )

        _LOGGER.debug("Oclean Y3P stream record point=%d (raw byte 34, APK: not used)", record[34])
        _LOGGER.debug(
            "Oclean Y3P stream record research: gestureCode=%s gestureArray=%s powerArray=%s",
            result.get(DATA_LAST_BRUSH_GESTURE_CODE, "n/a"),
            result.get(DATA_LAST_BRUSH_GESTURE_ARRAY, "n/a"),
            result.get(DATA_LAST_BRUSH_POWER_ARRAY, "n/a"),
        )

        _LOGGER.debug(
            "Oclean Y3P stream record: ts=%d duration=%s score=%s gestureCode=%s (raw: %s)",
            timestamp_s,
            result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
            result.get(DATA_LAST_BRUSH_SCORE, "n/a"),
            result.get(DATA_LAST_BRUSH_GESTURE_CODE, "n/a"),
            record[:T1_C3352G_RECORD_SIZE].hex(),
        )
        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean Y3P stream record parse error: %s (raw: %s)", err, record.hex())
        return {}


def _parse_t1_ocleanx20_inline(payload: bytes) -> dict[str, Any]:
    """Parse OCLEANX20 extended-offset inline 0307 payload.

    session_count==0 AND year_byte==0: 4-byte extended header at bytes 5–8 shifts
    the session record to offset 9. Byte 8 is unconfirmed (observed 0x8d).
    Confirmed via debug logs 2026-03-09 (issue #37).
    """
    if len(payload) < 18:
        return {}
    try:
        device_dt = _device_datetime(payload[9], payload[10], payload[11], payload[12], payload[13], payload[14])
        timestamp_s = int(time.mktime(device_dt.timetuple()))
        result: dict[str, Any] = {
            DATA_LAST_BRUSH_TIME: timestamp_s,
            DATA_LAST_BRUSH_PNUM: int(payload[15]),
        }
        # Bytes 16-17 are record bytes 7-8: the SCHEDULED programme length (see
        # _real_duration_s). The real-duration bytes 9-10 are cut off in this
        # inline form, so no DATA_LAST_BRUSH_DURATION is reported. Observed on
        # OCLEANV1a: a session saved 112 s after it started reported 200 s, the
        # length of the selected programme.
        scheduled_s = (payload[16] << 8) | payload[17]
        if scheduled_s > 0:
            result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s
        _LOGGER.debug(
            "Oclean 0307 extended-offset inline: ts=%d pNum=%d scheduled=%s s byte8=0x%02x (raw: %s)",
            timestamp_s,
            result[DATA_LAST_BRUSH_PNUM],
            result.get(DATA_LAST_BRUSH_DURATION_SCHEDULED, "n/a"),
            payload[8],
            payload.hex(),
        )
        return result
    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug(
            "Oclean 0307 extended-offset inline parse failed: %s (raw: %s)",
            err,
            payload.hex(),
        )
        return {}


def _parse_info_t1_response(payload: bytes) -> dict[str, Any]:
    """Parse a 0307 Type-1 running-data push payload (Oclean X / OCLEANY3M).

    The device responds in several modes depending on model and session state:

    **Inline mode** (session_count == 0, year_byte != 0, payload = 18 bytes):
      Header: "*B#" + 0x0000 + first 13 bytes of the most-recent m18f record.
      Score is NOT included (record truncated at byte 12).

    **Paginated mode** (session_count > 0, year_byte != 0, payload = 5 + N×42 bytes):
      Header: "*B#" + RecordCount[2B BE] + N × 42-byte m18f records.
      Full m18f records include score (byte 33), area pressures (bytes 11-16, 18-19).
      Multi-packet reassembly (C5733b.m8524e) handled by the BLE layer; the HA
      integration receives the already-reassembled payload.

    **OCLEANY3P deferred push** (session_count > 0, year_byte == 0):
      Device defers data; will push via 021f / 5100 notifications instead.

    **OCLEANX20 extended-offset inline** (session_count == 0, year_byte == 0,
      payload = 18 bytes):
      Header: "*B#" + 0x0000 + 4-byte extended header (bytes 5–8) + session record.
      Session record starts at byte 9: year/month/day/hour/min/sec/pNum + duration[2B].
      Byte 8 is an unconfirmed device-specific byte (observed: 0x8d on OCLEANX20).
      Discriminated from OCLEANY3P by session_count == 0.

    APK source: AbstractC0002b.m18f / C3385w0_fallback.java / C5733b.m8524e
    (DeviceType OCLEANY3M, protocol 14, i12=1).
    """
    _LOGGER.debug("Oclean Type-1 INFO response raw: %s", payload.hex())

    if len(payload) < _T1_MIN_SIZE:
        _LOGGER.debug("Oclean Type-1 INFO: payload too short (%d bytes)", len(payload))
        return {}

    session_count = (payload[3] << 8) | payload[4]

    # Paginated mode: session_count > 0, year_byte != 0, AND full 42-byte record fits.
    # When payload is short (< 47 bytes), the device used inline format with count > 0
    # (observed: session_count=1 with 18-byte payload).  Fall through to inline parse.
    if session_count > 0 and payload[5] != 0 and len(payload) >= 5 + _T1_FULL_RECORD_SIZE:
        result = _parse_m18f_record(payload[5 : 5 + _T1_FULL_RECORD_SIZE])
        if result:
            _LOGGER.debug(
                "Oclean 0307 paginated: %d session(s), newest ts=%d score=%s",
                session_count,
                result.get(DATA_LAST_BRUSH_TIME, 0),
                result.get(DATA_LAST_BRUSH_SCORE, "n/a"),
            )
        return result

    if payload[5] == 0:
        if session_count > 0:
            # OCLEANY3P: device has sessions but the inline header carries no data.
            # The full per-session records (incl. tooth areas) arrive as a *B#
            # multi-packet stream reassembled by the coordinator notification
            # handler – NOT via 021f/5100 pushes (those are a static constant /
            # 0xFF-filled placeholder; confirmed via issue #49 logs).
            _LOGGER.debug(
                "Oclean 0307: year_byte=0x00, session_count=%d – "
                "session records arrive via *B# multi-packet stream (raw: %s)",
                session_count,
                payload.hex(),
            )
            return {}

        # OCLEANX20 extended-offset inline: session_count == 0, year_byte == 0.
        # The 4-byte extended header (bytes 5–8) shifts the session record to offset 9.
        return _parse_t1_ocleanx20_inline(payload)

    # Inline mode (session_count == 0): truncated 13-byte record, no score
    try:
        device_dt = _device_datetime(payload[5], payload[6], payload[7], payload[8], payload[9], payload[10])
        timestamp_s = int(time.mktime(device_dt.timetuple()))

        result = {
            DATA_LAST_BRUSH_TIME: timestamp_s,
            DATA_LAST_BRUSH_PNUM: int(payload[11]),
        }

        # The truncated record keeps bytes 0-12: bytes 7-8 (payload 12-13) are the
        # scheduled programme length, bytes 9-10 (payload 14-15) validDuration.
        if len(payload) >= 14:
            scheduled_s = (payload[12] << 8) | payload[13]
            valid_s = (payload[14] << 8) | payload[15] if len(payload) >= 16 else 0
            real_s = _real_duration_s(scheduled_s, valid_s)
            if real_s is not None:
                result[DATA_LAST_BRUSH_DURATION] = real_s
            if scheduled_s > 0:
                result[DATA_LAST_BRUSH_DURATION_SCHEDULED] = scheduled_s

        _LOGGER.debug(
            "Oclean 0307 inline: ts=%d pNum=%d duration=%s s scheduled=%s s (raw: %s)",
            timestamp_s,
            result[DATA_LAST_BRUSH_PNUM],
            result.get(DATA_LAST_BRUSH_DURATION, "n/a"),
            result.get(DATA_LAST_BRUSH_DURATION_SCHEDULED, "n/a"),
            payload.hex(),
        )
        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean Type-1 record parse error: %s (raw: %s)", err, payload.hex())
        return {}


def _parse_running_data_record(data: bytes) -> dict[str, Any]:
    """Parse one binary running-data record from CMD_QUERY_RUNNING_DATA (0308) response.

    Byte layout reverse-engineered from C3340b1.m5348m1().
    Returns an empty dict if the data is too short or looks invalid.
    """
    if len(data) < _RUNNING_DATA_MIN_RECORD_SIZE:
        return {}

    try:
        device_dt = _device_datetime(data[0], data[1], data[2], data[3], data[4], data[5])
        # byte 6: timezone offset in quarter-hours (signed)
        tz_offset_quarters = _parse_signed_byte(data[6])
        week = data[7]
        p_num = data[8]
        # bytes 9–13: unknown

        # bytes 14–15: blunt-teeth count (little-endian uint16)
        blunt_teeth = int.from_bytes(data[14:16], byteorder="little")

        # bytes 16–17: pressure raw (little-endian uint16) / 300
        pressure_raw = int.from_bytes(data[16:18], byteorder="little")
        pressure = round(pressure_raw / 300, 2)

        timestamp_s = _build_utc_timestamp(device_dt, tz_offset_quarters)

        result: dict[str, Any] = {
            DATA_LAST_BRUSH_TIME: timestamp_s,
            DATA_LAST_BRUSH_PRESSURE: pressure,
            DATA_BRUSH_HEAD_USAGE: blunt_teeth,
        }
        _LOGGER.debug(
            "Oclean 0308-simple parsed: %s (blunt_teeth=%d, pNum=%d, week=%d)",
            result,
            blunt_teeth,
            p_num,
            week,
        )

        # Log unknown bytes to help identify their purpose over time.
        _LOGGER.debug(
            "Oclean 0308-simple unknown bytes –"
            " b7=0x%02x week=%d (weekday? 0-indexed?)"
            " b8=0x%02x pNum=%d (brush-scheme ID, not mapped to name here)"
            " b9-13=%s (unknown – 5 bytes)",
            data[7],
            week,
            data[8],
            p_num,
            data[9:14].hex(),
        )

        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean running-data record parse error: %s (raw: %s)", err, data.hex())
        return {}


def _parse_extended_running_data_record(data: bytes) -> dict[str, Any]:
    """Parse a 32+ byte extended running-data record (AbstractC0002b.m37y format).

    Byte layout reverse-engineered from AbstractC0002b.m37y():
      bytes  0-1:  record_length (BE uint16, total including this header)
      byte   2:    year - 2000
      byte   3:    month (1-12)
      byte   4:    day (1-31)
      byte   5:    hour (0-23)
      byte   6:    minute (0-59)
      byte   7:    second (0-59)
      byte   8:    pNum (brush-scheme ID; cloud-managed name)
      bytes  9-10: duration (BE uint16, total session seconds)
      bytes 11-12: validDuration (BE uint16, seconds with valid pressure)
      bytes 13-17: 5 pressure zone values (byte each)
      byte  18:    RESERVED
      byte  19:    timezone offset (signed int8, quarter-hours from UTC)
      bytes 20-27: 8 tooth area pressure values (BrushAreaType order, 1-8)
      byte  28:    score (0-100)
      byte  29:    schemeType (0-8, scheme category)
      byte  30:    busBrushing flag
      byte  31:    crossNumber (overPullNum)
      bytes 32+:   pressureProfile (variable)
    """
    if len(data) < _EXT_MIN_SIZE:
        return {}

    try:
        device_dt = _device_datetime(data[2], data[3], data[4], data[5], data[6], data[7])
        p_num = int(data[8])
        duration = int.from_bytes(data[9:11], byteorder="big")
        # data[13:18]: 5 intermediate pressure zone values (not mapped to sensors)
        tz_offset_quarters = _parse_signed_byte(data[19])
        area_pressures = data[20:28]  # 8 tooth area pressure bytes
        score = int(data[28])
        timestamp_s = _build_utc_timestamp(device_dt, tz_offset_quarters)
        area_dict, zones_cleaned, avg_pressure, coverage_pct, zone_levels = _build_area_stats(area_pressures)

        result: dict[str, Any] = {
            DATA_LAST_BRUSH_TIME: timestamp_s,
            DATA_LAST_BRUSH_DURATION: duration,
            DATA_LAST_BRUSH_SCORE: max(0, min(100, score)),
            DATA_LAST_BRUSH_PRESSURE: avg_pressure,
            DATA_LAST_BRUSH_AREAS: area_dict,
            DATA_LAST_BRUSH_COVERAGE: coverage_pct,
            DATA_LAST_BRUSH_ZONE_LEVELS: zone_levels,
            DATA_LAST_BRUSH_PNUM: p_num,
        }

        _LOGGER.debug(
            "Oclean extended running-data: ts=%d score=%d duration=%ds pNum=%d zones_cleaned=%d/8 coverage=%d%% avg_pressure=%d",
            timestamp_s,
            score,
            duration,
            p_num,
            zones_cleaned,
            coverage_pct,
            avg_pressure,
        )
        return result

    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean extended record parse error: %s (raw: %s)", err, data.hex())
        return {}


def _parse_k3guide_response(payload: bytes) -> dict[str, Any]:
    """Parse 0340 K3GUIDE real-time zone guidance notification.

    Sent by K3-series devices during active brushing to indicate the current
    active zone and live pressure per quadrant. Used for real-time guidance on
    the device display. Not stored as persistent sensor state.

    Byte layout (C3367n0.java):
      byte 0: liftUp          – left upper zone pressure (0-255)
      byte 1: liftDown        – left lower zone pressure (0-255)
      byte 2: rightUp         – right upper zone pressure (0-255)
      byte 3: rightDown       – right lower zone pressure (0-255)
      byte 4: currentPosition – active zone ID (1-8; 255 = brushing stopped)
      byte 5: workingState    – device working state
    """
    if len(payload) < 6:
        _LOGGER.debug("Oclean K3GUIDE payload too short: %s", payload.hex())
        return {}

    zone_id = payload[4]
    zone_name = TOOTH_AREA_NAMES[zone_id - 1] if 1 <= zone_id <= 8 else "stop"
    _LOGGER.debug(
        "Oclean K3GUIDE: liftUp=%d liftDown=%d rightUp=%d rightDown=%d zone=%d(%s) workingState=%d",
        payload[0],
        payload[1],
        payload[2],
        payload[3],
        zone_id,
        zone_name,
        payload[5],
    )
    # Real-time data only – not stored as persistent sensor state
    return {}


def _handle_device_info_ack(payload: bytes) -> dict[str, Any]:
    """Handle the 0202 "OK" ACK (clearRunningDate reply; no sensor data payload)."""
    _LOGGER.debug("Oclean device-info ACK: %s", payload.hex())
    return {}


def parse_device_settings_frame(data: bytes) -> dict[str, Any]:
    """Parse the data of a reassembled '#'-framed 0302 settings reply.

    *data* is everything after ``'#'`` + length byte, across all packets (each
    packet's own ``0302`` prefix removed). APK 4.0.8 reads the same offsets in
    every BLE handler (g/e, g/f, g/g, g/i via ``w/a.java``):
      11 pNum, 14-15 headUsedTimeLong, 16-21 device clock (Y-2000 M D h m s),
      22 overPressure, 23 areaRemind, 24 tz index, 25-26 headMaxTimeLong,
      27-28 headUsedDays, 29-30 headUsedTimes, 31 deviceLanguage.
    The frame carries no battery level. Short frames (OCLEANA1a sends 26 bytes,
    issue #161) yield only the fields they contain.
    """
    _LOGGER.debug("Oclean 0302 settings frame: %s  len=%d", data.hex(), len(data))
    result: dict[str, Any] = {}
    if len(data) > 2:
        result[DATA_BRUSH_PAUSE] = data[1] != 0
        result[DATA_RAISE_WAKE] = data[2] != 0
    if len(data) > 11:
        result[DATA_BRUSH_MODE] = data[11]
    if len(data) > 12:
        result[DATA_WAKE_UP_MODE] = data[12] != WAKE_UP_MODE_OFF
    if len(data) > 23:
        result[DATA_OVER_PRESSURE] = data[22] != 0
        result[DATA_AREA_REMIND] = data[23] != 0
    if len(data) >= 27:
        result[DATA_BRUSH_HEAD_MAX_MINUTES] = int.from_bytes(data[25:27], "big")
    if len(data) >= 31:
        result[DATA_BRUSH_HEAD_DAYS] = int.from_bytes(data[27:29], "big")
        result[DATA_BRUSH_HEAD_USAGE] = int.from_bytes(data[29:31], "big")
    if len(data) >= 22:
        # Diagnostic for issue #155: the brush's own clock at the time of the reply.
        clock = data[16:22]
        _LOGGER.debug(
            "Oclean 0302 device clock: %04d-%02d-%02d %02d:%02d:%02d (raw %s)",
            2000 + clock[0],
            clock[1],
            clock[2],
            clock[3],
            clock[4],
            clock[5],
            clock.hex(),
        )
    _LOGGER.debug("Oclean 0302 settings frame parsed: %s", result)
    return result


def _parse_device_settings_response(payload: bytes) -> dict[str, Any]:
    """Parse 0302 device-settings response payload (bytes after the 2-byte type marker).

    Sent by device in response to CMD_QUERY_DEVICE_SETTINGS (030201).
    Byte layout (source: APK C3367n0.java / C3385w0_fallback.java):
      byte 0: batteryLevel (also available from 0303; redundant)
      byte 1: networkStatus (bool)
      byte 2: raiseWake (bool)
      byte 3: voiceMainSwitch (bool)
      byte 4: bindState (bool)
      byte 5: modeNum – active brushing mode number (device-family-specific)
      byte 6: brushSongSwitch (bool)
      byte 7: unknown
      byte 8: overCross (bool)
      bytes 9-10: unknown (2-byte value)
      byte 11: deviceTheme
      bytes 12-15: unknown
      byte 16: year (+ 2000) – device clock
      bytes 17-21: month/day/hour/minute/second
      byte 22: unknown
      byte 23: areaRemind (bool)
      byte 24: timezone offset
      bytes 25-27: headMaxTimeLong (2-byte BE; unit TBD)
      bytes 27-29: headUsedTimeLong (2-byte BE; unit TBD)
      bytes 29-31: headUsedDays (2-byte BE; calendar days since brush-head reset)
      byte 31: headUsedTimes (session count since brush-head reset) / deviceLanguage
    """
    _LOGGER.debug("Oclean 0302 device-settings raw: %s  len=%d", payload.hex(), len(payload))
    for i, b in enumerate(payload):
        _LOGGER.debug("  0302[%02d] = 0x%02X  (%3d)", i, b, b)

    result: dict[str, Any] = {}

    # byte 0: batteryLevel (APK: C3385w0_fallback, also confirmed for OCLEANA1)
    # Redundant with 0303 byte 3 and 0x2A19, but serves as a reliable fallback
    # when the other sources fail (e.g. OCLEANA1 battery freeze issue #7).
    # Only trusted in the full (>= 32-byte) layout: OCLEANA1a also pushes a short
    # 18-byte frame (byte 0 = flags, 0x23) and a 10-byte clock frame (byte 0 =
    # year-2000, 0x1A in 2026) under the same 0302 prefix (issue #161). The same
    # applies to byte 5 (brushMode): in those frames it is the minute / other data.
    if len(payload) < _DEVICE_SETTINGS_FULL_LEN:
        _LOGGER.debug(
            "Oclean 0302 short frame (%d < %d bytes) – not the device-settings layout, ignored",
            len(payload),
            _DEVICE_SETTINGS_FULL_LEN,
        )
        return result

    batt = int(payload[0])
    if 0 <= batt <= 100:
        result[DATA_BATTERY] = batt

    result[DATA_BRUSH_MODE] = int(payload[5])

    head_max = int.from_bytes(payload[25:27], "big")
    head_used = int.from_bytes(payload[27:29], "big")
    head_days = int.from_bytes(payload[29:31], "big")
    head_times = payload[31]
    _LOGGER.debug(
        "Oclean 0302 brush-head counters –"
        " headMaxTimeLong=%d (0x%04x, min)"
        " headUsedTimeLong=%d (0x%04x, min)"
        " headUsedDays=%d"
        " headUsedTimes=%d",
        head_max,
        head_max,
        head_used,
        head_used,
        head_days,
        head_times,
    )
    result[DATA_BRUSH_HEAD_USAGE] = head_times
    result[DATA_BRUSH_HEAD_DAYS] = head_days

    _LOGGER.debug("Oclean device-settings parsed: %s", result)
    return result


def _parse_score_t1_response(payload: bytes) -> dict[str, Any]:
    """Parse 0000 score-push notification (Type-1 devices: Oclean X series).

    Observed byte layout (reverse-engineered from BLE log analysis 2026-02-24):
      byte  0: brushing score (0-100); 0xFF = no data
      byte  1: unknown (observed: 0x00)
      bytes 2-8: 7 × 0xFF = empty previous-session slots
      bytes 9+: older session reference data (timestamp-like)

    This notification is pushed by the device after a brushing session completes
    and carries the device-computed score.  It arrives *after* the 0307 response
    in the same poll cycle, so it correctly overwrites the 0307 formula estimate.
    """
    if len(payload) < 1:
        _LOGGER.debug("Oclean 0000 score: payload empty")
        return {}
    score = payload[0]
    if score == 0xFF:
        _LOGGER.debug("Oclean 0000 score: no data (0xFF)")
        return {}
    score_clamped = max(0, min(100, score))
    _LOGGER.debug("Oclean 0000 score=%d (raw: %s)", score_clamped, payload.hex())
    return {DATA_LAST_BRUSH_SCORE: score_clamped}


def _parse_session_meta_t1_response(payload: bytes) -> dict[str, Any]:
    """Parse 5a00 session-metadata push (Type-1 devices: Oclean X series).

    Observed byte layout (reverse-engineered from BLE log analysis 2026-02-24):
      bytes 0-6:  7 × 0xFF = empty slots (no previous sessions stored)
      byte  7:    year - 2000  (e.g. 0x1A = 26 → 2026)
      byte  8:    month (1-12)
      byte  9:    day   (1-31)
      byte  10:   hour  (0-23)
      byte  11:   minute (0-59)
      byte  12:   second (0-59)
      byte  13:   unknown
      byte  14:   unknown
      byte  15:   session duration in seconds (same value duplicated at byte 17)
      byte  16:   unknown
      byte  17:   session duration in seconds (duplicate of byte 15)

    NOTE: The coordinator applies "newer timestamp wins" logic before merging
    these values into the shared `collected` dict, so a stale 5a00 (which may
    carry an older session than the concurrent 0307 response) never overwrites
    a more recent timestamp + duration already seen in the same poll cycle.
    """
    if len(payload) < 18:
        _LOGGER.debug("Oclean 5a00 too short (%d bytes): %s", len(payload), payload.hex())
        return {}

    try:
        device_dt = _device_datetime(
            payload[7],
            payload[8],
            payload[9],
            payload[10],
            payload[11],
            payload[12],
        )
        timestamp_s = int(time.mktime(device_dt.timetuple()))
        duration = payload[15]
        _LOGGER.debug(
            "Oclean 5a00 session: date=%s ts=%d duration=%ds b13=0x%02x b16=0x%02x (raw: %s)",
            device_dt.strftime("%Y-%m-%d %H:%M:%S"),
            timestamp_s,
            duration,
            payload[13],
            payload[16],
            payload.hex(),
        )
        result: dict[str, Any] = {DATA_LAST_BRUSH_TIME: timestamp_s}
        if duration > 0 and duration != 0xFF:
            result[DATA_LAST_BRUSH_DURATION] = duration
        return result
    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean 5a00 parse error: %s (raw: %s)", err, payload.hex())
        return {}


def _parse_brush_areas_t1_response(payload: bytes) -> dict[str, Any]:
    """Parse 2604 per-tooth-area data (Type-1 devices: Oclean X series).

    Observed byte layout (reverse-engineered from BLE log analysis 2026-02-24):
      byte  0:   unknown (observed: 0x39 = 57; possibly secondary score or session counter)
      bytes 1-3: unknown (observed: 0x000000)
      byte  4:   unknown (observed: 0x0F = 15)
      byte  5:   unknown (observed: 0x00)
      bytes 6-13: 8 tooth-area pressure values, BrushAreaType order
                  (AREA_LIFT_UP_OUT … AREA_RIGHT_DOWN_IN; same as extended 0308 format)
      bytes 14+:  additional zone data (purpose unknown)
    """
    if len(payload) < 14:
        _LOGGER.debug("Oclean 2604 too short (%d bytes): %s", len(payload), payload.hex())
        return {}

    area_pressures = payload[6:14]
    area_dict, zones_cleaned, avg_pressure, coverage_pct, zone_levels = _build_area_stats(area_pressures)

    result: dict[str, Any] = {
        DATA_LAST_BRUSH_AREAS: area_dict,
        DATA_LAST_BRUSH_PRESSURE: avg_pressure,
        DATA_LAST_BRUSH_COVERAGE: coverage_pct,
        DATA_LAST_BRUSH_ZONE_LEVELS: zone_levels,
    }

    _LOGGER.debug(
        "Oclean 2604 areas: %s zones_cleaned=%d/8 coverage=%d%% avg_pressure=%d b0=0x%02x b4=0x%02x (raw: %s)",
        area_dict,
        zones_cleaned,
        coverage_pct,
        avg_pressure,
        payload[0],
        payload[4],
        payload.hex(),
    )
    return result


def _parse_0314_response(payload: bytes) -> dict[str, Any]:
    """Log a 0314 extended-data response for protocol research.

    NOTE: CMD_QUERY_EXTENDED_DATA_T1 (0314) is never sent by the coordinator.
    This handler exists for future research only — it will not be invoked in
    normal operation.  It is kept so that a 0314 response can be observed and
    decoded if the command is ever enabled.
    """
    _LOGGER.debug(
        "Oclean 0314 response received – raw hex: %s  len=%d",
        payload.hex(),
        len(payload),
    )
    for i, b in enumerate(payload):
        _LOGGER.debug("  0314[%02d] = 0x%02X  (%d)", i, b, b)
    return {}


def _log_5400_response(payload: bytes) -> dict[str, Any]:
    """Log all bytes of an 0x5400 push notification for empirical protocol analysis.

    This notification type is not present in the Oclean APK dispatch table –
    it appears to be emitted by newer Oclean X firmware after a brushing session.
    The byte layout is unknown; this handler captures the full payload so that
    field positions can be confirmed by comparing with known session values
    (score, area pressures) visible in the Oclean app.

    Once the layout is confirmed, replace this handler with a real parser.

    Observed raw (2026-02-24, Oclean X / OCLEANY3M, single data point):
      54 00  00 00 0f 00 08 23 17 22 08 00 11 11 07 0f 0f 11 00 00
             ^--- payload starts here (18 bytes)

    Candidate hypotheses (to be verified against app data):
      - bytes  0- 1: header / flags
      - byte   2:    unknown (0x0f = 15; count? duration LSB?)
      - byte   3:    unknown (0x00)
      - bytes  4-11: 8 tooth-area pressure values (8, 35, 23, 34, 8, 0, 17, 17)?
      - bytes 12-17: additional data (7, 15, 15, 17, 0, 0)

    Alternative: same offset as 2604 (bytes 6-13 for areas):
      - bytes  6-13: 23, 34, 8, 0, 17, 17, 7, 15
    """
    _LOGGER.debug("Oclean 5400 raw: %s  len=%d", payload.hex(), len(payload))
    for i, b in enumerate(payload):
        _LOGGER.debug("  5400[%02d] = 0x%02X  (%3d)", i, b, b)

    # Log the two most likely area-byte windows so they appear side-by-side in
    # the log and can be matched against the Oclean app's per-area values.
    if len(payload) >= 12:
        window_a = payload[4:12]  # hypothesis A: bytes 4-11
        _LOGGER.debug(
            "  5400 area-candidate A (bytes 4-11): %s → %s",
            window_a.hex(),
            list(window_a),
        )
    if len(payload) >= 14:
        window_b = payload[6:14]  # hypothesis B: bytes 6-13 (same offset as 2604)
        _LOGGER.debug(
            "  5400 area-candidate B (bytes 6-13): %s → %s",
            window_b.hex(),
            list(window_b),
        )

    return {}


def _log_4b00_response(payload: bytes) -> dict[str, Any]:
    """Log all bytes of a 0x4B00 push notification for empirical protocol analysis.

    Observed on OCLEANY3MH (issue #19, 2026-03-10, sw=1.0.0.3).
    Appears after the 0307 session response; may be a session index or list header.

    Observed raw (single data point):
      4b 00  00 00 1f 00 00 00 00 00 28 03 42 33 07 00 03 01 00 00
             ^--- payload starts here (18 bytes)

    Candidate hypotheses (unconfirmed):
      - byte   2: unknown (0x1f = 31; record count? buffer size?)
      - bytes  8- 9: unknown (0x28 0x03 = 40, 3)
      - bytes 10-12: unknown (0x42 0x33 0x07; possible internal address or CRC)
      - byte  14: unknown (0x03)
      - byte  15: unknown (0x01; could be page / record index)
    """
    _LOGGER.debug("Oclean 4b00 raw: %s  len=%d", payload.hex(), len(payload))
    for i, b in enumerate(payload):
        _LOGGER.debug("  4b00[%02d] = 0x%02X  (%3d)", i, b, b)
    return {}


def _parse_brush_areas_y3p_response(payload: bytes) -> dict[str, Any]:
    """Parse 021f per-tooth-area pressure data (OCLEANY3P / Oclean X Pro Elite).

    Analogous to 2604 on OCLEANY3M.  Byte layout confirmed 2026-03-07 from
    APK C3352g fallback analysis and cross-referenced against log data.

    Observed raw (2026-02-24, OCLEANY3P sw=1.0.0.41):
      021f  00 00 0f 00 0f 21 11 23 01 0d 12 0f 01 0f 0f 12 00 00
            ^--- payload (18 bytes)

    Byte layout (same offsets as 2604):
      bytes 0-1: unknown header (0x00 0x00)
      byte  2:   unknown (0x0f = 15; possibly session counter)
      byte  3:   unknown (0x00)
      byte  4:   unknown (0x0f = 15)
      byte  5:   unknown (0x21 = 33)
      bytes 6-13: 8 tooth-area pressure values, BrushAreaType order
                  (AREA_LIFT_UP_OUT … AREA_RIGHT_DOWN_IN)
      bytes 14+:  additional zone data
    """
    if len(payload) < 14:
        _LOGGER.debug("Oclean 021f too short (%d bytes): %s", len(payload), payload.hex())
        return {}

    area_pressures = payload[6:14]
    area_dict, zones_cleaned, avg_pressure, coverage_pct, zone_levels = _build_area_stats(area_pressures)

    result: dict[str, Any] = {
        DATA_LAST_BRUSH_AREAS: area_dict,
        DATA_LAST_BRUSH_PRESSURE: avg_pressure,
        DATA_LAST_BRUSH_COVERAGE: coverage_pct,
        DATA_LAST_BRUSH_ZONE_LEVELS: zone_levels,
    }

    _LOGGER.debug(
        "Oclean 021f areas: %s zones_cleaned=%d/8 coverage=%d%% avg_pressure=%d (raw: %s)",
        area_dict,
        zones_cleaned,
        coverage_pct,
        avg_pressure,
        payload.hex(),
    )
    return result


def _parse_session_meta_y3p_response(payload: bytes) -> dict[str, Any]:
    """Parse 5100 session-metadata push (OCLEANY3P / Oclean X Pro Elite).

    Analogous to 5a00 on OCLEANY3M but without an explicit year byte.
    The year is inferred from the current year, walking back by one year if
    the reconstructed datetime would lie in the future.

    Observed raw (2026-02-24, OCLEANY3P sw=1.0.0.41):
      5100  ff ff ff ff ff ff ff 00 08 0d 00 38 32 00 00 78 00 78
            ^--- payload (18 bytes)

    Byte layout (confirmed 2026-03-07):
      bytes 0-6:  7 × 0xFF = empty slots (no previous sessions stored)
      byte  7:    0x00 – type/version indicator (not year)
      byte  8:    month (1-12)
      byte  9:    day   (1-31)
      byte  10:   hour  (0-23)
      byte  11:   minute (0-59)
      byte  12:   second (0-59)
      bytes 13-14: unknown (observed: 0x00 0x00)
      byte  15:   session duration in seconds (observed: 0x78 = 120 s)
      byte  16:   unknown
      byte  17:   session duration duplicate
    """
    if len(payload) < 16:
        _LOGGER.debug("Oclean 5100 too short (%d bytes): %s", len(payload), payload.hex())
        return {}

    try:
        month = payload[8]
        day = payload[9]
        hour = payload[10]
        minute = payload[11]
        second = payload[12]

        # Year is not encoded; infer from current year, stepping back if the
        # result would be in the future (e.g., session in August, poll in February).
        now = datetime.datetime.now()
        year = now.year
        device_dt = datetime.datetime(year, month, day, hour, minute, second)
        if device_dt > now:
            year -= 1
            device_dt = datetime.datetime(year, month, day, hour, minute, second)

        timestamp_s = int(time.mktime(device_dt.timetuple()))
        duration = payload[15]

        _LOGGER.debug(
            "Oclean 5100 session: date=%s ts=%d duration=%ds b7=0x%02x (raw: %s)",
            device_dt.strftime("%Y-%m-%d %H:%M:%S"),
            timestamp_s,
            duration,
            payload[7],
            payload.hex(),
        )
        result: dict[str, Any] = {DATA_LAST_BRUSH_TIME: timestamp_s}
        if duration > 0 and duration != 0xFF:
            result[DATA_LAST_BRUSH_DURATION] = duration
        return result
    except (IndexError, ValueError, OverflowError) as err:
        _LOGGER.debug("Oclean 5100 parse error: %s (raw: %s)", err, payload.hex())
        return {}


# Strategy registry: 2-byte response-type prefix → handler function.
# To add support for a new notification type, add one entry here.
_PARSERS: dict[bytes, Callable[[bytes], dict[str, Any]]] = {
    RESP_STATE: _parse_state_response,
    RESP_DEVICE_SETTINGS: _parse_device_settings_response,
    RESP_INFO: _parse_info_response,
    RESP_INFO_T1: _parse_info_t1_response,
    RESP_DEVICE_INFO: _handle_device_info_ack,
    RESP_K3GUIDE: _parse_k3guide_response,
    RESP_EXTENDED_T1: _parse_0314_response,
    RESP_SCORE_T1: _parse_score_t1_response,
    RESP_SESSION_META_T1: _parse_session_meta_t1_response,
    RESP_BRUSH_AREAS_T1: _parse_brush_areas_t1_response,
    RESP_UNKNOWN_5400: _log_5400_response,
    RESP_UNKNOWN_4B00: _log_4b00_response,
    RESP_BRUSH_AREAS_Y3P: _parse_brush_areas_y3p_response,
    RESP_SESSION_META_Y3P: _parse_session_meta_y3p_response,
}


# Public set of all 2-byte prefixes recognised by parse_notification().
# Available for external callers (e.g. tests, diagnostic tools) that need to
# inspect which notification types this parser handles.
KNOWN_NOTIFICATION_PREFIXES: frozenset[bytes] = frozenset(_PARSERS.keys())


_JSON_KEY_MAP: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    # (result_key, candidate_keys, cast_to_int)
    (DATA_LAST_BRUSH_SCORE, ("score", "brushScore", "brush_score", "totalScore"), True),
    (DATA_LAST_BRUSH_DURATION, ("duration", "brushDuration", "brush_duration", "time"), True),
    (DATA_LAST_BRUSH_PRESSURE, ("pressure", "avgPressure", "avg_pressure"), True),
    (DATA_LAST_BRUSH_TIME, ("timestamp", "endTime", "end_time", "brushTime"), False),
)


def _map_json_brush_data(data: dict[str, Any]) -> dict[str, Any]:
    """Map keys from a JSON brush-session notification to internal data keys.

    Field names are guesses based on common Oclean API patterns.
    Adjust after observing actual notifications.
    """
    result: dict[str, Any] = {}
    for result_key, candidates, cast_int in _JSON_KEY_MAP:
        for key in candidates:
            if key not in data:
                continue
            value = data[key]
            if cast_int:
                # The device (or BLE proxy) may send a non-numeric value
                # (e.g. "n/a", null, or a nested object). Skip the field
                # instead of letting int() raise out of parse_notification().
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    _LOGGER.debug(
                        "Oclean JSON field %r has non-integer value %r – skipped",
                        key,
                        value,
                    )
                    break
            result[result_key] = value
            break
    if result:
        _LOGGER.debug("Oclean brush session data mapped: %s", result)
    else:
        _LOGGER.debug("Oclean JSON brush data – no known keys matched: %s", data)
    return result


def parse_battery(data: bytes) -> int | None:
    """Parse battery level from the standard BLE Battery Characteristic.

    Returns battery percentage (1–100) or None if data is invalid.

    0 means "not measured yet": right after waking up the brush reports 0 on
    0x2A19 before it has measured the battery (OCLEANX20 fw 0.0.3.9: first
    read 0x00, next poll 22 %). A brush that is really at 0 % cannot be
    connected to, so the last known level is kept instead.
    """
    if not data:
        return None
    level = data[0]
    if level == 0:
        _LOGGER.debug("Oclean battery value 0 ignored (not measured yet after wake-up)")
        return None
    if level <= 100:
        return level
    _LOGGER.warning("Oclean unexpected battery value: %d", level)
    return None
