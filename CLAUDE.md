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

### Tests, lint, format
```bash
.venv/bin/pytest                                                # all tests
.venv/bin/pytest tests/test_parser.py                           # one file
.venv/bin/pytest tests/test_parser.py::TestParseBattery::test_valid_value
.venv/bin/ruff check custom_components/ tests/                  # always include tests/
.venv/bin/ruff format --check custom_components/ tests/
```
CI runs ruff over the whole tree. The pre-commit hook only sees *staged*
files, so a change that leaves another file unformatted still passes locally.

No build step: a pure Python Home Assistant custom integration, installed by copying `custom_components/oclean_ble/` into an HA config directory.

---

## Architecture

**Home Assistant custom integration** (`domain: oclean_ble`) for Oclean smart toothbrushes. Connects via BLE every N seconds (default 300 s), reads brushing data, disconnects. No cloud, no account.

### Data flow

```
BLE Device
  └─ establish_connection (bleak_retry_connector)
       └─ OcleanCoordinator._poll_device()
            ├─ _read_device_info_service() → BLE DIS (model/fw/hw, cached 24 h)
            ├─ _probe_device_clock()       → OCLEANY3PB only: 0302 before 0201 (diagnostic)
            ├─ _calibrate_time()           → 0201 + 8-byte datetime on fbb85 (uses_t1_calibration);
            │                                020E + BE timestamp only for the UNKNOWN profile (no DIS model yet)
            ├─ _subscribe_notifications()  → DeviceProtocol.notify_chars
            ├─ _send_query_commands()      → DeviceProtocol.query_commands, one reply awaited per command
            │                                TYPE1/LEGACY/TYPE_Z1: 0303 + 0302 via fbb85, 0307 via fbb89
            ├─ _paginate_sessions()        → 0309 (UNKNOWN/TYPE0 profiles only)
            └─ _read_battery_and_unsubscribe()
                  → _make_notification_handler() routes packets per characteristic,
                    reassembles (reassembly.py), then parse_notification()
                       └─ _PARSERS registry keyed by 2-byte prefix, e.g.
                            0303 → _parse_state_response()       0302 → settings frame
                            0307 → _parse_info_t1_response()     0308 → _parse_info_response()
                            0202 → _handle_device_info_ack()     0000/2604 → optional score/area pushes
  └─ statistics import, then optional _clear_stored_sessions() (0202, second connection)
  └─ OcleanDeviceData (dataclass snapshot) → CoordinatorEntity subclasses
```

### Key files

