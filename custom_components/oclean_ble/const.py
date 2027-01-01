"""Constants for the Oclean Toothbrush integration."""

DOMAIN = "oclean_ble"

# Fired once per newly imported brushing session (oldest first).
EVENT_BRUSH_SESSION = f"{DOMAIN}_brush_session"
MANUFACTURER = "Oclean"

# Default polling interval in seconds
DEFAULT_POLL_INTERVAL = 300  # 5 minutes
MIN_POLL_INTERVAL = 60  # 1 minute
POLL_INTERVAL_MANUAL = 0  # sentinel: disable automatic polling; only poll on-demand

# Service names
SERVICE_POLL = "poll"
SERVICE_SET_CUSTOM_SCHEME = "set_custom_scheme"
SERVICE_SAVE_CUSTOM_PROGRAM = "save_custom_program"
SERVICE_DELETE_CUSTOM_PROGRAM = "delete_custom_program"
SERVICE_GET_SESSIONS = "get_sessions"

# Global, cross-device custom-programme store (shared by all config entries).
# File: .storage/oclean_ble_custom_programs
PROGRAMS_STORAGE_KEY = f"{DOMAIN}_custom_programs"
PROGRAMS_STORAGE_VERSION = 1

# Recent sessions kept in the per-MAC store for the get_sessions action:
# whichever bound is reached first.
SESSION_HISTORY_DAYS = 30
SESSION_HISTORY_MAX = 100

# Dispatcher signal fired whenever the custom-programme store changes, so every
# select entity refreshes its options + `programs` attribute.
SIGNAL_PROGRAMS_UPDATED = f"{DOMAIN}_programs_updated"

# Reserved pnum for "send/test without saving": below the custom range (>=120)
# and above every preset, so a test write clobbers neither a preset nor a saved
# custom programme.
SCRATCH_PNUM = 119

# BLE UUIDs
OCLEAN_SERVICE_UUID = "8082caa8-41a6-4021-91c6-56f9b954cc18"

# BLE Device Information Service (0x180A) – standard GATT service
DIS_MODEL_UUID = "00002a24-0000-1000-8000-00805f9b34fb"  # Model Number String
DIS_HW_REV_UUID = "00002a27-0000-1000-8000-00805f9b34fb"  # Hardware Revision String
DIS_SW_REV_UUID = "00002a28-0000-1000-8000-00805f9b34fb"  # Software Revision String
BATTERY_SERVICE_UUID = "0000180f-0000-1000-8000-00805f9b34fb"
BATTERY_CHAR_UUID = "00002a19-0000-1000-8000-00805f9b34fb"  # Read, Notify
READ_NOTIFY_CHAR_UUID = "5f78df94-798c-46f5-990a-855b673fbb86"  # Notify (all types)
WRITE_CHAR_UUID = "9d84b9a3-000c-49d8-9183-855b673fbb85"  # Write (all types)
SEND_BRUSH_CMD_UUID = "5f78df94-798c-46f5-990a-855b673fbb89"  # Write (Type 1 running-data cmd)
RECEIVE_BRUSH_UUID = "5f78df94-798c-46f5-990a-855b673fbb90"  # Notify (Type 1 brush records)
CHANGE_INFO_UUID = "6c290d2e-1c03-aca1-ab48-a9b908bae79e"  # Notify (Type 0 only)

# BLE Commands (hex bytes)
# Source: C3335a.java / C3340b1.java
CMD_QUERY_STATUS = bytes.fromhex("0303")  # mo5295Q0 – all types
# 0202 is NOT a query: it is the APK's clearRunningDate() (g.d.s0() in 4.0.8,
# identical on every BLE handler: g/e, g/f, g/g, g/i). The brush deletes its
# stored, not-yet-synced sessions and replies "0202 OK". The app only sends it
# once while pairing. It must never be part of a poll – sending it before 0307
# made the brush always report zero records (issue #155). Kept for reference only.
CMD_CLEAR_RUNNING_DATA = bytes.fromhex("0202")  # never in a query sequence; only after import (CONF_CLEAR_AFTER_IMPORT)
CMD_CALIBRATE_TIME_PREFIX = bytes.fromhex("020E")  # mo5289B Type 0: + 4-byte BE unix timestamp
# setBindingSuccess(true): 0213 + p(true)=0x02 (APK 4.0.8 g/d.p, f10187r=2). The app
# sends it on every connection (connect queue item 22); we send it to OCLEANY3PB only.
CMD_SET_BINDING_SUCCESS = bytes.fromhex("021302")
CMD_CALIBRATE_TIME_T1_PREFIX = bytes.fromhex("0201")  # mo5292L Type 1 (C3352g): + 8-byte datetime payload
CMD_QUERY_RUNNING_DATA = bytes.fromhex("0308")  # mo5299S0 Type 0 / C3340b1 – fetch brush records
CMD_QUERY_RUNNING_DATA_T1 = bytes.fromhex("0307")  # Type 1 (Oclean X): send to SEND_BRUSH_CMD_UUID
CMD_QUERY_RUNNING_DATA_NEXT = bytes.fromhex("0309")  # mo5301W0 – follow-up page
CMD_QUERY_EXTENDED_DATA_T1 = bytes.fromhex("0314")  # mo5337g1 – C3376s (Oclean X Pro); extended session data
CMD_QUERY_DEVICE_SETTINGS = bytes.fromhex(
    "030201"
)  # mo5301W0 / W0 – request device settings (modeNum, areaRemind, brush head counters, etc.)

