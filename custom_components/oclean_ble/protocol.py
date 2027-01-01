"""Device protocol profiles for Oclean BLE devices.

Each profile describes which GATT characteristics to subscribe and which
commands to send for one device family.  The coordinator selects the correct
profile after reading the Model Number from the BLE Device Information Service
(DIS) and uses it for every subsequent step of the poll.
"""

from __future__ import annotations

from dataclasses import dataclass

from .const import (
    AREA_COVERAGE_NORM_THRESHOLD,
    AREA_COVERAGE_V0_THRESHOLD,
    AREA_COVERAGE_Y3PD_THRESHOLD,
    AREA_COVERAGE_YD0003_THRESHOLD,
    CHANGE_INFO_UUID,
    CMD_QUERY_DEVICE_SETTINGS,
    CMD_QUERY_RUNNING_DATA,
    CMD_QUERY_RUNNING_DATA_T1,
    CMD_QUERY_STATUS,
    READ_NOTIFY_CHAR_UUID,
    RECEIVE_BRUSH_UUID,
    SEND_BRUSH_CMD_UUID,
    WRITE_CHAR_UUID,
)


@dataclass(frozen=True)
class DeviceProtocol:
    """Static capability profile of one Oclean device family.

    Attributes:
        name:                Human-readable family name (used in log messages).
        notify_chars:        GATT characteristics to subscribe for notifications.
        query_commands:      Sequence of (characteristic_uuid, command_bytes) pairs
                             to send after subscribing.  Sent in order; errors are
                             logged at DEBUG level and do not abort the poll.
        supports_pagination: True if the device supports 0309 session pagination
                             (Type-0 / Oclean X Pro family only).
        write_char:          GATT characteristic UUID used for one-off write commands
                             (area_remind, brush_head_max, reset_brush_head,
                             time calibration).  Type-0 and Type-Z1 use fbb85;
                             Type-1 uses fbb89.
        uses_t1_calibration: True if time calibration uses the 0201 + 8-byte datetime
                             payload (Type-1 / Type-Z1 format, mo5292L in APK).  False
                             uses the 020E + 4-byte big-endian Unix timestamp (Type-0
                             default).
        brush_head_max_little_endian: 0217 writes its uint16 little-endian
                             (APK 4.0.8 g/f mode 2, OCLEAN_Y5); every other
                             handler that supports 0217 uses big-endian.
    """

    name: str
    notify_chars: tuple[str, ...]
    query_commands: tuple[tuple[str, bytes], ...]
    supports_pagination: bool
    write_char: str = WRITE_CHAR_UUID
    uses_t1_calibration: bool = False
    brush_head_max_little_endian: bool = False


# ---------------------------------------------------------------------------
# Concrete profiles
# ---------------------------------------------------------------------------

#: Type-0 – reserved; currently no confirmed production devices use this profile.
#: OCLEANY3 was previously here but was reclassified to TYPE1 (issue #49).
TYPE0 = DeviceProtocol(
    name="Type-0",
    notify_chars=(READ_NOTIFY_CHAR_UUID, CHANGE_INFO_UUID),
    query_commands=(
        (WRITE_CHAR_UUID, CMD_QUERY_STATUS),
        (WRITE_CHAR_UUID, CMD_QUERY_DEVICE_SETTINGS),
        (WRITE_CHAR_UUID, CMD_QUERY_RUNNING_DATA),
    ),
    supports_pagination=True,
)

