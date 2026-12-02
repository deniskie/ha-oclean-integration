# Fake Oclean Brush Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A stateful fake Oclean brush under `tests/fake_brush/` that the real `OcleanCoordinator._poll_device()` talks to, so tests can assert both what HA imports and what is left on the brush.

**Architecture:** Pure data (`profiles.py`) + pure encoding (`records.py`) + a state machine that maps one write to replies (`device.py`) + a `BleakClient` stand-in that delivers those replies as async notifications (`client.py`) + a poll runner fixture (`harness.py`). Scenario tests in `tests/test_fake_brush_scenarios.py`.

**Tech Stack:** Python 3.13, pytest + pytest-asyncio (`asyncio_mode = auto`), `unittest.mock`. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-02-fake-oclean-brush-design.md`

## Global Constraints

- Tests run without Home Assistant; `tests/conftest.py` stubs `homeassistant.*` and `bleak*` (use `bleak.BleakError` from the stub).
- Do not modify `custom_components/oclean_ble/` in this plan. Do not change `tests/simulator.py` or its users.
- Every behaviour in a profile or in the command table carries a source string (APK `file:line` or `logs/<file>:<line>`), or the literal `"assumed"`.
- Reply characteristic: every `02xx`/`03xx` reply on fbb86 (`READ_NOTIFY_CHAR_UUID`); `*B#` stream on fbb90 (`RECEIVE_BRUSH_UUID`); battery on `BATTERY_CHAR_UUID` (`0x2A19`). Source: APK 4.0.8 `g/e.java:531`, `g/e.java:680`.
- Notifications are at most 20 bytes.
- Reading (`0307`) never clears records; only `0202` does.
- Lint/format must pass: `.venv/bin/ruff check custom_components/ tests/` and `.venv/bin/ruff format --check custom_components/ tests/`. Coverage floor `--cov-fail-under=81` stays green.
- Run tests with `.venv/bin/pytest`.

## Review Focus

1. A reply addressed to a characteristic the coordinator has not subscribed to must be dropped, not buffered and replayed later (Task 4).
2. `0307` with zero stored records: header `03072a4223 0000` + 13 leftover bytes. The coordinator must import nothing (Task 5).
3. 17 stored records (714 bytes, 36 continuation packets) arrive in order and all import (Task 5).
4. Two consecutive polls import each session exactly once (Task 5).
5. A session brushed while the clock is `never_set` (month 0) must not be imported with a garbage date (Task 5).

---

### Task 1: Record encoder and packetizer with golden tests

**Files:**
- Create: `tests/fake_brush/__init__.py` (empty)
- Create: `tests/fake_brush/records.py`
- Create: `tests/fake_brush/fixtures.py` (real hex frames copied from `logs/`, each with a `# logs/<file>:<line>` comment)
- Test: `tests/test_fake_brush_records.py`

**Interfaces:**
- Produces:
  - `class ClockState(enum.Enum): NEVER_SET, NO_YEAR, FULL`
  - `@dataclass Session: when: datetime.datetime; duration: int; valid_duration: int | None = None; score: int | None = None; areas: tuple[int, ...] | None = None; pnum: int = 0; short: bool = False; base: bytes | None = None`
  - `encode_record(session: Session, clock: ClockState) -> bytes` – 42 bytes, or 24 bytes when `session.short`.
  - `packetize_0307(records: list[bytes], leftover: bytes = bytes(13)) -> list[bytes]` – header packet + continuation packets, each ≤ 20 bytes.
  - `fixtures.STREAMS: dict[str, list[bytes]]` – keys `"y3p_no_year_17"`, `"y3p_full_1"`, `"y3m_full_1"`, `"y3mh_full_1"`, `"y3m_empty"`.

