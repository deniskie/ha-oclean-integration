# 04 – STATE (`0303`) and settings (`0302`) replies

Source: APK 4.0.8, paths relative to `apk/oclean-project-4.0.8/sources/`.
Handlers covered: `g/e` (modes 0, 1), `g/f` (modes 0, 1, 2), `g/g`, `g/i`
(modes 0, 1, 2). Which models map to which handler and mode is in
`01-device-identification.md`. This file uses these mode numbers. They are the
`f10191u` / `f10207u` / `f10225u` field values the `v(UUID, byte[])` notify
dispatchers switch on (`g/e.java:528`, `g/f.java:603`, `g/i.java:1000`).

Offset conventions:

- **"frame"** = the raw GATT notification, including the 2-byte command prefix.
- **"payload"** = frame minus the 2-byte prefix (what `g/d.e0()` returns).
- **"data"** = the reassembled `0302` buffer `w/a.f15917a` (payload minus the
  `#` + length header). The `0302` offset table uses data offsets.

All multi-byte integers are unsigned big-endian unless stated otherwise.
`ConverterUtils.bytesToIntBe(b, from, to)` reads `b[from..to)` (exclusive end,
`a2/b.java:866-871`) and masks every byte with `& 255`
(`com/ocleanble/lib/utils/ConverterUtils.java:60-68`, `:289-292`).

---

## 1. Common notify plumbing (all four handlers)

### 1.1 Prefix split – `g/d.e0()`

| Step | Logic | Citation |
|---|---|---|
| Minimum length | frame length ≤ 3 → `null` (the frame is dropped) | `g/d.java:479-481` |
| Prefix | first 2 bytes as an upper-case hex string (e.g. `"0302"`) | `g/d.java:483`, `ConverterUtils.java:332-335` |
| Payload | frame bytes 2..end are copied into a new array | `g/d.java:484-486` |
| `09ED` | consumed here: STATE result = ASCII of the last 2 payload bytes | `g/d.java:487-490` |
| `0307` | consumed here: INFO result = ASCII of the payload without its last 2 bytes (session stream, see `05-session-records.md`) | `g/d.java:494-495` |
| Any other prefix | returned as `(false, prefix, payload)` to the handler's own switch | `g/d.java:491-492` |

### 1.2 Where a parsed reply goes

Handlers report a reply in one of two ways:

| Mechanism | API | Consumer | Citation |
|---|---|---|---|
| **Command result** | `d.u(handler, state, ReceivedType, result)` adds a `NotifyResult` to queue `f10184o` | the command runner `g/b` that wrote the command, which then calls the listener's `onSucceed` | `g/d.java:117-122`, `g/b.java:71` |
| **Change event** | `d.t(ChangeType, obj)` → `OnOcleanChangeCallback` | registered data-change listeners | `g/d.java:649-721` |

How `g/b` treats a command result (`ReceivedType` ordinals are mapped through
`g/a.java:14-30`):

| `ReceivedType` | Behaviour in `g/b` | Citation |
|---|---|---|
| `INFO` | the result string is passed to `onSucceed` on the last packet of the command | `g/b.java:82-89` |
| `STATE` | the result must equal `"OK"`. Anything else throws error 78 (`command_info_0x4e`) | `g/b.java:90-100` |
| no result before timeout `dVar.e` | error −102 (`command_info_0x51`) | `g/b.java:71-75` |
| `PROGRESS` / `WIFI` / `ERROR` | OTA progress / error 83 / error 82 | `g/b.java:101-150` |

A result with `state == false` (multi-packet frame still incomplete) makes the
runner keep waiting: the result is dropped and the next `poll` starts a fresh
`receiveTimeout` (15 s), so the timeout is per packet, not per command. The
normal output at `g/b.java:151` is broken; `sources-simple/g/b.java:62-68`
(`if (state == false) goto L19`, loop flag unchanged; confirmed in
`jadx -m fallback`).

### 1.3 `ChangeType` → callback (`g/c.java` + `g/d.t`)