# Response type markers (first 2 bytes)
# Observed on Oclean X: the device echoes the command prefix as the response type.
# CMD_QUERY_STATUS (0303) → response starts with 0303
# CMD_QUERY_RUNNING_DATA (0308) → response starts with 0308
# CMD_CLEAR_RUNNING_DATA (0202) → response is "0202 4F 4B" (= "OK", records deleted)
RESP_STATE = bytes.fromhex("0303")  # Response to CMD_QUERY_STATUS – device status
RESP_DEVICE_SETTINGS = bytes.fromhex("0302")  # Device-Info notification – settings + brush head counters
RESP_INFO = bytes.fromhex("0308")  # Response to CMD_QUERY_RUNNING_DATA – brush records (Type 0)
RESP_INFO_T1 = bytes.fromhex("0307")  # Response to CMD_QUERY_RUNNING_DATA_T1 – brush records (Type 1, Oclean X)
RESP_DEVICE_INFO = bytes.fromhex("0202")  # Response to CMD_CLEAR_RUNNING_DATA – "OK" acknowledge
RESP_DEVICE_SETTINGS = bytes.fromhex("0302")  # Response to CMD_QUERY_DEVICE_SETTINGS – device settings payload
RESP_K3GUIDE = bytes.fromhex("0340")  # Real-time zone guidance during brushing (K3 devices)
RESP_EXTENDED_T1 = bytes.fromhex("0314")  # Response to CMD_QUERY_EXTENDED_DATA_T1 (score candidate)
RESP_SCORE_T1 = bytes.fromhex("0000")  # Score push (Type-1, Oclean X series): payload[0] = score 0-100
RESP_SESSION_META_T1 = bytes.fromhex("5a00")  # Session metadata push (Type-1): date/time + duration
RESP_BRUSH_AREAS_T1 = bytes.fromhex("2604")  # Per-tooth-area pressure data (Type-1)
RESP_UNKNOWN_5400 = bytes.fromhex(
    "5400"
)  # Unknown push (Type-1, Oclean X); not in APK – empirical analysis in progress
# OCLEANY3P-specific notification types (observed 2026-02-24, sw=1.0.0.41)
# Sent by device in response to CMD_QUERY_RUNNING_DATA_T1 (0307) on SEND_BRUSH_CMD_UUID.
# Analogous to 2604 (area pressures) and 5a00 (session meta) on OCLEANY3M.
# Byte layout confirmed from log analysis (2026-03-07) against APK C3352g fallback.
RESP_BRUSH_AREAS_Y3P = bytes.fromhex("021f")  # Zone/area pressure data for OCLEANY3P (analog to 2604)
RESP_SESSION_META_Y3P = bytes.fromhex("5100")  # Session metadata for OCLEANY3P (analog to 5a00)
# OCLEANY3MH-specific notification types (observed 2026-03-10, issue #19).
# Format not yet confirmed; logged verbosely for research.
RESP_UNKNOWN_4B00 = bytes.fromhex("4b00")  # Unknown push on OCLEANY3MH; may be session index/list
# Note: 0x3A03 is NOT registered here because byte 0 appears to vary with the
# brushing score (0x3a = 58 in one observed session). The unknown-notification
# fallback in parser.py detects this pattern and logs it verbosely.

# Config entry keys
CONF_MAC_ADDRESS = "mac_address"
CONF_POLL_INTERVAL = "poll_interval"
CONF_DEVICE_NAME = "device_name"
CONF_POLL_WINDOWS = "poll_windows"  # str: "HH:MM-HH:MM[, HH:MM-HH:MM, ...]", "" = disabled
CONF_POST_BRUSH_COOLDOWN = "post_brush_cooldown"  # int hours, 0 = disabled
# bool: send 0202 (clearRunningDate) after the brush's stored sessions are imported,
# like the app does after each sync. Off by default (since v1.7.0); entries
# created before the option existed have no key and stay off too.
CONF_CLEAR_AFTER_IMPORT = "clear_after_import"
DIAGRAM_STYLE_ARCH = "arch"  # coverage image: tooth arch
DIAGRAM_STYLE_RING = "ring"  # coverage image: zone ring with seconds per zone

