# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

### Set up / repair the dev venv
```bash
scripts/setup-venv.sh          # optional: scripts/setup-venv.sh python3.12 (rebuilds on a version mismatch)
```
Creates `.venv` and installs `requirements-test.txt`. A venv stores absolute
paths, so it breaks when the repo is renamed or moved (this repo was once
`ha-integration`) or Homebrew drops its Python; the script detects that and
rebuilds it. Use `.venv/bin/pytest` / `.venv/bin/ruff`; there is no global
pytest/ruff.

### Run all tests
```bash
.venv/bin/pytest
```

### Lint and format (always include tests/)
```bash
.venv/bin/ruff check custom_components/ tests/
.venv/bin/ruff format --check custom_components/ tests/
```
CI runs both over the whole tree. The pre-commit hook only sees *staged*
files, so a change that leaves another file unformatted still passes locally.

### Run a single test file
```bash
.venv/bin/pytest tests/test_parser.py
```

### Run a single test class or function
```bash
.venv/bin/pytest tests/test_parser.py::TestParseInfoT1Response
.venv/bin/pytest tests/test_parser.py::TestParseBattery::test_valid_value
```

No build step is needed – this is a pure Python Home Assistant custom integration installed by copying `custom_components/oclean_ble/` into an HA config directory.

---

## Architecture

This is a **Home Assistant custom integration** (`domain: oclean_ble`) for Oclean Smart Toothbrushes. It connects via BLE every N seconds (default 300 s), reads brushing data, then disconnects. No cloud, no account.

### Data flow

```
BLE Device
  └─ establish_connection (bleak_retry_connector)
       └─ OcleanCoordinator._poll_device()
            ├─ _calibrate_time()           → TYPE1/Z1: CMD 0201 + 8-byte datetime; TYPE0: 020E + BE timestamp (via DeviceProtocol.write_char = fbb85)
            ├─ _read_device_info_service() → BLE DIS (model/fw/hw, cached 24 h)
            ├─ _subscribe_notifications()  → up to 4 GATT notify characteristics (per DeviceProtocol.notify_chars)
            ├─ _send_query_commands()      → CMD sequence from DeviceProtocol.query_commands
            │                                TYPE1: 0303/0302 via fbb85, only 0307 via fbb89
            │                                TYPE0: 0303/0302/0308 all via fbb85 (WRITE_CHAR_UUID)
            ├─ _paginate_sessions()        → CMD 0309 via fbb85 until no new sessions (TYPE0 only)
            └─ _read_battery_and_unsubscribe()
                  → notification_handler() calls parse_notification()
                       └─ _PARSERS registry dispatches by 2-byte prefix
                            ├─ 0303 → _parse_state_response()
                            ├─ 0307 → _parse_info_t1_response()   (Type-1 / Oclean X family)
                            ├─ 0308 → _parse_info_response()      (Type-0; auto-detects extended vs. simple binary format)
                            ├─ 0202 → _handle_device_info_ack()  (only an "OK"; 0202 is never sent, see below)
                            ├─ 0000 → _parse_score_t1_response()  (Type-1 enrichment: score push after session)
                            ├─ 2604 → _parse_brush_areas_t1_response() (Type-1 enrichment: per-tooth areas)
                            └─ 0340 → _parse_k3guide_response()   (K3-series real-time guidance)
  └─ OcleanDeviceData (dataclass snapshot)
       └─ CoordinatorEntity subclasses (OcleanSensor, OcleanBinarySensor, OcleanButton)
```

### Key files