Byte layout to encode (from `parser.py` docstrings of `parse_t1_c3385w0_record` / `parse_y3p_stream_record`):
byte 0 year (`year-2000`; `0x00` for `NO_YEAR` and `NEVER_SET`), 1 month (0 for `NEVER_SET`), 2 day (0 for `NEVER_SET`), 3 hour, 4 minute, 5 second, 6 pnum, 7-8 duration BE, 9-10 valid_duration BE (default = duration), 23-30 areas, 33 score (`0xFF` if None). Start from `session.base` if given, else `bytes(42)` with byte 33 = `0xFF`, and overwrite only these fields. Short record: first 17 bytes as above, then 7 × `0xFF` (issue #154).
Header packet: `03 07 2a 42 23` + count (2 bytes BE) + first 13 bytes of the concatenated records (or `leftover` when there are none). Remaining bytes are cut into 20-byte continuation packets.

Fixture sources:
- `y3p_no_year_17`: `logs/20260316_#49_McGiverGim_oclean_ble.log`, poll at `2026-03-15 23:53:41`, header line 33 and every following `notification raw:` line until 714 record bytes are collected.
- `y3p_full_1`: `logs/20260318_#49_McGiverGim_comment12_working_after_app_sync.log`, poll `2026-03-18 13:34:05`.
- `y3m_full_1`: `logs/oclean_ble.log`, poll `2026-03-21 23:29:42`.
- `y3mh_full_1`: `logs/20260311_#19_NicGray78_v2.log`, line 12 ff.
- `y3m_empty`: `logs/oclean_ble.log` line 18 (single header packet, count 0).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("key", ["y3p_no_year_17", "y3p_full_1", "y3m_full_1", "y3mh_full_1"])
def test_packetize_reproduces_logged_stream(key):
    packets = STREAMS[key]
    records = records_from_stream(packets)          # test helper: strip header, split by 42
    assert packetize_0307(records) == packets

@pytest.mark.parametrize("key", ["y3p_no_year_17", "y3p_full_1", "y3m_full_1"])
def test_encode_rebuilds_logged_record_from_fields(key):
    for raw in records_from_stream(STREAMS[key]):
        s = session_from_record(raw)                # test helper reading the offsets listed above
        clock = ClockState.NO_YEAR if raw[0] == 0 else ClockState.FULL
        assert encode_record(dataclasses.replace(s, base=raw), clock) == raw
        assert encode_record(s, clock)[:11] == raw[:11]
        assert encode_record(s, clock)[23:31] == raw[23:31]
        assert encode_record(s, clock)[33] == raw[33]

def test_empty_stream_header_matches_log():
    assert packetize_0307([], leftover=STREAMS["y3m_empty"][0][7:20]) == STREAMS["y3m_empty"]

def test_never_set_clock_zeroes_date():
    rec = encode_record(Session(datetime(2026, 12, 2, 7, 39, 12), duration=180), ClockState.NEVER_SET)
    assert rec[0:3] == b"\x00\x00\x00"

def test_short_record_is_24_bytes_with_ff_tail():
    rec = encode_record(Session(datetime(2026, 3, 1, 8, 0, 0), duration=120, short=True), ClockState.FULL)
    assert len(rec) == 24 and rec[17:] == b"\xff" * 7

def test_packets_never_exceed_20_bytes():
    recs = [encode_record(Session(datetime(2026, 3, 1, 8, i, 0), duration=120), ClockState.FULL) for i in range(17)]
    assert all(len(p) <= 20 for p in packetize_0307(recs))
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_fake_brush_records.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tests.fake_brush.records'`

- [ ] **Step 3: Extract the fixture hex from the logs into `fixtures.py`, implement `records.py`**

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/pytest tests/test_fake_brush_records.py -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add tests/fake_brush/__init__.py tests/fake_brush/records.py tests/fake_brush/fixtures.py tests/test_fake_brush_records.py
git commit -m "test: fake brush record encoder with golden tests from real logs"
```

---

### Task 2: Device profiles

**Files:**
- Create: `tests/fake_brush/profiles.py`
- Test: `tests/test_fake_brush_profiles.py`

**Interfaces:**
- Consumes: `ClockState` (Task 1)
- Produces:
  - `@dataclass(frozen=True) DeviceProfile: model_id: str; hw_revision: str; sw_version: str; status: Literal["verified", "partial", "assumed"]; start_clock: ClockState; ignores_0201: bool; accepts_020e: bool; has_receive_brush: bool; fbb86_has_cccd: bool; state_frame: bytes; settings_frame: bytes | None; sources: dict[str, str]`
  - `PROFILES: dict[str, DeviceProfile]` keyed by model ID.

Values:

| model_id | status | start_clock | ignores_0201 | accepts_020e | has_receive_brush | fbb86_has_cccd | state_frame source |
|---|---|---|---|---|---|---|---|
| OCLEANY3M | verified | FULL | False | False | True | True | assumed (borrow Y3MH frame) |
| OCLEANY3 | verified | NO_YEAR | False | False | True | True | `logs/20260316_#49…:28` |
| OCLEANY3P | verified | NO_YEAR | False | False | True | True | `logs/20260316_#49…:28` (`0303020f05370200`) |
| OCLEANY3MH | verified | FULL | False | False | True | True | `logs/20260311_#19_NicGray78_v2.log:7` (`0303020e461b0100`) |
| OCLEANY3PB | partial | NEVER_SET | **True** | **True** | True | True | assumed |
| OCLEANX20 | partial | FULL | False | False | True | True | from `logs/20260309_#37_merlin_X20_oclean_ble.log` |
| OCLEANA1 | assumed | FULL | False | False | **False** | **False** | assumed |
| OCLEANY5 | assumed | FULL | False | False | True | True | assumed |

`settings_frame`: OCLEANY3PB uses the issue #155 frame `03021a0c0207252700010f00f00046005f040001`; all others `None` (no capture yet, the fake then does not answer `030201`). `hw_revision` for OCLEANY3PB is `"HH\x00\x03\x00\x04"` (issue #155); OCLEANY3M `"Rev.D"`, sw `"1.0.0.20"` (maintainer's device). Others: values seen in their logs, else `"assumed"`. `sources` keys: `"start_clock"`, `"ignores_0201"`, `"accepts_020e"`, `"state_frame"`, `"settings_frame"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_eight_models():
    assert set(PROFILES) == {"OCLEANY3M", "OCLEANY3", "OCLEANY3P", "OCLEANY3MH", "OCLEANY3PB", "OCLEANX20", "OCLEANA1", "OCLEANY5"}

@pytest.mark.parametrize("p", PROFILES.values(), ids=lambda p: p.model_id)
def test_every_behaviour_has_a_source(p):
    assert set(p.sources) >= {"start_clock", "ignores_0201", "accepts_020e", "state_frame"}
    assert all(v for v in p.sources.values())

@pytest.mark.parametrize("p", PROFILES.values(), ids=lambda p: p.model_id)
def test_state_frame_shape(p):
    assert p.state_frame[:2] == b"\x03\x03" and len(p.state_frame) == 8

def test_y3pb_quirks():
    p = PROFILES["OCLEANY3PB"]
    assert p.ignores_0201 and p.accepts_020e and p.start_clock is ClockState.NEVER_SET

def test_a1_has_no_receive_brush_and_no_cccd():
    p = PROFILES["OCLEANA1"]
    assert not p.has_receive_brush and not p.fbb86_has_cccd and p.status == "assumed"
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_fake_brush_profiles.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `profiles.py` with the table above**

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/pytest tests/test_fake_brush_profiles.py -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add tests/fake_brush/profiles.py tests/test_fake_brush_profiles.py
git commit -m "test: fake brush device profiles for eight models"
```

---

### Task 3: Device state machine

**Files:**
- Create: `tests/fake_brush/device.py`
- Test: `tests/test_fake_brush_device.py`

**Interfaces:**
- Consumes: `DeviceProfile`, `PROFILES` (Task 2); `Session`, `ClockState`, `encode_record`, `packetize_0307` (Task 1); UUID constants from `custom_components.oclean_ble.const`.
- Produces:
  - `class FakeOcleanBrush(profile: DeviceProfile, *, battery: int = 80, now: Callable[[], datetime] = datetime.now)`
  - attributes: `profile`, `battery: int`, `clock: ClockState`, `sessions: list[Session]`, `command_log: list[LoggedWrite]`
  - `@dataclass LoggedWrite: uuid: str; data: bytes; outcome: Literal["handled", "misrouted", "unknown", "ignored"]`
  - `brush(*, duration: int, score: int | None = None, areas: tuple[int, ...] | None = None, pnum: int = 0, short: bool = False) -> Session` – appends a session stamped with `now()`.
  - `handle_write(uuid: str, data: bytes) -> list[tuple[str, bytes]]` – returns `(reply_uuid, payload)` in delivery order.
  - `dis(uuid: str) -> bytes | None` – DIS model/hw/sw strings for `DIS_MODEL_UUID`/`DIS_HW_REV_UUID`/`DIS_SW_REV_UUID`.

Command table (prefix match on `data`; expected characteristic in brackets):

| Prefix | Char | Effect | Reply (char) |
|---|---|---|---|
| `0201` | fbb85 | `clock = FULL` unless `ignores_0201` (then outcome `ignored`) | `0201` + `4f4b` (fbb86) |
| `020e` | fbb85 | `clock = FULL` if `accepts_020e`, else outcome `ignored`, no reply | `020e4f4b` (fbb86) |
| `0303` | fbb85 | – | `state_frame` with frame byte 5 (= payload byte 3 after the `0303` prefix, `parser.py:420`) set to `battery` (fbb86) |
| `030201` | fbb85 | – | `settings_frame` if not None (fbb86) |
| `0307` | **fbb89** | – | `packetize_0307([encode_record(s, clock) ...])` (fbb90; for `has_receive_brush=False` → fbb86) |
| `0202` | fbb85 | `sessions.clear()` | `02024f4b` (fbb86) |
| other `02xx` (settings writes) | fbb85 | none | `<prefix>4f4b` (fbb86) |
| right prefix, wrong char | – | none, outcome `misrouted` | none |
| anything else (`0308`, `0309`, …) | – | none, outcome `unknown` | none |

After `0202` the header's leftover bytes are the first 13 bytes of the last cleared record (matches issue #155); before any clear, `bytes(13)`.

- [ ] **Step 1: Write the failing tests**

```python
def brush(model="OCLEANY3P", **kw):
    return FakeOcleanBrush(PROFILES[model], now=lambda: datetime(2026, 12, 2, 7, 30), **kw)

def test_0307_returns_stream_on_fbb90_and_keeps_sessions():
    b = brush(); b.brush(duration=120, score=90)
    replies = b.handle_write(SEND_BRUSH_CMD_UUID, bytes.fromhex("0307"))
    assert replies[0][0] == RECEIVE_BRUSH_UUID and replies[0][1][:7] == bytes.fromhex("03072a42230001")
    assert len(b.sessions) == 1

def test_0202_clears_sessions():
    b = brush(); b.brush(duration=120)
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0202")) == [(READ_NOTIFY_CHAR_UUID, bytes.fromhex("02024f4b"))]
    assert b.sessions == []

def test_0307_on_fbb85_is_misrouted():
    b = brush(); b.brush(duration=120)
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0307")) == []
    assert b.command_log[-1].outcome == "misrouted"

def test_y3pb_ignores_0201_accepts_020e():
    b = brush("OCLEANY3PB")
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0201") + bytes(8))
    assert b.clock is ClockState.NEVER_SET and b.command_log[-1].outcome == "ignored"
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("020e") + (1764660000).to_bytes(4, "big"))
    assert b.clock is ClockState.FULL