# Options-flow fields for the multi-step window setup (not persisted; combined into CONF_POLL_WINDOWS).
CONF_WINDOW_COUNT = "window_count"  # int 0-3: how many poll windows the user wants
CONF_WINDOW_START = "window_start"  # str "HH:MM:SS": start time in a per-window step
CONF_WINDOW_END = "window_end"  # str "HH:MM:SS": end time in a per-window step
DEFAULT_POST_BRUSH_COOLDOWN = 0
# Daily poll: one scheduled poll per day at a fixed time instead of the interval.
CONF_DAILY_POLL = "daily_poll"  # bool
CONF_DAILY_POLL_TIME = "daily_poll_time"  # str "HH:MM[:SS]" (local time)
DEFAULT_DAILY_POLL_TIME = "23:00:00"
# A failed daily poll (brush out of range) is retried this often, this many times.
DAILY_POLL_RETRY_INTERVAL_S = 15 * 60
DAILY_POLL_MAX_RETRIES = 8

# Coordinator data keys
DATA_BATTERY = "battery"
DATA_LAST_BRUSH_SCORE = "last_brush_score"
DATA_LAST_BRUSH_DURATION = "last_brush_duration"
# Scheduled programme length of the last session (the record's bytes-7-8 field);
# real brushed time lives in DATA_LAST_BRUSH_DURATION. Shown as sensor attribute.
DATA_LAST_BRUSH_DURATION_SCHEDULED = "last_brush_duration_scheduled"
DATA_LAST_BRUSH_PRESSURE = "last_brush_pressure"
DATA_LAST_BRUSH_TIME = "last_brush_time"

# BLE connection timeout in seconds
BLE_CONNECT_TIMEOUT = 10
# Post-connect pause before issuing GATT commands (proxy backend needs time to
# finish processing the GATT service table after establish_connection returns).
BLE_POST_CONNECT_DELAY = 2.0
# Time to wait for the session reply after the last query command. Every packet of
# a *B# stream starts it again, as in the app (g/b.java), so a large store or a slow
# ESPHome proxy (observed ~437 B/s) does not cut the stream.
BLE_NOTIFICATION_WAIT = 8
# A stream may use the poll's total timeout up to this rest, which the battery read
# and the disconnect need.
BLE_STREAM_RESERVE = 10
# Extra wait after receiving a session, allowing the device time to push
# enrichment notifications (0000 score, 2604 zone pressures).  These are
# unsolicited pushes the device sends shortly after the 0307 session response.
BLE_ENRICHMENT_WAIT = 1.5
# Wait for the reply to one query command before sending the next one.  The APK
# (g/b.java) blocks on every command until its notification arrives; sending
# 0303/0302/0307 back to back lets a late 0302 packet interleave with the *B#
# session stream (issue #172).  A missing reply only costs this timeout.
BLE_COMMAND_REPLY_WAIT = 1.5
# Wait for the "OK" ack of a 0206 brush-scheme packet before sending the 020B
# continuation (APK g/b.java: the next packet is only written after the ack).
BLE_SCHEME_ACK_WAIT = 3.0
# Wait before READ fallback poll for devices without CCCD (e.g. OCLEANA1).
BLE_READ_FALLBACK_DELAY = 1.5
# Per-page notification timeout used during 0309 session pagination.
BLE_PAGINATION_TIMEOUT = 2.0
# Timeout for the first start_notify() attempt.  Short so that a TimeoutError
# (e.g. stale CCCD from a crashed connection) triggers the CCCD-clear retry
# quickly instead of wasting 10 s per characteristic.
BLE_SUBSCRIBE_FIRST_TIMEOUT = 3.0
# Timeout for the retry attempt after a CCCD clear.  Longer because the device
# may need a moment to process the CCCD write before re-subscribing.
BLE_SUBSCRIBE_RETRY_TIMEOUT = 5.0
# Maximum total time for a single poll (connect → read → disconnect).
# Prevents a hung GATT operation from blocking HA's event loop indefinitely.
BLE_POLL_TOTAL_TIMEOUT = 60
# Maximum total time for a single write action (connect → write → disconnect),
# e.g. button presses or switch toggles.  Shorter than the poll ceiling because
# actions transfer only a few bytes; still generous enough for 3 connect
# attempts through a slow ESPHome proxy plus the post-connect delay.
BLE_ACTION_TOTAL_TIMEOUT = 45
# The app waits for the brush's "<prefix>...OK" reply before it treats a write
# as done (APK 4.0.8 g/b.java:71-100, error 0x51 on timeout). The wait is the
# BLE manager's receiveTimeout, 15 s (OcleanApplication.java:75).
BRUSH_HEAD_RESET_ACK_TIMEOUT = 15.0  # 020F
CLEAR_RUNNING_DATA_ACK_TIMEOUT = 15.0  # 0202
# Range of the brush-head limit number entity, in MINUTES of brushing (0217 /
# 0302 headMaxTimeLong, uint16). Not days: the issue #172 log shows
# headUsedTimeLong 14 after 6 sessions of 150 s and a limit of 240. The app
# never writes 0217.
BRUSH_HEAD_MAX_MINUTES_MIN = 1
BRUSH_HEAD_MAX_MINUTES_MAX = 65535
# Timeout for a single write_gatt_char() call in the polling path.
# Guards against BlueZ or ESPHome proxy hangs on individual write operations.
BLE_WRITE_TIMEOUT = 5.0
# Polling fallback: when notification subscriptions fail persistently (e.g. BlueZ
# "Notify acquired"), read the response characteristic in a loop instead.
BLE_POLL_FALLBACK_ATTEMPTS = 6
BLE_POLL_FALLBACK_INTERVAL = 1.0
# Shortened notification wait when no notify chars could be subscribed.
# Just enough for the device to process commands before polling starts.
BLE_NOTIFICATION_WAIT_NO_SUB = 2.0