`g/c.java:30-67` is only the jadx switch map (ordinal → case number).
`g/d.t()` does the dispatch:

| `ChangeType` | case | Callback | Citation |
|---|---|---|---|
| `BATTERY` | 1 | `onBatteryChange(addr, int)` | `g/c.java:32`, `g/d.java:655-660` |
| `STATUS` | 2 | `onStatusChange` | `g/c.java:36`, `g/d.java:662-667` |
| `INFO` | 3 | `onSchemeChange` | `g/c.java:40`, `g/d.java:669-674` |
| `BRUSH` | 4 | `onRunningData(addr, String)` | `g/c.java:44`, `g/d.java:676-681` |
| `STATE` | 5 | `onChargingStateChange` | `g/c.java:48`, `g/d.java:683-688` |
| `RUNNING` | 6 | `onRunningState` | `g/c.java:52`, `g/d.java:690-695` |
| `K3MODEL` | 7 | `onK3ModeChange` | `g/c.java:56`, `g/d.java:697-702` |
| `K3GUIDE` | 8 | `onK3AreasGuide(addr, String)` | `g/c.java:60`, `g/d.java:704-709` |
| `ERROR` | 9 | `onErrorInfo` | `g/c.java:64`, `g/d.java:711-716` |

What each covered handler emits as a `ChangeType`:

| Handler / mode | Emits | Trigger | Citation |
|---|---|---|---|
| all | `BATTERY` | notification on `0x2A19` (BAS), whole value BE | `g/e.java:693`, `:1013`; `g/f.java:851`, `:1231`, `:1604`; `g/g.java:399`; `g/i.java:1003`, `:1589`, `:1594` |
| `g/i` mode 2 only | `STATUS`, `INFO`, `STATE`, `ERROR`, `BRUSH` | notifications on `6C290D2E-1C03-ACA1-AB48-A9B908BAE79E` (`this.B` in mode 2) | `g/i.java:109-110`, `:1598-1621`, `:784-791` |
| `g/e`, `g/f`, `g/g`, `g/i` modes 0/1 | nothing beyond `BATTERY` | – | grep of `ChangeType.` in those files |

`onChargingStateChange` has only the default no-op in
`com/ocleanble/lib/callback/OnOcleanDataChangeListener.java:11` and the
fan-out in `j/g.java:265`. No class under `com/yunding` or `com/oclean`
implements it.

### 1.4 Notify characteristic

`0302` and `0303` replies are parsed only when they arrive on `this.A` =
`5f78df94-…-fbb86` (`OCLEAN_READ_INFO_UUID`). That is true in every covered
handler and mode: `g/e.java:67`, `:98`; `g/f.java:67`, `:99`, `:130`;
`g/g.java:65`; `g/i.java:72`, `:107`, `:135`. `fbb90` (`this.B`) carries the
session stream (not this file).

---

## 2. `0303` STATE reply

### 2.1 Request

| Handler | Bytes | Characteristic | Citation |
|---|---|---|---|
| `g/e` (both modes) | `0303` | `f10180k` = fbb85 (write) | `g/e.java:241`, `:245` |
| `g/f` (all modes) | `0303` | fbb85 | `g/f.java:320`, `:324`, `:328` |
| `g/g` | `0303` | fbb85 | `g/g.java:181` |
| `g/i` (all modes) | `0303` | fbb85 | `g/i.java:465`, `:469`, `:473` |

Public API: `OcleanBleManager.readBatteryLevel()` (`com/ocleanble/lib/OcleanBleManager.java:1631-1633`)
→ `ag/d.java:30` → `OcleanBleManager.java:378-381` → `g.d.Q0()`. The
connect sequence also calls `Q0` directly (`i/a.java:59`).

### 2.2 Reply parsing (payload offsets)

| Payload byte | Field | Read as | Handlers |
|---|---|---|---|
| 0 | `status` | `bytesToIntLe(p, 0, 1)` (1 byte, unsigned) | all |
| 1–2 | – | **not read** | all |
| 3 | `capacity` | `bytesToIntLe(p, 3, 4)` | all |
| 4.. | – | not read | all |