#: Type-1 – Oclean X / OCLEANY3M  (0307 push records)
TYPE1 = DeviceProtocol(
    name="Type-1",
    notify_chars=(READ_NOTIFY_CHAR_UUID, RECEIVE_BRUSH_UUID),  # fbb89 write-only, subscribe always fails
    # APK 4.0.4 (C3385w0 mode 1, C3352g mode 0) and 4.0.8 (g/i, g/e): 0303 and
    # 030201 are written to fbb85; only 0307 goes to fbb89.  Logs confirm it:
    # 0303 via fbb89 (bef5be21, Mar 2026) never produced a STATE response, while
    # 0303 via fbb85 always did.
    # 0202 is deliberately absent: it is clearRunningDate() and wipes the stored
    # sessions right before 0307 reads them (issue #155, see const.py).
    query_commands=(
        (WRITE_CHAR_UUID, CMD_QUERY_STATUS),
        (WRITE_CHAR_UUID, CMD_QUERY_DEVICE_SETTINGS),
        (SEND_BRUSH_CMD_UUID, CMD_QUERY_RUNNING_DATA_T1),
    ),
    supports_pagination=False,
    # All standalone writes (0201 calibration, 0206 brush scheme, 0209 area-remind,
    # 0217 brush-head-max-days, …) also use fbb85.
    write_char=WRITE_CHAR_UUID,
    uses_t1_calibration=True,
)

#: Type-Z1 – Oclean Z1 / OCLEANY5
#: APK handler: C3350f mode=1 (p105g/C3350f.java)
#: Query commands routed to fbb85 except 0307 which goes to fbb89.
#: Notify characteristics: fbb86 + fbb90 (fbb89 is write-only, subscribe fails).
#: Time calibration uses the TYPE1 format (0201 + 8-byte datetime, mo5292L).
#: Area-remind command: 0209 + byte (mo5305l0, same for all modes in C3350f).
#: Brush-head-max-days: 0217 + 2-byte LE short (APK 4.0.8 g/f.java:1612, mode 2).
TYPE_Z1 = DeviceProtocol(
    name="Type-Z1",
    notify_chars=(READ_NOTIFY_CHAR_UUID, RECEIVE_BRUSH_UUID),
    query_commands=(
        (WRITE_CHAR_UUID, CMD_QUERY_STATUS),
        (WRITE_CHAR_UUID, CMD_QUERY_DEVICE_SETTINGS),
        (SEND_BRUSH_CMD_UUID, CMD_QUERY_RUNNING_DATA_T1),
    ),
    supports_pagination=False,
    write_char=WRITE_CHAR_UUID,
    uses_t1_calibration=True,
    brush_head_max_little_endian=True,
)

#: Legacy – Oclean Air 1 / OCLEANA1, A1a-A1d
#: APK 4.0.8 handler g/f mode 1 (i/a.java cases 6-10, g/f.java):
#: - subscribes to 2A19, fbb86 **and fbb90** (g/f.java:79-83); 0303/0302 replies
#:   arrive on fbb86, the 0307 *B# session stream on fbb90 (issue #162),
#: - never reads a characteristic – everything is a notification,
#: - time calibration is 0201 + datetime (g/f.java:259-273), no 020E,
#: - 0307 goes to fbb89, everything else to fbb85, no pagination.
#: fbb86/fbb90 have no CCCD on this brush; _subscribe_notifications then tries
#: the no-CCCD path, and the coordinator falls back to READ / fbb90 polling.
#: Records use their own layout (no score, 12 zones): parser.parse_a1_record.
LEGACY = DeviceProtocol(
    name="Legacy",
    notify_chars=(READ_NOTIFY_CHAR_UUID, RECEIVE_BRUSH_UUID),
    query_commands=(
        (WRITE_CHAR_UUID, CMD_QUERY_STATUS),  # 0303 – state + battery (byte 3)
        (WRITE_CHAR_UUID, CMD_QUERY_DEVICE_SETTINGS),  # 0302 – brush-head counter
        (SEND_BRUSH_CMD_UUID, CMD_QUERY_RUNNING_DATA_T1),  # 0307 via fbb89 – session data
    ),
    supports_pagination=False,
    uses_t1_calibration=True,
)

#: Models whose *B# records use the Air 1 layout (APK g/f mode 1).
A1_RECORD_MODELS: frozenset[str] = frozenset({"OCLEANA1", "OCLEANA1a", "OCLEANA1b", "OCLEANA1c", "OCLEANA1d"})