def test_0303_reports_current_battery():
    b = brush(battery=42)
    (uuid, frame), = b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0303"))
    assert uuid == READ_NOTIFY_CHAR_UUID and parse_notification(frame)[DATA_BATTERY] == 42

def test_0308_is_unknown_for_type1():
    b = brush()
    assert b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0308")) == []
    assert b.command_log[-1].outcome == "unknown"

def test_empty_after_clear_has_leftover_of_last_record():
    b = brush(); s = b.brush(duration=180, score=66)
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    (_, header), = b.handle_write(SEND_BRUSH_CMD_UUID, bytes.fromhex("0307"))
    assert header[5:7] == b"\x00\x00" and header[7:20] == encode_record(s, b.clock)[:13]
```

(`parse_notification` and `DATA_BATTERY` come from the integration; the 0303 battery byte must agree with its `_parse_state_response`.)

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_fake_brush_device.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `device.py`**

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/pytest tests/test_fake_brush_device.py -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add tests/fake_brush/device.py tests/test_fake_brush_device.py
git commit -m "test: fake brush state machine with APK command table"
```

---

### Task 4: Fake BleakClient

**Files:**
- Create: `tests/fake_brush/client.py`
- Test: `tests/test_fake_brush_client.py`

**Interfaces:**
- Consumes: `FakeOcleanBrush` (Task 3).
- Produces: `class FakeBleakClient(brush: FakeOcleanBrush)` with
  - `is_connected: bool` (True until `disconnect()`)
  - `async write_gatt_char(uuid: str, data: bytes | bytearray, response: bool = ...) -> None` – calls `brush.handle_write`, schedules each reply with `asyncio.get_running_loop().call_soon` to the handler registered for its uuid; replies for unsubscribed uuids are dropped (and for `fbb86` without CCCD stored as the latest read value).
  - `async start_notify(uuid: str, handler) -> None` – raises `bleak.BleakError("Operation is not supported")` for `SEND_BRUSH_CMD_UUID`; for `READ_NOTIFY_CHAR_UUID` when `not profile.fbb86_has_cccd` raises `BleakError("No CCCD")`; raises `BleakError("Characteristic not found")` for `CHANGE_INFO_UUID` and for `RECEIVE_BRUSH_UUID` when `not profile.has_receive_brush`.
  - `async stop_notify(uuid: str) -> None`, `async write_gatt_descriptor(handle, data) -> None` (no-op), `async disconnect() -> None`
  - `async read_gatt_char(uuid: str) -> bytearray` – DIS strings, `bytearray([battery])` for `BATTERY_CHAR_UUID`, latest unsubscribed fbb86 value for `READ_NOTIFY_CHAR_UUID`.
  - `services.get_characteristic(uuid) -> None` (so `_clear_cccd` exits early, as `_make_bleak_client` does today)
  - every async method wrapped as `AsyncMock(wraps=...)` so tests may assert calls.