If the payload is shorter than 4 bytes, both fields are 0. The result is a
command result `ReceivedType.INFO` with the JSON string
`{"status":<b0>,"capacity":<b3>}`. No `ChangeType` is emitted.

| Handler / mode | Citation |
|---|---|
| `g/e` mode 0 | `g/e.java:658-671` |
| `g/e` mode 1 | `g/e.java:808-822` |
| `g/f` mode 0 | `g/f.java:825-841` |
| `g/f` mode 1 | `g/f.java:1205-1221` |
| `g/f` mode 2 | `g/f.java:1381-1397` |
| `g/g` | `g/g.java:556-570` |
| `g/i` mode 0 | `g/i.java:1174-1184` |
| `g/i` mode 1 | `g/i.java:1569-1580` |
| `g/i` mode 2 (fbb86, command reply) | `g/i.java:1644-1654` |

**`g/i` mode 2 only (BAIYAO_W1), unsolicited `0303` on `6C290D2E…`:**
`status = p[0]`. If `p[3] <= 0` → `ChangeType.ERROR` with value 1, otherwise
`ChangeType.STATE` with `status` → `onChargingStateChange`
(`g/i.java:1609-1621`). This is the only place in the four handlers where
`0303` byte 0 becomes a charging-state event, and the only place where
capacity ≤ 0 is treated as an error.

### 2.3 How the app uses it

| Consumer | Uses | Citation |
|---|---|---|
| Connect step (`i/a.a()`) | `optInt("capacity", 0)` as the battery value. `status` is ignored | `i/a.java:57-67`, `i/c.java:52` |

### 2.4 Meaning of the bytes

| Byte | Meaning | Source |
|---|---|---|
| 0 | charging state: `0x01` on the charger, `0x02` off it. `0x03` (dock + full) has not been seen yet | **[empirical]** OCLEANY3M log 2026-12-13 (CLAUDE.md). The APK never interprets it for the covered handlers |
| 1–2 | battery voltage in mV, BE (3632 mV at 22 % … 4250 mV at 100 %) | **[empirical]** 86 replies across devices (CLAUDE.md). Not read by the APK |
| 3 | battery capacity in % | `i/a.java:57-67` (used as the battery value) |
| 4 | not the stored-session count | **[empirical]** OCLEANY3P (CLAUDE.md) |

---

## 3. `0302` settings reply

### 3.1 Request

The request is `030201` (prefix `0302` + `01`), written to fbb85:
`g/e.java:286`, `:290`; `g/f.java:380`, `:384`, `:388`; `g/g.java:205`;
`g/i.java:555` (mode 0), `:559` (mode 1). `g/i` mode 2 sends `0309`
instead (`g/i.java:563`). Public API: `OcleanBleManager.readDeviceInfo()`
(`OcleanBleManager.java:1641-1643`) → `ag/p.java:27` →
`OcleanBleManager.java:392-395` → `g.d.W0()`. App callers:
`OcleanDataService.java:674`, `:718`; `BrushHeaderActivity.java:64` (both
under `com/yunding/noopsychebrushforeign/page/device/…`).

### 3.2 `#`-frame reassembly – `w/a.a(payload)`

Each covered handler owns one `w.a` instance (`g/e.java:58`, `:89`;
`g/f.java:58`, `:90`, `:121`; `g/g.java:56`; `g/i.java:63`, `:126`; `g/i`
mode 2 uses `x.a` instead, `g/i.java:95`). Every `0302` payload is passed to
it (`g/e.java:596`, `:740`; `g/f.java:752`, `:1135`, `:1299`; `g/g.java:491`;
`g/i.java:1063`, `:1426`).

Wire format (frame offsets):

| Packet | Frame bytes | Content |
|---|---|---|
| First | `03 02 23 LL d0 d1 …` | `0x23` = ASCII `#`. `LL` = 1 byte. The data is `LL − 2` bytes long (LL counts `#` and itself) |
| Continuation | `03 02 dN …` | raw data continues, no marker |