# Brush head reset command
CMD_CLEAR_BRUSH_HEAD = bytes.fromhex("020F")
# Brush scheme set command (TYPE1 devices: OCLEANY3M family)
# Source: C3385w0.java / AbstractC0002b.m28p() — command array {"0206", "020B"}
CMD_SET_BRUSH_SCHEME = bytes.fromhex("0206")  # packet 1 header
CMD_SET_BRUSH_SCHEME_CONT = bytes.fromhex("020B")  # packet 2 header (MTU split only)
# Area reminder command (mo5298S, OcleanBleManager.setAreaRemind)
CMD_AREA_REMIND = bytes.fromhex("020D")  # + 0x01 (on) / 0x00 (off)
# Over-pressure alert command (C3376s.G0, OcleanBleManager.setOverPressure)
CMD_OVER_PRESSURE = bytes.fromhex("0212")  # + 0x01 (on) / 0x00 (off)
# Device switches on the app's device page (APK 4.0.8 OcleanBleManager ->
# g.d.q0 / N0 / m0, DeviceInfoPageImpl.java:316/329/381):
#   setBrushPause     -> 0222 + 01/00  "Toothbrush paused"          (0302 byte 1)
#   setRaiseWake      -> 0223 + 01/00  "Lift toothbrush to wake up" (0302 byte 2)
#   setRunningPattern -> 0209 + 01/EC  "Wake-up mode"               (0302 byte 12, off = 0xEC)
CMD_BRUSH_PAUSE = bytes.fromhex("0222")
CMD_RAISE_WAKE = bytes.fromhex("0223")
CMD_WAKE_UP_MODE = bytes.fromhex("0209")
WAKE_UP_MODE_OFF = 0xEC  # 236: the app's "off" byte for 0209 and the 0302 byte 12 readback
# Brush head limit command (mo5345x, OcleanBleManager.setRunningHeadMaxTime)
# + uint16 minutes of brushing: big-endian on every TYPE1 handler (g/e, g/g, g/i), little-endian on
# OCLEANY5 (g/f mode 2) - see DeviceProtocol.brush_head_max_little_endian.
CMD_BRUSH_HEAD_MAX = bytes.fromhex("0217")

