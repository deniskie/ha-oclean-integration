# Changelog

## [Unreleased]

### Fixes

- **Delete sessions on the brush after import: closed the cases in which a session could be lost.** Nothing is deleted any more when a Bluetooth packet was lost, when Home Assistant's recorder rejected the import, when a session was dropped for a date in the future, or when any session in the reply, not just the newest, is missing in the statistics. Older sessions that could not be read before are imported later, without counting as new brushing.
- **Sessions the brush stored without a clock no longer block the deletion.** They were taken for unreadable, so the brush was never cleared and every poll logged a warning.
- **Lost packets no longer create sessions that never happened** or a random score. Only records that are certainly complete are used; the rest is read on the next poll.
- **X Pro 20 and other WiFi models (#37, #233):** hardware `HH 000C 0000` is recognised, the last session is shown again when the brush reports no stored sessions, and hardware `HH 0005`, `0006`, `0007`, `000D` and `0011` uses the same record format. Not yet confirmed by a device log with stored sessions.
- **Large session stores on slow connections are read completely:** the wait goes on while packets arrive. An empty brush ends the connection about 8 s earlier, which saves its battery.
- **A session without its own score no longer gets the score and zones of the session before it.**
- **Coverage and pressure values stay** after a poll without a new session and after a restart.
- **Sessions from another time zone or from before a clock change have the right time.** The zone stored with each session is used, as in the app.
- **One record without zone data no longer stops the import of all later ones.**
- **X Ultra 20:** with the delete option on, the brush is cleared once per session instead of on every poll.
- **Zone ring image:** the mark shows the model's own threshold, and brushes that report seconds are labelled with them.
- Unreadable sessions are reported once instead of on every poll, and their raw data only appears in the debug log.

### Notes

- Coverage of the WiFi models counts zones from 5 s on, like the app's tooth view. The app's own percentage counts them from 1 s on, so it can be higher (correction to v1.10.0).

## [v1.11.0] – 2027-01-01

### New

- **Oclean One: brushing seconds per quadrant (#221).** The *Coverage* sensor has a new attribute `quadrant_seconds` (`upper_left`, `lower_left`, `upper_right`, `lower_right`), scaled to the brushing time as in the app; a quadrant counts as brushed from 20 s on. Both coverage images show the seconds next to each quadrant, and the ring counts quadrants (x/4) instead of zones (x/8).

## [v1.10.0] – 2027-01-01

### New

- **OCLEANY3XB and other WiFi models with hardware `HH 000C`, `0010`, `0012`, `0013` or `0014`: sessions are read (#233).** These brushes send their sessions in a different format: every record carries its own length. Implemented from the app's code (handler g/v0) and not yet confirmed by a device log. A zone counts as brushed from 5 s on, as in the app. No brush-scheme select.

### Fixes

- **Sessions the integration cannot read are no longer deleted from the brush.** With *Delete sessions on the brush after import* turned on (off by default), a brush with an unknown record format had its stored sessions deleted although none was imported. Now nothing is deleted when a dated record could not be read or no session was read at all; unreadable records are logged as a warning.

## [v1.9.0] – 2026-12-20

### New

- **Oclean One (OCLEANX1): coverage images and coverage sensor (#221).** The One stores four quadrant values instead of eight zones. They are rated like in the app: each value is scaled to the brushing time (value × brushing time / sum), and a quadrant counts as brushed from 20 s on. Order from the app's tooth view: upper left, lower left, upper right, lower right. Each quadrant colours both the inner and the outer side of its teeth; coverage = brushed quadrants × 25 %. The *Cleaned Zones* sensor stays unavailable on the One, because the brush stores shares per quadrant, not seconds per zone.
- **`zone_levels` attribute on *Cleaned Zones* (#214):** `covered` / `too_short` / `not_brushed` per zone, the same classification and per-model thresholds as the coverage images, so cards like toothbrush-card can colour zones without repeating the thresholds.

## [v1.8.1] – 2026-12-20

### Fixes

- **v1.8.0 loads again on Home Assistant 2026.8 and later (#225).** Setup failed with `cannot import name 'async_extract_referenced_entity_ids' from 'homeassistant.helpers.service'`: HA removed that helper in 2026.8. The `get_sessions` action now resolves its target with `homeassistant.helpers.target` (HA 2025.8+) and falls back to the old helper on older versions.

## [v1.8.0] – 2026-12-20

### New

- **Action `oclean_ble.get_sessions` (#214):** returns the recent sessions read from one brush (start, duration, programme length, score, coverage, programme number), optionally filtered by `start`/`end`. The target can be the device, one of its entities, or an area/floor/label with one Oclean brush; `routine_length` mirrors `duration_scheduled` for toothbrush-card. The integration now keeps the last 30 days, up to 100 sessions, in its store, so two sessions in the same hour stay apart and keep their exact time, unlike in the long-term statistics. The list starts with the last stored session and fills from the first poll on this version.
- **Oclean One (OCLEANX1) support (#221):** sessions are read. The One uses the 40-byte Unix-timestamp records of the Oclean SE (APK handler g/a1); v1.7.0 parsed them as X records and imported nothing. Its clock is set correctly by the normal calibration. Score is computed locally like on the Air 1, including the gesture byte. No brush-scheme select and no brush-head lifetime setting (the app has neither command for the One).
- **Poll once a day** option: one scheduled poll at a chosen time instead of the interval, retried every 15 min (up to 8 times) while the brush is out of range. Fewer connections save the brush battery; *Update Now* still polls at once.

### Fixes

- **Oclean SE (OCLEANY2): sessions are read.** Its `*B#` records are 40 bytes with a big-endian Unix timestamp (the Air 1 layout shifted by 2 bytes), not the 42-byte X layout, so every record was rejected and Duration, Score, Last Session and Last Scheme stayed unknown. Score is computed locally as for the Air 1. Confirmed from a device log (FW 1.0.0.7, Rev.D).
- **Oclean SE: the brush clock is no longer reset on every poll.** TYPE1's `0201` + datetime set the SE clock back to its factory default (2016-05-27), so sessions got that date. The SE now gets a Unix-timestamp calibration (`020E`, then `0201` + timestamp); the clock read back from the 0302 reply (bytes 0-3) decides which one is kept. Sessions still dated before 2020 are skipped.
- **Sessions are no longer silently skipped when the Bluetooth GATT cache is incomplete (#216).** BlueZ sometimes keeps a service table without the session characteristics (fbb89/fbb90). The query for sessions then could not be sent, yet the poll reported success with 0 sessions until Home Assistant was restarted. The integration now clears the cached table and reconnects once; if the characteristics are still missing, the poll fails with a warning instead.
- **Oclean SE: no brush-scheme select.** It offered the Oclean X programmes (pNum 72-89); the SE uses its own family (21-50) and did not acknowledge the packets.
- **Coverage is rated against the time actually brushed (#219).** Zone times are now normalised by the session's valid brushing time, as in the app, instead of the programme length, so aborted sessions are no longer rated too generously. The Oclean X Pro Digital (OCLEANY3PB) uses the app's zone threshold of 8 s instead of 9 s.
- **Replies and acknowledgements are awaited like in the app (#220).** Each query waits for its complete reply (all packets of a multi-packet 0302 frame) before the next one is sent, and the brush-head reset (`020F`) and session delete (`0202`) now wait up to 15 s for the brush's OK instead of 3 s.

## [v1.7.0] – 2026-12-18

First full release of the 1.7.0 line. It contains everything from the v1.7.0b1
and v1.7.0b2 betas (see below) plus the fixes from the HACS default review (#15726).

### Fixes

- **Brush schemes are no longer written to the wrong brush family (HACS review #15726).** The *Brush Scheme* select and the `set_custom_scheme` action are now offered only for models with a confirmed scheme list (currently `OCLEANY3M`, `OCLEANY3`/`S`/`T`, `OCLEANY5`). Other brushes (Oclean X Pro/Elite, X Ultra, Air 1, unrecognised models) no longer get the select, and the action raises instead of sending another family's programme numbers to them.
- **No clock command is sent before the brush model is known (HACS review #15726).** On the very first poll the integration now reads the device model first, so a Type-1 brush is never sent the Type-0 `020E` time command. While the model is still unknown, time calibration is skipped and the *Sync Time* button reports that the model is not known yet.
- **Deleting sessions on the brush after import is now off by default (HACS review #15726).** New installations no longer delete the brush's stored sessions unless you turn the option on under *Configure*. **Only turn it on if you do not use the Oclean app**, which can no longer fetch deleted sessions. Existing installations are unchanged.
- **Brush-head lifetime write confirmed on hardware (#209).** The *Brush Head Lifetime* value (in minutes of brushing, fixed in the betas) was verified end-to-end on an Oclean X (`OCLEANY3M`, firmware 1.0.0.20): setting 200 is read back as 200.

## [v1.7.0b2] – 2026-12-13 (beta)

### New

- **Switches *Brush Pause*, *Lift to Wake* and *Wake-up Mode* (#210).** The same three settings as on the device page of the official app. The brush reports their state at every poll, so a change made in the app shows up too. Oclean X Pro Elite (`OCLEANY3P`), `OCLEANY3PD`, X Pro Digital (`OCLEANY3PB`) and `OCLEANY3X` get all three; the Oclean X / X Pro family, R3L, Y5 and the Air 1 family (`OCLEANA1`–`OCLEANA1d`) only *Wake-up Mode*. On other models (A1e/A1f, X Pro 20, X Ultra) the switches stay unavailable, because the app does not send these commands to them either.
- **Oclean X Ultra 20 (`OCLEANV20`): the stored session is deleted after import (#208).** This brush always reports the *oldest* session it still stores, so every poll showed the same session until the official app cleared it. With the option *Delete sessions on the brush after import* on, the integration now deletes it once it is imported, so the next poll gets the next session. Not yet confirmed on a real X Ultra 20; feedback welcome.

### Fixes

- **Brush-head lifetime is in minutes of brushing, not days (#209).** The brush counts the brush-head limit in minutes of brushing time. The number *Brush Head Lifetime* showed it as days and allowed only 30–365; it now shows minutes and allows 1–65535. **If you had set a limit, set it again:** "90 days" was really 90 minutes (about 36 sessions of 2.5 min). Entity ID and stored value are unchanged.
- **Voided sessions no longer get a score of 1 (#206).** The brush marks a session it does not rate (too short, or brushed mostly without motion) with score 1. That was shown as a real score of 1; such sessions now have no score. Duration and the other values stay.

## [v1.7.0b1] – 2026-12-13 (beta)

### New

- **Charging sensor.** A new binary sensor *Charging* is on while the brush sits on its charger. The brush reports this in its status reply; the official app receives it too but never shows it. Confirmed on an Oclean X (`OCLEANY3M`). It updates at every poll, not live. If a poll gets no status reply, it shows unknown instead of an old state.
- **Delete sessions on the brush after import (#204).** The official app deletes the sessions stored on the brush after every sync; the integration never did, so the brush's memory kept filling up. The new option *Delete sessions on the brush after import* does the same as the app, but only after the sessions are imported into the statistics, only when every stored session arrived and the newest one is imported. If anything fails, the sessions stay on the brush. The option is on for new installations and off for existing ones (turn it on under *Configure*).
- **Event `oclean_ble_brush_session` for every new brushing session (#202).** Fired once per newly imported session, oldest first, with `device_id`, `mac`, `device_name`, `timestamp`/`unix_ts`, `duration`, `duration_scheduled`, `score`, `coverage` and `pnum`. Sessions brushed while Home Assistant was offline arrive with their real time. Brushing history from before the update is not replayed.
- **Diagnostic sensors *Battery Voltage* and *Stored Sessions* (#203).** The battery voltage in mV comes from the brush's status reply; *Stored Sessions* is the number of sessions the brush still holds.

### Fixes

- **Battery no longer drops to 0 % after the brush wakes up (#201).** Right after waking up, some brushes report 0 % before they have measured the battery. 0 is now ignored and the last known level stays. The battery sensor has a new `last_updated` attribute with the time of the last real reading.
- **Brushing duration for short session records (#199).** When the brush sends only the short form of the last session, the integration reported the programme length (e.g. 150 s) instead of the time actually brushed. It now reports the brushed time; where the record has none, the programme length goes only to the scheduled duration.
- **Oclean X Pro Elite (`OCLEANY3P`): wrong year or missing programme for a whole session page (#200).** An undated placeholder entry at the start of a page made the integration read the whole page in the older record layout. The layout is now chosen from the first dated record.

## [v1.6.0] – 2026-12-07

### New

- **Coverage diagram: two image entities show the last session's tooth zones as a picture (#197).** *Brush coverage arch* draws a tooth arch whose teeth have an outer and an inner half; *Brush coverage ring* draws the 8 zones as a ring with the seconds per zone, a mark at the 9 s threshold, the number of covered zones and the duration. Both use the mirror view (your left side on the left) and the same rule as the Coverage sensor, so picture and percentage always agree: green = brushed long enough, amber = brushed but too briefly, grey = not brushed. The pictures are SVGs drawn by the integration itself, need no extra files and follow light or dark mode. Thanks to @PPP01 for the session data and findings in #88, which this replaces.

## [v1.5.7] – 2026-12-03

### Fixes

- **Preset brush schemes are written byte for byte like the official app (issue #172).** Each programme step starts with a hint byte. For every preset except Standard Clean the app sends 32 there, because the presets' `toastType` in Oclean's programme data is 1. The integration derived the byte from the step's intensity instead (for example `0x14` for Clean 8). Presets now send 32. Standard Clean and custom programmes keep the previous encoding, as in the app.
- **Oclean Air 1 family (`OCLEANA1`, `OCLEANA1a`–`OCLEANA1d`): sessions get a score (issue #162).** The brush stores no score in its session record; the official app computes it on the phone from the brushing time, the pressure distribution, the gesture value and the programme's intensity levels. The integration now uses the same formula. The app adds a random 0–3 points; the integration always adds 3, so its score is at most 3 points above the app's (example from the issue: app 77, integration 79).

## [v1.5.6] – 2026-12-02

### Changes

- **Oclean X Pro Digital (`OCLEANY3PB`): the debug log shows whether the brush keeps its clock (issue #155, diagnostic).** This brush stores sessions without a valid date, although the integration sets its clock exactly as the official app does. To find out why, the integration now reads the brush's clock once *before* setting it on every poll of this model. Every settings reply also logs the device clock for all models (`0302 device clock`). Polls of the X Pro Digital take 1.5–3 s longer; nothing else changes.

## [v1.5.5] – 2026-12-02

### Fixes

- **Oclean Air 1 family (`OCLEANA1`, `OCLEANA1a`–`OCLEANA1d`): session history is now requested the way the official app does it (issue #162).** The app receives the sessions of these brushes as notifications on the session characteristic (`fbb90`), the same channel the Oclean X family uses, and sets the clock with the regular date/time command (`0201`). The integration only listened on the status characteristic and sent the timestamp command (`020E`). It now subscribes to both characteristics, uses `0201`, and parses the Air 1 record layout. Like the official app, it reports no score and no tooth zones for these brushes: the app has no zone diagram for the Air 1 family. Because these brushes have no notification descriptor on the session characteristic, it is not yet confirmed that the sessions arrive; the debug log now shows the raw records if they do.
- **Air 1 family: "Reset Brush Head" no longer fails.** These brushes keep no brush-head counter of their own; the official app tracks it in its cloud and has no reset command for them. The integration sent the reset command anyway and, since v1.5.3, waited for a confirmation that never comes. For the Air 1 family the button now only resets the integration's own counter, without connecting to the brush.

## [v1.5.4] – 2026-12-02

### Fixes

- **Oclean X Pro Elite (`OCLEANY3P` / `OCLEANY3PD`): session records can no longer be shifted by other replies (issue #172).** The integration sent its status, settings and session queries back to back and treated every notification during a session transfer as session data, so a late settings packet could land inside the session stream and shift every following record (sessions dated years in the future, durations of several hours). As in the official app, each query now waits for its reply before the next is sent, only packets from the session characteristic are added to the stream, and a new stream header restarts the transfer. For these two models records are always read as fixed 42-byte blocks, as the app does.
- **Brush scheme changes are applied reliably (issue #172).** A brush scheme that does not fit into one BLE packet is sent in two parts. The second part was sent 50 ms after the first without waiting for the brush, and was sometimes lost, so the brush ran the new programme number with the old programme's remaining steps. Like the official app, the integration now waits for the brush's "OK" before sending the second part, and reports an error if the brush rejects the first.

## [v1.5.3] – 2026-12-02

### Changes

- **Removed the "Brushing Reminder" and "Auto Power-Off Timer" switches.** The official app (4.0.8) sends these commands (`0239`/`0240`) only to one model this integration does not support, and never reads them back. On every supported brush the switches did nothing. Their entities are removed automatically.
- **Brush head reset is confirmed by the brush.** Like the app, the integration now waits for the brush's `OK` reply to the reset and only then resets its own counter. If the brush rejects the reset or does not answer, the button reports an error instead of silently resetting the counter in HA.
- **New custom programmes use numbers 230–255.** The app treats programme numbers below 230 as presets and 230 and up as custom programmes. Existing programmes (120–229) keep working and can still be edited.

### Fixes

- **Oclean Z1 (OCLEANY5): brush head lifetime was written in the wrong byte order.** The app sends this value little-endian to the Z1 and big-endian to all other models; the integration used big-endian everywhere.
- **Brush Head Lifetime shows the value stored on the brush** when the settings reply reports one in the entity's 30–365 day range, and is unavailable on the Air 1 family, whose app has no such setting.
- **README:** Oclean X Pro (OCLEANY3) and X Pro Elite (OCLEANY3P) are marked as tested; existing logs confirm score, tooth zones, time and duration.

## [v1.5.2] – 2026-12-02

### Fixes

- **Oclean X Pro Digital (OCLEANY3PB): connect sequence now matches the official app (issue #155).** The analysis of the official app shows that for this model it sets the clock only with the regular date/time command (`0201`), never with the timestamp command (`020E`) that v1.5.0 added, and that it confirms the binding (`0213 02`) on every connection. The integration now does exactly the same. With v1.5.1 the Y3PB delivers its sessions again, but they still carried month 0 and were rejected: the brush seems to lose its clock between connections. Whether the binding confirmation fixes that is unconfirmed – please report back if your Y3PB still imports no sessions.
- **Brush-head counters and reminder switches now come from the brush (issue #154).** The brush sends its settings (`0302`) as a reply split over two notifications. The integration discarded both parts as "too short", so brush-head days and sessions fell back to the software counter, and the zone-reminder and over-pressure switches stayed unknown until set in HA. The reply is now reassembled and read with the same offsets as the official app. It contains no battery level, which also ends the occasional "35 %" battery reading.
- **Zone coverage matches the app on newer brushes (issue #154).** For brushes the app identifies by their hardware revision (e.g. Oclean X Pro Elite `OCLEANY3X`, X Pro Digital `OCLEANY3PB`), a zone now counts as covered after 9 seconds of brushing time, as in the app. Before, coverage was normalised to the session length and could show 100 % where the app shows 75 %.
- **Duration Rating is now the daily value from the app.** It shows today's total brushing time against the app's daily target of 240 s (two sessions of 2 minutes = 100 %). Before, it rated only the last session against 240 s.
- **Oclean X Pro Elite (`OCLEANY3X`):** the gesture code and power array are no longer reported, because this model's records do not contain them. The hardware revision is shown as `HH 000B 0001` instead of raw control characters.

## [v1.5.1] – 2026-12-02

### Fixes

- **Brush sessions are no longer deleted on every poll (issue #155).** Every poll sent the `0202` command, which we took for a "device info" query. In the official app it is `clearRunningDate`: it deletes the sessions stored on the brush and is only used once while pairing. Up to v1.4.x it went to a characteristic where most brushes ignored it. v1.5.0 (PR #173) sent it to the correct one, so it deleted the stored sessions right before the session query. The brush then always reported zero sessions. `0202` is no longer sent at all. **If you run v1.5.0, update now.** Sessions already deleted by v1.5.0 cannot be recovered.

## [v1.5.0] – 2026-12-02

### New Features

- **Named custom brushing programmes, shared across devices (PR #177).** Three new actions manage your own programmes: `oclean_ble.save_custom_program` stores a named programme (1–8 steps, each a gear 1–41 and a duration of 1–255 s) in a global store shared by all Oclean devices, `oclean_ble.delete_custom_program` removes one, and `oclean_ble.set_custom_scheme` writes an arbitrary programme number and step list directly to one device. Saved programmes appear in every device's **Brush Scheme** select next to the model presets; the select's `programs` attribute exposes them for a dashboard editor. Custom programmes use programme numbers 120 and up, so they never collide with a preset. Thanks to @PPP01.
- **Italian translation (PR #148).**

### Fixes

- **TYPE1 status and settings queries reach the brush again (PR #173).** Since March 2026 the `0303` (status), `0202` (device info) and `0302` (settings) queries went to the wrong characteristic on Oclean X / X Pro / X Pro Elite and the TYPE1 fallback, and the brush never answered them. Brush-head counters and the brushing state were therefore not updated (battery kept working via the standard battery service). They now go to `fbb85` as in the official app; only the `0307` session query stays on `fbb89`.
- **Session records no longer shift after a short record (issue #154).** Some sessions are stored as a short 24-byte record without gesture or score data. Fixed 42-byte slicing shifted every following record, so sessions were rejected with "implausible year_base". Records are now split at their real boundary; short records simply have no areas/score.
- **ESPHome Bluetooth proxy: notifications on characteristics without CCCD (issue #167, PR #168).** On an OCLEANY3 behind an ESPHome proxy, subscribing to `fbb86`/`fbb90` failed with "Invalid handle", so no session data ever arrived. These characteristics are now subscribed directly through the proxy without a descriptor write. Thanks to @maljaysia.
- **One mis-parsed future timestamp no longer blocks all session imports (issue #172).** Sessions dated more than 24 h in the future are dropped, and a stored future "last session" is reset on load. Before, a single garbage record (year 2255) made every real session look already imported.
- **Oclean Air 1a battery no longer jumps to 35 % / 26 % (issue #161).** Short `0302` frames are no longer read as battery level.
- **Oclean X Pro Digital (OCLEANY3PB) time calibration (issue #155).** This model ignores the usual date/time calibration, so its records carried year 0 and were all rejected. It now additionally receives the timestamp-based calibration (`020E`) used by related models. Unconfirmed on real hardware yet – please report back if your Y3PB still imports no sessions.
- **Home Assistant deprecations (issues #170, #171).** Statistics metadata now carries `unit_class`, and the device registry lookup uses the per-config-entry API (with fallback for older cores).

### Improvements

- CI runs the test suite on Python 3.12, 3.13 and 3.14.
- Dependency updates: ruff ≥ 0.17.6, mypy ≥ 2.4.1, pytest ≥ 9.2.0, pytest-asyncio ≥ 1.5.0.

---

## [v1.4.0] – 2026-09-19

### New Features

- **Signal strength sensor.** Every device gains a diagnostic **Signal strength** sensor reporting the advertisement RSSI in dBm, read live from Home Assistant's Bluetooth registry rather than from a BLE poll. It therefore stays meaningful between polls and while the brush is asleep, and works with both a local adapter and an ESPHome proxy. A `by_scanner` attribute lists the RSSI seen by each proxy, which is useful when deciding where to place one. Thanks to @PPP01.
- **Three more model IDs recognised:** `OCLEANY3X` (Oclean X Pro Elite, issue #110), `OCLEANV20` (Oclean X Ultra 20, issue #134) and `OCLEANY2` (Oclean SE, issue #141). These already polled via the Type-1 fallback; mapping them explicitly removes the "unrecognised model" warning and enables the brush-scheme select. For `OCLEANY2` the mapping is APK-confirmed (handler `C3391z0` uses exactly the Type-1 characteristics). Note that an `OCLEANY2` with firmware older than 1.0.0.4 would need a different command (`0306` instead of `0307`) and is not supported — no such device has been reported.

### Fixes

- **Duration now reports the time you actually brushed (issues #111, #137).** The sensor previously showed the *scheduled programme length*, so aborting a 3:00 programme after 31 seconds still displayed 3:00 — and Duration Rating consequently claimed 100 % for a 31-second brush. Session records carry two duration fields; the integration now reads the real one. The scheduled length is kept as a `scheduled_duration_s` attribute on the sensor, so a dashboard can render "0:31 of 3:00". Affects the Oclean X, X Pro, X Pro Elite and X Pro Elite D families. Thanks to @PPP01 and @dsidoren-byte for the device captures that pinned this down.
- **Statistics import will keep working on Home Assistant 2026.11 (issue #124).** The integration passed the deprecated `has_mean` flag when importing long-term statistics, which HA removes in 2026.11 — the whole session statistics import would have stopped there. It now passes `mean_type`, falling back to the old flag on older cores.
- **No more blocking file I/O on the event loop (issue #124).** With debug logging enabled, writing `oclean_ble.log` happened inline on HA's event loop, and on log rotation also a close/open pair, which HA reported as a blocking call. All file writes now happen on a dedicated listener thread.
- **Config entry no longer aborts when the brush is asleep (issue #116).** A spurious `CancelledError` leaked by the ESPHome BLE proxy on a connect timeout aborted setup with "config entry cancelled" instead of retrying. Genuine cancellation (HA shutdown, entry reload) still propagates. Thanks to @PPP01.
- **Home Assistant no longer stalls at startup (issue #117).** The first poll was awaited during setup, blocking for up to a minute per sleeping brush and triggering HA's "still starting" warning. It now runs in the background; entities appear immediately and populate once the poll succeeds. Thanks to @PPP01.
- **Update Now and the `oclean_ble.poll` service always poll.** Both were silently suppressed by the poll-window and post-brush cooldown gates, making on-demand troubleshooting impossible. Scheduled polls keep honouring those gates. Thanks to @PPP01.
- **Button, switch, number and select actions can no longer hang (issue #121).** Write actions had no total timeout and no handling for the proxy-leaked cancellation, so pressing "Sync Time" on a sleeping brush could stall indefinitely or fail with a raw "Task cancelled". They now have a 45-second ceiling, a clean retryable error, a guaranteed disconnect, and are serialised so two entity actions cannot race for the brush's single GATT slot. Thanks to @PPP01.
- **Parser no longer crashes on malformed JSON notifications.** A device or proxy sending valid JSON with a non-numeric value (e.g. `{"score": "err"}`) raised out of the notification handler and aborted the poll. Such fields are now skipped and the remaining valid fields are kept. Thanks to @PPP01.

### Changed

- **The `oclean_ble.log` file is now opt-in.** Previously the integration always wrote `<config>/oclean_ble.log`, which collected brushing session times, scores and the device MAC into the config directory — and therefore into every Home Assistant backup — even for users who never asked for diagnostics. The file handler is now attached only while debug logging is enabled for the integration (⋮ → **Enable debug logging**, or a `logger:` entry in `configuration.yaml` followed by a reload). With debug disabled, no file is created; warnings and errors still appear in the main HA log as before. See "Debug Logging" in the README.

  **If you are reporting an issue and are asked for a log:** enable debug logging, reload the Oclean integration, reproduce the problem (e.g. brush), then attach `oclean_ble.log`.

### Improvements

- CI now verifies formatting (`ruff format --check`), not just linting, so formatting drift can no longer reach `main` unnoticed.
- Dependency updates: ruff ≥ 0.16.7, mypy ≥ 2.3.1, pytest ≥ 9.1.1, `actions/checkout` v7, `actions/setup-python` v7.

---

## [v1.3.7] – 2026-06-17

### Fixes

- **Stable session values on devices with a long session backlog (issue #109 follow-up).** Some devices (e.g. Oclean X Pro with many stored sessions) send a large multi-record `*B#` burst that does not always arrive completely. This could make two consecutive reads of an *unchanged* brush show different values (e.g. a wrong score like 24, or zones flipping to 0), because a misaligned trailing record with the same timestamp overwrote the correctly-parsed one, and a poll that only retrieved older sessions could regress the displayed "last brush":
  - A later record with the **same timestamp** can no longer overwrite the first, correctly-parsed record (strict newer-than check).
  - The displayed last session is now **monotonic** — a poll that only retrieves older sessions never downgrades it to an earlier timestamp.

  Note: this makes the displayed values stable and correct. If a device's burst is truncated by a slow BLE link (e.g. a distant ESPHome proxy), the very newest sessions may still take additional polls to appear — that part depends on BLE throughput, not the integration.

---

## [v1.3.6] – 2026-06-17

### Changed

- **Tidied up the diagnostic block.** Three raw fields whose values have no confirmed user-facing meaning are now **disabled by default** (still available — enable them manually under the device's entities if you want the raw data): **Gesture** (`gesture_code`, a 0-3 value with no mapping found in the app), **Power Distribution** (`power_array`, per-zone 0-3, meaning unconfirmed) and **Pressure Detail** (`pressure_ratio`, the raw 5-bucket distribution — superseded by the new "Pressure Level" sensor). Existing installs keep whatever state these entities already had; this only affects how they appear on new setups.
- **Coverage is now a primary sensor** (no longer under "Diagnostic"), since it is a user-facing brushing-quality metric alongside the score.

---

## [v1.3.5] – 2026-06-16

### New

- **New "Pressure Level" sensor** (`last_brush_pressure_code`). Replicates the official app's internal pressure code (APK routine `a.b.m14b`) computed from the per-session pressure distribution: a single value `0 / 50 / 60 / 70 / 80 / 90` summarising the dominant brushing-pressure bucket — higher means more of the session was at higher pressure, `0` means predominantly light. Exposed as a diagnostic sensor. (The exact label the app shows for this code is not present in the APK; the derivation itself is reproduced faithfully.)

---

## [v1.3.4] – 2026-06-16

### New

- **Unrecognised models now poll out of the box.** A device that reports a model ID we don't explicitly map now falls back to the **TYPE1** protocol (the stack used by every modern Oclean brush) instead of the discovery-only `UNKNOWN` profile, so battery, last-brush time and usually the full session details work immediately. A warning still logs the unknown model ID asking you to report it. Model-specific *write* features (the brush-scheme select) remain disabled for unmapped models, since those need the device's actual scheme list.
- **Per-model coverage threshold for OCLEANY3PD.** The coverage classifier uses the device-specific threshold confirmed from the APK (`cc.a`/`EnumC1322a` → `C1793b.m3804z`): **OCLEANY3PD** uses 10, all other TYPE1 models use the default 9.

### Notes

- Analysed three further record fields and intentionally left them as-is: `pressureCode` (a derived `50–90` value computed by a complex APK routine over a different byte range, with no user-facing label and no gain over the raw `pressureRatio` we already expose), and `gestureCode` / `powerArray` (extracted as raw research fields, but their `0–3` value meanings are not determinable from the app). See `CLAUDE.md` for details.

---

## [v1.3.3] – 2026-06-16

### Changes

- **Tooth-area coverage now follows the official app's on-device formula.** Previously a zone counted as "covered" when its raw per-zone value exceeded a fixed threshold (7) — a homegrown heuristic. APK analysis (`C1793b.m3803y`/`m3804z`) plus smali tracing of the caller (`MineReportActivity` passes `BrushRecordEntity.getTimeLong()`) confirmed the app instead **normalizes** each zone by the sum of all zones and scales by the session duration: `norm = raw / sum * duration`, with a zone counting as covered when `norm >= 9` (the default-device threshold). Coverage is now computed this way, so it is scale-invariant and adjusts correctly to the session length (e.g. shorter brush programs). The per-zone raw values exposed as sensors are unchanged.
- **Honest documentation of coverage limits.** The coverage % the official app *displays* is a separate `clean` field computed in the Oclean cloud (`BrushRecordResult.getClean()`); it is not present in the BLE record and cannot be reproduced exactly offline. Our value reproduces the on-device diagram classification — the closest faithful local equivalent. The earlier ">7 s = brushed" note (v1.3.1) was incorrect and has been corrected. Device-specific thresholds (8 / 9 / 10) exist; we use the default 9 for all TYPE1 devices for now.

---

## [v1.3.2] – 2026-06-16

### Fixes

- **OCLEANY3 / OCLEANY3M reported wrong tooth-area values** – The X Pro / X parser (`parse_t1_c3385w0_record`) was reading the per-zone values from the **pressureRatio** bytes (11–15) instead of the `gestureArray` (bytes 23–30). A perfectly-scored session therefore looked unbalanced — one zone near 90, the rest 0 (#109). Tooth areas now come from the per-zone brushing-time bytes (23–30, > 7 s = covered) and a coverage % is exposed, identical to the OCLEANY3P path. This was the same root cause as the v1.3.0/v1.3.1 OCLEANY3P fix, in the second parser path that had been missed. The brushing **score** is unaffected — it is read directly from the device (record byte 33).

---

## [v1.3.1] – 2026-06-13

### Fixes

- **OCLEANY3P coverage % was always ~0** – Follow-up to v1.3.0. APK analysis (`BrushAreaType`, `DentalCastRegionView2`, `BrushRecordEntity.gestureArray = getTime12()`) confirmed that the per-zone bytes 23–30 are brushing **time in seconds**, not pressure. v1.3.0 compared them against the raw-pressure coverage threshold (100), so no zone ever counted as covered. Coverage now uses a 7-second time threshold (the official app's dental-cast bucket: > 7 s = brushed) — e.g. a real session with 5 of 8 zones over 7 s now reports 62 %. The per-zone tooth-area values (time) and zone order are unchanged and remain APK-confirmed.
- **Bogus `pressure` value removed for TYPE1 `*B#` sessions** – The same path reported the *average of the per-zone times* as `last_brush_pressure`, which is meaningless. It is no longer set from the time bytes; brushing pressure remains available via the Pressure Detail sensor (the 5-segment `pressureRatio`, bytes 11–15).

---

## [v1.3.0] – 2026-06-12

### Fixes

- **OCLEANY3P / OCLEANY3 tooth areas** – Per-zone tooth-area coverage is now extracted **inline** from the 42-byte `*B#` session record (bytes 23–30, the APK `gestureArray` field). The long-standing assumption that areas arrive via separate `021f` / `5100` / `2604` push notifications was disproven through issue #49 log analysis + APK `C3352g` review: `2604` never appears on OCLEANY3P, `021f` is a static constant, and `5100` is `0xFF`-filled. Areas populate only when the device has new, un-synced sessions (i.e. right after brushing, before opening the Oclean app). Confirmed against two real OCLEANY3P session records (#72, #105).
- **OCLEANY3S "Unknown" protocol lock** – A flaky GATT table (`handle=65534 Invalid handle`) could let the hardware/software Device Information characteristics read while the **model** characteristic failed, which locked the protocol profile to `Unknown` for 24 h even though OCLEANY3S is mapped to TYPE1. The DIS is now re-read every poll until a valid model ID is obtained, and the 24 h refresh timer only advances once the model has actually been read (#102).

### Maintenance

- Dev-dependency bumps via Dependabot: pytest ≥9.0.3, pytest-asyncio ≥1.4.0, pytest-cov ≥7.1.0, voluptuous ≥0.16.0, mypy ≥2.1.0, ruff ≥0.15.16. Test suite at 787 tests.

---

## [v1.2.3] – 2026-04-26

### New Device Support

- **OCLEANY3PB** (Oclean X Pro Digital) mapped to the TYPE1 protocol — BLE logs confirm the same stack as OCLEANY3P (#89).
- **OCLEANA1e / OCLEANA1f** mapped to TYPE1 (APK `C3352g` mode=3): same GATT setup as TYPE1, brush-head reset via `0313`.

### Fixes

- **OCLEANV1a** (Oclean X Ultra) – Retry the receive-brush probe after an inline-only session, and extract partial brush areas from the `*B#` record; corrected the brush-scheme command constant (#90).
- **Fallback probe** – Clear `session_received` before the fallback probe and fix a sleep-indentation bug that could shorten the notification wait.

---

## [v1.2.2] – 2026-03-28

### Fixes

- **OCLEANA1 battery fallback** – Extract battery level from 0302 device-settings byte 0 as a reliable fallback source. This fixes the battery freeze on Oclean Air 1 devices where 0x2A19 notifications and 0303 byte 3 may not arrive due to the ESPHome proxy GATT cache issue (#7).

---

## [v1.2.1] – 2026-03-28

### Fixes

- **BLE subscription hardened** – Proactively clear all CCCD descriptors before subscribing; disconnect+reconnect retry when all subscriptions fail persistently ("Notify acquired"); improved warning message with actionable user steps (#78).
- **`is_brushing` binary sensor removed** – The sensor parsed 0303 byte 0 bit 0 correctly but was unreliable in practice: the toothbrush does not push BLE data during brushing and the 300 s polling interval cannot catch the ~2–3 min window (#6).
- **gestureCode/gestureArray byte offsets corrected** – All three 42-byte record parsers (m18f format) now extract gestureCode as a 2-bit value from byte 30 (was byte 14/19) and gestureArray from bytes 23–30 (was 18–30), matching APK `AbstractC0002b` analysis (#72).
- **OCLEANA1 LEGACY protocol expanded** – Added `0202` (device info), `0302` (brush-head counter), and `0307 via fbb89` (session data) to the LEGACY query commands. APK confirms OCLEANA1 uses the same session path as TYPE1 (#7).

### Docs

- **README** – Removed Binary Sensors section, added Oclean X Ultra (OCLEANV1a) to compatibility table, changed "Not Yet Implemented" to "Not Planned" with explanation for active-brushing detection.

---

## [v1.2.0] – 2026-03-28

### New Features

- **Coverage sensor** (0–100 %) — percentage of zones adequately cleaned per session. Calculation is device-type-aware:
  - **TYPE1** (Oclean X family): calculated from `pressureRatio` — 5 zone groups with time share > 0 ÷ 5 × 100 %. Verified via Oclean Cloud API: `pressureDistribution` is always empty for OCLEANY3M.
  - **TYPE0 / enrichment** (2604/021f): zones with raw pressure > 100 ÷ 8 × 100 % (matches official Oclean app threshold from `C2928q.java`).
- **Duration Rating sensor** (0–100 %) — how well the recommended 240 s brushing duration was met. Formula from APK: `min(100, duration / 240 × 100)`.
- **Pressure Detail sensor** — average of the 5-segment pressure ratio from 42-byte session records. Per-segment values available as entity attributes (`segment_1` … `segment_5`).
- **Power Distribution sensor** — number of zones with power > 0 from per-zone power levels (0–3 scale). Per-zone values and `gesture_array` available as attributes.
- **Gesture sensor** — raw brushing technique indicator (byte 14 of 42-byte session records).
- **Remind Switch** (CMD 0239) — toggle the brushing reminder on/off.
- **Running Switch** (CMD 0240) — toggle the auto power-off timer on/off.
- **Cloud API session viewer** (`tools/oclean_api_test.py`) — fetch session data from the Oclean Cloud API to compare with BLE raw values. Helps reverse-engineer coverage and pressure calculations across device models.

### Fixes

- **TYPE1 coverage from pressureRatio** — bytes 11-15 of the 0307 m18f record are time-distribution percentages across 5 zone groups (sum ≈ 100), NOT per-tooth area pressures. The previous mapping to 8 tooth areas was incorrect for OCLEANY3M.
- **Polling fallback** — added fallback when BLE notification subscriptions fail (#78).
- **Enrichment wait** — fixed enrichment wait for inline sessions and OCLEANA1 battery read.

---

## [v1.1.3] – 2026-03-26

### Bug Fixes

- **OCLEANA1 live battery** – Enabled live battery readings via no-CCCD subscribe fallback for fbb86 on Oclean Air 1 devices (#85).

---

## [v1.1.2] – 2026-03-25

### New Features

- **Oclean X Ultra support** – Added `OCLEANV1a` (Oclean X Ultra) to the TYPE1 protocol map.

### Bug Fixes

- **BLE connection reliability** – Hardened connection handling to reduce disconnects and retry failures (#83).
- **READ fallback for RECEIVE_BRUSH_UUID** – Fixed fallback when BlueZ "Notify acquired" persists on fbb90, preventing session data from being read.
- **Firmware checker tool** – Corrected Oclean API field names and success code in `oclean_firmware_check.py`.

---

## [v1.1.1] – 2026-03-23

### New Features

- **Oclean Z1 support** – Added support for the Oclean Z1 (`OCLEANY5`). Uses a new `TYPE_Z1` protocol profile with hybrid command routing: 0303 / 0202 / 0302 via `fbb85`, 0307 via `fbb89`. Notify on `fbb86` + `fbb90`. Time calibration uses the TYPE1 format (closes #69).
- **Brush Scheme select** – New select entity to change the active brushing programme directly from HA. Supported on all TYPE1 devices (Oclean X family) and TYPE_Z1 (Oclean Z1). Model-specific scheme lists are used automatically.
- **Last Poll sensor** – New diagnostic timestamp sensor showing when the device was last successfully polled over BLE.

### Improvements

- **Sensor renames** – All sensor names have been shortened for a cleaner dashboard display:

  | Before | After |
  |---|---|
  | Last Brush Score | Score |
  | Last Brush Duration | Duration |
  | Last Brush Pressure | Pressure |
  | Last Brush Time | Last Session |
  | Brush Head Usage | Head Sessions |
  | Brush Head Days | Head Age |
  | Brush Mode | Mode |
  | Hardware Revision | HW Revision |
  | Firmware Version | Firmware |
  | Last Brush Areas | Cleaned Zones |
  | Last Brush Scheme Type | Last Scheme |
  | Tooth Area X | Zone X |

- **Diagnostic block** – The following entities were moved to the diagnostic section to keep the main sensor block focused on brushing data: Pressure, Head Age, Mode, all Zone sensors (8×), Brushing binary sensor, Area Reminder switch, Brush Head Lifetime number.
- **Research sensors removed** – Gesture Code, Gesture Array, and Power Array are no longer exposed as HA entities. Their raw values are still logged at DEBUG level (prefix `research:`) for protocol analysis.
- **"Notify acquired" retry** – When BlueZ reports a stale CCCD subscription from a previous dropped connection, the integration now releases it via `stop_notify` and retries automatically instead of logging a warning (closes #49).
- **Button renamed** – "Poll Now" renamed to "Update Now" for clarity.

### Bug Fixes

- **Wrong area bytes on OCLEANY3P** – The C3352g and C3385w0 record parsers were incorrectly sharing byte-layout logic. Split into separate parsers; area pressure bytes are now read from the correct offsets for each device family.

---

## [v1.1.0] – 2026-03-21

### New Features

- **Poll Now button** – New button entity (`button.oclean_poll_now`) triggers an immediate BLE poll directly from the HA dashboard, without needing to use the `oclean_ble.poll` service action.
- **Software brush-head counter** – When the device does not expose a hardware session counter via the `0302` response (e.g. OCLEANY3M), the integration now maintains a software counter that increments by the number of new sessions on each poll. The hardware value always takes priority when available; both counters stay in sync. The counter is reset to 0 when "Reset Brush Head" is pressed.

### Improvements

- **Last Brush Duration** – Default display unit changed from seconds to minutes (e.g. `2.5 min` instead of `150 s`). The unit can still be overridden per entity in HA settings.
- **TYPE1 command routing** – All four query commands (0303 / 0202 / 0302 / 0307) for TYPE1 devices (Oclean X family) are now sent via `fbb89` (`SEND_BRUSH_CMD_UUID`) as required by the firmware. Previously 0303 / 0202 / 0302 were incorrectly sent to `fbb85`.
- **`write_char` field on DeviceProtocol** – Each protocol profile now declares the correct characteristic for one-off write commands (area reminder, brush-head lifetime, time calibration, reset). TYPE1 uses `fbb89`; all other profiles use `fbb85`.
- **Standalone writes on TYPE1** – Area Reminder, Brush Head Lifetime, Sync Time, and Reset Brush Head now subscribe to the device's notify characteristics before writing. This is required on TYPE1 devices where `fbb89` is only exposed after at least one notify subscription (e.g. `fbb90`) is active.
- **020F ACK logging** – "Reset Brush Head" subscribes to `fbb86` and `fbb90` before sending the reset command and logs any notification received within 2 seconds. This aids protocol research into whether the device returns an updated counter value.

### Bug Fixes

- **Area Reminder switch "Characteristic not found"** – Toggling the switch on TYPE1 devices (OCLEANY3M etc.) failed with `Characteristic fbb89 was not found`. Fixed by subscribing to notify chars before the write (see improvement above).
- **Sync Time button on TYPE1** – Same root cause as Area Reminder; the `020E`/`0201` calibration write now also uses the subscribe-first pattern.
- **ESPHome proxy – battery stuck** (closes #7): When the ESPHome BLE proxy has a stale GATT cache and `0x2A19` (Battery Service) is not found, the integration now immediately invalidates the DIS cache and triggers a full GATT re-discovery, then retries the battery notification subscription within the same poll. Previously the proxy would not rediscover `0x2A19` for up to 24 hours.

---

## [v1.0.10] – 2026-03-20

### Bug Fixes

- **Config flow 500 error on open** (closes #55): The setup wizard crashed with a `500 Internal Server Error` when opened via Settings → Integrations. Root cause: `voluptuous_serialize` cannot serialize custom validator functions. Replaced `_validate_poll_interval` with `selector.NumberSelector` (HA-idiomatic, serializable). The poll interval gap constraint (must be 0 or ≥ 60 s) is now validated inline, consistent with the options flow.

---

## [v1.0.9] – 2026-03-15

### Bug Fixes

- **OCLEANY3P – all sessions now imported** (closes #49): The `*B#` multi-packet reassembly was skipped for Oclean X Pro Elite devices because they encode `0x00` at record byte 0 (no year stored on device). Only the first session was imported; the remaining sessions were silently discarded. The coordinator now correctly enters reassembly for all devices and selects the right parser based on the year byte: `0x00` → year inferred from wall clock (`parse_y3p_stream_record`), any other value → year read from the record (`parse_t1_c3352g_record`).
- **Non-blocking startup**: The integration no longer raises `ConfigEntryNotReady` when the device is unreachable at HA startup. Coordinator and entities are registered immediately so the poll service and all entity entries always exist. Entities show as unavailable until the first successful poll.
- **Battery notifications** (closes #7): Subscribe to characteristic `0x2A19` before reading to ensure notifications are received.
- **Options flow**: Reject poll interval values between 1 and 59 seconds (must be 0 for manual or ≥ 60 s).
- **Setup wizard**: Allow poll interval 0 (manual / no auto-polling) in the config flow (closes #51).
- **Stability**: Added timeout to `start_notify()` to prevent a BlueZ hang on stale subscriptions.

### Internal

- Log active config on entry load; clarify `poll_interval=0` wording in UI.

---

## [v1.0.8] – 2026-03-11

### New Features

- **Oclean X Pro full session data** – Reclassified OCLEANY3 from Type-0 to Type-1 protocol; sessions are now fetched via `0307` and multi-packet `*B#` reassembly instead of the non-working `0308` path. Score, duration, and tooth area pressures are now available.
- **`*B#` multi-packet BLE reassembly** – The coordinator now correctly reassembles multi-packet session streams (used by OCLEANY3 / OCLEANY3P) into complete 42-byte records before parsing.
- **OCLEANY3MH score parsing** – The dynamic-prefix `XX03` notification format (score at byte 0, confirmed from empirical logs) is now parsed. Score, duration, pNum and timestamp are extracted and stored.
- **Per-coordinator log prefix** – Every log line is now prefixed with `[MODEL/XX]` (e.g. `[OCLEANY3M/A4]`) to make multi-device log files easier to filter.

### Bug Fixes

- Fixed sessions sensor showing score/areas of the *oldest* retrieved session instead of the newest when multiple sessions were returned in one poll (e.g. paginated `*B#` records).
- Fixed DIS (Device Information Service) cached values being lost when a BLE read fails mid-session; the coordinator now falls back to the previously cached model/firmware values instead of resetting to `UNKNOWN`.

## [v1.0.7] – 2026-03-09

### New Features

- **Oclean X Pro 20 (OCLEANX20) support** – Added protocol mapping and parser for the extended-offset inline `0307` format used by OCLEANX20 devices (issue #37).
- **Manual poll action** – Added `oclean_ble.poll` service action to trigger an immediate BLE poll without waiting for the next scheduled interval (issue #39).
- **Sync Time button** – New button entity to manually calibrate the device clock (020E command) on demand (issue #43).
- **Spanish translation** – Added `es.json` locale.

### Bug Fixes

- Fixed initial poll being skipped when poll windows were configured but no cached data existed yet (issue #34).
- Fixed brush-head counter sensor not updating immediately after pressing "Reset Brush Head" (issues #40/#41).

### Internal

- Named BLE timing constants replace magic numbers throughout the coordinator.
- Coordinator `_setup_and_read` split into focused helper methods for readability.
- `DATA_*` and `Callable` constants used consistently; string literals removed.
- Dependabot added for pip and GitHub Actions dependency updates.

---

## [v1.0.6] – 2026-03-09

### Bug Fixes

- Fixed initial poll being skipped when poll windows were configured and no cached data existed (issue #36).
- State is now persisted after every successful poll (not only when new sessions are found).

---

## [v1.0.5] – 2026-03-09

### New Features

- **Oclean X Pro Elite (OCLEANY3P) session data** – `021f` (tooth areas) and `5100` (session metadata) notifications are now parsed and stored (issue #3).
- **Paginated 0307 score + areas** – Full 42-byte `m18f` records from paginated `0307` responses now yield score and tooth area pressures (issue #29).
- **Enrichment wait** – A short wait after session notifications allows `0000`/`2604` score/area pushes to arrive before the poll completes (issue #31).
- **Extended protocol map** – All known Oclean model IDs from the APK are now mapped to the correct protocol (issue #25).

### Bug Fixes

- Fixed spurious "could not parse" log entries for short `0308` status ACK packets (issue #26).
- Fixed a race condition in the file log handler attachment (issue #24).

---

## [v1.0.4] – 2026-03-07

### New Features

- **DeviceProtocol profiles** – Introduced per-device-family protocol objects (`TYPE0`, `TYPE1`, `LEGACY`, `UNKNOWN`) replacing hard-coded characteristic lists (issue #15).
- **Oclean Air 1 (OCLEANA1) support** – Added READ fallback for devices that lack a CCCD on the notify characteristic and therefore cannot subscribe to BLE notifications (issue #7/#16).
- **021f/5100 research logging** – Verbose per-byte logging for OCLEANY3P push notifications to enable format analysis (issue #3/#17).

### Bug Fixes

- Fixed Last Brush Score sensor remaining `unavailable` after an HA restart even when a valid score had been seen before (issue #19).
- Statistics module extracted to `statistics.py` to avoid circular imports.

---

## [v1.0.3] – 2026-03-06

### New Features

- **Brand images** – Integration logo and icon are now served via the HA 2026.3 brands proxy API (issue #14).

### Bug Fixes

- Fixed `datetime` unbound error when session timestamp parsing failed during pagination (issue #8).
- Fixed `CancelledError` propagating out of the pagination loop and aborting the entire poll (issue #9).
- Fixed silent `return` missing for `0307` year_byte=0 case on OCLEANY3P (issue #3).

---

## [v1.0.2] – 2026-02-24

### New Features

- **Tooth area sensors** – Each of the 8 tooth zones (e.g. *Left Upper Outside*, *Right Lower Inside*) now has its own sensor entity, populated from `2604` area notifications on Type-1 devices (Oclean X series).
- **Per-zone long-term statistics** – Area pressure values are imported as individual HA long-term statistics so zone history appears correctly in the Energy/Statistics dashboard.
- **Last Brush Scheme sensor** – The active brushing scheme (pNum) is now extracted from `0307` responses and mapped to a human-readable scheme name.
- **Duration from `0307`** – Session duration is now parsed directly from bytes 12–13 of the `0307` payload, replacing the previous formula estimate.
- **Type-1 enrichment notifications** – Score (`0000`), per-area data (`2604`), and session metadata (`5a00`) are now parsed and merged into the session snapshot for Oclean X devices.
- **Unavailable sensors** – Sensors that are structurally unavailable for a given device (e.g. area sensors on Oclean X Pro vs. Oclean X) are now explicitly marked as `unavailable` rather than showing stale data.
- **`0x5400` notification capture** – A newly observed firmware push (`0x5400`, absent from the APK) is now logged byte-by-byte to support ongoing protocol analysis.

### Bug Fixes

- Fixed score reporting on Type-1 devices: the device-computed score from `0000` notifications now correctly overwrites the previous formula-based estimate.
- Fixed enrichment notifications (`0000` / `2604`) not being merged into the session snapshot when they arrived after the `0307` response in the same poll cycle.
- Removed incorrect claim that `0307` byte 13 encodes session duration (it does not).

### Removed

- `last_brush_clean` sensor removed – it was redundant with the individual zone pressure sensors.

### Internal

- Shared parser helpers (`_device_datetime`, `_build_area_stats`, `_build_utc_timestamp`) extracted to reduce duplication.
- GitHub Actions workflows added: Hassfest, HACS validation, and pytest CI.