State machine (`f15921f`: 11 = idle/complete, 10 = collecting; starts at 11, `w/a.java:24`):

| Condition | Action | Result | Citation |
|---|---|---|---|
| `payload[0] == '#'` | state = 10; `need = payload[1] − 2` | – | `w/a.java:30-33` |
| … and `need ≤ 0` | state = 11, buffer **not** replaced | `true` | `w/a.java:52-54` |
| … and `need ≤ len(payload) − 2` | copy exactly `need` bytes from `payload[2..]`, state = 11 (extra trailing bytes ignored) | `true` | `w/a.java:34-44` |
| … else | allocate `need`, copy `len − 2` bytes, `have = len − 2` | `false` | `w/a.java:45-50` |
| no `#`, state == 10, `need ≤ have + len` | copy `need − have` bytes, state = 11 | `true` | `w/a.java:55-65` |
| no `#`, state == 10, else | append the whole payload, `have += len` | `false` | `w/a.java:66-73` |
| no `#`, state == 11 | nothing | `true` (buffer from the previous frame, or `null`) | `w/a.java:55`, `:79` |

Notes derived from the code:

- A `0302` reply without the `#` header is never parsed: the buffer stays
  `null` (or stale) and the handler emits `"data":{}`.
- A continuation packet whose first data byte happens to be `0x23` is taken
  as a new header (`w/a.java:30`).
- Each handler emits `d.u(…, complete, INFO, json)` per packet. Incomplete
  packets carry `state=false` and an empty string (e.g. `g/e.java:655`).

### 3.3 Result envelope

`{"protocol":<DeviceType.protocol>,"address":"<mac>","data":{…}}`
(`g/e.java:651`, `g/g.java:546`, `g/i.java:1488`). If the data buffer is
shorter than the handler's minimum, `data` is `{}` but the result still counts
as a success (e.g. `g/e.java:600`, `:651`). `g/i` mode 0 builds the same JSON
by string concatenation (`g/i.java:1128-1164`).

Minimum data length per handler:

| `g/e` m0 | `g/e` m1 | `g/f` m0 | `g/f` m1 | `g/f` m2 | `g/g` | `g/i` m0 | `g/i` m1 |
|---|---|---|---|---|---|---|---|
| 34 (`g/e.java:600`) | 25 (`g/e.java:746`) | 27 (`g/f.java:759`) | 25 (`g/f.java:1142`) | 32 (`g/f.java:1305`) | 34 (`g/g.java:495`) | 34 (`g/i.java:1066`) | 32 (`g/i.java:1430`) |

### 3.4 Data offset table (data offsets, after `#` + `LL`)

Legend: `—` = not read; `(ign)` = read but discarded. The value semantics are in 3.5.