| File | Role |
|------|------|
| `coordinator.py` | `OcleanCoordinator` – BLE polling, session pagination, HA long-term statistics import, stale-data persistence |
| `parser.py` | Pure functions: BLE byte payload → dict. Strategy registry `_PARSERS` keyed on 2-byte response prefix. Two binary record formats (simple 18-byte and extended 32-byte). |
| `reassembly.py` | Buffer state for multi-packet replies: `T1StreamAssembler` (0307 `*B#` stream, per-characteristic routing #172), `SettingsFrameAssembler` ('#'-framed 0302), `select_t1_parser()` (record parser per model / first record bytes). No parsing or merging — that stays in `coordinator._make_notification_handler`. |
| `protocol.py` | `DeviceProtocol` dataclass – per-family capability profile: `notify_chars`, `query_commands`, `supports_pagination`, `write_char`. `protocol_for_model()` maps DIS model-IDs to profiles. |
| `models.py` | `OcleanDeviceData` dataclass – typed snapshot returned by the coordinator. Field names match `DATA_*` string constants from `const.py` so sensors look up values via `getattr`. |
| `const.py` | All GATT UUIDs, BLE command bytes, response type markers, `DATA_*` / `SENSOR_*` key constants, `SCHEME_NAMES` lookup, `TOOTH_AREA_NAMES` tuple |
| `diagram.py` | Pure SVG renderers for the coverage image: `arch` (tooth arch, default) and `ring` (zone ring with seconds). Mirror view: user's left on the left, upper jaw on top. Colours from `DATA_LAST_BRUSH_ZONE_LEVELS` (same rule as the coverage sensor) |
| `image.py` | `OcleanCoverageImage` – two `ImageEntity`s serving the SVG, one per style (arch keeps unique id `brush_coverage_diagram`, ring is `brush_coverage_ring`) |
| `entity.py` | `OcleanEntity` base class – shared `unique_id`, `device_info`, and `available` logic |
| `sensor.py` | All sensor entities; `OcleanSensor` (generic), `OcleanBrushAreasSensor` (zone dict as attributes), `OcleanSchemeSensor` (pNum + name attribute) |
| `config_flow.py` | Config + options flow; auto-discovery via Bluetooth, manual MAC entry fallback |
| `__init__.py` | `async_setup_entry` / `async_unload_entry`; attaches/detaches a rotating file log handler (`oclean_ble.log`, 1 MB × 3) shared across all config entries. **Opt-in:** the handler is only attached when debug logging is enabled for `custom_components.oclean_ble` at setup time |

### Parser format detection (0308 path)

`_parse_info_response()` auto-detects which binary format to use:
- **Extended (32+ bytes):** `payload[0] == 0` AND `payload[1] >= 32` AND `len(payload) >= payload[1]` → `_parse_extended_running_data_record()` – yields score, duration, 8 tooth area pressures, scheme type, pNum
- **Simple (18 bytes):** fallback → `_parse_running_data_record()` – yields timestamp, pressure, brush-head wear counter

The Type-1 path (0307) is a separate handler `_parse_info_t1_response()` with a different byte layout (device constant in bytes 0-4, timestamp bytes 5-10, brushing metric byte 13).

### Session import and deduplication

`OcleanCoordinator` persists state in HA storage (one store per MAC, keyed `oclean_ble.<mac_slug>`):
- `last_session_ts` – Unix timestamp of the newest imported session; prevents re-importing sessions across restarts
- `brush_head_sw_count` – software brush-head session counter; incremented per new session when the device does not expose a hardware counter via 0302. When the hardware value IS available, it syncs `brush_head_sw_count` to match, so switching between HW and SW mode is seamless. Reset by `async_reset_brush_head()`.

New sessions are imported via `recorder.statistics.async_add_external_statistics` with their actual timestamps so historical data appears correctly in HA graphs.

### Test setup

Tests run **without a full Home Assistant instance**. `tests/conftest.py` injects lightweight module stubs for all `homeassistant.*` and `bleak*` imports before the integration code is imported. BleakClient is mocked in coordinator tests using `unittest.mock.AsyncMock`. No fixtures are required; test classes directly construct `OcleanCoordinator` with a `MagicMock` hass.

### BLE compatibility note

`coordinator.py` patches `aioesphomeapi._join_split_uuid` at module load time to handle malformed GATT descriptors from Oclean firmware (zero-element UUID lists). This is a one-time no-op on setups without an ESPHome BLE proxy.

---

## Log analysis (`oclean_ble.log`)

The integration writes `oclean_ble.log` to the HA config directory **only while debug logging is enabled** for `custom_components.oclean_ble` (UI toggle under the integration's ⋮ menu, or a `logger:` entry in `configuration.yaml` + reload). Without debug enabled no file is created at all. When asking a user for a log, tell them to enable debug logging first, reload the integration, then brush. Use a Task/Bash agent to analyze it – the file can exceed 256 KB.

### Key grep patterns

```bash
# Errors and warnings
grep "ERROR\|WARNING" oclean_ble.log

# Parse failures
grep "could not parse\|parse error\|too short\|parsing failed\|implausible" oclean_ble.log

# Format breakdown: how often is each path used?
grep -c "extended running-data" oclean_ble.log     # 0308 extended (OCLEANY3/Y3P)
grep -c "0308-simple parsed" oclean_ble.log        # 0308 simple
grep -c "Type-1 INFO response raw" oclean_ble.log  # 0307 (Oclean X)

# Extended format detected but parsing failed?
grep -c "extended format detected but parsing failed" oclean_ble.log

# Successful session parses with field values
grep "extended running-data" oclean_ble.log | tail -5
grep "Type-1 INFO" oclean_ble.log | grep -v "raw" | tail -5

# Connection problems
grep "BleakError\|not found\|Insufficient" oclean_ble.log | grep -v "DEBUG" | head -20

# DIS cache behaviour
grep -c "skipped, cached" oclean_ble.log
grep -c "DIS read" oclean_ble.log
```

### Device protocol mapping (confirmed via APK + empirical logs)

| Device | Model-ID | Protocol | Commands via | Session response | Extended fields |
|--------|----------|----------|-----------------|-----------------|-----------------|
| Oclean X | OCLEANY3M | TYPE1 | fbb85; 0307 → fbb89 (SEND_BRUSH_CMD_UUID) | fbb90 (RECEIVE_BRUSH_UUID) | Score + areas **inline** in the 42-byte `*B#` record (areas = gestureArray bytes 23-30). `0000`/`2604` enrichment pushes may additionally arrive. |
| Oclean X Pro | OCLEANY3 | TYPE1 | fbb85; 0307 → fbb89 | fbb90 | Score + areas **inline** in the 42-byte `*B#` record (areas = gestureArray bytes 23-30). Same `parse_t1_c3385w0_record` path as OCLEANY3M. |
| Oclean X Pro Elite | OCLEANY3P | TYPE1 | fbb85; 0307 → fbb89 | fbb90 | Score + areas **inline** in the 42-byte `*B#` record (areas = gestureArray bytes 23-30). NOT via `021f`/`5100`/`2604` pushes. |
| Oclean Air 1 | OCLEANA1 | LEGACY | fbb85 (WRITE_CHAR_UUID) | fbb86 READ (no CCCD) | None |

**Unknown-model fallback (`protocol_for_model`).** An absent model ID (None/empty, pre-DIS) → `UNKNOWN` (discovery profile; DIS is re-read each poll). A *present but unmapped* model ID → `TYPE1` (every modern Oclean brush uses the TYPE1 stack), so new devices poll out of the box. A WARNING still logs the unrecognised ID asking the user to report it (that is how OCLEANX20/V1a/Y3PB were discovered). `is_known_model()` gates *write* features that need per-model data: the brush-scheme select is offered only for explicitly mapped models, never for the TYPE1 fallback (we won't guess a device's scheme list).

**All TYPE1 devices** send `0303`/`030201` via `fbb85` (`WRITE_CHAR_UUID`) and only `0307` via `fbb89` (`SEND_BRUSH_CMD_UUID`) — confirmed in APK 4.0.4 and 4.0.8. Between bef5be21 (2026-03) and the fix (2026-12) all four went to fbb89; in every log from that period 0303/0302 never got a response (STATE/battery came only via 0x2A19). Time calibration for TYPE1 is `0201` + 8-byte datetime, not `020E`. Responses arrive as notifications on `fbb90` (`RECEIVE_BRUSH_UUID`) or `fbb86` (`READ_NOTIFY_CHAR_UUID`). The `write_char` field on `DeviceProtocol` controls which characteristic is used for one-off standalone writes (area_remind, brush_head_max_days, reset_brush_head, time calibration, brush scheme). For TYPE1, standalone writes use `fbb85` (`WRITE_CHAR_UUID`) — confirmed via APK `C3385w0_fallback.java` (the TYPE1 handler); only `0307` poll queries use `fbb89`. Note: `C3376s.java` in the APK sources is the handler for **WiFi-only devices** (model IDs 0005/0006/000D) and must not be used as a reference for TYPE1 BLE behavior.

**`0202` is `clearRunningDate` — the integration never sends it (issue #155, v1.5.1).** APK 4.0.8: `OcleanBleManager.clearRunningDate()` → `g.d.s0()` → `0202` on fbb85, identical in every BLE handler (`g/e`, `g/f`, `g/g`, `g/i`). The brush deletes its stored sessions and answers `0202 OK`. The app sends it once while pairing (queue item 19 in `page/device/b.java`) **and after every successful sync**: `OcleanDataService.java:349-369` (`onSucceed` of the cloud upload "提交刷牙数据返回") posts `f8561v` (`i11 = 1` → `default` branch, line 730 → `clearRunningDate()`) when the server answers 1 or 2. So the app empties the brush's store after each upload; the integration never does (one unconfirmed report: an OCLEANY3S locked up with 32 stored sessions). Sending it *before* `0307` (the #155 bug) loses them. The integration now sends `0202` like the app, *after* the import, when the option `clear_after_import` is on (`_clear_stored_sessions`): on a second short connection after the statistics import and store save, only when the `*B#` header count is > 0, every announced record arrived, and the newest received session is imported. It waits for `0202 OK`; any failure only logs. New config entries get `clear_after_import: True` in `entry.data`; entries from before have no key and stay off. `0202` stays out of every `query_commands` profile. It used to be in every poll profile as a supposed "device info" query. While it went to fbb89 it was ignored; #173 (v1.5.0) moved it to fbb85, where it wiped the sessions right before `0307`, so the brush always reported `count=0`. The constant is now `CMD_CLEAR_RUNNING_DATA` and a test forbids it in any `query_commands`.

**App device-type detection:** the app resolves the type from bytes 2-3 of the DIS hardware revision when it starts with `HH` (e.g. `HH 00 03 00 04` → `"0003"` → `OCLEAN_0003`, handler `g/g.java`), *before* the model string. OCLEANY3PB is such a device. `g/g` uses the same `0307` → `*B#` → 42-byte record flow as the Y3P.

**OCLEANY3PB clock (issue #155, v1.5.2).** APK 4.0.8 `g/g.java` (OCLEAN_0003) sends on every connection `0201` + 8-byte datetime (calibrationTime → `B()` → `L("")`) and `0213 02` (setBindingSuccess → `i0`, `p(true)` = 2), both via fbb85. The handler has **no `020E`** at all; v1.5.0's extra `020E` for the Y3PB was a guess and is gone. Observed (2026-12-02): the `0302` reply shows the calibrated time within the poll, yet sessions brushed between polls are stored with month=0 — the brush loses its clock between connections. v1.5.2 sends `0213 02` after `0201` (`BINDING_CONFIRM_MODELS`); whether that keeps the clock is unconfirmed. The fake brush models the loss (`keeps_clock_across_connections=False`) and keeps the dated-session scenario as `xfail(strict=True)`. **Diagnostic (2026-12-02):** for `CLOCK_PROBE_MODELS` (OCLEANY3PB) the coordinator subscribes first and reads `0302` *before* `0201` (`_probe_device_clock`); the parser logs every `0302` clock (`grep "clock probe\|0302 device clock" oclean_ble.log`). The first line per poll shows whether the brush kept the previous poll's time.

**OCLEANY3M / OCLEANY3**: Both use `parse_t1_c3385w0_record` for the reassembled `*B#` record. **Score and per-zone tooth areas are inline in that record** (score = byte 33, areas = gestureArray bytes 23-30, time-per-zone). The `0000`/`2604` enrichment pushes on fbb90 are additional/optional — they were never the only source of areas. In inline mode (no new sessions) the 13-byte truncated record omits score and gestureArray; enrichment pushes may or may not follow depending on firmware.

**Score byte 33 = `1` means a voided session** (too short, or brushed mostly without motion). `_is_real_score` drops it like `0xFF`. Evidence: the #49 comment12 record (11 s) and the #137 buffer row (8 s) both carry score 1, the next longer row (26 s) 47.

**Issue #109 fix (2026-06-16):** `parse_t1_c3385w0_record` previously read tooth areas from bytes 11-15, which are the **pressureRatio** buckets (values 50–90), not the per-zone gestureArray. A session therefore looked unbalanced (one zone ≈90, the rest 0). Areas now come from the gestureArray (bytes 23-30), identical to `parse_t1_c3352g_record`. `pressure_ratio` remains a separate field from bytes 11-15. This was the same bug as #72/#105 in the other parser path.

**Short `*B#` records (issue #154, OCLEANY3X):** records are not always 42 bytes. A session without gesture/score data is stored as a 24-byte record (17 data bytes: date, pNum, durations, pressureRatio + 7× `0xFF`). Fixed 42-byte slicing shifted every following record. `split_t1_records()` (parser.py) cuts a record where a ≥7-byte `0xFF` run ends before byte 42 and a plausible year byte follows, then pads it to 42 bytes. `_apply_m18f_metrics` omits areas when the gesture bytes contain `0xFF`. The stream is also complete once `record_count` records are split, since it is shorter than count × 42.

**OCLEANY3P** (Oclean X Pro Elite): Uses 0307. When the device has new unsynced sessions, it responds with the `*B#` (hex `2a4223`) multi-packet stream, reassembled by the coordinator into 42-byte records. **All session data — including per-zone tooth areas — is inline in that record**; there is no separate area/score push.

**Empirically disproven (issue #49 logs + APK C3352g analysis, 2026-06):** the old `021f`/`5100`/`2604` "enrichment push" theory for OCLEANY3P is wrong:
- `2604` never appears on OCLEANY3P (it is the OCLEANY3M variant).
- `021f` is a static constant (`021f00000f000f211123010d120f010f0f120000`), not session data.
- `5100` is `0xFF`-filled placeholder.
- `0000` "notifications" are actually `*B#` stream continuation fragments.

Areas are parsed from record bytes 23-30 (the APK `gestureArray` field) by **all three TYPE1 `*B#` parsers** — `parse_t1_c3385w0_record` (OCLEANY3M/OCLEANY3), `parse_t1_c3352g_record` (OCLEANY3P) and `parse_y3p_stream_record`. These 8 values are `gestureArray` = `getTime12()`, a per-zone metric mapped 1:1 onto `TOOTH_AREA_NAMES` (BrushAreaType enum order, value 1..8). pressureRatio is the separate bytes-11-15 field.

**Coverage reproduces the app's on-device diagram logic (revised 2026-06-16, fully verified; supersedes the v1.3.1 ">7 s" note).** From APK `C1793b.m3803y`/`m3804z` (formula) + smali (the `i10` multiplier):
- The app **normalizes** each zone by the sum of all zones, scaled by the session duration: `norm[k] = raw[k] / sum * duration`. The multiplier `i10` was confirmed in smali — the caller in `MineReportActivity` passes `BrushRecordEntity.getTimeLong()` (the session duration in seconds) to `m3803y`/`m3804z`.
- A zone is "covered" (diagram level 3) when `norm[k] >= threshold`. 8-zone path thresholds map by the `cc.a`/`EnumC1322a` device enum (confirmed: each model's `protocol` int → enum constant): **OCLEANY3PD → 10**; OCLEANY3M / OCLEANY3 / OCLEANY3P / OCLEANY3S → **9** (default); YD0003 → 8. 12-zone path uses `<=2.0 → 1, <5.5 → 2, else 3`. There is **no literal "7 s" threshold anywhere** in the APK — the old v1.3.1 note was wrong.
- Our parsers implement this exactly: `share_threshold = AREA_COVERAGE_NORM_THRESHOLD(=9) / duration`, then a zone counts when `raw/sum >= share_threshold` (see `_build_area_stats` and `const.py`). The coordinator passes `AREA_COVERAGE_Y3PD_THRESHOLD(=10)` to the record parser when the DIS model is exactly `OCLEANY3PD`. So coverage scales with session length and matches the per-model threshold.
- **Caveat:** the coverage **%** the official app *displays* is a separate `clean` field sourced from the **cloud** (`BrushRecordResult.getClean()`); it is **absent from the BLE record** (no `clean` key in the record JSON) and cannot be reproduced exactly offline. Our value reproduces the on-device *diagram classification*, the closest faithful local equivalent — not the cloud %.

**HH-revision devices (issue #154, v1.5.2).** The app resolves the device type from bytes 2-3 of a DIS hardware revision starting with `HH` (OCLEANY3X = `HH 00 0B 00 01` → OCLEAN_000B → handler `g/i` mode 0 → profile YD000B; OCLEANY3PB = `0003` → `g/g` → YD0003). Profiles with `isNewValidBrushTime` (fc/a.java: YD0001/3/4/5/6, YD000A–YD0014) rate coverage on **raw** zone seconds: covered when `raw >= 9` (a2/b.java), **no** duration normalisation — `protocol.uses_raw_area_seconds`. The normalised formula below applies to the older Y3/Y3M/Y3P profiles only. Handler `g/i` (codes 0004/000B) has no gestureCode/powerArray (`protocol.has_gesture_power`). The hardware revision is displayed as `HH 000B 0001`.

**0302 settings are a '#'-framed multi-packet reply (issue #154, v1.5.2).** Every APK handler reassembles 0302 via `w/a.java`: first packet `0302 23 LL` + data, continuation packets `0302` + data, LL−2 data bytes in total. Offsets in the data (same in g/e, g/f, g/g, g/i): 11 pNum, 14-15 headUsedTimeLong (minutes), 16-21 device clock, 22 overPressure, 23 areaRemind, 24 tz, 25-26 headMaxTimeLong, 27-28 headUsedDays, 29-30 headUsedTimes, 31 deviceLanguage. **No battery byte** (the `0x23` that once read as 35 % is the `#`). The coordinator reassembles it (`parse_device_settings_frame`) and sets the area-remind / over-pressure switch states from it. Golden data: OCLEANA1a (#161, 26 bytes), OCLEANY3PB second packet (#155).

**Write commands checked against APK 4.0.8 (v1.5.3).**
- `0239`/`0240` (remind / running switch) are sent only by `g/i` mode 2 (BAIYAO_W1), so the integration has no such switches; old entities are deleted on setup.
- `020F` brush-head reset: the app waits for a `020F` + `"OK"` reply on fbb86 (`g/b.java:71-96`, error 0x51 on timeout, 0x4e on a non-OK reply). The coordinator does the same, `BRUSH_HEAD_RESET_ACK_TIMEOUT`.
- `0217` brush-head max: uint16 big-endian in `g/e` mode 0, `g/g`, `g/i` modes 0/1. It is little-endian only in `g/f` mode 2 (OCLEANY5), see `brush_head_max_little_endian`. The Air 1 family (`g/f` mode 1, `g/e` mode 1) has no 0217 (`NO_BRUSH_HEAD_MAX_MODELS`). Readback is 0302 data bytes 25-26 (`headMaxTimeLong`), 0 is ignored. **Unit = minutes of brushing** (v1.7, was wrongly days 30-365): the APK never calls `setRunningHeadMaxTime` and never shows `headMaxTimeLong`/`headUsedTimeLong`, so it cannot tell; the issue #172 frame has headUsedTimeLong 14 after 6 sessions of 150 s and a limit of 240 (≈ 96 sessions of 2.5 min), which only fits minutes. Entity key/store key stay `brush_head_max_days` (unique_id).
- **Device switches (0222 / 0223 / 0209).** `setBrushPause` → `g.d.q0` → `0222`+01/00 ("Toothbrush paused"), `setRaiseWake` → `N0` → `0223`+01/00 ("Lift toothbrush to wake up"), `setRunningPattern` → `m0` → `0209`+01/**EC** ("Wake-up mode"); the device page calls all three (`DeviceInfoPageImpl.java:316/329/381`). All three: `g/e` mode 0, `g/g`, `g/i` mode 0. Only `0209`: `g/i` mode 1 and every `g/f` mode. None: `g/e` mode 1 (A1e/A1f, `g/d` returns false). Readback in the 0302 data (same in g/e, g/g, g/i, g/f): byte 1 brushPause, byte 2 raiseWake, byte 12 brushMode (`!= 236`). Gating: `protocol.device_switch_keys` (model ID or HH code); entities `OcleanDeviceSwitch`, unavailable elsewhere. Real frames: #172 Y3P bytes 1/2/12 = 01/01/00, #161 A1a byte 12 = EC. The semantics of "Wake-up mode" are not described in the APK. Note: `DATA_BRUSH_MODE` is the pNum (byte 11), not this switch.
- Custom programme pNums: the app treats `pNum < 230` as a preset and `>= 230` as DIY (`og/a.java:110`). New custom programmes are allocated from 230; pre-1.5.3 ones (120-229) stay valid.
- Handler map (`i/a.java` switch with `i/d.java` ordinals):

  | Handler | Devices |
  |---|---|
  | `g/i` mode 1 | Y3, Y3S, Y3T, Y3M family, Y3N, Y3D*, R3L |
  | `g/i` mode 0 | 0004, 000B |
  | `g/i` mode 2 | BAIYAO_W1 |
  | `g/e` mode 0 | Y3P, Y3PD, 0001 |
  | `g/e` mode 1 | A1E, A1F |
  | `g/f` mode 1 | A1–A1D |
  | `g/f` mode 2 | Y5 |
  | `g/f` mode 0 | 0002 |
  | `g/g` | 0003, 000A |

**Air 1 score is computed locally (issue #162).** The A1 record has no score. The app (OcleanDataService → `og.a` mode 0 for A1–A1D → `og/b.java` `c()`; cleaner jadx of 4.0.4 smali `kg/b.smali`) computes it from duration/validDuration, the 5 pressureRatio buckets, `gestureCode // 20`, an offset `k` from the programme's gear levels (`(gear-1)//4+1`, plan from GetAllResources, unknown pNum → plan 0) and `round(random()*3)`. `parser.a1_local_score` ports it with float32 rounding and always adds 3 (user decision: no randomness, take the higher value). Plans: `A1_PRESET_PLANS` in `const.py`. Golden case: issue #162 session → app 77, we 79. The X-family records carry the score at byte 33 and do not use this path.

**Duration Rating (v1.5.2)** = today's total brushing time / 240 s (APK MineReportModel: a *daily* timeLongRatio), tracked by `_add_daily_brush_time` and persisted; it is not a per-session value.

**Other record fields analysed from the APK (2026-06-16):**
- **`pressureCode` — IMPLEMENTED** (`_pressure_code`, sensor `last_brush_pressure_code` / "Pressure Level"). Faithfully replicates APK `a.b.m14b` (smali `a/b.smali`) over the 5 `pressureRatio` values (bytes 11-15 — the APK's `iBytesToIntBe10..14` are the 10th-14th *reads*, i.e. those same bytes, NOT byte offsets 10-14). It returns the *dominant pressure bucket* as `0/50/60/70/80/90`: a heavier dominant bucket → higher code (index 4 dominant → 90); `values[0] >= 85` → 0 (predominantly light). Mapping: single dominant idx 0/1→60, 2→70, 3→80, 4→90; two tied buckets keyed by index-sum (1-2→50, 3-4→60, 5-6→70, 7→80); 3 tied→80; 4-5 tied→90. The exact user-facing label is not in the APK; documented as a diagnostic.
- **`gestureCode` (2-bit, byte 30)** — stored as the DB `gesture` column / `BrushRecordEntity.gesture`. A second, exhaustive search (sources + smali + `resources/res/values*` strings) found **no 0-3 → label mapping anywhere**: the value is extracted, stored and uploaded but never displayed or switched on. Confirmed unresolvable from this APK. Kept as the raw `last_brush_gesture_code` field; not surfaced as a labelled sensor.
- **`powerArray` (12× 2-bit, bytes 30-32)** — stored as `BrushRecordEntity.powerArray`. No code maps the recorded 0-3 nibbles to labels. **Lead (unconfirmed):** the only 4-level power scale in the app is the plan-customisation strings `plan_set_power_extremely_low / low / medium / higher` ("Very Low/Low/Medium/High"), which matches a 0-3 range — but these are used for *setting* brush power, not wired to the recorded `powerArray`. So `powerArray[k]` is *plausibly* a per-zone power-intensity level (0=Very Low … 3=High), but this is not code-confirmed. Kept as the raw `last_brush_power_array` field; not surfaced as labelled sensors until confirmed.
- **Extended command set (`0241-0245`, `02A1-02A5`, `0313`)** — only used by APK handlers `C3367n0`/`C3387x0` for generic models `0008/0009/000E/000F`, which we do not support. No action.

**OCLEANA1** (Oclean Air 1): fbb86 characteristic exists but has no CCCD → cannot subscribe for notifications. Coordinator uses direct `read_gatt_char()` fallback after sending query commands.

### OCLEANY3P APK References
- `apk/oclean-project/sources/p352w/C5733b.java` – multi-packet reassembly for 0307 (header: "0307*B#" + RecordCount[2B] + RecordLen[1-2B] + data)
- `apk/oclean-project/sources/p105g/C3376s.java` – Type-1 protocol handler

### Known recurring BleakErrors (harmless, every poll)

- `5f78df94-...-fbb89`: characteristic does not support notify/indicate – firmware limitation on Oclean X
- `6c290d2e-...`: characteristic not found – likely K3-series only, absent on Oclean X

### What to look for when debugging missing extended fields (OCLEANY3/Y3P)

1. Check if any `0308` prefix responses are received at all (grep `"INFO response raw payload"`)
2. If `0308` arrives: check if `payload[0]==0 and payload[1]>=32` – if not, it falls to simple parser
3. If extended detected: does `"extended running-data"` appear? If not, check `"extended record parse error"`
4. If simple parser runs instead: fields like Areas/Pressure/Scheme are not in that format

### What to look for when debugging missing Score/Areas on TYPE1 (OCLEANY3M/OCLEANY3)

Score and per-zone areas are **inline in the reassembled 42-byte `*B#` record** (score = byte 33, areas = gestureArray bytes 23-30). The `0000`/`2604` pushes are optional enrichment.
1. Check if 0307 session is received at all: `grep "0307 inline\|0307 paginated\|C3385w0 record\|C3352g record\|m18f parsed" oclean_ble.log`
2. If the full `*B#` record was reassembled, check the parsed areas/coverage: `grep "C3385w0 record: areas\|C3385w0 record parsed" oclean_ble.log`
3. If only a 13-byte truncated record arrived (inline mode, no new sessions), score/gestureArray are absent — optional enrichment may follow: `grep "0000 score\|2604 areas" oclean_ble.log`
4. Areas look unbalanced despite a high score? Confirm areas come from bytes 23-30, not the pressureRatio bytes 11-15 (the issue #109 bug).
5. Check 0303/0302 responses: `grep "STATE parsed\|0302 brush-head counters" oclean_ble.log` – both must appear; they are sent via fbb85 (fbb89 gets no answer)

### Byte 0 in 0303 STATE response = charging state

APK 4.0.8 `g/i.java:1620` forwards byte 0 as `ChangeType.STATE`, which `g/c.java` maps to `onChargingStateChange`. The app never overrides that callback, so the values are not in the APK. Confirmed on an OCLEANY3M (2026-12-13): `0x01` on the charger (voltage +37 mV within a minute), `0x02` off it. `0x03` = on the dock with a full battery (not seen in our logs yet) → `charging = False`. Every older log shows `0x02`; none was taken on the charger. Like the app, it is taken only when byte 3 (capacity) is > 0. Parsed as `charging` → `binary_sensor` (device class `battery_charging`). Not a persistent key: a poll without a 0303 reply leaves it unknown. On the charger the `*B#` stream once stopped at 513/546 bytes (8 s timeout); off the charger it was complete.

There is **no live brushing state** for the supported families: `ChangeType.RUNNING` (`onRunningState`) is emitted only by handlers `b0`, `r`, `w0`, `v0`, not by `g/e`, `g/f`, `g/g`, `g/i`. `030D` (`onStatusChange`) is sent only by `g/i` mode 2 (BAIYAO_W1).

### Bytes 1-2 in 0303 STATE response = battery voltage

The official app does **not** read bytes 1-2 of the 0303 STATE response: every handler in APK 4.0.8 (`g/e`, `g/f`, `g/g`, `g/i`) takes only byte 0 (status) and byte 3 (capacity). The logs show that bytes 1-2 are the battery voltage in mV, big-endian: 86 distinct replies across devices rise with byte 3, from 0x0e30 = 3632 mV at 22 % to 0x109a = 4250 mV at 100 %. Parsed as `battery_voltage` (diagnostic, kept only within 2500-4500 mV). Byte 4 is **not** the stored-session count (OCLEANY3P shows 2 while `*B#` reports 3-17).

### Stored sessions = `*B#` record count

The record count in the 0307 `*B#` header is the number of sessions the brush still stores (`stored_sessions`, diagnostic). In the logs it grows across days (14 → 15 → 17) and drops after the app syncs (it sends `0202`). A count of 0 always arrives with the 13-byte last-session record or `0xFF` filler. OCLEANX20/V1a (inline mode) always report 0. Fewer parsed records than the count means the stream timed out, not a wrong count.

**X Ultra 20 store clear.** OCLEANX20 / OCLEANV1a / OCLEANV20 answer `0307` with count 0 plus the **oldest** session still stored, so every poll shows the same session until the store is cleared. With `clear_after_import` on, `_clear_stored_sessions` also sends `0202` for a count-0 reply when the model is in `INLINE_STORE_CLEAR_MODELS` (only `OCLEANV20`) and the session arrived this poll and is imported. No dock check: like the `*B#` path, a session finished in the seconds between the poll and the `0202` connection would be lost. Not confirmed on hardware yet; two sessions between polls show only the first.