# Coordinator data keys (additional)
DATA_BRUSH_HEAD_USAGE = "brush_head_usage"
DATA_BRUSH_HEAD_DAYS = "brush_head_days"
DATA_MODEL_ID = "model_id"  # Model Number from BLE DIS (e.g. "OCLEANY3M")
DATA_HW_REVISION = "hw_revision"  # Hardware Revision from BLE DIS (e.g. "Rev.D")
DATA_SW_VERSION = "sw_version"  # Software Revision from BLE DIS (e.g. "1.0.0.20")
DATA_LAST_BRUSH_AREAS = "last_brush_areas"  # dict: zone_name → pressure (0-255)
DATA_LAST_BRUSH_COVERAGE = "last_brush_coverage"  # int 0-100: percentage of zones adequately cleaned
# dict: zone_name → ZONE_LEVEL_* (same rule as DATA_LAST_BRUSH_COVERAGE; drives the coverage diagram)
DATA_LAST_BRUSH_ZONE_LEVELS = "last_brush_zone_levels"
# dict: ONE_QUADRANTS name → seconds (Oclean One only, scaled to the brushing time like in the app)
DATA_LAST_BRUSH_QUADRANTS = "last_brush_quadrants"
ZONE_LEVEL_NONE = 0  # zone not brushed (value 0)
ZONE_LEVEL_SHORT = 1  # brushed, but below the coverage threshold
ZONE_LEVEL_COVERED = 2  # counts towards DATA_LAST_BRUSH_COVERAGE
DATA_LAST_BRUSH_PNUM = "last_brush_pnum"  # int (brush-scheme ID; see SCHEME_NAMES below)
DATA_LAST_BRUSH_GESTURE_CODE = "last_brush_gesture_code"  # int 0-255 (APK: byte 14)
DATA_LAST_BRUSH_PRESSURE_RATIO = "last_brush_pressure_ratio"  # list[int] len=5 (bytes 11-15)
DATA_LAST_BRUSH_PRESSURE_CODE = "last_brush_pressure_code"  # int 0/50/60/70/80/90 (APK a.b.m14b over pressureRatio)
DATA_LAST_BRUSH_GESTURE_ARRAY = "last_brush_gesture_array"  # list[int] len=13 (bytes 18-30)
DATA_LAST_BRUSH_POWER_ARRAY = "last_brush_power_array"  # list[int] len=12, each 0-3 (nibbles from bytes 30-32)
DATA_BRUSH_MODE = "brush_mode"  # int: active programme (pNum) from the 0302 settings frame (data byte 11)
# headMaxTimeLong, 0302 data bytes 25-26, minutes of brushing. The key string keeps
# its old "days" name: it is the number entity's unique_id key and the store key.
DATA_BRUSH_HEAD_MAX_MINUTES = "brush_head_max_days"
DATA_AREA_REMIND = "area_remind"  # bool: zone reminder switch from the 0302 settings frame (data byte 23)
DATA_OVER_PRESSURE = "over_pressure"  # bool: over-pressure alert from the 0302 settings frame (data byte 22)
DATA_BRUSH_PAUSE = "brush_pause"  # bool: 0302 data byte 1 (0222)
DATA_RAISE_WAKE = "raise_wake"  # bool: 0302 data byte 2 (0223)
DATA_WAKE_UP_MODE = "wake_up_mode"  # bool: 0302 data byte 12 != 0xEC (0209)
DATA_BATTERY_UPDATED = "battery_updated"  # Unix timestamp of the last real battery reading
# Battery voltage in mV: 0303 STATE bytes 1-2 (big-endian). Not read by the app;
# identified from logs (rises with byte 3 across all devices, 3632 mV @ 22 % to 4250 mV @ 100 %).
DATA_BATTERY_VOLTAGE = "battery_voltage"
# Charging state: 0303 STATE byte 0. APK 4.0.8 g/i.java:1620 forwards it as
# onChargingStateChange (the app never displays it). Confirmed on an OCLEANY3M
# (2026-12-13): 0x01 on the charger, 0x02 off it. 0x03 = on the dock with a
# full battery, so not charging (not seen in our logs yet). Other values are
# not mapped.
DATA_CHARGING = "charging"
STATE_BYTE0_CHARGING = 0x01
STATE_BYTE0_NOT_CHARGING = 0x02
STATE_BYTE0_DOCKED_FULL = 0x03

# Models whose 0307 reply is always count 0 plus the OLDEST stored session, so
# every poll shows the same session until the store is cleared. With the
# clear-after-import option on, 0202 clears it once it is imported. Only the
# X Ultra 20; the X Pro 20 (OCLEANX20) and the first X Ultra (OCLEANV1a) answer
# the same way but are not verified with 0202.
INLINE_STORE_CLEAR_MODELS = frozenset({"OCLEANV20"})
BATTERY_VOLTAGE_MIN_MV = 2500  # plausibility window for a single Li-ion cell
BATTERY_VOLTAGE_MAX_MV = 4500
# Sessions stored on the brush: record count from the 0307 *B# header. The brush
# keeps them until 0202 (clearRunningDate), which the integration only sends with
# CONF_CLEAR_AFTER_IMPORT.
DATA_STORED_SESSIONS = "stored_sessions"
#: Poll-internal: a session's time read in HA's zone, only when its record names another zone.
DATA_SESSION_LOCAL_TS = "session_local_ts"
#: Oclean SE: brush clock (Unix seconds) read back from the 0302 reply; poll-internal.
DATA_SE_CLOCK = "se_clock"
DATA_LAST_POLL = "last_poll"  # Unix timestamp (seconds) of the last successful BLE poll
DATA_DURATION_RATIO = "duration_ratio"  # int 0-100+: duration/240*100 (APK: MineReportModel.timeLongRatio)

# Coverage calculation threshold (APK: C2928q.java — raw_pressure * 4 > 400 → pressure > 100)
COVERAGE_PRESSURE_THRESHOLD = 100

# Per-zone coverage threshold for the gestureArray path (TYPE1 *B# records). This
# reproduces the official app's on-device tooth-diagram logic (a2/b.G, APK 4.0.8;
# docs/apk-spec/06-evaluation.md section 2.4). The multiplier is
# BrushRecordEntity.getTimeLong() (xg/a.java:30), which every import path sets to
# validDuration, the actually brushed seconds (og/a.java:379), not the programme length:
#       norm[k] = raw[k] / sum * valid_duration_seconds
#       zone "covered" (good) when norm[k] >= threshold
# Profiles with isNewValidBrushTime compare the raw value instead (no normalisation).
# Thresholds, shared by both paths (a2/b.java:316-342): Y3PD 10, YD0003 8, others 9.
#
# Equivalently the decision is the zone's SHARE of the total: raw[k]/sum >= 9/duration.
# Callers pass `share_threshold = AREA_COVERAGE_NORM_THRESHOLD / duration` to
# `_build_area_stats`, so coverage scales correctly with the session length.
#
# NOTE: the coverage % the official app DISPLAYS is the `clean` field. On a local
# import the app sets it to min(score + random 1-3, 100) (og/a.java:399-403); a cloud
# download replaces it. This reproduces the on-device DIAGRAM classification instead.
AREA_COVERAGE_NORM_THRESHOLD = 9