| Data byte(s) | `g/e` m0 | `g/e` m1 | `g/f` m0 | `g/f` m1 | `g/f` m2 | `g/g` | `g/i` m0 | `g/i` m1 |
|---|---|---|---|---|---|---|---|---|
| 0 | deviceTheme | (ign, 0-3 long) | (ign, 0-3) | (ign, 0-3 long) | (ign, 0-3 long) | deviceTheme | deviceTheme | deviceTheme |
| 1 | brushPause | ↑ | ↑ | ↑ | ↑ | brushPause | brushPause | — |
| 2 | raiseWake | ↑ | ↑ | ↑ | ↑ | raiseWake | raiseWake | — |
| 3 | fillBrush | ↑ | ↑ | ↑ | ↑ | fillBrush | fillBrush | — |
| 4 | autoMode | voice (u32 4-7) | (ign, 4-7) | voice (u32 4-7) | voice (u32 4-7) | autoMode | autoMode | voice (u32 4-7) |
| 5–7 | — | ↑ | ↑ | ↑ | ↑ | — | — | ↑ |
| 8 | volumeSwitch | volumeSwitch | volumeSwitch | volumeSwitch | volumeSwitch | volumeSwitch | volumeSwitch | volumeSwitch |
| 9 | volume | volume | volume | volume | volume | volume | volume | volume |
| 10 | calendarSwitch | calendarSwitch | calendarSwitch | calendarSwitch | calendarSwitch | **remindFestival** | calendarSwitch | calendarSwitch |
| 11 | pNum | pNum | pNum | pNum | pNum | pNum | pNum | pNum |
| 12 | brushMode | brushMode | brushMode | brushMode | brushMode | brushMode | brushMode | brushMode |
| 13 | splashPrevent | splashPrevent | — | splashPrevent | splashPrevent | **schemeType** | splashPrevent | splashPrevent |
| 14 | headUsedTimeLong (u16 14-15) | — | — | — | (ign) | headUsedTimeLong (u16 14-15) | headUsedTimeLong (u16 14-15) | (ign) |
| 15 | ↑ | (ign) | — | (ign) | **headUsedTimeLong (u8)** | ↑ | ↑ | **headUsedTimeLong (u8)** |
| 16 | year − 2000 | year − 2000 | year − 2000 | year − 2000 | year − 2000 | year − 2000 | year − 2000 | year − 2000 |
| 17 | month (1-12) | month | month | month | month | month | month | month |
| 18 | day | day | day | day | day | day | day | day |
| 19 | hour | hour | hour | hour | hour | hour | hour | hour |
| 20 | minute | minute | minute | minute | minute | minute | minute | minute |
| 21 | second | second | second | second | second | second | second | second |
| 22 | overPressure | overPressure | overPressure | overPressure | overPressure | overPressure | overPressure | overPressure |
| 23 | areaRemind | areaRemind | areaRemind | areaRemind | areaRemind | areaRemind | areaRemind | areaRemind |
| 24 | timeZone idx | timeZone idx | timeZone idx | timeZone idx | timeZone idx | timeZone idx | timeZone idx | timeZone idx |
| 25–26 | headMaxTimeLong (u16) | — | **factorySettings** (25), **pvModel** (26) | — | headMaxTimeLong | headMaxTimeLong | headMaxTimeLong | headMaxTimeLong |
| 27–28 | headUsedDays (u16) | — | — | — | headUsedDays | headUsedDays | headUsedDays | headUsedDays |
| 29–30 | headUsedTimes (u16) | — | — | — | headUsedTimes | headUsedTimes | headUsedTimes | headUsedTimes |
| 31 | deviceLanguage | — | — | — | deviceLanguage | deviceLanguage | deviceLanguage | deviceLanguage |
| 32 | (ign) | — | — | — | — | (ign) | (ign) | — |
| 33 | (ign) | — | — | — | — | **overCross** | (ign) | — |

Citations (byte reads / JSON puts):

| Handler / mode | Reads | JSON put | Clock / tz |
|---|---|---|---|
| `g/e` m0 | `g/e.java:602-628` | `g/e.java:640`, `:649` | `g/e.java:629-631` |
| `g/e` m1 | `g/e.java:748-768` (0-3 long at 749, 4-7 at 750, 15 ign at 760) | `g/e.java:782`, `:795` | `g/e.java:769-771` |
| `g/f` m0 | `g/f.java:761-781` (0-3/4-7 ign at 761-762) | `g/f.java:794`, `:807` | `g/f.java:782-784` |
| `g/f` m1 | `g/f.java:1144-1163` (15 ign at 1155) | `g/f.java:1177`, `:1190` | `g/f.java:1164-1166` |
| `g/f` m2 | `g/f.java:1308-1333` (0-3 long ign at 1308, 4-7 at 1309, 14 ign at 1319, 15 at 1320) | `g/f.java:1352`, `:1365` | `g/f.java:1334-1336` |
| `g/g` | `g/g.java:497-523` | `g/g.java:535`, `:544` | `g/g.java:524-526` |
| `g/i` m0 | `g/i.java:1068-1094` | `g/i.java:1106-1164` (string builder) | `g/i.java:1095-1097` |
| `g/i` m1 | `g/i.java:1432-1454` (14 ign at 1440, 15 at 1441) | `g/i.java:1473`, `:1486` | `g/i.java:1455-1457` |

