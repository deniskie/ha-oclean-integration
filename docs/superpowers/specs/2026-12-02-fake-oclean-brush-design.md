# Fake Oclean Brush – stateful protocol emulator for the test suite

Date: 2026-12-02 · Status: approved

## Intent

The coordinator tests replace `BleakClient` with mocks that ignore every write. A command
that changes device state can therefore never break a test. That is how the `0202` bug
(issue #155, fixed in v1.5.1) shipped: `0202` is the APK's `clearRunningDate()` and wiped
the stored sessions right before `0307` read them, and none of the 172 coordinator tests
could notice.

Goal: a **fake brush** that behaves like the real device at the BLE-protocol level. It keeps
state (clock, battery, stored sessions, settings), reacts to each written command the way the
APK and the real logs say the firmware does, and pushes notifications back. Tests run the
**real** coordinator poll (`_poll_device`) against it and assert on the outcome *and* on the
device state afterwards ("sessions are still on the brush after a poll").

## Goals

- Run the unmodified coordinator poll end-to-end against a stateful fake, in pytest/CI, no hardware.
- One **profile per model** (model ID, DIS strings, characteristics, quirks), so model-specific
  behaviour is tested per model.
- Catch state bugs: sessions deleted, clock not set, commands sent to the wrong characteristic,
  commands that the real device would ignore.
- The session encoder is checked byte-exactly against real `*B#` records from `logs/`.
- Regression tests for #155 (`0202` clears), #154 (short 24-byte records), #173 (fbb85 vs fbb89 routing).

## Non-goals

- No real radio (no ESP32/BlueZ peripheral). Variant B was explicitly rejected.
- No firmware emulation (no OTA image is obtainable for the Y3M; see the session notes).
- No simulation of BLE link-layer problems beyond what `bleak` exposes to the coordinator
  (connect errors, `start_notify` errors, missing characteristics) – those stay as now.
- No replacement of `tests/simulator.py`; existing tests keep using it.

## Anti-goals (would make it a failure even if it "works")

- The fake mirrors our parser's assumptions instead of the device. Every behaviour must cite its
  source (APK class/line or log file); a behaviour without a source is marked `assumed` in the profile.
- Profiles invented for models without data presented as verified.
- Tests that pass because the fake is lenient (e.g. it answers on a characteristic the real brush
  would not).

## Evidence base (what the fake may claim)

| Model | Sessions (`*B#` with data) | `0303` | `0302` | Profile status |
|---|---|---|---|---|
| OCLEANY3 / OCLEANY3P | 130+ streams | 130+ | – | verified |
| OCLEANY3MH | 4 | 3 | – | verified (thin) |
| OCLEANY3M | 3 (+16 in `ble_oclean.log`) | – | – | verified (thin) |
| OCLEANX20 | only `count=0` | 7 | – | partial |
| OCLEANY3PB | only `count=0` | – | 3 frames (issue #155 comments) | partial |
| OCLEANA1 | none (battery only) | – | – | assumed (APK only) |
| OCLEANY5 (Z1) | scanner log only | – | – | assumed (APK only) |

`0302` is missing because the brush never answered it before v1.5.0. A fresh v1.5.1 debug log
from the maintainer's own OCLEANY3M would add it.

Observed device behaviour the fake must reproduce:

- Notifications are ≤ 20 bytes. A `0307` reply is a header packet
  `03 07 2a 42 23 <count:2 BE> <first 13 record bytes>` followed by unprefixed 20-byte
  continuation packets (`logs/20260316_#49_McGiverGim_oclean_ble.log`, line 33 ff.).
- With no records the header is `03072a4223 0000` followed by leftover buffer bytes that the
  app ignores (issue #155).
- **Reading does not clear records.** Y3P `count=14` at 07:52 and again at 07:54, then 15, 17 over
  days; Y3M `count=1` in two consecutive polls. Records are only cleared by `0202`
  (`clearRunningDate`, APK 4.0.8 `g.d.s0()`). How the app reduces the count after its own sync is
  unknown (it is not `0202` on a normal connect, `OcleanDataService:2095` passes `false`).
- Records are 42 bytes, or 24 bytes (17 data + 7×`0xFF`) for sessions without gesture/score (#154).
- Y3PB ignores `0201` time calibration and accepts `020E` + 4-byte BE timestamp (#155): its
  records carried year 0 / month 0 until `020E`.
- `fbb89` is write-only (subscribing fails with "Operation is not supported"); `0307` must be
  written there, `0303`/`030201` and standalone writes go to `fbb85` (#173).
- OCLEANA1: `fbb86` has no CCCD; the coordinator falls back to `read_gatt_char`.

## Approaches considered

1. **Pure replay** – per model a recorded byte sequence returned verbatim. Exact bytes, but no
   state: `0202` deletes nothing, so it would not have caught #155. Rejected.
2. **State + encoder (chosen)** – the fake holds device state, encodes `*B#` records itself and
   reacts per command as the APK/logs describe. Static frames (`0303`, DIS, constants such as
   `021f…`) come from the logs per profile. The encoder is pinned by byte-exact golden tests against
   real records. Chosen by the maintainer.
3. **Both, separately** – replay for parser tests, state machine for coordinator tests. Duplicate
   upkeep; the existing `tests/simulator.py` + `test_generated_real_data.py` already cover the
   replay side.

## Design

### Placement

New package `tests/fake_brush/`:

- `device.py` – `FakeOcleanBrush`: state + command dispatch + notification emission.
- `client.py` – `FakeBleakClient`: the object the coordinator talks to; implements exactly the
  surface the coordinator uses (`write_gatt_char`, `read_gatt_char`, `start_notify`, `stop_notify`,
  `write_gatt_descriptor`, `disconnect`, `is_connected`, `services.get_characteristic`). Methods are
  `AsyncMock(wraps=...)` so tests can still assert calls.
- `records.py` – encoder: `Session` dataclass → 42- or 24-byte record → 20-byte packets.
- `profiles.py` – `DeviceProfile` per model (data only).
- `fixtures/` – real frames extracted from `logs/` (hex, with source file + line in a comment).
- `conftest.py` additions: a `fake_brush(model)` fixture that patches `establish_connection` (and
  the HA bluetooth lookups, as `TestPollDeviceSuccess` does) to return the fake client.

### State

`clock` with three states (call made during review, see below), `battery`, `sessions: list[Session]`,
`settings` (brush-head counters, area remind, scheme pNum, …), `subscriptions: set[uuid]`,
`command_log: list[(uuid, bytes)]`, `connected`.

### Command handling (per profile, defaults from APK 4.0.8 TYPE1)

| Write | Characteristic | Effect | Reply |
|---|---|---|---|
| `0201` + 8-byte datetime | fbb85 | set clock (unless profile `ignores_0201`) | `0201 OK` ack |
| `020E` + 4-byte BE ts | fbb85 | set clock if profile `accepts_020e`, else ignored | ack or nothing |
| `0303` | fbb85 | – | `0303` state frame (from profile/log) with current battery |
| `030201` | fbb85 | – | `0302` settings frame (profile template, counters from state) |
| `0307` | **fbb89** | – | `*B#` header + packets for all stored sessions, on fbb90 |
| `0202` | fbb85 | **clear sessions** | `0202 4f4b` |
| standalone writes (`0206`, `0209`, `0217`, `0213`, …) | fbb85 | update settings | ack |
| anything on the wrong characteristic | – | **ignored, recorded as `misrouted`** | none |
| unknown command | – | ignored, recorded as `unknown` | none |

Reply characteristic (APK 4.0.8 `g/e.java:531`/`680`, `g/g.java` `v()`): every `02xx`/`03xx`
reply (`0201`, `0202`, `0302`, `0303`, …) arrives on **fbb86** (`OCLEAN_READ_INFO_UUID`); the
`*B#` stream arrives on **fbb90** (`OCLEAN_RECEIVE_BRUSH_UUID`). Battery on `0x2A19`.
Replies are delivered only on characteristics the coordinator has subscribed to (or exposed via
`read_gatt_char` for profiles without CCCD), asynchronously via `loop.call_soon`, so
`asyncio.Event` waits in the coordinator behave as on hardware.

### Session API for tests

`brush.brush(duration=120, score=88, areas=(…8…), pnum=…, short=False)` appends a session stamped
with the current device clock. `brush.sessions` exposes what is still stored after a poll.

### Profiles

Each `DeviceProfile` has: `model_id`, DIS strings (model, hw, sw), notify-capable characteristics,
write routing, `ignores_0201`, `accepts_020e`, record parser family (C3385w0 / C3352g / Y3P stream),
static frames, and a `status` (`verified` / `partial` / `assumed`) plus source references.
Initial set: OCLEANY3M, OCLEANY3, OCLEANY3P, OCLEANY3MH, OCLEANY3PB, OCLEANX20, OCLEANA1, OCLEANY5.

### Tests to add

1. **Golden encoder tests**: for ≥3 real records per verified model, `records.encode(Session(...))`
   equals the logged bytes, and the packetization equals the logged notification sequence.
2. **Poll does not destroy data** (all profiles): after `_poll_device`, `brush.sessions` is unchanged
   and no `0202` is in `command_log`.
3. **#155 Y3PB**: with `ignores_0201` + `accepts_020e`, sessions brushed after one poll import with
   the correct date.
4. **#154**: mixed 42/24-byte records import in order.
5. **Routing (#173)**: `command_log` has no `misrouted` entries for any profile.
6. **Import idempotence**: two consecutive polls import each session once (state persists in the fake,
   coordinator storage persists between polls).
7. **A1 read fallback**: without CCCD the session/battery path still works.
8. A sanity test that reverting the v1.5.1 fix (re-adding `0202` to `TYPE1.query_commands`) makes
   test 2 fail – run once manually, documented in the PR, not kept as a test.

## Decisions made during the builder review (author's calls, correct if wrong)

1. **Clock has three states**, because the best-documented Y3/Y3P records start with year byte
   `0x00` but a valid month/day (`00 08 1b …`), and `parse_y3p_stream_record` exists for exactly that:
   - `never_set`: month/day 0 → records `00 00 …` (Y3PB in #155, Y3P `comment10/11` logs).
   - `no_year`: RTC runs, year not stored → records `00 MM DD …` (Y3/Y3P before an app sync).
   - `full`: records `YY MM DD …` with `YY = year-2000` (after an app sync; `issue72`, `ble_oclean.log`).
   Each profile states its start state and which writes move it: `0201` → `full` on all TYPE1
   profiles except Y3PB (verified for Y3MH in #155, `assumed` for the others); `020E` → `full`
   only on Y3PB (verified), ignored elsewhere (`assumed`). Because `no_year` is the observed
   default for Y3/Y3P, their profiles start in `no_year`, so a fresh-start test does not lose
   sessions to a guessed clock.
2. **Starting state of tests**: the default fixture pre-seeds the coordinator with the model ID
   (as after the first DIS read), so the model's real protocol profile is exercised. One extra
   test per profile starts fresh (`UNKNOWN` profile on poll 1). For that test only "no session
   destroyed" and "model detected, poll 2 uses the right profile" are asserted. Writes the fake
   cannot attribute (`0308`, `0309`, subscribe to `6c290d2e`/fbb89) are logged as `unknown`, not
   `misrouted`; the routing test (5) runs on the model-known polls only.
3. **OCLEANA1 test 7 covers battery and `0303` state only**, no sessions: there is no A1 session
   capture, and multi-packet `*B#` over three `read_gatt_char` calls would need invented read
   semantics (anti-goal). The A1 profile stays `assumed`.
4. **Unknown record bytes**: the encoder takes the full 42-byte record as a base (`raw` bytes from a
   fixture) and only overwrites the fields it models, so golden tests match byte for byte.

## Left to the builder

- Exact module split inside `tests/fake_brush/`, helper names, fixture names.
- How frames are extracted from `logs/` (one-off script is fine; commit only the extracted hex).
- Whether `FakeBleakClient` subclasses `AsyncMock` or wraps one.
- Coverage threshold impact (keep the existing 81 % minimum green).