- [ ] **Step 1: Write the failing tests**

```python
async def test_reply_delivered_async_to_subscriber():
    b = FakeOcleanBrush(PROFILES["OCLEANY3P"]); c = FakeBleakClient(b); got = []
    await c.start_notify(READ_NOTIFY_CHAR_UUID, lambda _s, d: got.append(bytes(d)))
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    assert got == []                       # not synchronous
    await asyncio.sleep(0)
    assert got == [bytes.fromhex("02024f4b")]

async def test_reply_to_unsubscribed_char_is_dropped_not_replayed():
    b = FakeOcleanBrush(PROFILES["OCLEANY3P"]); c = FakeBleakClient(b); got = []
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0202")); await asyncio.sleep(0)
    await c.start_notify(READ_NOTIFY_CHAR_UUID, lambda _s, d: got.append(bytes(d))); await asyncio.sleep(0)
    assert got == []

async def test_fbb89_cannot_be_subscribed():
    c = FakeBleakClient(FakeOcleanBrush(PROFILES["OCLEANY3P"]))
    with pytest.raises(BleakError, match="not supported"):
        await c.start_notify(SEND_BRUSH_CMD_UUID, lambda *_: None)

async def test_dis_strings():
    c = FakeBleakClient(FakeOcleanBrush(PROFILES["OCLEANY3PB"]))
    assert bytes(await c.read_gatt_char(DIS_MODEL_UUID)) == b"OCLEANY3PB"

async def test_a1_fbb86_read_fallback_returns_last_reply():
    b = FakeOcleanBrush(PROFILES["OCLEANA1"], battery=55); c = FakeBleakClient(b)
    await c.write_gatt_char(WRITE_CHAR_UUID, bytes.fromhex("0303")); await asyncio.sleep(0)
    assert bytes(await c.read_gatt_char(READ_NOTIFY_CHAR_UUID))[:2] == b"\x03\x03"
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_fake_brush_client.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `client.py`**

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/pytest tests/test_fake_brush_client.py -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add tests/fake_brush/client.py tests/test_fake_brush_client.py
git commit -m "test: fake BleakClient delivering brush replies as notifications"
```