### 3.5 Field semantics

| Field | Rule | Citation |
|---|---|---|
| `deviceTheme` | raw byte | `g/e.java:649` |
| `brushPause`, `raiseWake`, `fillBrush`, `autoMode` | `byte != 0` | `g/e.java:649`, `g/g.java:544`, `g/i.java:1118-1121` |
| voice (u32 BE, data 4-7) | `isBaseVoice = v < 10`; `isBaseVoiceNoise = v ∈ {1, 3}`; `isBaseVoiceLanguage = v != 2` | `g/e.java:778-782`, `g/f.java:1173-1177`, `g/f.java:1344-1352`, `g/i.java:1465-1473` |
| `volumeSwitch` | `byte == 0` (inverted) | `g/e.java:640` |
| `volume` | index of the byte in `{46, 52, 58, 62}` → 0..3; 0 if not found | `h/a.java:7`, `g/e.java:641-648` |
| `calendarSwitch` | `byte == 0` (inverted) | `g/e.java:649` |
| `remindFestival` (`g/g` only, byte 10) | `byte != 0` | `g/g.java:544` |
| `pNum` | raw byte | `g/e.java:649` |
| `brushMode` | `byte != 236` (`0xEC`) | `g/e.java:649` |
| `splashPrevent` | `byte != 0` | `g/e.java:649` |
| `schemeType` (`g/g` only, byte 13) | raw byte | `g/g.java:544` |
| `headUsedTimeLong` | u16 BE 14-15, or u8 at 15 (`g/i` m1, `g/f` m2) | see table |
| clock | `Calendar.getInstance(tz).set(2000 + b16, b17 − 1, b18, b19, b20, b21)` → `date` `%04d-%02d-%02d`, `time` `%02d:%02d:%02d`, `timestamp` (ms) | `g/e.java:629-640` |
| `timeZone` | `DateUtils.getTimeZoneString(b24)`: 1-based index into a 33-entry table (`1` = `GMT-12:00`, `14` = `GMT+00:00`, `15` = `GMT+01:00`, `33` = `GMT+13:00`). Out of range → the phone's local zone | `com/ocleanble/lib/utils/DateUtils.java:18`, `:195-203` |
| `overPressure`, `areaRemind` | `byte != 0` | `g/e.java:649` |
| `headMaxTimeLong`, `headUsedDays`, `headUsedTimes` | u16 BE, raw | `g/e.java:623-625`, `:649` |
| `deviceLanguage` | raw byte | `g/e.java:626`, `:649` |
| `overCross` (`g/g` only, byte 33) | `byte != 0` | `g/g.java:523`, `:544` |
| `factorySettings`, `pvModel` (`g/f` m0 only, bytes 25/26) | raw byte | `g/f.java:780-781`, `:807` |

The Java `Calendar` is lenient by default, so an out-of-range clock (e.g.
month byte 0) rolls over instead of failing. **[unconfirmed]**: the handlers
do not call `setLenient(false)`; this is standard JDK behaviour, not verified
against Android here.

The app-side DTO `com/oclean/library/entrys/device/led/DeviceInfo.java:11-51`
has a field for every JSON key above.

### 3.6 Golden data (empirical)

| Device | Observation | Source |
|---|---|---|
| OCLEANA1a (`g/f` m1) | 26-byte data block, byte 12 = `0xEC` (brushMode false) | **[empirical]** #161 |
| OCLEANY3P (`g/e` m0) | bytes 1/2/12 = `01`/`01`/`00` | **[empirical]** #172 |
| OCLEANY3P | `headUsedTimeLong` 14 after 6 sessions of 150 s, `headMaxTimeLong` 240 → unit minutes | **[empirical]** #172 |
| OCLEANY3PB (`g/g`) | second packet of a multi-packet `0302` | **[empirical]** #155 |

---

## 4. Other replies on fbb86 in these handlers (brief)

