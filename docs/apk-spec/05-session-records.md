# 05 – Session records (`0307` `*B#` stream)

Source: APK 4.0.8, paths relative to `apk/oclean-project-4.0.8/sources/`
unless stated otherwise. Handler/mode → device lists come from
`01-device-identification.md`; this file only cites where each handler is
constructed (`i/a.java`).

## 1. Overview

| Step | What happens | Citation |
|---|---|---|
| App asks for records | `OcleanDataService` calls `OcleanBleManager.readRunningData()` with listener `OcleanDataService.d` (skipped for every profile of type 17, 19 or 178, i.e. all WiFi models: the check compares `getType()` with YD0005/YD000E/YD000F, and YD0006, YD000C, YD000D, YD00010 and YD0011–YD0014 share type 17 with YD0005) | `com/yunding/noopsychebrushforeign/page/device/OcleanDataService.java:1855-1863` |
| API → handler | `readRunningData` → `ag.k` case 4 → `I1111ll` → `handler.S0()` | `com/ocleanble/lib/OcleanBleManager.java:1681-1684`, `ag/k.java:35-36`, `com/ocleanble/lib/OcleanBleManager.java:449-452` |
| Request | `S0()` writes `0307` (2 bytes, no payload) to **fbb89** (`OCLEAN_SEND_BRUSH_CMD_UUID`) in g/e (both modes), g/f (all modes), g/g, g/i modes 0/1. g/i mode 2 (BAIYAO_W1) sends `0308` on fbb85 instead | `g/e.java:267-279`, `g/f.java:357-372`, `g/g.java:195-199`, `g/i.java:516-532` |
| Reply | Notifications on **fbb90** (`OCLEAN_RECEIVE_BRUSH_UUID`, field `B`), reassembled by `w.b` | `g/e.java:71,102`, `g/f.java:71,103,134`, `g/g.java:69`, `g/i.java:76,139` |
| Parse | Handler turns the buffer into a JSON string per record (section 4) | section 4 |
| Store | `OcleanDataService.a()` maps the JSON to `BrushRecordEntity` (section 5) | `OcleanDataService.java:750-1661` |

Base class default (`g/d.I1111l11I1`) would write `0307` to fbb85
(`f10180k`), but the handlers above override `S0()` with fbb89
(`g/d.java:221-224`).

A notification on **fbb86** whose first two bytes are `0307` is not a
record: `g/d.e0()` turns its payload (minus the last 2 bytes) into an ASCII
INFO result (`g/d.java:491-494`).

## 2. `*B#` header and reassembly (`w/b.java`)

`w.b` has several reassembly variants. Offsets in this section are
**absolute within the notification packet** (byte 0 = first byte of the
`0307` prefix), not relative to the payload.

### 2.1 Variants and users

| Method | Header check | Count | Record length | Data starts at | Users (our handlers) | Citation |
|---|---|---|---|---|---|---|
| `e()` | bytes 0-1 hex `0307` + bytes 2-4 ASCII `*B#` | bytes 5-6, uint16 BE | **fixed 42**, not in header | byte 7 | g/e mode 0, g/g, g/i mode 0, g/i mode 1, g/f mode 1, g/f mode 2 | `w/b.java:285-351`; users `g/e.java:682`, `g/g.java:605`, `g/i.java:1014,1216`, `g/f.java:874,1413` |
| `b()` | same | bytes 5-6, uint16 BE | **byte 7**, uint8 | byte 8 | g/e mode 1, g/f mode 0 | `w/b.java:83-149`; users `g/e.java:847`, `g/f.java:623` |
| `c()` | same | bytes 5-6, uint16 BE | bytes 7-8 = **total data length** (uint16 BE), not per record | byte 9 | none of e/f/g/i (b0, r, v0) | `w/b.java:151-215`; `g/b0.java:462`, `g/r.java:465`, `g/v0.java:635` |
| `d()` | same | bytes 5-6, uint16 BE | fixed 40 | byte 7 | none of e/f/g/i (a1, e1, z0) | `w/b.java:217-283`; `g/a1.java:297`, `g/e1.java:264`, `g/z0.java:459` |
| `f()` | `0306*B#` | – | bytes 5-6 = total length | byte 7 | none of e/f/g/i | `w/b.java:353-416` |
| `a()` | no `*B#`; ASCII `OK` at bytes 3-4 | bytes 0-1 | byte 2 | – | none of e/f/g/i (b1, y0) | `w/b.java:27-81` |

### 2.2 Header layout (variant `e()`, used by every TYPE1 handler)

| Byte (packet-absolute) | Size | Meaning | Citation |
|---|---|---|---|
| 0-1 | 2 | `03 07` | `w/b.java:290` |
| 2-4 | 3 | ASCII `*B#` (`2A 42 23`) | `w/b.java:290` |
| 5-6 | 2 | record count, uint16 BE → `w.b.e` (later JSON `size`) | `w/b.java:291-292` |
| 7… | n | first record bytes | `w/b.java:299-316` |