# OCLEANY3PD (Oclean X Pro Elite D) uses a higher threshold of 10 in the same APK
# formula (C1793b.m3804z: enum Y3PD → < 10.0). All other TYPE1 models use the
# default 9 (Y3M/Y3/Y3P/Y3S map to non-Y3PD enum constants → < 9.0). The coordinator
# passes this to the record parser when the DIS model ID is exactly "OCLEANY3PD".
AREA_COVERAGE_Y3PD_THRESHOLD = 10

# YD0003 (OCLEAN_0003 = OCLEANY3PB, HH code "0003") uses 8 (a2/b.java:326-333). It is
# an isNewValidBrushTime profile, so the threshold applies to raw zone seconds.
AREA_COVERAGE_YD0003_THRESHOLD = 8

# WiFi models with length-prefixed records (dentalCast 12, e.g. OCLEANY3XB, issue #233):
# a2/b.java J rates raw seconds as < 1 / < 5 / else and the tooth view colours a zone as
# covered from 5 s on. We use the same limit for the coverage %, so image and sensor agree.
# Assumption: both app rules are written for 12 zones, the record has 8, and the app's own
# % already counts zones from 1 s on (xg/c.java:219-231).
AREA_COVERAGE_V0_THRESHOLD = 5

# Oclean One (OCLEANX1, issue #221): 4 quadrants instead of 8 zones (dentalCast 4,
# a2/b.java:346-377 H). raw * validDuration / sum < 3 → 1, < 20 → 2, else 3; only
# level 3 is drawn white, the rest red (xg/c.java:279-292). So a quadrant is covered
# from 20 s on.
AREA_COVERAGE_ONE_THRESHOLD = 20

# One quadrant order in record bytes 17-20 (gestureArray entries 1-4): drawColor4
# colours[0..3] = upper left, lower left, upper right, lower right
# (resources/assets/3dmode_loader.html:64-112).
ONE_QUADRANTS: tuple[str, ...] = ("upper_left", "lower_left", "upper_right", "lower_right")

# Tooth area zone names in BrushAreaType enum order (value 1 → index 0 … value 8 → index 7)
# Source: com/ocleanble/lib/device/BrushAreaType.java
TOOTH_AREA_NAMES: tuple[str, ...] = (
    "upper_left_out",  # AREA_LIFT_UP_OUT    (value 1)
    "upper_left_in",  # AREA_LIFT_UP_IN     (value 2)
    "lower_left_out",  # AREA_LIFT_DOWN_OUT  (value 3)
    "lower_left_in",  # AREA_LIFT_DOWN_IN   (value 4)
    "upper_right_out",  # AREA_RIGHT_UP_OUT   (value 5)
    "upper_right_in",  # AREA_RIGHT_UP_IN    (value 6)
    "lower_right_out",  # AREA_RIGHT_DOWN_OUT (value 7)
    "lower_right_in",  # AREA_RIGHT_DOWN_IN  (value 8)
)

# Brush scheme name lookup: pNum → English display name.
# Source: GET /Romap/v1/DeviceContoller/GetAllResources (language=en), fetched 2026-02-22.
# Notes:
#   - pNum is device-family-specific; same integer can mean different schemes on different models.
#   - pNums 0-2 are omitted here because they conflict across device families.
#   - Missing translations (K1/OCLEANR3W/V1 series) are also omitted.
#   - pNums 21-50: OCLEANX1, OCLEANA1, OCLEANY2 family
#   - pNums 72-104: OCLEANY3, OCLEANY5, OCLEANR3W, OCLEANV1/V20 family (newer devices)
SCHEME_NAMES: dict[int, str] = {
    # OCLEANX1 / OCLEANA1 / OCLEANY2 family
    21: "Sensitive Cleaning",
    23: "Robust Cleaning",
    24: "Beginner",
    25: "Strong Cleaning",
    26: "Sugary Diet Cleaning",
    27: "Gestation Period Cleaning",
    28: "Strong Whitening",
    30: "Gum Care",
    31: "Standard Quick Cleaning",
    32: "Standard Whitening",
    34: "Deep Cleaning",
    36: "Braces Cleaning",
    37: "Sensitive Cleaning",
    38: "Robust Whitening",
    39: "Gentle Teeth Spa",
    40: "Teeth Spa",
    41: "Strong Teeth Spa",
    42: "Gentle Quick Cleaning",
    43: "Beginner",
    44: "Whitening",
    45: "Gum Massage",
    46: "Travel",
    47: "18 Days Whitening",
    48: "24 Days Whitening",
    49: "Teeth Strengthening",
    50: "Super Cleaning",
    53: "Standard Brushing Regimen",
    # OCLEANY3 / OCLEANY5 / OCLEANR3W / OCLEANV1/V20 family (newer models)
    72: "Strong Cleaning",
    73: "Super Cleaning",
    74: "Post-Wash Sensitivity",
    75: "Standard Whitening",
    76: "Strong Whitening",
    77: "Super Whitening",
    78: "Sensitive Cleaning",
    79: "Gentle Teeth Spa",
    80: "Standard Teeth Spa",
    81: "Deep Cleaning Spa",
    82: "Gum Care Cleaning",
    83: "Clear Your Mouth After Meals",
    84: "Gum Massage",
    85: "Gum Care Cleaning",
    86: "Newbie Whitening",
    87: "Braces Cleaning",
    88: "Quick Cleaning",
    89: "Travel",
    90: "Gestation Care",
    91: "Gentle Teeth Spa",
    92: "Standard Teeth Spa",
    93: "Deep Cleaning Spa",
    94: "Newbie Whitening",
    95: "Strong Whitening",
    96: "Super Whitening",
    97: "Sensitive Cleaning",
    98: "Braces Cleaning",
    99: "Strong Cleaning",
    100: "Super Cleaning",
    101: "Gestation Care",
    102: "Gum Care Cleaning",
    103: "Travel",
    104: "Gum Care Cleaning",
}