---

### Task 5: Poll harness and end-to-end scenarios

**Files:**
- Create: `tests/fake_brush/harness.py`
- Test: `tests/test_fake_brush_scenarios.py`

**Interfaces:**
- Consumes: everything above; `integration_helpers.make_coordinator`, `make_service_info`.
- Produces:
  - `@dataclass PollResult: data: dict; imported: list[dict]` (sessions passed to `import_new_sessions` in this poll)
  - `async run_fake_poll(coord: OcleanCoordinator, brush: FakeOcleanBrush) -> PollResult` – like `integration_helpers.run_poll`, but: `establish_connection` returns a new `FakeBleakClient(brush)`; `import_new_sessions` is an `AsyncMock` that records `sessions` and returns the max `timestamp` of sessions newer than `last_session_ts` (else the old value), so a second poll sees the advanced ts; `_paginate_sessions` is **not** patched; the coordinator-module names `BLE_NOTIFICATION_WAIT`, `BLE_NOTIFICATION_WAIT_NO_SUB`, `BLE_ENRICHMENT_WAIT`, `BLE_READ_FALLBACK_DELAY`, `BLE_PAGINATION_TIMEOUT` are patched to `0.05`; `asyncio.sleep` in the coordinator is patched to a no-op.
  - `make_known_coordinator(model_id: str) -> OcleanCoordinator` – `make_coordinator(...)` with `_last_raw[DATA_MODEL_ID] = model_id` (spec decision 2).

