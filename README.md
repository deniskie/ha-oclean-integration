# Oclean Toothbrush (unofficial) – Home Assistant Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/v/release/deniskie/ha-oclean-integration)](https://github.com/deniskie/ha-oclean-integration/releases)
[![License](https://img.shields.io/github/license/deniskie/ha-oclean-integration)](LICENSE)
[![Tests](https://img.shields.io/github/actions/workflow/status/deniskie/ha-oclean-integration/tests.yaml?label=tests)](https://github.com/deniskie/ha-oclean-integration/actions)
[![hassfest](https://img.shields.io/github/actions/workflow/status/deniskie/ha-oclean-integration/hassfest.yaml?label=hassfest)](https://github.com/deniskie/ha-oclean-integration/actions/workflows/hassfest.yaml)
[![validate](https://img.shields.io/github/actions/workflow/status/deniskie/ha-oclean-integration/validate.yaml?label=validate)](https://github.com/deniskie/ha-oclean-integration/actions/workflows/validate.yaml)

> **Unofficial community integration.** This project is not affiliated with, endorsed by,
> or connected to Oclean / Zhuhai Ice Bear Smart Home Technology Co., Ltd.
> "Oclean" is a registered trademark of its respective owner.

Custom integration for **Oclean Smart Toothbrushes** (Oclean X, X Pro, X Pro Elite, X Ultra, Air 1 and compatible models).

Connects via Bluetooth every 5 minutes (configurable), reads your brushing sessions, then disconnects.
**No cloud, no account, fully local.** The protocol was reverse-engineered from the official Oclean app.

**Contents:** [Supported devices](#supported-devices) · [Installation](#installation) · [Entities](#entities) · [Configuration](#configuration) · [How it works](#how-it-works) · [Troubleshooting](#troubleshooting--debug-logging) · [Roadmap](#roadmap)

---

## Supported devices

| Device | Model ID | Status | Notes |
|--------|----------|--------|-------|
| Oclean X | OCLEANY3M | ✅ Tested | Battery, score, time, duration and programme confirmed. |
| Oclean X (HW variant) | OCLEANY3MH | ✅ Tested | Score, tooth zones, time, duration and programme confirmed (issue #19). |
| Oclean Air 1 | OCLEANA1 | ✅ Tested | Battery, time, duration and programme; sessions read like the app since v1.5.5 (confirmed on the OCLEANA1a, issue #162). The app computes the score itself; the integration does the same (up to 3 points above the app). |
| Oclean X Pro | OCLEANY3 | ✅ Tested | Score, tooth zones, time and duration confirmed over 17 sessions (issue #109). |
| Oclean X Pro Elite | OCLEANY3P | ✅ Tested | Score, tooth zones, time, duration and programme confirmed (issues #49, #72). |
| Oclean Z1 | OCLEANY5 | ✅ Tested | Score, tooth zones, coverage, pressure level, programme and settings confirmed (FW 1.0.0.10, issue #69). |
| Oclean X Pro Elite (X) | OCLEANY3X | ⚠️ Partial | Coverage, brush-head counters and settings handled as in the app (issues #110, #154). |
| Oclean X WiFi model (HH 0010) | OCLEANY3XB | ⚠️ Partial | Session format implemented from the app's code, not yet confirmed by a device log (issue #233). No brush-scheme select. |
| Oclean X Pro Digital | OCLEANY3PB | ⚠️ Partial | Sessions brushed between polls may arrive without a date – under investigation (issue #155). |
| Oclean X Pro 20 | OCLEANX20 | ⚠️ Partial | Time and duration confirmed; further fields pending. |
| Oclean X Ultra | OCLEANV1a | ⚠️ Partial | Battery, time, duration and programme confirmed; score and zones pending (issue #81). |
| Oclean X Ultra 20 | OCLEANV20 | ⚠️ Partial | Same family as the X Ultra; no device log yet (issue #134). |
| Oclean SE | OCLEANY2 | ⚠️ Partial | Time, duration, programme and pressure confirmed (FW 1.0.0.7); score computed like the app does for the Air 1. No tooth zones. Brush-scheme select not offered. Firmware below 1.0.0.4 is not supported (issue #141). |
| Oclean One | OCLEANX1 | ⚠️ Partial | Time, duration, programme and pressure from a device log (FW 1.0.1.18, issue #221); score computed like the app does for the Air 1. Coverage sensor and images from the brush's 4 quadrants; no per-zone values, no brush-head lifetime setting, no brush-scheme select. Firmware below 1.0.1.12 is not supported. |
| Oclean Air 1 variants | OCLEANA1a–f | ⚠️ Partial | A1a–A1d use the Air 1 protocol, A1e and A1f the X-series protocol. OCLEANA1a confirmed (issue #162), the others untested. |
| Other Oclean models | – | ⚠️ Unknown | Polled with the standard X-series protocol automatically; a warning in the log asks you to report the model. Please [open an issue](#contributing--feedback). |

**Legend:** ✅ **Tested** – confirmed on real hardware · ⚠️ **Partial / Unconfirmed** – implemented from the official app's code, needs more real-device testing.

Your model is missing or a field looks wrong? See [Troubleshooting](#troubleshooting--debug-logging) – a debug log is how every model so far was added.

---

## Installation

**Requirements**
- Home Assistant **2024.12** or newer
- HA **Bluetooth** integration enabled (built-in; needs a Bluetooth adapter or an ESPHome Bluetooth proxy in range of the brush)

### Option A – HACS (recommended)

1. Open **HACS** in Home Assistant.
2. Click **⋮ → Custom repositories**.
3. Add `https://github.com/deniskie/ha-oclean-integration` as **Integration**.
4. Search for **Oclean** and install.
5. Restart Home Assistant.

### Option B – Manual

1. Download or clone this repository.
2. Copy `custom_components/oclean_ble/` to `/config/custom_components/oclean_ble/`.
3. Restart Home Assistant.

### Setup

Go to **Settings → Devices & Services → Add Integration** and search for **Oclean**.

- If the brush is on and nearby, it is usually **auto-discovered** via Bluetooth.
- Otherwise enter its **MAC address** (shown in the official Oclean app under device settings).

> Close the official Oclean app while HA polls – the brush accepts only one Bluetooth connection at a time.

---

## Entities

Entity IDs follow `<platform>.<device_name>_<suffix>`; `<device_name>` is the name you chose during setup (default: `oclean`).

### Brushing session – updated after each session

| Name | Suffix | What it shows | Unit | Status |
|------|--------|---------------|------|--------|
| Last Session | `_last_session` | When you last brushed | timestamp | ✅ |
| Score | `_score` | Brushing score of the last session (0–100) | – | ✅ |
| Duration | `_duration` | **Actual** brushing time of the last session; the programme length is in the `scheduled_duration_s` attribute | min | ✅ |
| Last Scheme | `_last_scheme` | Programme used (e.g. "Clean", "Sensitive"); raw number if unknown | – | ✅ |
| Coverage | `_coverage` | Share of the 8 tooth zones brushed long enough (see [Coverage](#coverage)). Oclean One: seconds per quadrant in the `quadrant_seconds` attribute | % | ✅ |
| Duration Rating | `_duration_rating` | **Today's** total brushing time against the recommended 240 s per day, capped at 100 %; resets at midnight (same as the app's daily report) | % | ⚠️ |
| Cleaned Zones | `_cleaned_zones` | Number of zones (0–8) brushed; per-zone values as attributes, plus `zone_levels` (`covered` / `too_short` / `not_brushed`, as in the coverage images) | – | ⚠️ |
| Zone \<name\> | `_zone_<name>` | One sensor per zone (`upper_left_out`, `upper_left_in`, `lower_left_out`, `lower_left_in`, `upper_right_out`, `upper_right_in`, `lower_right_out`, `lower_right_in`); 0 = not brushed | – | ⚠️ |
| Pressure | `_pressure` | Average brushing pressure (raw 0–255; older devices only) | – | ⚠️ |
| Pressure Detail | `_pressure_detail` | Average of the 5 pressure segments; segments as attributes. **Disabled by default** | – | ⚠️ |
| Pressure Level | `_pressure_level` | Dominant pressure level (0/50–90, higher = heavier), computed like the app | – | ⚠️ |
| Power Distribution | `_power_distribution` | Zones with brushing power > 0; per-zone levels (0–3) as attributes. **Disabled by default** | – | ⚠️ |

### Battery and brush head

| Name | Suffix | What it shows | Unit | Status |
|------|--------|---------------|------|--------|
| Battery | `_battery` | Battery level | % | ✅ |
| Charging | `_charging` | On while the brush sits on the charger (binary sensor). Updated at each poll, not live | – | ✅ |
| Head Sessions | `_head_sessions` | Sessions since the last brush-head reset (read from the brush) | – | ⚠️ |
| Head Age | `_head_age` | Days since the last brush-head reset (read from the brush) | d | ⚠️ |
| Mode | `_mode` | Programme currently set on the brush (not the last session's) | – | ⚠️ |

### Controls

| Name | Type | Suffix | What it does | Status |
|------|------|--------|--------------|--------|
| Brush Scheme | select | `_brush_scheme` | Sets the brushing programme on the brush; includes your [custom programmes](#custom-brushing-programmes). Only offered for explicitly supported models | ⚠️ |
| Area Reminder | switch | `_area_reminder` | Zone-change reminder on the brush; state read back from the brush where supported | ⚠️ |
| Over-Pressure Alert | switch | `_over_pressure_alert` | Over-pressure alert on the brush; state read back from the brush where supported | ⚠️ |
| Brush Pause | switch | `_brush_pause` | App setting "Toothbrush paused"; read back from the brush. X Pro Elite (`OCLEANY3P`/`Y3PD`/`Y3X`), X Pro Digital (`OCLEANY3PB`) only | ⚠️ |
| Lift to Wake | switch | `_lift_to_wake` | App setting "Lift toothbrush to wake up"; read back from the brush. Same models as Brush Pause | ⚠️ |
| Wake-up Mode | switch | `_wake_up_mode` | App setting "Wake-up mode"; read back from the brush. Models above plus Oclean X / X Pro (`OCLEANY3*`), R3L, Z1 and the Air 1 family (`OCLEANA1`-`A1d`) | ⚠️ |
| Brush Head Lifetime | number | `_brush_head_lifetime` | Brush-head lifetime stored on the brush, in **minutes of brushing** (not days); read back from the brush where it reports a plausible value. Not available on the Air 1 family and the Oclean One, for which the app has no such setting | ⚠️ |
| Reset Brush Head | button | `_reset_brush_head` | Resets the brush-head counter on the brush; HA resets its own counter only after the brush confirms (as in the app) | ⚠️ |
| Sync Time | button | `_sync_time` | Sets the brush clock to HA's time (also done on every poll) | ✅ |
| Update Now | button | `_update_now` | Polls the brush immediately (same as the `oclean_ble.poll` action) | ✅ |

### Coverage diagram

<p align="center"><img src="docs/images/coverage-diagram.svg" alt="Coverage diagram: tooth arch and zone ring for a session with both left outer zones brushed too briefly" width="680"></p>

Two image entities draw the last session's zones as a picture. Put either one on a dashboard with a **Picture entity** card. Both use the mirror view (your left side on the left, upper jaw on top) and the same colours as the [Coverage](#coverage) sensor: green = brushed long enough, amber = brushed too briefly, grey = not brushed.

| Name | Suffix | What it shows | Status |
|------|--------|---------------|--------|
| Brush coverage arch | `_brush_coverage_arch` | Tooth arch; each tooth's outer and inner half show the outer and inner zone | ✅ |
| Brush coverage ring | `_brush_coverage_ring` | Ring of the 8 zones with the seconds per zone, a 9 s mark, covered zones and duration | ✅ |

```yaml
type: picture-entity
entity: image.oclean_brush_coverage_arch
show_name: false
show_state: false
```

The pictures follow the light or dark mode of your browser or device, not the Home Assistant theme. They need zone data, so they stay unavailable on brushes that report none (e.g. the Air 1 family). The Oclean One reports 4 quadrants; both sides of a quadrant get the same colour.

### Diagnostics

| Name | Suffix | What it shows | Status |
|------|--------|---------------|--------|
| Model | `_model` | Model ID, e.g. `OCLEANY3M` | ✅ |
| Firmware | `_firmware` | Firmware version, e.g. `1.0.0.20` | ✅ |
| HW Revision | `_hw_revision` | Hardware revision, e.g. `Rev.D` or `HH 000B 0001` | ✅ |
| MAC Address | `_mac_address` | Bluetooth MAC address | ✅ |
| Last Poll | `_last_poll` | Time of the last successful poll | ✅ |
| Battery Voltage | `_battery_voltage` | Battery voltage in mV, from the status reply (about 3.6 V when low, 4.2 V when full) | ✅ |
| Stored Sessions | `_stored_sessions` | Sessions still stored on the brush. With [Delete sessions on the brush after import](#configuration) on, this drops to 0 after each import; otherwise it grows until the Oclean app syncs | ✅ |
| Signal strength | `_signal_strength` | Bluetooth RSSI from HA's Bluetooth stack – available between polls; `by_scanner` lists each adapter/proxy | ✅ |
| Gesture | `_gesture` | Raw gesture code (0–3) – meaning unknown, **disabled by default** | ⚠️ |

### Event: `oclean_ble_brush_session`

Fired once for every newly imported brushing session, oldest first, also for sessions brushed while Home Assistant was offline (they arrive with their real time). Sessions that were already on the brush when the integration was set up are not announced.

| Field | Content |
|-------|---------|
| `device_id`, `mac`, `device_name` | The brush |
| `timestamp`, `unix_ts` | When the session was brushed (ISO 8601 / Unix seconds) |
| `duration`, `duration_scheduled` | Brushed time and programme length in seconds (`null` when the brush does not report it) |
| `score`, `coverage`, `pnum` | Score, coverage % and programme number (`null` when not reported) |

```yaml
triggers:
  - trigger: event
    event_type: oclean_ble_brush_session
actions:
  - action: notify.notify
    data:
      message: "Brushed {{ trigger.event.data.duration }} s, score {{ trigger.event.data.score }}"
```

---

## Configuration

All options are under **Settings → Devices & Services → Oclean → Configure**.

| Option | Default | What it does |
|--------|---------|--------------|
| Poll interval | 300 s | 60–86400 s, or `0` for [manual polling only](#manual-polling) |
| Poll once a day | off | One poll per day at the **Daily poll time** (default 23:00) instead of the poll interval, which saves the brush battery. If the brush is out of range, it is retried every 15 min, up to 8 times. Poll windows and cooldown do not apply to this poll. Pick a time after your last brushing of the day, so Duration Rating covers the whole day |
| Poll windows | none | Up to 3 time windows (e.g. morning and evening); outside them the brush is not polled |
| Post-brush cooldown | 0 h (off) | After a new session, pause polling for this many hours |
| Delete sessions on the brush after import | off | After the sessions are imported, delete them from the brush, as the Oclean app does after each sync. This keeps the brush's memory from filling up. **Only turn it on if you do not use the Oclean app**: the app can no longer fetch sessions that were deleted. Nothing is deleted if a session was not imported or the transfer was incomplete. Exception: sessions the brush stored without a valid date (its clock was not set) can never be imported and are deleted with the others |

### Manual polling

With the poll interval set to `0`, the brush is only contacted when you trigger a poll. The `oclean_ble.poll` action works in both modes:

```yaml
action: oclean_ble.poll
data: {}             # polls all Oclean devices
```

For one brush only, pass its `entry_id` (**Settings → Devices & Services → Oclean → ⋮ → System Information**):

```yaml
action: oclean_ble.poll
data:
  entry_id: "abc123def456..."
```

Example – poll as soon as a bed-occupancy sensor turns on:

```yaml
automation:
  trigger:
    - platform: state
      entity_id: binary_sensor.bed_occupancy
      to: "on"
  action:
    - action: oclean_ble.poll
      data: {}
```

### Reading recent sessions

The `oclean_ble.get_sessions` action returns the sessions the integration has read from one brush, oldest first: at most the last 30 days and 100 sessions. The list starts filling with the first poll on v1.8.0 or newer.

```yaml
action: oclean_ble.get_sessions
target:
  entity_id: sensor.oclean_score
data:
  start: "2026-12-01 00:00:00"   # optional, also: end
response_variable: result
```

- Target exactly one brush: its device, one of its entities, or an area, floor or label that contains only one Oclean brush. `entry_id` works too.
- `result.sessions` lists `started_at`, `duration`, `duration_scheduled`, `score`, `coverage` and `pnum` per session; values the brush did not report are left out. `routine_length` repeats `duration_scheduled` for toothbrush-card.

### Custom brushing programmes

Define named programmes once; they appear in every brush's **Brush Scheme** select next to the presets.

```yaml
action: oclean_ble.save_custom_program
data:
  name: Intensive
  steps:
    - gear: 20
      duration: 60
    - gear: 34
      duration: 30
```

- 1–8 steps; `gear` 1–41 (1–32 Clean, 33–36 Whitening, 37–40 Massage), `duration` 1–255 s.
- New custom programmes get numbers from 230 upwards – the range the official app uses for its own custom programmes, so they never collide with a preset. Programmes created before v1.5.3 (120–229) keep working. Pass an existing `pnum` to overwrite one.
- `oclean_ble.delete_custom_program` (with `pnum`) removes one. The select's `programs` attribute lists all presets and custom programmes.
- `oclean_ble.set_custom_scheme` (`entry_id`, `pnum`, `steps`) writes a programme directly to one brush without storing it.

---

## How it works

- **Session import:** every new session on the brush is imported into HA long-term statistics with its real timestamp, so history graphs are correct. Sessions are deduplicated – nothing is imported twice, also across restarts.
- **Offline sessions:** sessions brushed while HA was unreachable are imported on the next poll, as long as they are still stored on the brush. The integration deletes sessions from the brush only if you turn on [Delete sessions on the brush after import](#configuration). The official app deletes them after each sync, so sessions it fetched first are not imported.
- **Clock:** the brush clock is set on every poll.
- **Stale data:** when the brush is out of range, sensors keep their last value.
- **Multiple brushes:** each brush is its own config entry (not yet tested with several devices).

### Coverage

Coverage reproduces the zone diagram the official app draws on the phone:

- **X / X Pro / X Pro Elite (Y3, Y3M, Y3P):** each zone's share is scaled to the time actually brushed (not the programme length); a zone counts from 9 s (10 s on OCLEANY3PD).
- **Newer models** with an `HH…` hardware revision (e.g. OCLEANY3X): a zone counts from 9 s of brushing time (8 s on the X Pro Digital, OCLEANY3PB; 5 s on the WiFi models, e.g. OCLEANY3XB).
- **Oclean One:** 4 quadrants instead of 8 zones, scaled to the time actually brushed; a quadrant counts from 20 s and adds 25 %.

The coverage % shown in the app itself comes from the Oclean cloud and can differ.

### Not planned

- **Live "brushing now" detection** – removed in v1.3.0. The brush does not push data while brushing, and polling cannot reliably catch a 2–3 minute window.

---

## Troubleshooting & debug logging

Debug logging is **opt-in**. While it is off, nothing is written to disk besides the normal HA log – raw Bluetooth data, scores and your MAC stay out of your config directory and backups.

**Enable it** in one of two ways:

1. **UI (no restart):** Settings → Devices & Services → Oclean → ⋮ → **Enable debug logging**. HA reloads the integration.
2. **`configuration.yaml`:**
   ```yaml
   logger:
     default: warning
     logs:
       custom_components.oclean_ble: debug
   ```
   Then restart HA or reload the integration.

While enabled, the integration writes `oclean_ble.log` next to `configuration.yaml` (rotates at 1 MB, keeps 3 files). Turning debug logging off stops writing; delete the file manually if you no longer need it.

**Reporting a problem or a new model:**
1. Enable debug logging and reload the integration.
2. Brush your teeth, then wait for the next poll (or press **Update Now**).
3. Open an issue and attach `oclean_ble.log`.

---

## Roadmap

- [x] Confirm score and tooth zones on X Pro (OCLEANY3) and X Pro Elite (OCLEANY3P) with real-device logs
- [ ] Confirm brush-head counters and settings read from the brush (needs a v1.5.2+ log)
- [ ] Validate real-time zone guidance on K3-series devices
- [ ] Publish to the HACS default repository
- [ ] Decode remaining unknown fields in session data
- [x] Configurable poll windows with native time picker
- [x] Manual polling mode with `oclean_ble.poll` action

---

## For developers

Protocol documentation (GATT UUIDs, command tables, byte layouts, device-type matrix):
→ [BLE Protocol Reference](docs/BLE-PROTOCOL-REFERENCE.md)

---

## Contributing & feedback

- **Bugs / feature requests:** open an issue on GitHub
- **New device data:** follow [Reporting a problem or a new model](#troubleshooting--debug-logging)
- **Pull requests:** welcome – please describe what you tested

---

## License

MIT – see [LICENSE](LICENSE)