#: Oclean SE (OCLEANY2). Confirmed from device logs (FW 1.0.0.7, Rev.D):
#: - the 0307 ``*B#`` stream carries **40-byte** records whose first 4 bytes are
#:   a big-endian Unix timestamp; the rest is the Air 1 layout shifted by 2
#:   (see ``parser.parse_se_record``);
#: - the '#'-framed 0302 reply is 27 bytes; bytes 0-3 are the brush clock as a
#:   big-endian Unix timestamp (the date at 16-21 is only an echo of 0201);
#: - TYPE1's ``0201`` + 8-byte datetime does NOT set that clock: right after it
#:   the clock reads 2016-05-27 04:24:30 (the factory default) and every session
#:   brushed afterwards is stamped relative to it. The coordinator therefore
#:   uses its own calibration for SE (``SE_CLOCK_METHODS``) and checks the
#:   result against the clock in the 0302 reply.
SE_RECORD_MODELS: frozenset[str] = frozenset({"OCLEANY2"})

#: Calibration commands tried in order for SE models until the brush clock read
#: back from 0302 matches HA's time. "none" = stop calibrating (the clock is at
#: least no longer reset on every poll).
SE_CLOCK_METHODS: tuple[str, ...] = ("020e_unix", "0201_unix", "none")


def is_se_model(model_id: str | None) -> bool:
    """True for the Oclean SE family (40-byte Unix-timestamp records)."""
    return bool(model_id) and model_id in SE_RECORD_MODELS


#: Oclean One (OCLEANX1, issue #221): APK handler g/a1 uses the same 40-byte
#: Unix-timestamp records as the SE (``w.b.d()`` + ``q.G``), confirmed by a
#: device log (FW 1.0.1.18, Rev.D). Unlike the SE its clock is set correctly by
#: TYPE1's ``0201`` + datetime (0302 bytes 0-3 matched host time), so it does
#: not get the SE calibration.
ONE_RECORD_MODELS: frozenset[str] = frozenset({"OCLEANX1"})

#: All models with 40-byte Unix-timestamp *B# records.
UNIX_RECORD_MODELS: frozenset[str] = SE_RECORD_MODELS | ONE_RECORD_MODELS


def has_unix_records(model_id: str | None) -> bool:
    """True for models whose *B# records are 40 bytes with a Unix timestamp (SE, One)."""
    return bool(model_id) and model_id in UNIX_RECORD_MODELS


#: Models that must not get the brush-scheme select: their pNum family
#: (21-50 for the SE and One) has no known gear table, and the TYPE1 scheme
#: packets are not acknowledged by the SE ("no ACK" in device logs).
NO_SCHEME_MODELS: frozenset[str] = UNIX_RECORD_MODELS

#: Unknown – fallback for unrecognised or absent model IDs.
#: Subscribes to all known characteristics and sends all known commands so
#: that new devices produce useful debug logs and degrade gracefully.
UNKNOWN = DeviceProtocol(
    name="Unknown",
    notify_chars=(
        READ_NOTIFY_CHAR_UUID,
        RECEIVE_BRUSH_UUID,
        CHANGE_INFO_UUID,
        SEND_BRUSH_CMD_UUID,
    ),
    query_commands=(
        (WRITE_CHAR_UUID, CMD_QUERY_STATUS),
        (WRITE_CHAR_UUID, CMD_QUERY_DEVICE_SETTINGS),
        (WRITE_CHAR_UUID, CMD_QUERY_RUNNING_DATA),
        (SEND_BRUSH_CMD_UUID, CMD_QUERY_RUNNING_DATA_T1),
    ),
    supports_pagination=True,  # safe: pagination stops when no new sessions arrive
)


# ---------------------------------------------------------------------------
# Model-ID → protocol lookup
# ---------------------------------------------------------------------------