There is **no record-length byte** in this variant; the expected length is
`count × 42` (`w/b.java:293-294`).

Variant `b()` (g/e mode 1, g/f mode 0) differs only in byte 7 = record
length (uint8) and data from byte 8; expected length `count × recLen`
(`w/b.java:88-97`).

### 2.3 Reassembly state machine (`e()`, identical logic in `b()`)

State field `f15926f`: 10 = in progress, 11 = complete, 12 = error
(`w/b.java:25`).

| Input | Condition | Action | Citation |
|---|---|---|---|
| header packet | any state | reset: `e = count`, `expected = count×42`, new buffer, `pos = 0`, state 10 | `w/b.java:290-297` |
| header packet | `expected == 0` (count 0) | state 11 immediately; **remaining packet bytes are ignored** | `w/b.java:298,318-319` |
| header packet | `expected ≤ len−7` | copy `expected` bytes, state 11 (rest of packet dropped) | `w/b.java:299-308` |
| header packet | `expected > len−7` | copy all `len−7` bytes, stay 10 | `w/b.java:309-316` |
| continuation | state 10, `expected ≤ pos+len` | copy only the missing bytes, state 11 (extra bytes dropped) | `w/b.java:321-333` |
| continuation | state 10, else | append whole packet | `w/b.java:334-343` |
| continuation | state ≠ 10 | state 12 (error) | `w/b.java:344-346` |