Scenarios (all in `tests/test_fake_brush_scenarios.py`; `KNOWN = ["OCLEANY3M", "OCLEANY3", "OCLEANY3P", "OCLEANY3MH", "OCLEANY3PB", "OCLEANX20", "OCLEANY5"]`):

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("model", KNOWN)
async def test_poll_leaves_sessions_on_brush(model):
    b = FakeOcleanBrush(PROFILES[model]); b.brush(duration=120, score=90)
    await run_fake_poll(make_known_coordinator(model), b)
    assert len(b.sessions) == 1
    assert not any(w.data[:2] == b"\x02\x02" for w in b.command_log)

@pytest.mark.parametrize("model", KNOWN)
async def test_no_misrouted_writes(model):
    b = FakeOcleanBrush(PROFILES[model])
    await run_fake_poll(make_known_coordinator(model), b)
    assert [w for w in b.command_log if w.outcome == "misrouted"] == []

@pytest.mark.parametrize("model", ["OCLEANY3M", "OCLEANY3", "OCLEANY3P", "OCLEANY3MH"])
async def test_session_is_imported_with_its_time(model):
    b = FakeOcleanBrush(PROFILES[model]); s = b.brush(duration=120, score=90)
    r = await run_fake_poll(make_known_coordinator(model), b)
    assert [x["timestamp"] for x in r.imported] == [int(s.when.timestamp())]

async def test_y3pb_session_after_calibration_imports_with_correct_date():   # issue #155
    b = FakeOcleanBrush(PROFILES["OCLEANY3PB"]); coord = make_known_coordinator("OCLEANY3PB")
    await run_fake_poll(coord, b)                 # calibrates via 020E
    assert b.clock is ClockState.FULL
    s = b.brush(duration=180, score=66)
    r = await run_fake_poll(coord, b)
    assert [x["timestamp"] for x in r.imported] == [int(s.when.timestamp())]