_MODEL_MAP: dict[str, DeviceProtocol] = {
    # ------------------------------------------------------------------
    # Type-1 – 0307 push via RECEIVE_BRUSH_UUID / SEND_BRUSH_CMD_UUID
    # APK handler: C3385w0 mode=1
    # ------------------------------------------------------------------
    "OCLEANY3M": TYPE1,  # Oclean X              – confirmed (logs 2026-02-21)
    "OCLEANY3MH": TYPE1,  # Oclean X (HW variant) – confirmed (logs 2026-03-09, issue #19)
    "OCLEANY3MT": TYPE1,  # Oclean X (T)          – APK DeviceType 25
    "OCLEANY3MTN": TYPE1,  # Oclean X (TN)         – APK DeviceType 26
    "OCLEANY3MN": TYPE1,  # Oclean X (N)          – APK DeviceType 27
    "OCLEANY3N": TYPE1,  # Oclean X (N model)    – APK DeviceType 28
    "OCLEANY3MD": TYPE1,  # Oclean X (MD)         – APK DeviceType 30
    "OCLEANY3D": TYPE1,  # Oclean X (D)          – APK DeviceType 32
    "OCLEANY3D1": TYPE1,  # Oclean X (D1)         – APK DeviceType 33
    "OCLEANY3D2": TYPE1,  # Oclean X (D2)         – APK DeviceType 43
    "OCLEANR3L": TYPE1,  # Oclean R3L            – APK DeviceType 38
    # APK handler: C3352g mode=0  (same BLE structure as OCLEANY3P)
    "OCLEANY3P": TYPE1,  # Oclean X Pro Elite    – confirmed (logs 2026-02-25, issue #3)
    "OCLEANY3PB": TYPE1,  # Oclean X Pro Digital  – confirmed TYPE1 BLE stack (issue #89)
    "OCLEANY3PD": TYPE1,  # Oclean X Pro Elite D  – APK DeviceType 29
    # OCLEANY3X is newer than this APK (no DeviceType entry), but the reporter
    # in issue #110 identifies it as an Oclean X Pro Elite, i.e. the same
    # product as OCLEANY3P, which uses the C3352g TYPE1 stack.
    "OCLEANY3X": TYPE1,  # Oclean X Pro Elite (X) – issue #110
    # HH 0010, APK handler g/v0 (WiFi model): TYPE1 commands and characteristics,
    # but length-prefixed session records, see LENGTH_PREFIXED_RECORD_CODES.
    "OCLEANY3XB": TYPE1,  # issue #233
    # OCLEANX20 – Oclean X Pro 20: confirmed TYPE1 via debug logs (issue #37, 2026-03-09)
    # No CHANGE_INFO_UUID, fbb89 write-only (subscribe fails), 0307 push via fbb90.
    # Same year_byte=0/021f/5100 pattern as OCLEANY3P.
    "OCLEANX20": TYPE1,  # Oclean X Pro 20       – confirmed (logs 2026-03-09, issue #37)
    "OCLEANV1a": TYPE1,  # Oclean X Ultra        – confirmed TYPE1 inline format (issue #81)
    # Also newer than this APK. Same Oclean X Ultra family as OCLEANV1a, which
    # was confirmed TYPE1 from device logs.
    "OCLEANV20": TYPE1,  # Oclean X Ultra 20     – issue #134
    # ------------------------------------------------------------------
    # Type-1 – Oclean X Pro / OCLEANY3 family
    # Previously mapped to Type-0 (0308/fbb86) based on APK analysis, but
    # empirical BLE logs (issue #49, 2026-03-10) show the device only pushes
    # session data when CMD 0307 is sent to fbb89 (SEND_BRUSH_CMD_UUID).
    # With Type-0 the device receives 0308 on fbb85 and returns nothing.
    # The response uses the same *B# multi-packet format as OCLEANY3P.
    # ------------------------------------------------------------------
    "OCLEANY3": TYPE1,  # Oclean X Pro          – corrected (logs 2026-03-10, issue #49)
    "OCLEANY3S": TYPE1,  # Oclean X Pro (S)      – APK DeviceType 9
    "OCLEANY3T": TYPE1,  # Oclean X Pro (T)      – APK DeviceType 10
    # ------------------------------------------------------------------
    # Type-Z1 – Oclean Z1 / OCLEANY5
    # APK handler: C3350f mode=1
    # 0303/0302 via fbb85; 0307 via fbb89; notify on fbb86+fbb90.
    # ------------------------------------------------------------------
    "OCLEANY5": TYPE_Z1,  # Oclean Z1 – confirmed (issue #69, 2026-03-23)
    # ------------------------------------------------------------------
    # Legacy – fbb86 has no CCCD; battery read via direct characteristic read
    # APK handler: C3385w0 mode=0 (Air 1 family)
    # ------------------------------------------------------------------
    "OCLEANA1": LEGACY,  # Oclean Air 1          – confirmed (logs 2026-02-27, issue #7)
    "OCLEANA1a": LEGACY,  # Oclean Air 1a         – APK DeviceType 7
    "OCLEANA1b": LEGACY,  # Oclean Air 1b         – APK DeviceType 15
    "OCLEANA1c": LEGACY,  # Oclean Air 1c         – APK DeviceType 17
    "OCLEANA1d": LEGACY,  # Oclean Air 1d         – APK DeviceType 18
    # ------------------------------------------------------------------
    # Type-1 – Oclean Air 1e / Air 1f
    # APK handler: C3352g mode=3.  Same GATT setup as TYPE1 (subscribes fbb90,
    # sends 0307 via fbb89).  Only difference: brush-head reset uses 0313
    # instead of TYPE1's 030201.  Session flow is identical to TYPE1.
    # ------------------------------------------------------------------
    "OCLEANA1e": TYPE1,  # Oclean Air 1e         – APK DeviceType 31
    "OCLEANA1f": TYPE1,  # Oclean Air 1f         – APK DeviceType 33
    # ------------------------------------------------------------------
    # Oclean SE / OCLEANY2 – APK handler C3391z0 (DeviceType OCLEAN_SE).
    # Despite being an older Dialog-era class, its GATT usage is exactly the
    # TYPE1 profile: 0303 / 030201 and the time calibration all
    # go to OCLEAN_WRITE_INFO_UUID (fbb85), and the session query goes to
    # OCLEAN_SEND_BRUSH_CMD_UUID (fbb89).
    #
    # Caveat: C3391z0 branches on CheckDeviceVision.seProtocol(firmware), which
    # is a *firmware revision* check, not a model one:
    #   fw >= 1.0.0.6 -> 3 (0307 + 030201)  <- what TYPE1 sends
    #   fw >= 1.0.0.4 -> 2 (0307 + 0302)
    #   older         -> 1 (0306 + 0301)    <- NOT supported by TYPE1
    # So current firmware works; a pre-1.0.0.4 device would need 0306 instead
    # of 0307. No such device has been reported (issue #141).
    # Record layout, clock and calibration differ from the rest of TYPE1:
    # see SE_RECORD_MODELS below.
    # ------------------------------------------------------------------
    "OCLEANY2": TYPE1,  # Oclean SE             – APK C3391z0 (issue #141)
    # ------------------------------------------------------------------
    # Oclean One / OCLEANX1 – APK handler g/a1 (DeviceType OCLEAN_ONE).
    # CheckDeviceVision.oneProtocol(firmware): fw >= 1.0.1.15 -> 3
    # (0307 + 030201, as TYPE1 sends), >= 1.0.1.12 -> 2 (0307 + 0302),
    # older -> 1 (0306 + 0301, not supported). Records: ONE_RECORD_MODELS.
    # ------------------------------------------------------------------
    "OCLEANX1": TYPE1,  # Oclean One            – APK g/a1 (issue #221)
    # ------------------------------------------------------------------
    # Not mapped → UNKNOWN fallback (tries all chars/commands, logs everything):
    #   OCLEANX1+/OCLEANY2+/OCLEANK1 – older Dialog handler classes
    #   OCLEANW1/W1a/W1b/W1d – Wone serial protocol, unrelated BLE stack
    #   OCLEANC1 – WiFi only, no BLE session data
    #   0001..000F generic model IDs – handler confirmed but protocol untested via BLE
    # ------------------------------------------------------------------
}