| File | Role |
|------|------|
| `coordinator.py` | `OcleanCoordinator`: BLE polling, notification routing, session import, persistence |
| `parser.py` | Pure functions: payload → dict. `_PARSERS` registry; record parsers `parse_t1_c3385w0_record`, `parse_t1_c3352g_record`, `parse_y3p_stream_record`, `parse_a1_record`; `_apply_m18f_metrics` (pressure, areas, coverage); `parse_device_settings_frame` (0302) |
| `reassembly.py` | Multi-packet buffers: `T1StreamAssembler` (0307 `*B#`, per-characteristic routing #172), `SettingsFrameAssembler` ('#'-framed 0302), `select_t1_parser()`. No parsing/merging |
| `protocol.py` | `DeviceProtocol` profiles (`TYPE1`, `TYPE_Z1`, `LEGACY`, `UNKNOWN`, unused `TYPE0`), `protocol_for_model()`, per-model/HH-code gates (`hh_device_code`, `uses_raw_area_seconds`, `has_gesture_power`, `device_switch_keys`, …) |
| `statistics.py` | HA long-term statistics import |
| `models.py` | `OcleanDeviceData`; field names match `DATA_*` constants so sensors use `getattr` |
| `const.py` | GATT UUIDs, command bytes, `DATA_*`/`SENSOR_*` keys, thresholds, `SCHEME_NAMES`, `TOOTH_AREA_NAMES`, `A1_PRESET_PLANS` |
| `programs.py` / `program_utils.py` | Custom brushing programmes (global store, pNum allocation) |
| `diagram.py` / `image.py` | SVG coverage diagrams (`arch` default, `ring`); two `ImageEntity`s (unique ids `brush_coverage_diagram`, `brush_coverage_ring`). Mirror view, colours from `DATA_LAST_BRUSH_ZONE_LEVELS` |
| `entity.py`, `sensor.py`, `binary_sensor.py`, `switch.py`, `number.py`, `select.py`, `button.py` | Entities (`OcleanEntity` base: unique_id, device_info, available) |
| `config_flow.py` | Config + options flow; Bluetooth discovery, manual MAC fallback |
| `__init__.py` | Setup/unload; attaches a rotating `oclean_ble.log` (1 MB × 3) **only** when debug logging is enabled for `custom_components.oclean_ble` at setup |

### Session import and deduplication

One HA store per MAC (`oclean_ble.<mac_slug>`):
- `last_session_ts` – newest imported session; prevents re-import across restarts.
- `brush_head_sw_count` – software brush-head counter, incremented per new session when 0302 has no hardware counter; synced to the hardware value when available. Reset by `async_reset_brush_head()`.
- `sessions` – recent sessions for `get_sessions` (`session_history.py`): last 30 days, at most 100, appended in `_poll_device` with the same `count_threshold`; a store without the key is seeded from `last_session`.

Sessions are imported with `recorder.statistics.async_add_external_statistics` at their real timestamps.

### Test setup

Tests run **without Home Assistant**. `tests/conftest.py` stubs all `homeassistant.*` and `bleak*` modules before import. BleakClient is mocked with `AsyncMock`; tests construct `OcleanCoordinator` with a `MagicMock` hass. A fake brush models device behaviour for coordinator scenarios.

Because of the stubs, the tests cannot notice when Home Assistant removes an API (#225). The `HA compatibility` workflow (`.github/workflows/ha-compat.yaml`, also nightly) installs the latest HA and runs `scripts/ha_compat_check.py check`: every `homeassistant` import outside an `except ImportError` fallback must resolve, the package must import, and no deprecation report may name the integration. Fallbacks for older cores go inside `except ImportError`, otherwise the check treats them as current API.

### BLE compatibility note

`coordinator.py` patches `aioesphomeapi._join_split_uuid` at load time for malformed GATT descriptors (zero-element UUID lists). No-op without an ESPHome BLE proxy.

---

## APK protocol specification

The official app (APK **4.0.8**) is the protocol reference. Its logic is specified in [`docs/apk-spec/`](docs/apk-spec/README.md); read it there instead of the decompiled sources. Cite 4.0.8 paths only.

| File | Topic |
|---|---|
| [01-device-identification](docs/apk-spec/01-device-identification.md) | Model string / HH hardware revision → DeviceType → handler + profile |
| [02-connection-flow](docs/apk-spec/02-connection-flow.md) | GATT characteristics, connect queues, timeouts, when `0202` is sent |
| [03-commands](docs/apk-spec/03-commands.md) | Every command per handler, payloads, ACK rules |
| [04-state-and-settings](docs/apk-spec/04-state-and-settings.md) | `0303` state, `0302` settings frame offsets per handler |
| [05-session-records](docs/apk-spec/05-session-records.md) | `*B#` stream (`w/b`), record variants, field offsets |
| [06-evaluation](docs/apk-spec/06-evaluation.md) | Coverage (`a2/b`), local score (`og/b`), pressureCode, daily ratings |
| [07-entities](docs/apk-spec/07-entities.md) | What the app shows, mapped to our entities |
| [08-handler-matrix](docs/apk-spec/08-handler-matrix.md) | Handler × feature matrix |
| [09-open-questions](docs/apk-spec/09-open-questions.md) | Open questions; **§2.7 lists where the code still deviates from the APK** |

Handler map (`i/a.java` + `i/d.java`): `g/i` m1 = Y3/Y3S/Y3T/Y3M family/Y3N/Y3D*/R3L; `g/i` m0 = HH 0004/000B; `g/i` m2 = BAIYAO_W1; `g/e` m0 = Y3P/Y3PD/HH 0001; `g/e` m1 = A1E/A1F; `g/f` m1 = A1–A1D; `g/f` m2 = Y5; `g/f` m0 = HH 0002; `g/g` = HH 0003/000A; `g/a1` = OCLEANX1 and `g/e1` = OCLEANY2 (40-byte Unix-timestamp records, `q.G`).

---

## Integration facts (device behaviour, decisions, issues)

### Profiles and characteristics
- Every supported BLE handler writes everything to fbb85 (`WRITE_CHAR_UUID`) except `0307`, which goes to fbb89 (`SEND_BRUSH_CMD_UUID`). Replies arrive on fbb90 (`RECEIVE_BRUSH_UUID`) or fbb86. `DeviceProtocol.write_char` (fbb85) is used for standalone writes (area remind, brush-head max/reset, time, scheme, switches). Between bef5be21 (2026-03) and the 2026-12 fix 0303/0302 went to fbb89 and never got an answer.
- `LEGACY` (Air 1, `g/f` m1) uses the same flow as TYPE1: `0201`, `0307` via fbb89, `*B#` on fbb90. The coordinator still falls back to `read_gatt_char` on fbb90/fbb86 when notifications stay silent.
- `protocol_for_model()`: absent model ID → `UNKNOWN` (discovery profile, DIS re-read each poll; it still sends `020E`/`0308`/`0309`, see 09 X-2). Present but unmapped ID → `TYPE1` plus a WARNING asking the user to report it. `is_known_model()` gates write features needing per-model data (scheme select only for mapped models).
- HH devices: a DIS hardware revision starting with `HH` resolves the type from bytes 2-3 before the model string (`hh_device_code`; OCLEANY3X = `HH 000B 0001` → `g/i` m0, OCLEANY3PB = `0003` → `g/g`). Displayed as `HH 000B 0001`. The app's exceptions (OCLEANY3D2, HH `0000`, unknown codes) are not replicated (09 X-7).

### `0202` = clearRunningDate (issue #155, v1.5.1)
`0202` deletes the brush's stored sessions (reply `0202 OK`). The app sends it after every `0307` reply with records (`OcleanDataService.java:334-379,769-780`), not after the cloud upload. The integration never puts it in `query_commands` (a test forbids it; constant `CMD_CLEAR_RUNNING_DATA`). With option `clear_after_import` (`CONF_CLEAR_AFTER_IMPORT`; off by default) `_clear_stored_sessions` sends it on a second short connection after import + store save, only when the `*B#` count > 0, the stream had no gap, every announced record was readable (undated ones, month or year 0, do not count), none was dropped as future, at least one session was read and **every** one is in the statistics (`_imported_ts`, persisted; a rejected import raises `StatisticsImportError` and keeps the store). Older sessions that an earlier poll could not read are imported late, without counting as new. It waits for `OK`, failures only log. History: #173 (v1.5.0) moved the old "device info" `0202` to fbb85, where it wiped the store right before `0307` (count always 0).
- **X Ultra 20:** OCLEANX20/V1a/V20 answer `0307` with count 0 plus the *oldest* stored session. For `INLINE_STORE_CLEAR_MODELS` (only OCLEANV20) `0202` is also sent on a count-0 reply when that session is imported and not cleared before (`_inline_cleared_ts`; the app never does this; V20 has no APK handler). Unconfirmed on hardware.

### OCLEANY3PB clock (issue #155, v1.5.2)
`g/g` sends `0201` + datetime and `0213 02` (binding) on every connection, no `020E`. Observed 2026-12-02: sessions brushed between polls are stored with month=0 (clock lost between connections). v1.5.2 sends `0213 02` after `0201` (`BINDING_CONFIRM_MODELS`); effect unconfirmed. Fake brush: `keeps_clock_across_connections=False`, dated-session scenario `xfail(strict=True)`. `CLOCK_PROBE_MODELS` read `0302` before `0201` (`_probe_device_clock`); `grep "clock probe\|0302 device clock" oclean_ble.log`.

### Session records (`*B#`)
- `0307` reply: `*B#` stream, header count[2], fixed 42-byte records, no length byte (`w/b.e`, 05). Reassembled by `T1StreamAssembler`, expected = count × 42.
- WiFi models (`g/v0` HH 000C/0010/0012/0013/0014, `g/r` 0005/0006/000D/0011, `g/b0` 0007; OCLEANY3XB #233, OCLEANX20/V1a/V20 without an HH revision): header bytes 7-8 = total data length, each record starts with its own uint16 length (`w/b.c()`, `q.java:542`). `split_length_prefixed_records` rearranges them into the 42-byte layout. Count 0: filler, or the newest session behind its length (#37). The app never runs this path for type-17 profiles (05 §4.8), so the layout is unconfirmed until a log shows it.
- Byte 17 = time zone index (`TZ_OFFSETS_MIN`). `_record_timestamp` uses it like the app; 27 is the app's "unknown zone" and our own (rounded) index means local time. The 13-byte inline form has no index.
- A lost packet must not invent or delete a session: an incomplete stream only yields records followed by a plausible record date (`_confirmed_records`), later packets of it are ignored, and every packet restarts the 8 s wait (`_wait_for_sessions`).
- Score = byte 33 (`_is_real_score` drops `0xFF` and `1` = voided session: #49 record 11 s and #137 row 8 s carry 1, a 26 s row 47). Areas = gestureArray bytes 23-30 in all three TYPE1 parsers; pressureRatio = bytes 11-15 (issue #109: areas were once read from 11-15). The 1:1 mapping onto `TOOTH_AREA_NAMES` is assumed, not APK-confirmed (09 X-27).
- Inline mode (count 0): a 13-byte truncated record without score/gestureArray; optional `0000`/`2604` pushes may follow. The old `021f`/`5100`/`2604` enrichment theory for OCLEANY3P is disproven (#49): `021f` is a constant, `5100` filler, `0000` packets are stream continuations.
- Short records (issue #154, OCLEANY3X): 24-byte records (17 data bytes + 7× `0xFF`). `split_t1_records()` cuts only at exactly 24 bytes, followed by a plausible year byte or filler, and pads to 42; `_apply_m18f_metrics` omits areas when gesture bytes contain `0xFF`. The stream counts as complete once `count` records are split; the app would time out instead (09 X-28).
- `gestureCode`/`powerArray` are diagnostic raw fields. The code reads them from bytes 30-32 for all handlers except HH 0004/000B (`NO_GESTURE_POWER_CODES`) and the WiFi models with length-prefixed records; per the APK this is wrong for most models (09 X-14, X-15). No label mapping exists in the app.
- Stored sessions = `*B#` count (`stored_sessions`); grows across days, drops after the app syncs. Fewer parsed records than the count means a stream timeout. Once on the charger the stream stopped at 513/546 bytes.

### Coverage (06 §2)
- `norm[k] = raw[k] / sum * validDuration` (record bytes 9-10, `og/a.java:379`, `a2/b.java:244-257`); covered when `norm[k] >= threshold`. Profiles with `isNewValidBrushTime` (HH devices, `uses_raw_area_seconds`) compare raw seconds instead.
- Thresholds, same for both paths (`a2/b.java:316-342`): OCLEANY3PD 10 (`AREA_COVERAGE_Y3PD_THRESHOLD`), HH 0003/YD0003 8 (`AREA_COVERAGE_YD0003_THRESHOLD`), `g/v0` models 5 (`AREA_COVERAGE_V0_THRESHOLD`, `a2/b` `J`), else 9 (`AREA_COVERAGE_NORM_THRESHOLD`); HH 0005/0006 8 (`a2/b` `I`); chosen in `protocol.coverage_rule`, also used by the ring image. Implemented as a share: `raw/sum >= threshold / validDuration`.
- The % the app displays is `clean` = `min(score + random 1-3, 100)` on local import (`og/a.java:399-403`), replaced by a cloud download. We reproduce the diagram classification instead.

### Other evaluation
- **Air 1 score (issue #162):** A1 records have no score; the app computes it in `og/b.java` `c()` from duration/validDuration, pressureRatio, `gestureCode // 20`, a gear offset from the programme plan and `round(random()*3)`. `parser.a1_local_score` ports it (float32) and always adds 3 (user decision). Plans: `A1_PRESET_PLANS`. Golden case: #162 → app 77, we 79.
- **pressureCode:** `_pressure_code` ports `androidx/fragment/app/q.java:830-886` over the 5 pressureRatio buckets (dominant bucket → 0/50/60/70/80/90; `values[0] >= 85` → 0). Sensor `last_brush_pressure_code`.
- **Duration rating (v1.5.2):** today's brushing time / 240 s, `_add_daily_brush_time`, persisted. The app counts only valid sessions (score > 1, validDuration ≥ 15 s); we count all (09 X-23).
- **Oclean One quadrants (#221):** OCLEANX1 records bytes 17-20 = UL, LL, UR, LR (`drawColor4`). `raw * validDuration / sum >= 20` s is covered (`AREA_COVERAGE_ONE_THRESHOLD`, `a2/b.java` `H`); both faces of a quadrant get its level, coverage = covered quadrants × 25. The scaled seconds are in `DATA_LAST_BRUSH_QUADRANTS` (attribute `quadrant_seconds` of the coverage sensor, labels in both images). No `areas` (the cleaned-zones sensor stays unavailable). The app draws only white (covered) or red.

### State and settings
- `0303`: byte 0 = charging state, bytes 1-2 = battery voltage mV BE, byte 3 = capacity. The supported handlers only use status + capacity; bytes 0-2 meanings are **empirical**. Byte 0: `0x01` on the charger, `0x02` off (OCLEANY3M, 2026-12-13), `0x03` assumed full on dock → `charging` binary sensor, only when capacity > 0 (our gate). Voltage: 86 replies, 3632 mV at 22 % to 4250 mV at 100 %; kept within 2500-4500 mV. Byte 4 is not the session count. No live brushing state exists for these handlers.
- `0302`: '#'-framed multi-packet reply (`w/a.java`; `0302 23 LL` + data, LL−2 data bytes), no battery byte. Data offsets: 1 brushPause, 2 raiseWake, 11 pNum, 12 brushMode, 16-21 clock, 22 overPressure, 23 areaRemind, 24 tz, 25-26 headMaxTimeLong, 27-28 headUsedDays, 29-30 headUsedTimes, 31 language. Offsets differ for some handlers (Air 1 frames are shorter; 04, 09 X-11); `parse_device_settings_frame` gates by length. Golden data: OCLEANA1a (#161, 26 bytes), OCLEANY3PB (#155).

### Write commands (v1.5.3, details in 03)
- Every command waits for a reply, and each prefix in the handler's ACK list must answer `OK` (15 s in the app, `g/b.java:71-100`). The integration waits for `OK` only on `020F` and `0202`, 15 s like the app (`BRUSH_HEAD_RESET_ACK_TIMEOUT`, `CLEAR_RUNNING_DATA_ACK_TIMEOUT`). Each query waits for its complete reply (all packets of a `#` 0302 frame) before the next one.
- `0217` brush-head max: uint16 BE, LE only on OCLEANY5 (`brush_head_max_little_endian`); absent for the Air 1 family (`NO_BRUSH_HEAD_MAX_MODELS`). Readback 0302 bytes 25-26, 0 ignored. Unit = **minutes of brushing** (v1.7; the #172 frame fits only minutes). Store/unique-id key stays `brush_head_max_days`.
- Device switches: `0222` pause, `0223` raise-to-wake, `0209` wake-up mode (01/`EC`), gated by `device_switch_keys`; entities `OcleanDeviceSwitch`. Readback 0302 bytes 1/2/12. `DATA_BRUSH_MODE` is the pNum, not this switch. `0239`/`0240` exist only in `g/i` m2, so those old entities are deleted on setup.
- Custom programmes: `APP_DIY_MIN_PNUM = 230`. The app's session import treats `>= 230` as DIY, its settings page `> 230` (09 X-26).

---

## Log analysis (`oclean_ble.log`)

Written to the HA config directory **only while debug logging is enabled** for `custom_components.oclean_ble` (⋮ menu toggle, or `logger:` in `configuration.yaml` + reload). Ask users to enable debug, reload, then brush. Use an agent for analysis: the file can exceed 256 KB.

```bash
grep "ERROR\|WARNING" oclean_ble.log
grep "could not parse\|parse error\|too short\|parsing failed\|implausible" oclean_ble.log
grep -c "Type-1 INFO response raw" oclean_ble.log            # 0307 replies
grep -c "extended running-data\|0308-simple parsed" oclean_ble.log   # 0308 (UNKNOWN profile only)
grep "BleakError\|not found\|Insufficient" oclean_ble.log | grep -v "DEBUG" | head -20
grep -c "DIS skipped (cached" oclean_ble.log                 # DIS cache hits
```

Harmless BleakErrors every poll: `...fbb89` does not support notify (write-only); `6c290d2e-...` not found (only BAIYAO_W1 uses it).

### Debugging missing score/areas (TYPE1)
1. Was `0307` answered? `grep "0307 inline\|0307 paginated\|C3385w0 record\|C3352g record\|m18f parsed" oclean_ble.log`
2. Full record parsed? `grep "C3385w0 record parsed\|C3352g record\|m18f parsed" oclean_ble.log` (score, areas)
3. Only the 13-byte inline record (count 0)? Score/areas are absent; look for `grep "0000 score\|2604 areas" oclean_ble.log`
4. Areas unbalanced despite a high score? Check they come from bytes 23-30, not 11-15 (#109).
5. `0303`/`0302` answered? `grep "STATE parsed\|0302 brush-head counters" oclean_ble.log` (both go via fbb85).