# OCLEANY3M brush scheme presets.
# Source: GET /Romap/v1/DeviceContoller/GetAllResources, dataBrushScheme.program,
#         filtered to deviceType == "OCLEANY3M" (exact), fetched 2026-03-22.
# dict: pnum -> (english_name, [(gear, duration_seconds), ...])
# Gear values: 1-32 = Clean intensity 1-32, 33-36 = Whitening 1-4,
#              37-40 = Massage 1-4, 41 = extended (above documented range).
OCLEANY3M_SCHEMES: dict[int, tuple[str, list[tuple[int, int]]]] = {
    0: ("Standard Clean", [(2, 30), (2, 30), (2, 30), (2, 30)]),
    72: ("Medium-Strong Clean", [(16, 30), (16, 30), (24, 30), (16, 30), (16, 30), (37, 30)]),
    73: ("Strong Clean", [(38, 30), (24, 30), (24, 30), (24, 30), (24, 30), (32, 30)]),
    74: ("Post-Wash Sensitive", [(8, 30), (8, 30), (37, 30), (8, 30), (8, 30)]),
    75: ("Daily Whitening", [(34, 30), (34, 30), (24, 30), (16, 30), (16, 30)]),
    76: ("Medium Whitening", [(32, 30), (35, 30), (24, 30), (24, 30), (35, 30)]),
    77: ("Super Whitening", [(32, 30), (36, 30), (32, 30), (36, 30), (32, 30)]),
    78: ("Sensitive Clean", [(37, 30), (41, 30), (41, 30), (41, 30), (41, 30), (41, 30)]),
    79: ("Gentle SPA", [(8, 30), (33, 30), (33, 30), (37, 30), (37, 30), (8, 30)]),
    80: ("Standard SPA", [(38, 30), (38, 30), (34, 30), (34, 30), (16, 30), (16, 30)]),
    81: ("Deep SPA", [(39, 30), (35, 30), (24, 30), (24, 30), (39, 30), (35, 30)]),
    82: ("After Sweets", [(18, 30), (18, 30), (12, 30), (12, 30)]),
    83: ("Post-Meal Fresh", [(41, 30), (41, 30), (1, 30), (41, 30), (41, 30)]),
    84: ("Gum Massage", [(38, 30), (38, 30), (38, 30), (38, 30)]),
    85: ("Gum Care Clean", [(8, 30), (8, 30), (37, 30), (8, 30), (8, 30), (37, 20), (8, 30)]),
    86: ("Beginner Whitening", [(33, 30), (6, 30), (33, 30), (6, 30), (6, 30)]),
    87: ("Braces Clean", [(8, 30), (8, 30), (8, 30), (8, 30), (8, 30), (8, 30)]),
    88: ("Quick Clean", [(30, 20), (30, 20), (30, 20), (30, 20)]),
    89: ("Travel", [(17, 30), (17, 30), (35, 30), (35, 30)]),
}

# OCLEANY3 brush scheme presets (TYPE1 devices: OCLEANY3, OCLEANY3S, OCLEANY3T).
# Extends OCLEANY3M_SCHEMES with pnum 90 (Gestation Care), which is exclusive to
# the OCLEANY3 deviceType in the GetAllResources API response.
OCLEANY3_SCHEMES: dict[int, tuple[str, list[tuple[int, int]]]] = {
    **OCLEANY3M_SCHEMES,
    90: ("Gestation Care", [(12, 30), (12, 30), (20, 30), (38, 30), (12, 30), (12, 30)]),
}