### 4.1 `OK` acknowledgements

For the prefixes below, the result is `ReceivedType.STATE` with the ASCII of
the **last 2 payload bytes**. `g/b` accepts only `"OK"` (1.2).

| Handler / mode | Ack prefixes | Citation |
|---|---|---|
| `g/e` m0 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 0224 0225 | `sources-simple/g/e.java:906-982` |
| `g/e` m1 | 0201 0202 0206 020B 0212 0213 | `g/e.java:716-733`, `:415-435`, `:507` |
| `g/f` m0 | 0201 0202 0206 0209 020B | `g/f.java:706-746` |
| `g/f` m1 | 0201 0202 0206 0209 020B 020C 020D 0211 0212 | `g/f.java:1059-1128` |
| `g/f` m2 | 0201 0202 0206 0209 020B 020C 020D 020F 0211 0212 0213 0215 0217 | `sources-simple/g/f.java:600-664` |
| `g/g` | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 0224 0225 0226 0228 0229 0230 | `sources-simple/g/g.java:357-458` (`0230` `:392`) |
| `g/i` m0 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 | `sources-simple/g/i.java:1708-1726,1907-1937` |
| `g/i` m1 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0214 0216 0217 0221 02A0 (no 0222/0223) | `sources-simple/g/i.java:1217-1325` |
| `g/i` m2 | 0202 0206 020B 020E 0239 0240 0723 | `sources-simple/g/i.java:1081-1112,1179-1190` |

### 4.2 Other parsed replies

| Prefix | Handler | Result (INFO JSON / value) | Citation |
|---|---|---|---|
| `0313` | `g/e` m1 | `{"gears":p[0],"overPressure":p[1]!=0}`; request `0313` only in m1 | `g/e.java:824-831`, `:342-347` |
| `0215` | `g/i` m1 | decimal string of `p[0 .. len−2)` as BE int (not an OK ack) | `g/i.java:1543-1549` |
| `0227` | `g/g` | `{"tag":p[0],"state":ascii(p[0..len−2))=="OK"}` | `g/g.java:468-474` |
| `0308` | `g/g` | `{"tag":u64 p[2..10),"value":u16 p[0..2),"state":…=="OK"}` | `g/g.java:572-580` |
| `0309` | `g/g` | OTA state `{"batteryState":p0,"workState":p1,"buttonState":p2}` | `g/g.java:582-589` |
| `0309` | `g/i` m2 | `{"pNum":p0,"remindState":p1==1}` | `g/i.java:1661-1680` |
| `030A`/`030B`/`030C`/`030D`/`0308`/`2A42` | `g/i` m2 | BAIYAO_W1 specific | `g/i.java:1656-1708` |
| any other | all | hex string of the payload as INFO | e.g. `g/e.java:675`, `g/i.java:1188` |

`0340` (K3 real-time guidance, `ChangeType.K3GUIDE`) does **not** occur in
`g/e`, `g/f`, `g/g` or `g/i`. Among the `g/*` handlers only `g/k0.java`
references it (grep `"0340"\|K3GUIDE`), and the integration does not support
that handler.