Continuation packets carry **no prefix**; any non-header packet on fbb90 is
appended raw. Logs show these fragments as packets starting with arbitrary
bytes such as `0000` **[empirical]** (issue #49).

### 2.4 Completion rule and timeout

| Rule | Citation |
|---|---|
| Every fbb90 notification posts a `NotifyResult(state, INFO, json)`; `state = (w.b returned 11)`, `json = ""` while incomplete | `g/e.java:681-687`, `g/g.java:604-750`, `g/i.java:1013-1023`, `g/d.java:117-122` |
| On completion the handler sets state back to 11 and drops the buffer (`f15923b = null`) | `g/e.java:685-686`, `g/i.java:1019-1020`, `g/g.java:748-749` |
| The command loop polls results with the receive timeout; a result with `state = true` and type INFO ends the command and calls `onSucceed(json)` | `g/b.java:69-89` |
| No result within the receive timeout → error `-102` (`command_info_0x51`) | `g/b.java:71-75` |
| Receive timeout used by the app: 15000 ms (per poll, so per packet) | `com/yunding/noopsychebrushforeign/OcleanApplication.java:75`, `g/d.java:102` |
| A `state = false` result does not end the command: it is dropped and the next `poll` starts a fresh receive timeout (the normal output at `g/b.java:80,151` leaves the loop flag unassigned; confirmed in `jadx -m fallback`) | `sources-simple/g/b.java:62-68` |
| Queues are cleared before each write; the `w.b` state is not | `g/b.java:42-43` |

Consequences (derived from the rules above):

- The stream is complete only when at least `count × 42` bytes arrived
  (surplus bytes of the last packet are dropped). A shorter stream never
  completes: every packet posts `state = false`, and 15 s after the last
  packet the command ends with −102 → `onTimeout`, which the sync listener
  ignores (no record stored, no `0202`) (`sources-simple/w/b.java:334-345,357-373`;
  `OcleanDataService.java:343-347,374-378`).
- A header with count 0 completes with an empty buffer → JSON `size: 0`,
  `data: []`. Any record bytes in the same packet (the 13-byte "last
  session" or `0xFF` filler seen in logs **[empirical]**, CLAUDE.md
  "Stored sessions") are discarded by the app.

### 2.5 JSON envelope (all handlers)

`{"protocol":<DeviceType.protocol>,"address":"<MAC>","size":<count>,"data":[<record>,…]}`
(`g/e.java:684`, `g/i.java:1021`, `g/g.java:750`, `g/f.java:695`).
`size` is the header count, not the number of parsed records.

## 3. Common record conventions

- Offsets in all record tables are **relative to the record start** inside
  the reassembled buffer (header excluded).
- All multi-byte integers are unsigned big-endian
  (`ConverterUtils.bytesToIntBe`, `com/ocleanble/lib/utils/ConverterUtils.java:60-67,289-291`).
- Records are cut at a **fixed stride** (42, or the header length for
  `b()`; only the WiFi variant `c()` has a length per record, section 4.8); there is no detection of short records or `0xFF` filler anywhere
  in these parsers (section 4.7).

### 3.1 Date/time fields (identical in every 42-byte variant)

| Byte | Field | Conversion | Citation (shared parser) |
|---|---|---|---|
| 0 | year | `+2000` | `androidx/fragment/app/q.java:307` |
| 1 | month | 1-12; passed as `month−1` to `Calendar.set` | `q.java:309,381` |
| 2 | day | | `q.java:311` |
| 3 | hour | | `q.java:313` |
| 4 | minute | | `q.java:315` |
| 5 | second | | `q.java:317` |
| 17 | time zone | 1-based index into a 33-entry table `GMT-12:00 … GMT+13:00`; out of range → phone time zone | `q.java:337,377`, `com/ocleanble/lib/utils/DateUtils.java:18,195-203` |

JSON keys built from these: `date` (`%04d-%02d-%02d`) and `time`
(`%02d:%02d:%02d`) from the **normalised** `Calendar` in the record time
zone, `timeZone` (e.g. `GMT+01:00`), `timestamp` (ms), `brushTime` (raw
fields, not normalised) (`q.java:378-391`). `Calendar.getInstance()` is
lenient by default, so month 0 / day 0 roll back into the previous
month/year rather than failing (Java behaviour, not APK code) – relevant to
the month=0 records of issue #155 **[empirical]**.

### 3.2 Array encoding (`f10175f`)

Each handler builds `gestureArray`, `powerArray` and `pressureRatio` in one
of two encodings, chosen by `g.d.f10175f`:

| `f10175f` | Encoding | Example |
|---|---|---|
| `true` | JSON-like array string `"[a,b,…]"` (`q.p`) | `q.java:914-929` |
| `false` | `#`-joined string `"a#b#…"` | e.g. `q.java:361-375` |

`f10175f` comes from the manifest meta-data `VALIDATE`
(`com/ocleanble/lib/OcleanBleManager.java:242,247,255` → `j/g.java:96` →
`i/b.java:64` → e.g. `i/a.java:389,392` → `g/d.java:103`). The shipped app
sets `VALIDATE = false` (`resources/AndroidManifest.xml:168-170`, path
relative to `apk/oclean-project-4.0.8/`), so **the `#` encoding is the one
the app uses**. The `[…]` variant is listed for completeness; its element
order sometimes differs (noted per table).

### 3.3 Derived JSON fields

| Key | Formula | Citation |
|---|---|---|
| `pressureCode` | `q.l(pr0..pr4)` over the 5 `pressureRatio` bytes: `pr0 ≥ 85` → 0; else dominant bucket(s): one max at idx 0/1→60, 2→70, 3→80, 4→90; two tied maxima by index sum 1-2→50, 3-4→60, 5-6→70, 7→80; three tied → 80; four/five tied → 90 | `q.java:830-886` |
| `powerArray` element | `q.j(byte, k)` = 2-bit field `k` of a byte, MSB first: k0 = bits 7-6, k1 = bits 5-4, k2 = bits 3-2, k3 = bits 1-0 | `q.java:814-828` |

Details of how `pressureCode`, the gesture array and the score are used are
in `06-evaluation.md`.

## 4. Record layouts per handler

### 4.1 Variant A – 42-byte, 8 zones, shared parser `q.F`

Handlers: **g/e mode 0** (`g/e.java:680-688`; constructed `i/a.java:447,533`)
and **g/i mode 0** (`g/i.java:1012-1024`; constructed `i/a.java:574`).
Parser: `androidx/fragment/app/q.java:295-399`, stride 42 (`q.java:303-304`).

| Byte | Field | JSON key | Citation (`q.java`) |
|---|---|---|---|
| 0-5 | date/time (3.1) | `date`, `time`, `timestamp`, `brushTime` | 307-317 |
| 6 | pNum (programme) | `pNum` | 319 |
| 7-8 | duration (s), uint16 BE | `duration` | 321 |
| 9-10 | valid duration (s), uint16 BE | `validDuration` | 323 |
| 11-15 | pressureRatio, 5 × uint8 | `pressureRatio`, `pressureCode` | 325-334, 391 |
| 16 | read, discarded | – | 336 |
| 17 | time zone (3.1) | `timeZone` | 337 |
| 18-22 | not read | – | – |
| 23-30 | gestureArray, 8 × uint8 | `gestureArray` | 339-353 |
| 31-32 | not read | – | – |
| 33 | score | `score` | 355 |
| 34 | point | `point` | 356 |
| 35-41 | not read | – | – |

`gestureArray` string: `#` form = `"0#0#0#0#0#b23#b24#b25#b26#b27#b28#b29#b30"`
(13 elements, 5 leading zeros) (`q.java:361-368`); `[…]` form =
`[b23,…,b30,0,0,0,0]` (12 elements) (`q.java:357-359`).
`pressureRatio` = `"b11#b12#b13#b14#b15"` (`q.java:369-375`).
**No `gestureCode` and no `powerArray` key** is emitted (`q.java:391`).

### 4.2 Variant B – 42-byte, 8 zones, g/g (OCLEAN_0003, OCLEAN_000A)

Handler g/g, inline parser `g/g.java:603-750`, stride 42 (`g/g.java:617`);
constructed `i/a.java:560`. Bytes 0-34 are identical to variant A
(`g/g.java:620-681`, gesture bytes 23-30 at `g/g.java:659-677`, score 33 at
`g/g.java:679`, point 34 at `g/g.java:681`), plus:

| Byte | Field | JSON key | Citation |
|---|---|---|---|
| 35 | scheme type | `schemeType` | `g/g.java:683,728` |
| 36 | cross number; read only when `f10218x`, else 0 | `crossNumber` | `g/g.java:684,726` |

`f10218x` = true, except for OCLEAN_0003 where it is
`CheckDeviceVision.checkRevision(true, "1.0.2.0", softwareRevision)`
(firmware revision ≥ 1.0.2.0) (`g/g.java:70`,
`com/ocleanble/lib/utils/CheckDeviceVision.java:13-47`).
Array encodings as variant A (`g/g.java:685-704`). No `gestureCode`, no
`powerArray` key (`g/g.java:726-728`).

### 4.3 Variant C – 42-byte, g/i mode 1 (Y3 family) and g/f mode 2 (Y5)

Handlers: **g/i mode 1** (`g/i.java:1214-1393`; constructed `i/a.java:432`)
and **g/f mode 2** (`g/f.java:1411-1600`; constructed `i/a.java:461`), same
layout. Stride 42 (`g/i.java:1226`, `g/f.java:1423`). Citations below are
`g/i.java`.

| Byte | Field | JSON key | Citation |
|---|---|---|---|
| 0-5 | date/time (3.1) | `date`, `time`, `timestamp`, `brushTime` | 1231-1243 |
| 6 | pNum | `pNum` | 1244 |
| 7-8 | duration, uint16 BE | `duration` | 1246 |
| 9-10 | valid duration, uint16 BE | `validDuration` | 1249 |
| 11-15 | pressureRatio, 5 × uint8 | `pressureRatio`, `pressureCode` | 1252-1261 |
| 16 | read, discarded | – | 1264 |
| 17 | time zone | `timeZone` | 1266, 1364 |
| 18 | **gestureCode** (whole byte) – also element 0 of the `#` gestureArray | `gestureCode` | 1269, 1383 |
| 18-30 | gestureArray elements (see below) | `gestureArray` | 1269-1298, 1331-1340 |
| 30-32 | powerArray, 3 bytes × 4 × 2 bit (byte 30 is shared with the gesture array) | `powerArray` | 1298-1317, 1341-1349 |
| 33 | score | `score` | 1304 |
| 34 | point | `point` | 1305 |
| 35-41 | not read | – | – |

Encodings:

| Key | `#` form (used by the app) | `[…]` form | Citation |
|---|---|---|---|
| `gestureArray` | 13 elements `b18#b19#…#b30` | `[b18,…,b25,0,0,0,0]` | `g/i.java:1325,1331-1340` |
| `powerArray` | 12 elements: `j(b30,0..3)#j(b31,0..3)#j(b32,0..3)` | `[j(b31,0..3), j(b32,0..3), 0,0,0,0]` | `g/i.java:1306-1317,1328,1341-1348` |
| `pressureRatio` | `b11#b12#b13#b14#b15` | `[b11,…,b15]` | `g/i.java:1329,1350-1356` |

The coverage code reads the 8 zones from elements `off+4 … off+11` with
`off = 1` when the `#` array has more than 12 elements
(`a2/b.java:230-243`, method `G`, called from `xg/a.java:70`), i.e. elements 5-12 =
**bytes 23-30** for both variant A (5 zero placeholders) and variant C. See
`06-evaluation.md`.

### 4.4 Variant D – 42-byte, Air 1 family, g/f mode 1 (A1 – A1D)

Handler g/f mode 1, `g/f.java:872-1036`, reassembly `e()` (`g/f.java:874`),
stride 42 (`g/f.java:884`); constructed `i/a.java:378`. Request `0307` on
fbb89 (`g/f.java:363-366`, `g/f.java:76`), reply on fbb90 (`g/f.java:71`).

| Byte | Field | JSON key | Citation (`g/f.java`) |
|---|---|---|---|
| 0-5 | date/time (3.1) | `date`, `time`, `timestamp`, `brushTime` | 889-900 |
| 6 | pNum | `pNum` | 902 |
| 7-8 | duration, uint16 BE | `duration` | 904 |
| 9-10 | valid duration, uint16 BE | `validDuration` | 907 |
| 11-15 | pressureRatio, 5 × uint8 | `pressureRatio`, `pressureCode` | 910-919 |
| 16 | read, discarded | – | 922 |
| 17 | time zone | `timeZone` | 924 |
| 18 | gestureCode (whole byte) | `gestureCode` | 927, 1024 |
| 19-29 | gesture values, 11 × uint8 | `gestureArray` | 930-954 |
| 30-32 | powerArray, 12 × 2 bit | `powerArray` | 956-971, 1026 |
| 33-41 | not read – **no score** | – | – |

Encodings: `gestureArray` `#` form = 12 elements `b18#b19#…#b29`
(gestureCode first) (`g/f.java:983-990`); `[…]` form = `[b19,…,b29,0]`
(`g/f.java:979`). `powerArray` `#` form = 12 elements from bytes 30-32 in
both encodings (`g/f.java:980,991-998`). `pressureRatio` as usual
(`g/f.java:999-1006`). The JSON has no `score` and no `point`
(`g/f.java:1024`); the app computes the score locally (`og/b.c`, see 5.2
and `06-evaluation.md`).

### 4.5 Variant E – header-length records, g/e mode 1 (A1E, A1F)

Handler g/e mode 1, `g/e.java:845-1012`, reassembly `b()` (`g/e.java:847`).
Record length = header byte 7 (`g/e.java:850`), stride = that length
(`g/e.java:858`); constructed `i/a.java:392,406`.

| Byte | Field | JSON key | Citation (`g/e.java`) |
|---|---|---|---|
| 0-5 | date/time (3.1) | `date`, `time`, `timestamp`, `brushTime` | 863-873 |
| 6 | pNum | `pNum` | 875 |
| 7-8 | duration, uint16 BE | `duration` | 878 |
| 9-10 | valid duration, uint16 BE | `validDuration` | 881 |
| 11-15 | pressureRatio | `pressureRatio`, `pressureCode` | 884-894 |
| 16 | read, discarded | – | 896 |
| 17 | time zone | `timeZone` | 898 |
| 18 | read, discarded | – | 901 |
| 19 | gestureCode = first gesture value | `gestureCode` | 903, 943/966 |
| 19-30 | gestureArray, 12 × uint8 | `gestureArray` | 903-930 |
| 31-32 | read, discarded | – | 932-934 |
| 33 | score | `score` | 935 |

Both encodings contain bytes 19-30 in order (`g/e.java:942,947-956`). No
`powerArray`, no `point` (`g/e.java:982`). The parser reads up to byte 33,
so it assumes `recLen ≥ 34`; the loop only checks `buffer.length ≥ start +
recLen` (`g/e.java:858-859`).

### 4.6 Variant F – g/f mode 0 (OCLEAN_0002)

Handler g/f mode 0, `g/f.java:621-694`, reassembly `b()` (`g/f.java:623`)
but **stride fixed at 42**, ignoring the header record length
(`g/f.java:633`); constructed `i/a.java:546`.

| Byte | Field | JSON key | Citation (`g/f.java`) |
|---|---|---|---|
| 0-5 | date/time | `date`, `time`, `timestamp`, `brushTime` | 638-649 |
| 6 | pNum | `pNum` | 651 |
| 7-8 | duration | `duration` | 653 |
| 9-10 | valid duration | `validDuration` | 655 |
| 17 | time zone | `timeZone` | 657 |
| 33 | score | `score` | 659 |

No pressure, gesture or power fields (`g/f.java:676`). OCLEAN_0002 has no
branch in the `OcleanDataService` record switch (it is not in the ordinal
map, `OcleanDataService.java:144-316`), so these records are not stored
there (section 5.1).

### 4.7 Short records / `0xFF` fill

None of the parsers above detect short records or `0xFF` filler: they cut
the buffer at a fixed stride (`q.java:303`, `g/i.java:1226`, `g/g.java:617`,
`g/f.java:884`) and read every byte as an unsigned value. The buffer is always exactly
`count × 42` bytes (`w.b.e`), so the stride loops' "fewer than 42 bytes
left" branch never runs (in the bytecode it would not even advance:
`sources-simple/g/g.java:655-666`, `sources-simple/g/i.java:1492-1502`). It
is not a short-record filter. The only downstream guards are:

| Guard | Effect | Citation |
|---|---|---|
| `og.b.a(date)` | record goes to `ErrorBrushRecordEntity` if year < 2017 or > current year, month < 0 or > 12, day < 0 or > 31 (on the normalised `date`) | `og/b.java:91-118`; used `og/a.java:434`, `OcleanDataService.java:1443` |
| empty `schemeId` (pNum not resolvable) | record goes to `ErrorBrushRecordEntity` | `og/a.java:420-432` |
| caps | `gesture`, `pressure`, `score`, `speckle` clamped to 100 | `og/a.java:380-389` |

Logs show 24-byte records (17 data bytes + 7 × `0xFF`) inside the `*B#`
stream of OCLEANY3X **[empirical]** (issue #154). By the rules in 2.3/2.4
such a stream is shorter than `count × 42`. The app never completes it:
the command times out after 15 s without a packet, nothing is stored and
no `0202` is sent (2.4; `sources-simple/g/b.java:62-68,154-162`). Not
observed with the app on such a brush; whether the firmware really sends
fewer than `count × 42` bytes rests on the #154 log **[empirical]**.

### 4.8 Length-prefixed records, WiFi models: g/v0 (000C, 0010, 0012, 0013, 0014), g/r (0005, 0006, 000D, 0011), g/b0 (0007)

Header variant `c()` (§2.1): bytes 7-8 = total data length, data from byte 9.
Length 0 completes the reply (`w/b.java:156-183`; the count is only stored). That
the integration also stops at count 0 is its own rule; in all logged empty
replies both are 0. The packet may still hold the newest session behind its
record length **[empirical]** (#37, OCLEANX20).
Record parser: `androidx/fragment/app/q.java:542` `H` (g/v0, g/b0, 0005) and
`q.java:666` `I` (0006, 000D, 0011: same bytes 0-31, then magnetometer fields).

**The app never runs this path for these models:** `readRunningData` is skipped
for type 17 (section 1), their records come from the cloud. The layout is thus
from unused code and not confirmed from a device log (#233, OCLEANY3XB = HH 0010).

| Record byte | Field |
|---|---|
| 0-1 | record length, uint16 BE, including these two bytes |
| 2-7 | year − 2000, month, day, hour, minute, second |
| 8 | pNum |
| 9-10 | duration, uint16 BE |
| 11-12 | validDuration, uint16 BE |
| 13-17 | pressureRatio |
| 18 | unused |
| 19 | time zone |
| 20-27 | 8 zones, seconds (covered from 5 s, `a2/b.java` `J`, written for 12 zones; 0005/0006 above 7 s, `I`) |
| 28 | score |
| 29 / 30 / 31 | schemeType / busBrushing / crossNumber |
| 32… | pressureProfile (length − 32 bytes) |

## 5. Record JSON → `BrushRecordEntity`

### 5.1 Dispatch by device type

`OcleanDataService.a()` returns 0 if `size == 0`, 1 if the string or
`data` is empty or nothing was stored, 2 if records were stored
(`OcleanDataService.java:769-780,1661`). It dispatches on
`DeviceType.Companion.getDeviceType(json.protocol)` (`OcleanDataService.java:799-800`;
ordinal map `OcleanDataService.java:144-316`):

| DeviceType(s) | Record variant (handler) | Consumer | Citation |
|---|---|---|---|
| A1, A1A, A1B, A1C, A1D | D (g/f mode 1) | `og.a` mode 0 | `OcleanDataService.java:831-840` |
| A1E, A1F | E (g/e mode 1) | `og.e` mode 1 | `OcleanDataService.java:842-847` |
| Y3, Y3S, Y3M, Y3D, **Y3P**, Y3T, Y3MT, Y3N, Y3MN, Y3MTN, **Y3PD**, Y3MD, R3L, Y3D1 | A (Y3P, Y3PD: g/e mode 0) or C (others: g/i mode 1) | `og.a` mode 2 (`default` branch) | `OcleanDataService.java:849-868`, `og/a.java:47,307-460` |
| Y5 | C (g/f mode 2) | `og.a` mode 3 + inline code | `OcleanDataService.java:870-874` |
| 0001, Y3D2, 0004, 0005, 0006, 0007, 000A, 000B | A (0001: g/e mode 0; 0004/000B: g/i mode 0), B (000A: g/g) | inline | `OcleanDataService.java:1291-1468` |
| 0003 | B (g/g) | inline | `OcleanDataService.java:1469-1659` |
| 0002 | F (g/f mode 0) | none – falls through, returns 1 | `OcleanDataService.java:800,1661` |

Which device maps to which handler mode: see `01-device-identification.md`.

### 5.2 Field mapping

| Entity field | og.a mode 2 (Y3 family) | inline 0001/000B… | inline 0003 | og.a mode 0 (A1) | og.e mode 1 (A1E/F) |
|---|---|---|---|---|---|
| `gestureArray` | `gestureArray` (`og/a.java:367`) | same (`OcleanDataService.java:1366`) | same (`:1540`) | same (`og/a.java:105`) | same (`og/e.java:235`) |
| `powerArray` | `powerArray`, `""` if absent (`og/a.java:331,368`) | default `"0#…#0"` (12 zeros) if absent (`:1331,1367`) | default 12 zeros (`:1503,1541`) | `og/a.java:106` | `og/e.java:236` |
| `pressureRatio` | `og/a.java:369` | `:1368` | `:1542` | `og/a.java:107` | `og/e.java:237` |
| `timeLong` | `validDuration` (`og/a.java:379`); `duration` is read and discarded (`og/a.java:322`) | `validDuration` (`:1378`) | `validDuration` (`:1547,1568`) | `validDuration`, clamped to the programme time (`og/b.java:156-160,260,280`) | `validDuration` (`og/e.java:246`) |
| `planTimeLong` | – | – | `duration`, only when `planType ≠ 3` (`:1548`) | – | – |
| `planType` | – | `schemeType`, 0 → 3 (`:1370`) | `schemeType`, 0 → 3 (`:1544`) | – | – |
| `overPullNum` | – | – | `crossNumber` (`:1504,1545`) | – | – |
| `gesture` | `gestureCode`, ≤ 100 (`og/a.java:387`) – 0 for variant A (no key) | same (`:1386`) | same (`:1556,1576`) – always 0 (g/g sends no key) | `og/b.java:270,290` | `og/e.java:247` |
| `pressure` | `pressureCode`, ≤ 100 (`og/a.java:383`) | `:1382` | `:1552,1572` | computed (`og/b.java:272,292`) | `pressureCode` (`og/e.java:249`) |
| `score` | `score`, ≤ 100 (`og/a.java:389`) | `:1388` | `:1558,1578` | computed locally (`og/b.java:263,268,283,288`) | `score` (`og/e.java:245`) |
| `speckle` | = score (`og/a.java:388`) | `:1387` | `:1557,1577` | computed (`og/b.java:271,291`) | 0 (`og/e.java:248`) |
| `clean` | `score + round(random·2) + 1`, ≤ 100 (`og/a.java:399-400`) | same (`:1398-1402`) | same | computed (`og/b.java:262-267`) | – |
| `isValid` | 1 if `score > 1 && validDuration ≥ 15`, else 2 (`og/a.java:390`) | same (`:1389`) | `validDuration ≥ 15` only when `planType ≠ 3` (`:1559`), else as left (`:1579`) | `og/b.java:273,293` | same as left (`og/e.java:250`) |
| `y3_Point` | `point` (`og/a.java:413`) | `point` (`:1415`) | `point` (`:1606`) | 0 (`og/a.java:139`) | 0 (`og/e.java:268`) |
| `schemeType` / `schemeId` | `pNum < 230` → 1 (preset), else 2 (DIY) (`og/a.java:372-378`) | same (`:1371-1377`) | same, only when `planType == 3` (`:1561-1567`) | same (`og/a.java:110-118`) | always 1 |
| `date`, `timer` | normalised `date`, `time` (`og/a.java:391-392`) | `:1390-1391` | `:1581-1582` | `og/a.java:122-123` | |
| `amorpm`, `second` | hour < 12 → 1 else 2; seconds | `og/a.java:393-394` | | | |
| `b_DateTime` | raw `brushTime` (`og/a.java:412`) | `:1414` | `:1605` | `og/a.java:138` | |
| `b_TimeZone` / `c_TimeZone` | record `timeZone` minus `GMT` / phone time zone (`og/a.java:405-411`) | | | | |

Short sessions: `timeLong ≤ 5` → `clean = 0`, `score = 1`
(`og/a.java:401-404`, `OcleanDataService.java:1403-1406`).

Storing: entities whose `date`+`timer` repeat inside the batch are dropped
(`og/b.java:120-132`, `og/a.java:448`); `og.b.i()` inserts each entity
unless the DB already has one with the same `date`, `timer` and
`userTagId`, and returns true for a non-empty list (`og/b.java:834-851`).
Error records go to `ErrorBrushRecordEntity` via `og.b.j()`
(`og/b.java:853-858`).

### 5.3 After parsing: `0202`

The listener `OcleanDataService.d.onSucceed` parses the `0307` JSON with
`a()` and, when the result is 1 or 2, posts runnable `f8561v`, which calls
`clearRunningDate()` (`0202`) (`OcleanDataService.java:334,350-370,700-730`).
Result 0 (header count 0) posts nothing. Command bytes and the cloud upload
are in `02-connection-flow.md` / `03-commands.md`.

## 6. `0308` / `0309` and other non-`*B#` paths

In 4.0.8 no handler of e/f/g/i modes 0/1 uses `0308` or `0309` for session
records.

| Command | Handler | Sent by / on | Reply parsing | Citation |
|---|---|---|---|---|
| `0308` | g/g | `b1()`, fbb85 | fbb86 reply: bytes 0-1 `value` (uint16 BE), bytes 2-9 `tag` (uint64 BE), `state` = payload ASCII minus last 2 bytes equals `OK` | `g/g.java:220-224,572-580` |
| `0309` | g/g | `e1()`, fbb85 | bytes 0/1/2 → `batteryState`, `workState`, `buttonState` | `g/g.java:247-251,582-588` |
| `0308` | g/i mode 2 (BAIYAO_W1) | `S0()` default branch, fbb85 | records via `x.a` → `q.o()`: per record LE `startTime`/`endTime` (s), `pNum`, `bluntTeethNumber`, `water` – irrigator data, not a toothbrush record | `g/i.java:526-529,1610-1611,1656-1658,784-810`, `q.java:888-912` |
| `0309` | g/i mode 2 | `W0()` default branch, fbb85 | `pNum` + flag | `g/i.java:560-564,1661-1675` |
| `40`-byte timestamp records (`q.G`) | e1, a1 only (not our handlers) | – | 4-byte BE Unix time, pNum, durations, gestureCode, 11 gesture values, powerArray | `q.java:402-541`, `g/e1.java:268`, `g/a1.java:301` |

The 18-byte "simple" and 32-byte "extended" `0308` formats used by the
integration's TYPE0 path have no counterpart in any parser listed above.

## Contradictions with CLAUDE.md

1. **`*B#` header has no record-length byte for TYPE1.** CLAUDE.md
   ("OCLEANY3P APK References") describes the header as `"0307*B#" +
   RecordCount[2B] + RecordLen[1-2B] + data` (CLAUDE.md's old class name `p352w/C5733b`; in 4.0.8 the reassembly is `w/b.java`).
   In 4.0.8 every TYPE1 handler (g/e mode 0, g/g, g/i modes 0/1) and the A1
   family (g/f mode 1) uses `w.b.e()`: count at bytes 5-6, fixed 42-byte
   records, data from byte 7 (`w/b.java:285-316`). A length byte exists
   only in `b()` (g/e mode 1 = A1E/A1F, g/f mode 0 = 0002). The
   integration's reassembler already follows `e()`.
2. **`gestureCode` is not byte 30 / 2-bit.** CLAUDE.md ("Other record
   fields") says `gestureCode (2-bit, byte 30)`. Source: `gestureCode` is
   the whole byte 18 in g/i mode 1 and g/f modes 1/2 (`g/i.java:1269,1383`,
   `g/f.java:927,1024` mode 1, `g/f.java:1466,1574` mode 2), byte 19 in g/e mode 1 (`g/e.java:903,943`), and is
   **not emitted at all** by `q.F` (g/e mode 0 = Y3P/Y3PD, g/i mode 0) and
   g/g (`q.java:391`, `g/g.java:726-728`), so those devices store
   `gesture = 0`.
3. **`powerArray` is not present in every record.** CLAUDE.md implies the
   X-family records carry `powerArray` (bytes 30-32). Only g/i mode 1, g/f
   modes 1/2 emit it (`g/i.java:1383`, `g/f.java:1026,1576`); `q.F`
   (Y3P/Y3PD/0004/000B) and g/g emit none. For g/i mode 1 the bytes are
   30-32 only in the `#` encoding; the `[…]` encoding uses 31-32
   (`g/i.java:1328`).
4. **gestureArray for g/i mode 1 (Y3/Y3M family) spans bytes 18-30, not
   23-30.** CLAUDE.md says all three TYPE1 parsers take areas from bytes
   23-30. The stored string is `b18#…#b30` (13 elements,
   `g/i.java:1331-1340`). The coverage code reads elements 5-12
   (`a2/b.java:230-243`), which are bytes 23-30, so the 8 zone values match
   CLAUDE.md; the record field itself is wider.
5. **Air 1 (A1–A1D) uses the `0307` `*B#` path.** CLAUDE.md's device
   table lists OCLEANA1 as LEGACY (commands on fbb85, session response via
   fbb86 READ, no extended fields), and the data flow lists a TYPE0
   `0308`/`0309` path. In 4.0.8, g/f mode 1 sends `0307` on fbb89 and
   reassembles 42-byte `*B#` records from fbb90 with pressureRatio,
   gestureCode, 11 gesture values and powerArray (`g/f.java:363-366,872-1036`).
   No e/f/g/i handler uses `0308`/`0309` for records (section 6).
   Whether the A1's fbb90 notifications work on real hardware is not
   decidable from the APK.
6. **The `0202` trigger is the local parse result, not a server answer.**
   CLAUDE.md says the app posts `f8561v` in the `onSucceed` of the cloud
   upload "提交刷牙数据返回" when the server answers 1 or 2. In 4.0.8 that
   `onSucceed` belongs to `OcleanDataService.d`, the listener passed to
   `readRunningData` (`OcleanDataService.java:1863`); `1`/`2` are the
   return values of the local parser `a()` (`OcleanDataService.java:359-370,
   774-780,1661`). The log tag string is misleading.

## Open points

- Resolved: `g/b.java:80`: on a `state = false` result the `sources/` output
  leaves the loop flag unassigned. `sources-simple/g/b.java:68` jumps back to
  the loop head `L19` (`:62-63`) with the flag still `true`: the loop keeps
  waiting, each `poll` with a fresh timeout (`:65`, `dVar.e` = the app's
  `receiveTimeout` 15000 ms, `OcleanApplication.java:75`).
- Meaning of bytes 19-22 in variant C (elements 1-4 of the 13-element
  gesture string) and of bytes 16, 18-22, 31-32 in variant A: read or
  skipped without any label in the APK.
- Whether variant C's byte 30 is really both the 8th zone and the first
  four `powerArray` entries, or an off-by-one in the app (the `[…]` form
  uses bytes 31-32 only).
- OCLEAN_0002 records (variant F) are parsed but have no consumer branch in
  `OcleanDataService.a()`; whether another code path stores them was not
  traced.
- Y5 (case 27): the inline code after `og.a` mode 3 was not traced field by
  field.
- Resolved: a stream shorter than `count × 42` (issue #154 short records)
  times out in the app (2.4, 4.7; 09 CO-3).
- The `[…]` encoding (`VALIDATE = true`) is dead in the shipped app; its
  differing element order (variant A/B 5 zeros at the end instead of the
  start, variant C bytes 18-25) is documented but irrelevant unless a
  build flips the flag.