def protocol_for_model(model_id: str | None) -> DeviceProtocol:
    """Return the DeviceProtocol for a BLE DIS model-ID string.

    Behaviour:
    * Absent model ID (None/empty) → UNKNOWN, the discovery profile (subscribes to
      all characteristics and sends all commands). The coordinator keeps re-reading
      the DIS until a model is known, so this is only the transient pre-DIS state.
    * Present but unmapped model ID → TYPE1. Every modern Oclean brush (Oclean X /
      X Pro / X Pro Elite families, the C3385w0 / C3352g handlers) uses the TYPE1
      BLE stack, so a new/unrecognised model gets a working poll out of the box
      instead of the noisier discovery-only UNKNOWN profile. Out-of-scope families
      (Dialog/Wone serial, WiFi-only) would not yield session data under UNKNOWN
      either, so TYPE1 is no worse for them.
    """
    if not model_id:
        return UNKNOWN
    return _MODEL_MAP.get(model_id, TYPE1)


#: Models that get ``0213 02`` (setBindingSuccess) after the TYPE1 ``0201``
#: datetime, exactly like the official app (issue #155). OCLEANY3PB (X Pro
#: Digital) stores sessions with month=0 although ``0201`` sets its clock for the
#: running connection. APK 4.0.8 ``g/g.java`` (OCLEAN_0003) sends on every
#: connection ``0201`` (calibrationTime -> B() -> L("")) and ``0213 02``
#: (setBindingSuccess -> i0); it has no ``020E`` at all, so v1.5.1's extra
#: ``020E`` was dropped. Whether ``0213 02`` keeps the clock is unconfirmed.
BINDING_CONFIRM_MODELS: frozenset[str] = frozenset({"OCLEANY3PB"})