async def test_never_set_clock_session_is_not_imported():                  # Review Focus 5
    b = FakeOcleanBrush(PROFILES["OCLEANY3PB"]); b.brush(duration=180)
    b.profile = dataclasses.replace(b.profile, accepts_020e=False)
    r = await run_fake_poll(make_known_coordinator("OCLEANY3PB"), b)
    assert r.imported == []

async def test_short_and_long_records_import_in_order():                    # issue #154
    b = FakeOcleanBrush(PROFILES["OCLEANY3M"])
    times = [b.brush(duration=120, short=(i == 1)).when for i in range(3)]  # use a `now` that advances 1 min per call
    r = await run_fake_poll(make_known_coordinator("OCLEANY3M"), b)
    assert [x["timestamp"] for x in r.imported] == [int(t.timestamp()) for t in times]

async def test_seventeen_sessions_all_import():                             # Review Focus 3
    b = FakeOcleanBrush(PROFILES["OCLEANY3P"])
    for _ in range(17): b.brush(duration=120)                               # advancing `now`
    r = await run_fake_poll(make_known_coordinator("OCLEANY3P"), b)
    assert len(r.imported) == 17

async def test_empty_brush_imports_nothing():                               # Review Focus 2
    b = FakeOcleanBrush(PROFILES["OCLEANY3M"]); b.brush(duration=60)
    b.handle_write(WRITE_CHAR_UUID, bytes.fromhex("0202"))
    r = await run_fake_poll(make_known_coordinator("OCLEANY3M"), b)
    assert r.imported == []

async def test_second_poll_imports_nothing_new():                           # Review Focus 4
    b = FakeOcleanBrush(PROFILES["OCLEANY3M"]); b.brush(duration=120)
    coord = make_known_coordinator("OCLEANY3M")
    first = await run_fake_poll(coord, b); second = await run_fake_poll(coord, b)
    assert len(first.imported) == 1
    assert [x for x in second.imported if x["timestamp"] > coord._last_session_ts] == []

@pytest.mark.parametrize("model", KNOWN)
async def test_fresh_coordinator_detects_model_and_destroys_nothing(model):  # spec decision 2
    b = FakeOcleanBrush(PROFILES[model]); b.brush(duration=120)
    coord = make_coordinator("AA:BB:CC:DD:EE:FF", "Fake")
    await run_fake_poll(coord, b)
    assert coord._last_raw.get(DATA_MODEL_ID) == model and len(b.sessions) == 1

async def test_a1_battery_and_state():                                      # spec decision 3
    b = FakeOcleanBrush(PROFILES["OCLEANA1"], battery=55)
    r = await run_fake_poll(make_known_coordinator("OCLEANA1"), b)
    assert r.data[DATA_BATTERY] == 55
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_fake_brush_scenarios.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tests.fake_brush.harness'`

- [ ] **Step 3: Implement `harness.py`**

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/pytest tests/test_fake_brush_scenarios.py -v`
Expected: all PASS. If a scenario fails, decide from the logs/APK whether the fake or the coordinator is wrong. Never loosen the fake to make a test pass (spec anti-goal); a real coordinator bug is reported to the maintainer, the test is marked `xfail(strict=True, reason=...)` and named in the PR description.

- [ ] **Step 5: Mutation check (manual, not committed)**

Temporarily add `(WRITE_CHAR_UUID, CMD_CLEAR_RUNNING_DATA)` to `TYPE1.query_commands` in `custom_components/oclean_ble/protocol.py`, run `.venv/bin/pytest tests/test_fake_brush_scenarios.py -k leaves_sessions`.
Expected: FAIL for every TYPE1 model. Revert with `git checkout custom_components/oclean_ble/protocol.py`; note the result for the PR.

- [ ] **Step 6: Full suite, lint, commit**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check custom_components/ tests/ && .venv/bin/ruff format --check custom_components/ tests/`
Expected: all pass, coverage ≥ 81 %.

```bash
git add tests/fake_brush/harness.py tests/test_fake_brush_scenarios.py
git commit -m "test: end-to-end poll scenarios against the fake brush (#154, #155, #173)"
```