# OCLEANY5 (Oclean Z1) brush scheme presets.
# Source: GET /Romap/v1/DeviceContoller/GetAllResources, dataBrushScheme.program,
#         filtered to deviceType == "OCLEANY5", fetched 2026-03-22.
# BLE encoding: same AbstractC0002b.m28p() as TYPE1 — confirmed via C3350f.java line 61.
# Write characteristic: WRITE_CHAR_UUID (fbb85), unlike TYPE1 which uses SEND_BRUSH_CMD_UUID.
OCLEANY5_SCHEMES: dict[int, tuple[str, list[tuple[int, int]]]] = {
    0: ("Standard Clean", [(2, 30), (2, 30), (2, 30), (2, 30)]),
    91: ("Gentle Teeth Spa", [(33, 30), (33, 30), (37, 30), (8, 30), (37, 30), (8, 30)]),
    92: ("Standard Teeth Spa", [(16, 30), (34, 30), (38, 30), (16, 30), (38, 30), (34, 30)]),
    93: ("Deep Cleaning Spa", [(40, 30), (24, 30), (40, 30), (36, 30), (36, 30), (24, 30)]),
    94: ("Newbie Whitening", [(6, 30), (33, 30), (33, 30), (6, 30), (6, 30)]),
    95: ("Strong Whitening", [(24, 30), (34, 30), (32, 30), (24, 30), (34, 30)]),
    96: ("Super Whitening", [(36, 30), (36, 30), (32, 30), (32, 30), (32, 30)]),
    97: ("Sensitive Cleaning", [(41, 30), (41, 30), (41, 30), (37, 30), (41, 30), (41, 30)]),
    98: ("Braces Cleaning", [(8, 30), (8, 30), (8, 30), (8, 30), (8, 30), (8, 30)]),
    99: ("Strong Cleaning", [(16, 30), (37, 30), (16, 30), (16, 30), (24, 30), (16, 30)]),
    100: ("Super Cleaning", [(38, 30), (32, 30), (24, 30), (24, 30), (24, 30), (24, 30)]),
    101: ("Gestation Care", [(12, 30), (12, 30), (12, 30), (20, 30), (12, 30), (38, 30)]),
    102: ("Gum Care Cleaning", [(12, 30), (18, 30), (18, 30), (12, 30)]),
    103: ("Travel", [(17, 30), (36, 30), (36, 30), (17, 30)]),
    104: ("Gum Care Cleaning", [(8, 30), (8, 30), (8, 30), (8, 30), (8, 30), (37, 20), (37, 30)]),
}

# Oclean Air 1 family presets: pnum -> (programme length in s, step gears).
# Source: GetAllResources (tools/scheme_raw_all_resources.json), deviceType OCLEANA1;
# OCLEANA1a-A1d offer a subset with identical entries.  Used only for the
# app's local score (parser.a1_local_score), which needs the gear levels.
A1_PRESET_PLANS: dict[int, tuple[int, tuple[int, ...]]] = {
    0: (120, (2, 2, 2, 2)),
    21: (150, (9, 1, 1, 1, 1)),
    25: (180, (2, 2, 2, 3, 2, 9)),
    28: (150, (7, 3, 3, 7, 4)),
    30: (180, (2, 3, 10, 2, 2, 2)),
    31: (80, (4, 4, 4)),
    32: (150, (6, 3, 2, 2, 6)),
    34: (120, (3, 3, 3, 3)),
    36: (150, (1, 1, 1, 1, 1)),
    37: (180, (9, 1, 1, 1, 9, 1)),
    38: (150, (8, 8, 4, 4, 4)),
    39: (180, (9, 1, 9, 5, 5, 1)),
    40: (180, (2, 10, 6, 10, 6, 2)),
    41: (180, (7, 3, 3, 7, 11, 11)),
    42: (80, (2, 2, 3)),
    43: (120, (1, 1, 1, 1)),
    44: (120, (5, 5, 1, 1)),
    45: (120, (9,)),
    46: (120, (6, 2, 6, 2)),
    47: (150, (7, 3, 7, 7, 3)),
    48: (80, (2, 7, 7, 2)),
    49: (80, (2, 2, 1, 1)),
}

# Per-model scheme dict.  Only models with their own confirmed scheme list are
# listed; a model that is not here gets no scheme select and no scheme write, so
# we never guess another family's presets (HACS review #15726).
SCHEMES_BY_MODEL: dict[str, dict[int, tuple[str, list[tuple[int, int]]]]] = {
    "OCLEANY3M": OCLEANY3M_SCHEMES,  # confirmed on an OCLEANY3M
    "OCLEANY3": OCLEANY3_SCHEMES,  # has exclusive pnum 90
    "OCLEANY3S": OCLEANY3_SCHEMES,
    "OCLEANY3T": OCLEANY3_SCHEMES,
    "OCLEANY5": OCLEANY5_SCHEMES,  # Oclean Z1 — different pnum range (91-104)
}

# Persistent storage for session history
STORAGE_VERSION = 1

# Max number of 0309 pages to fetch per poll (safety limit)
MAX_SESSION_PAGES = 50