def needs_binding_confirmation(model_id: str | None) -> bool:
    """True if *model_id* gets the app's ``0213 02`` after time calibration (issue #155)."""
    return bool(model_id) and model_id in BINDING_CONFIRM_MODELS


#: Models whose device clock is read (``0302``) before ``0201`` on every poll, to
#: see whether the brush keeps its clock between connections (issue #155,
#: diagnostic). The app does not do this read.
CLOCK_PROBE_MODELS: frozenset[str] = frozenset({"OCLEANY3PB"})


def needs_clock_probe(model_id: str | None) -> bool:
    """True if *model_id* gets the pre-calibration clock read (issue #155)."""
    return bool(model_id) and model_id in CLOCK_PROBE_MODELS


def is_known_model(model_id: str | None) -> bool:
    """True if the model ID is explicitly mapped (not just the TYPE1 fallback).

    Used to gate device-specific *write* features (e.g. brush-scheme selection)
    that need per-model knowledge, even though unmapped models still *poll* as
    TYPE1 via ``protocol_for_model``.
    """
    return bool(model_id) and model_id in _MODEL_MAP


# ---------------------------------------------------------------------------
# Devices identified by an "HH" DIS hardware revision (issue #154)
# ---------------------------------------------------------------------------
#: APK 4.0.8 resolves the device type from bytes 2-3 of a hardware revision
#: that starts with "HH" (e.g. ``HH 00 0B 00 01`` -> OCLEAN_000B), before the
#: model string. Codes whose app profile (fc/a.java) sets ``isNewValidBrushTime``:
#: a zone counts as covered when its raw value is >= 9 s (a2/b.java), without the
#: duration normalisation of older models.
RAW_AREA_SECONDS_CODES: frozenset[str] = frozenset(
    {"0001", "0003", "0004", "0005", "0006"} | {f"{c:04X}" for c in range(0x0A, 0x15)}
)
#: Codes handled by APK g/i.java, whose record has no gestureCode/powerArray
#: (androidx/fragment/app/q.java:295-394); bytes 30-32 are zone time / unused.
NO_GESTURE_POWER_CODES: frozenset[str] = frozenset({"0004", "000B"})


def hh_device_code(hw_revision: str | None) -> str | None:
    """Return the 4-hex-digit device code of an "HH" hardware revision, else None."""
    if not hw_revision or len(hw_revision) < 4 or not hw_revision.startswith("HH"):
        return None
    code = f"{ord(hw_revision[2]):02X}{ord(hw_revision[3]):02X}"
    return None if code == "0000" else code  # the app ignores 0000 (DeviceType.java:113)


def uses_raw_area_seconds(hw_revision: str | None) -> bool:
    """True if the app rates zone coverage on raw seconds for this device."""
    return hh_device_code(hw_revision) in RAW_AREA_SECONDS_CODES