One result per reply: in the normal output of `g/i` modes 0/1 and `g/g` the
code falls through from a parsed result to an extra "hex string" `d.u(…)`
(e.g. `g/i.java:1172`, `:1185`, `g/g.java:474`, method marked "Code
decompiled incorrectly"). That is a jadx artefact: every `d.u(…)` in `v()` is
followed by `return` (`sources-simple/g/i.java:1332`, `:1467`, `:1901`;
`sources-simple/g/g.java:406-407`, `:628`; exits checked in
`jadx -m fallback`). A prefix whose hash matches a case but whose string does
not ends in the INFO default.

---

## Contradictions with CLAUDE.md

1. **`0303` byte 0 → `ChangeType.STATE`.** CLAUDE.md: "`g/i.java:1620` forwards
   byte 0 as `ChangeType.STATE`, which `g/c.java` maps to
   `onChargingStateChange`", which reads as if it applied to the supported
   families. The source: `g/i.java:1620` is in `g/i` **mode 2 (BAIYAO_W1)
   only**, on characteristic `6C290D2E…` (`g/i.java:109-110`, `:1598`). In
   `g/e`, `g/f`, `g/g` and `g/i` modes 0/1, the `0303` reply is only a command
   result `{"status","capacity"}` (section 2.2). No `ChangeType` is emitted,
   and the app reads only `capacity` (`i/a.java:57-67`). `g/c.java` is just the
   switch map. The dispatch is in `g/d.t()` (`g/d.java:649-721`). The
   conclusion "the values are not in the APK" still holds.
2. **"Like the app, it is taken only when byte 3 (capacity) is > 0."** The
   `capacity <= 0` → `ERROR` check exists only in `g/i` mode 2
   (`g/i.java:1617-1618`). The covered handlers report status and capacity
   unconditionally (payload ≥ 4 bytes).
3. **`0302` offsets "same in g/e, g/f, g/g, g/i".** Not true for every mode:
   - `headUsedTimeLong` is u16 BE at 14-15 only in `g/e` m0, `g/g` and `g/i`
     m0. `g/i` **m1 (Y3/Y3M family)** and `g/f` m2 (Y5) read **only byte 15**
     (u8) and discard byte 14 (`g/i.java:1440-1441`, `g/f.java:1319-1320`).
   - `g/e` m1 and `g/f` m1 (Air 1 family) and `g/f` m0 have **no**
     `headUsedTimeLong`, `headMaxTimeLong`, `headUsedDays`, `headUsedTimes` or
     `deviceLanguage` (min length 25/27; `g/e.java:746-795`,
     `g/f.java:1142-1190`, `g/f.java:759-807`). In `g/f` m0, data bytes 25/26
     are `factorySettings`/`pvModel`.
4. **"Readback in the 0302 data (same in g/e, g/g, g/i, g/f): byte 1
   brushPause, byte 2 raiseWake, byte 12 brushMode."** Byte 12 is common to
   all. Bytes 1/2 are parsed only in `g/e` m0, `g/g` and `g/i` m0. `g/e` m1,
   every `g/f` mode and `g/i` m1 do not read them (they read data 4-7 as a
   voice word instead). This matches CLAUDE.md's own gating list ("all three:
   g/e mode 0, g/g, g/i mode 0"). Only the "same in … g/f" wording is wrong.
5. **"0302 settings: every APK handler reassembles via `w/a.java`".** True for
   `g/e`, `g/f`, `g/g` and `g/i` modes 0/1. `g/i` mode 2 uses `x.a`
   (`g/i.java:95`) and does not send `030201` at all (`g/i.java:563`). Minor:
   BAIYAO_W1 is not supported.

## Open points

- Resolved: `g/b` loop behaviour for `NotifyResult.state == false`
  (incomplete `0302` frame). The `sources/` output is broken
  (`g/b.java:151`); `sources-simple/g/b.java:68` jumps straight back to the
  loop head `L19` (`:62-63`) with the loop flag still `true`, so the loop
  keeps waiting and the next `poll` starts a fresh `dVar.e` timeout
  (`sources-simple/g/b.java:65`; 15000 ms, `OcleanApplication.java:75`).
- Resolved: the ack prefix set of `g/i` mode 1 (4.1;
  `sources-simple/g/i.java:1217-1325`). It differs from mode 0: it adds
  `0214`, `0221`, `02A0` and lacks `0222`/`0223`.
- The meaning of the `0303` status values (`0x01`/`0x02`/`0x03`) is not in the
  APK. The values come from logs only.
- The `deviceTheme`, `deviceLanguage`, `schemeType`, `factorySettings` and
  `pvModel` value tables are not resolved here (UI code not traced).
- The meaning of the u32 voice word (data 4-7) beyond the three derived flags
  is not resolved.
- Whether Android's `Calendar` keeps lenient roll-over for invalid clock bytes
  (relevant to the OCLEANY3PB month = 0 case, #155) is not verified.