#: WiFi models whose *B# header also carries the total data length (w/b.java:151-215)
#: and whose records start with their own length (androidx/fragment/app/q.java:542 H,
#: :666 I; both have the fields we read at the same place). APK handlers g/v0, g/r
#: (0005, 0006, 000D, 0011) and g/b0 (0007).
LENGTH_PREFIXED_RECORD_CODES: frozenset[str] = frozenset(
    {"0005", "0006", "0007", "000C", "000D", "0010", "0011", "0012", "0013", "0014"}
)
#: Used only while the hardware revision is not known. The X Pro 20 and X Ultra
#: replies in the logs have this header (issue #37).
LENGTH_PREFIXED_RECORD_MODELS: frozenset[str] = frozenset({"OCLEANY3XB", "OCLEANX20", "OCLEANV1a", "OCLEANV20"})
#: Codes of that format the app shows with 8 instead of 12 zones, covered above 7 s (a2/b.java:379-401 I).
_EIGHT_ZONE_WIFI_CODES: frozenset[str] = frozenset({"0005", "0006"})


def has_length_prefixed_records(model_id: str | None, hw_revision: str | None) -> bool:
    """True for devices whose *B# records carry a length prefix (APK g/v0, g/r, g/b0)."""
    if model_id == "OCLEANY3D2":
        return False  # the app never looks at this model's hardware code (DeviceType.java:107-112)
    code = hh_device_code(hw_revision)
    if code is not None:
        return code in LENGTH_PREFIXED_RECORD_CODES
    return model_id in LENGTH_PREFIXED_RECORD_MODELS


def coverage_rule(model_id: str | None, hw_revision: str | None) -> tuple[int, bool]:
    """``(threshold in seconds, compare raw seconds)`` for the zone coverage.

    APK thresholds per profile (a2/b.java:316-342): Y3PD 10, YD0003 8, others 9;
    WiFi models 5 (J) or 8 (I).
    """
    code = hh_device_code(hw_revision)
    length_prefixed = has_length_prefixed_records(model_id, hw_revision)
    if model_id == "OCLEANY3PD":
        threshold = AREA_COVERAGE_Y3PD_THRESHOLD
    elif length_prefixed and code not in _EIGHT_ZONE_WIFI_CODES:
        threshold = AREA_COVERAGE_V0_THRESHOLD
    elif length_prefixed or code == "0003":
        threshold = AREA_COVERAGE_YD0003_THRESHOLD
    else:
        threshold = AREA_COVERAGE_NORM_THRESHOLD
    return threshold, length_prefixed or uses_raw_area_seconds(hw_revision)


def has_gesture_power(hw_revision: str | None) -> bool:
    """False for devices whose records carry no gestureCode/powerArray."""
    return hh_device_code(hw_revision) not in NO_GESTURE_POWER_CODES


#: Models handled by APK g/e mode 0 (i/a.java switch cases 26/27) and g/f
#: mode 1 (Air 1 family). Their stream parser (w/b.e()) always reads
#: ``count × 42`` bytes: no short records.
FIXED_RECORD_MODELS: frozenset[str] = frozenset({"OCLEANY3P", "OCLEANY3PD"}) | A1_RECORD_MODELS | UNIX_RECORD_MODELS


def allows_short_records(model_id: str | None) -> bool:
    """True if *B# streams from this model may contain short 24-byte records.

    Short records were seen on OCLEANY3X (issue #154, handler g/i). The
    Y3P/Y3PD handler g/e slices fixed 42-byte records, so the short-record
    heuristic must not cut a full record whose gesture bytes are 0xFF there
    (issue #172). Unknown models keep the heuristic.
    """
    return model_id not in FIXED_RECORD_MODELS


def format_hw_revision(hw_revision: str | None) -> str | None:
    """Readable hardware revision: ``HH\\x00\\x0b\\x00\\x01`` -> ``HH 000B 0001``."""
    code = hh_device_code(hw_revision)
    if code is None or hw_revision is None:
        return hw_revision.strip("\x00") if hw_revision else hw_revision
    rest = "".join(f"{ord(ch):02X}" for ch in hw_revision[4:])
    return f"HH {code} {rest}".rstrip()


#: Models whose app handler has no 0217 (brush-head max lifetime) command: the Air 1
#: family runs on g/f mode 1 (A1-A1d) and g/e mode 1 (A1e/A1f); both fall back to
#: g/d.x(), which sends nothing (APK 4.0.8 i/a.java + i/d.java). The Oclean One
#: handler g/a1 sends neither 0217 nor 020F either (its command set is 0201-0203,
#: 0206/0207/0209, 020B-020E, 0212, g/a1.java:206-246); its 0302 frame reads 0 there.
NO_BRUSH_HEAD_MAX_MODELS: frozenset[str] = (
    frozenset({"OCLEANA1", "OCLEANA1a", "OCLEANA1b", "OCLEANA1c", "OCLEANA1d", "OCLEANA1e", "OCLEANA1f"})
    | ONE_RECORD_MODELS
)


def supports_brush_head_max(model_id: str | None) -> bool:
    """True unless the model is known to lack the 0217 command (unknown models keep it)."""
    return model_id not in NO_BRUSH_HEAD_MAX_MODELS


def has_device_brush_head(model_id: str | None) -> bool:
    """False if the brush keeps no brush-head counter of its own (Air 1 family).

    The app profile of A1-A1F has ``hasHead = false`` (fc/a.java). The app then
    reads and resets the brush-head counter through the cloud
    (BrushHeaderActivity.java:58-62, 96-104) and never sends ``020F``: its
    handlers g/f mode 1 and g/e mode 1 fall back to g/d.F0(), which sends
    nothing. Unknown models keep the device counter.
    """
    return model_id not in NO_BRUSH_HEAD_MAX_MODELS


#: Device switches per APK 4.0.8 handler (i/a.java + i/d.java):
#: g/e mode 0 (Y3P, Y3PD, 0001), g/g (0003, 000A) and g/i mode 0 (0004, 000B)
#: send 0222 brush pause, 0223 lift to wake and 0209 wake-up mode; g/i mode 1
#: (Y3 / Y3M family, R3L) and every g/f mode (A1-A1d, Y5, 0002) send only 0209;
#: g/e mode 1 (A1e/A1f) sends none. Newer models without an APK handler
#: (OCLEANX20, OCLEANV1a, OCLEANV20) and the SE (OCLEANY2) get none.
_ALL_DEVICE_SWITCHES = frozenset({"brush_pause", "raise_wake", "wake_up_mode"})
_WAKE_UP_MODE_ONLY = frozenset({"wake_up_mode"})
ALL_DEVICE_SWITCH_MODELS: frozenset[str] = frozenset({"OCLEANY3P", "OCLEANY3PD", "OCLEANY3PB", "OCLEANY3X"})
ALL_DEVICE_SWITCH_CODES: frozenset[str] = frozenset({"0001", "0003", "000A", "0004", "000B"})
WAKE_UP_MODE_MODELS: frozenset[str] = frozenset(
    {
        "OCLEANY3",
        "OCLEANY3S",
        "OCLEANY3T",
        "OCLEANY3M",
        "OCLEANY3MH",
        "OCLEANY3MT",
        "OCLEANY3MTN",
        "OCLEANY3MN",
        "OCLEANY3N",
        "OCLEANY3MD",
        "OCLEANY3D",
        "OCLEANY3D1",
        "OCLEANY3D2",
        "OCLEANR3L",
        "OCLEANY5",
    }
    | A1_RECORD_MODELS
)


def device_switch_keys(model_id: str | None, hw_revision: str | None) -> frozenset[str]:
    """Device switches (brush pause / lift to wake / wake-up mode) this brush's app handler sends."""
    if model_id in ALL_DEVICE_SWITCH_MODELS or hh_device_code(hw_revision) in ALL_DEVICE_SWITCH_CODES:
        return _ALL_DEVICE_SWITCHES
    if model_id in WAKE_UP_MODE_MODELS:
        return _WAKE_UP_MODE_ONLY
    return frozenset()
