# 03 – Write commands

Every command the app writes to the brush through the four BLE handlers
`g/e`, `g/f`, `g/g`, `g/i`, including the query commands. Source: APK 4.0.8,
paths relative to `apk/oclean-project-4.0.8/sources/`.

Conventions in this file:

- **Payload** columns and byte offsets are 0-based and relative to the bytes
  *after* the 2-byte command prefix (so `0213 02` has payload byte 0 = `0x02`).
- "Prefix" is the first two bytes on the wire, written as hex.
- How the device type maps to a handler and mode is in
  `01-device-identification.md`. This file only names the handler/mode.
  The device names in the table below come from the handler map in `CLAUDE.md`.
  They are shown for orientation only and are not re-verified here.

## Handler / mode short names

| Short | Handler, mode | Constructed at | Devices (from CLAUDE.md map, see 01) |
|---|---|---|---|
| e0 | `g/e` mode 0 | `i/a.java:447`, `i/a.java:533` | Y3P, Y3PD, 0001 |
| e1 | `g/e` mode 1 | `i/a.java:392`, `i/a.java:406` | A1E, A1F |
| f0 | `g/f` mode 0 | `i/a.java:546` | 0002 |
| f1 | `g/f` mode 1 | `i/a.java:378` | A1–A1D |
| f2 | `g/f` mode 2 | `i/a.java:461` | Y5 |
| g | `g/g` (no mode) | `i/a.java:560` | 0003, 000A |
| i0 | `g/i` mode 0 | `i/a.java:574` | 0004, 000B |
| i1 | `g/i` mode 1 | `i/a.java:432` | Y3, Y3S, Y3T, Y3M family, Y3N, Y3D*, R3L |
| i2 | `g/i` mode 2 | `i/a.java:520` | BAIYAO_W1 |

The mode is the last constructor argument. It is stored in `f10191u` (`g/e.java:51`),
`f10207u` (`g/f.java:51`) and `f10225u` (`g/i.java:56`).

## Characteristics

| Name in code | UUID suffix | Field | Set at |
|---|---|---|---|
| `OCLEAN_WRITE_INFO_UUID` | `…fbb85` (`9d84b9a3-000c-49d8-9183-855b673fbb85`) | `d.f10180k` – default write characteristic | `g/e.java:74`, `g/e.java:105`; `g/f.java:74/106/137`; `g/g.java:73`; `g/i.java:79/113/142` |
| `OCLEAN_SEND_BRUSH_CMD_UUID` | `…fbb89` (`5f78df94-798c-46f5-990a-855b673fbb89`) | `g/e.f10195y`, `g/f.f10211y`, `g/g.f10219y`, `g/i.f10229y` (modes 0/1) | `g/e.java:76/107`; `g/f.java:76/108/139`; `g/g.java:75`; `g/i.java:81/144` |
| `OCLEAN_READ_INFO_UUID` | `…fbb86` | notify; replies to fbb85 writes | `g/e.java:66-67`, `g/e.java:81` |
| `OCLEAN_RECEIVE_BRUSH_UUID` | `…fbb90` | notify; `*B#` session stream | `g/e.java:70-71`, `g/e.java:83` |
| `OCLEAN_CHANGE_INFO_UUID` | `6C290D2E-1C03-ACA1-AB48-A9B908BAE79E` | notify, i2 only. i2 has no fbb89 (`f10229y` holds a reassembly buffer instead, `g/i.java:99`) | `g/i.java:109`, `g/i.java:120` |

**Rule:** every command except `0307` goes to fbb85. `0307` goes to fbb89 in
e0, e1, f0, f1, f2, g, i0 and i1 (`g/e.java:271/275`, `g/f.java:361/365/369`,
`g/g.java:198`, `g/i.java:521/525`).

## How a command is sent (all handlers)

| Step | Behaviour | Source |
|---|---|---|
| API → handler | `OcleanBleManager.<api>(address, …)` looks up the handler and calls the `g.d` method shown in the master table, through `ag.*` lambdas and static helpers | e.g. `com/ocleanble/lib/OcleanBleManager.java:1199-1201` → `ag/p.java:38-39` → `OcleanBleManager.java:2162-2164` (`clearRunningDate` → `s0`) |
| Unsupported | Base class `g/d` returns `false` for every command method and sends nothing. A handler that does not override a method, or that calls `super.x(…)` for a mode, therefore does not support the command | `g/d.java:124-780` (e.g. `x` at `g/d.java:751-754`) |
| Queue | Writes run one after another on a single-thread executor per handler | `g/d.java:108`, `a4/n.java:25-26`, `g/d.java:640` |
| Length check | A packet longer than `MTU − 3` fails with error 104 | `g/b.java:39-41` |
| Stale replies | Both reply queues are cleared before each packet is written | `g/b.java:42-43` |
| Write callback | Waits up to `sendTimeout` ms for `onCharacteristicWrite`. Timeout → `onTimeout(-101, command_info_0x50)`. Status ≠ 0 → `onError(101)` | `g/b.java:57-68`, `j/h.java:111-134` |
| Reply wait | Every handler call passes `wait=true` (3rd argument of `r()`/`s()`), so each packet waits up to `receiveTimeout` ms for a notification. Timeout → `onTimeout(-102, command_info_0x51)` | `g/b.java:71-75` |
| Reply kinds | `INFO` → success, and the string is passed to `onSucceed`. `STATE` → must equal `"OK"`, otherwise `onError(78 = 0x4e, command_info_0x4e)` | `g/b.java:80-100` |
| Incomplete reply | A result with `state=false` (multi-packet `0302` frame or `*B#` stream not yet complete) is dropped and the wait starts again with a fresh `receiveTimeout`; the timeout is per notification, not per command | `sources-simple/g/b.java:62-68,154-162` (09 CO-2) |
| Multi-packet | `onSucceed` fires only after the last packet (`i9 + 1 >= i10`). Every packet still waits for its own reply | `g/b.java:45`, `g/b.java:87-99` |
| Gap | 100 ms sleep after each finished command | `a0/g.java:139`, `a0/g.java:163` |
| Timeouts set by the app | `sendTimeout = 3000`, `receiveTimeout = 15000` (library defaults are 3000/5000) | `com/yunding/noopsychebrushforeign/OcleanApplication.java:75`, `com/ocleanble/lib/OcleanBleManager.java:139-142` |
| Timeouts passed in | The handler constructor gets `(sendTimeout, receiveTimeout)` as `i9`/`i10` → `d.f10174d`/`d.e` | `i/a.java:299-300`, `g/d.java:101-102` |

### Acknowledgement format ("OK" ACK)

A reply on fbb86 is split as `prefix = bytes[0..1]`, `payload = bytes[2..]`
(`g/d.java:477-496`). The handler's `v()` turns a reply into a `STATE` result
with `ascii(payload[len-2 .. len-1])` (the last two bytes as ASCII, i.e. `"OK"`)
when the prefix is in the handler's ACK list. Any other prefix is passed on as
`INFO` (hex string), which `g/b` treats as success.

| Handler | Prefixes answered as STATE ("OK" required) | Source |
|---|---|---|
| e0 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 0224 0225 | `sources-simple/g/e.java:906-982` (STATE push `:936`) |
| e1 | 0201 0202 0206 020B 0212 0213 | `g/e.java:413-435`, `g/e.java:505-507`; cases `g/e.java:716-734`; `sources-simple/g/e.java:505-542` |
| f0 | 0201 0202 0206 0209 020B | `g/f.java:706-745`; `sources-simple/g/f.java:1478-1511` |
| f1 | 0201 0202 0206 0209 020B 020C 020D 0211 0212 | `g/f.java:1057-1129`; `sources-simple/g/f.java:1061-1110` |
| f2 | 0201 0202 0206 0209 020B 020C 020D 020F 0211 0212 0213 0215 0217 | `sources-simple/g/f.java:600-664` (STATE push `:627`) |
| g | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 0224 0225 0226 0228 0229 0230 | `sources-simple/g/g.java:357-458` (`0230` `:392`, STATE push `:394`) |
| i0 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 | `sources-simple/g/i.java:1708-1726,1907-1937` |
| i1 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0214 0216 0217 0221 02A0 (not 0222/0223; `0215` is INFO) | `sources-simple/g/i.java:1217-1325` (STATE push `:1225`) |
| i2 | 0202 0206 020B 020E 0239 0240 0723 | `sources-simple/g/i.java:1081-1112,1179-1190` |

Separate replies: `0302` (settings frame), `0303` (state), `0307`/`*B#`,
`0308`/`0309` (g, i2), `0227` (g) are parsed into JSON `INFO`. Their
layouts are in 04/05.

## Master table

Payload = bytes after the 2-byte prefix. "—" = no payload.
Char: 85 = fbb85, 89 = fbb89. "Supported" lists the handler/modes that send it. Every other handler/mode returns `false`.

| Prefix | `OcleanBleManager` API → `g.d` method | Payload | Char | Supported | Reply |
|---|---|---|---|---|---|
| 0201 | `calibrationTime(addr)` → `B` → `L("")`; `calibrationTime(addr, timeString)` → `L` | 8 bytes datetime (§0201) | 85 | e0 e1 f0 f1 f2 g i0 i1 | STATE "OK" |
| 020E | `calibrationTime(addr)` → `B` | uint32 BE Unix seconds | 85 | i2 only | STATE "OK" |
| 0202 | `clearRunningDate` → `s0` | — | 85 | all nine | STATE "OK" |
| 0206 / 020B | `syncRunningScheme` → `H` | scheme (§0206) | 85 | all nine (i2 has its own layout) | STATE "OK" per packet |
| 0209 | `setRunningPattern` → `m0` | 1 byte: `01` on, `EC` (236) off | 85 | e0 f0 f1 f2 g i0 i1 | STATE "OK" |
| 020C | `setPreventSplash` → `L0` | 1 byte 01/00 | 85 | f1 f2 | STATE "OK" |
| 020D | `setAreaRemind` → `S` | 1 byte 01/00 | 85 | e0 f1 f2 g i0 i1 | STATE "OK" |
| 020F | `clearHeadData` → `F0` | — | 85 | e0 f2 g i0 i1 | STATE "OK" |
| 0211 | `setUserInfo` → `a0` | 4 bytes (§other) | 85 | e0 f1 f2 g i0 i1 | STATE "OK" |
| 0212 | `setOverPressure` → `G0` | 1 byte 01/00 | 85 | e0 e1 f1 (not A1D) f2 g i0 i1 | STATE "OK" |
| 0213 | `setBindingSuccess` → `i0` | 1 byte: `02` true, `03` false | 85 | e0 f2 g i0 i1 | STATE "OK" |
| 0213 | `syncRunningGears(gear, _)` → `w` | 1 byte gear | 85 | e1 only | STATE "OK" |
| 0215 | `getTotalPoint` → `K0` | — | 85 | f2 i1 | f2: STATE; i1: INFO |
| 0216 | `changeDeviceUILanguage` → `f0` | 1 byte language | 85 | e0 g i0 i1 | STATE "OK" |
| 0217 | `setRunningHeadMaxTime` → `x` | uint16, **BE** (e0 g i0 i1) / **LE** (f2) | 85 | e0 f2 g i0 i1 | STATE "OK" |
| 0221 | `changeDeviceTheme` → `j0` | 1 byte theme | 85 | i1 | STATE "OK" |
| 0222 | `setBrushPause` → `q0` | 1 byte 01/00 | 85 | e0 g i0 | STATE "OK" |
| 0223 | `setRaiseWake` → `N0` | 1 byte 01/00 | 85 | e0 g i0 | STATE "OK" |
| 0224 | `setFillBrush` → `y0` | 1 byte 01/00 | 85 | e0, g (0003 only) | STATE "OK" |
| 0225 | `setAutoMode` → `d0` | 1 byte 01/00 | 85 | e0, g (0003 only) | STATE "OK" |
| 0226 | `syncBaseGrowth` → `v0` | uint16 BE | 85 | g | STATE "OK" |
| 0227 | `clearGrowthIncrement` → `C0` | — | 85 | g | INFO `{tag,state}` |
| 0228 | `setRemindFestival` → `P0` | 1 byte 01/00 | 85 | g (0003 only) | STATE "OK" |
| 0229 | `syncNursingPlan` → `c0` | 2 schemes (§0229) | 85 | g | STATE "OK" |
| 0230 | `syncOverCross` → `D0` | 1 byte 01/00 | 85 | g (0003 needs FW ≥ 1.0.2.0) | STATE "OK" (`sources-simple/g/g.java:392-394`) |
| 0239 | `setRemindSwitch` → `R0` | 1 byte 01/00 | 85 | i2 only | STATE "OK" |
| 0240 | `setRunningSwitch` → `T0` | 1 byte 01/00 | 85 | i2 only | STATE "OK" |
| 0302 | `readDeviceInfo` → `W0` | `01` (wire `03 02 01`) | 85 | e0 e1 f0 f1 f2 g i0 i1 | `#`-framed settings (see 04) |
| 0303 | `readBatteryLevel` → `Q0` | — | 85 | all nine | `{status, capacity}` (see 04) |
| 0307 | `readRunningData` → `S0` | — | **89** | e0 e1 f0 f1 f2 g i0 i1 | `*B#` stream on fbb90 (see 05) |
| 0308 | `readRunningData` → `S0` | — | 85 | i2 | multi-packet running data |
| 0308 | `readGrowthIncrement` → `b1` | — | 85 | g | INFO `{tag, value, state}` |
| 0309 | `readDeviceInfo` → `W0` | — | 85 | i2 | INFO `{pNum, remindState}` |
| 0309 | `readOtaState` → `e1` | — | 85 | g | INFO `{batteryState, workState, buttonState}` |
| 030A | `readDeviceTime` → `a1` | — | 85 | i2 | INFO (device time) |
| 030B | `readHardwareInfo` → `c1` | — | 85 | i2 | INFO |
| 030D | `readDeviceStatus` → `Y0` | — | 85 | i2 | INFO `{status}` |
| 0313 | `readRunningGears` → `f1` | — | 85 | e1 only | INFO |
| 0214 | `syncWeatherInfo` → `P` | `23 n` + n×4 bytes | 85 | i1 (Y3/Y3T/Y3N only) | STATE "OK" |
| 02A0 | `showImagesData` → `i1` (`02`), `startDeviceUIImages` → `j1` (`00`), `syncDeviceUIData` → `F` | 1 byte / data | 85 | i1 | STATE "OK" per packet |
| 0723 | `writeHardwareInfo` → `N` | strings | 85 | i2 | INFO |

API → method resolution (static helper that calls the `g.d` method):

| API | Lambda | Helper → method |
|---|---|---|
| `calibrationTime(addr)` `OcleanBleManager.java:1099-1101` | `ag/d.java:44-45` | `OcleanBleManager.java:2629-2631` → `B` |
| `calibrationTime(addr, t)` `OcleanBleManager.java:2267-2270` | `ag/z.java:27-28` | `OcleanBleManager.java:2634-2636` → `L` |
| `clearRunningDate` `:1199-1201` | `ag/p.java:38-39` | `:2162-2164` → `s0` |
| `clearHeadData` `:1194-1196` | `ag/p.java:32-33` | `:2157-2159` → `F0` |
| `readBatteryLevel` `:1631-1633` | `ag/d.java:29-30` | `:378-380` → `Q0` |
| `readDeviceInfo` `:1641-1643` | `ag/p.java:26-27` | `:392-394` → `W0` |
| `readRunningData` `:1681-1683` | `ag/k.java:35-36` | `:449-451` → `S0` |
| `readRunningGears` `:1686-1688` | `ag/k.java:41-42` | `:454-456` → `f1` |
| `readGrowthIncrement` `:1661-1663` | `ag/k.java:29-30` | `:2394-2396` → `b1` |
| `readOtaState` `:1676-1678` | `ag/p.java:35-36` | `:2404-2406` → `e1` |
| `setAreaRemind` `:1793-1795` | `ag/i.java:33-34` | `:2282-2284` → `S` |
| `setOverPressure` `:1889-1891` | `ag/m.java:36-37` | `:326-328` → `G0` |
| `setBindingSuccess` `:1803-1805` | `ag/m.java:39-40` | `:2132-2134` → `i0` |
| `setBrushPause` `:1808-1810` | `ag/i.java:36-37` | `:311-313` → `q0` |
| `setRaiseWake` `:1899-1901` | `ag/s.java:41-42` | `:336-338` → `N0` |
| `setRunningPattern` `:1919-1921` | `ag/f.java:35-36` | `:359-361` → `m0` |
| `setRemindSwitch` `:1909-1911` | `ag/s.java:32-33` | `:2452-2454` → `R0` |
| `setRunningSwitch` `:1924-1926` | `ag/i.java:27-28` | `:364-366` → `T0` |
| `setRunningHeadMaxTime` `:1914-1916` | `ag/j0.java:27-28` | `:2137-2139` → `x` |
| `syncRunningScheme` `:2080-2083` | `ag/o.java:55-56` | `:2644-2646` → `H` |
| `syncNursingPlan` `:2043-2046` | `ag/t.java` (case 1) | `:2649-2651` → `c0` |
| `syncRunningGears` `:2070-2077` | inline `ag.p0` | `:2676-2678` → `w` |
| `setSchemeDiyName` `:1929-1932` | `ag/q.java:27-28` | `:2496-2498` → `b0` (no handler overrides it) |
| `setAutoMode` `:1798-1800` | `ag/m.java:33-34` | `:301-303` → `d0` |
| `setFillBrush` `:1874-1876` | `ag/i.java` default | `:321-323` → `y0` |
| `setPreventSplash` `:1894-1896` | `ag/f.java:33-34` | `:331-333` → `L0` |
| `setRemindFestival` `:1904-1906` | `ag/m.java` default | `:2351-2353` → `P0` |
| `syncOverCross` `:2049-2051` | `ag/s.java:29-30` | `:397-399` → `D0` |

## Per-command details

### 0201 – time calibration (`calibrationTime`)

| Item | Value | Source |
|---|---|---|
| Entry | `B()` calls `L("")` in e0/e1, every g/f mode, g, i0, i1 | `g/e.java:120-132`, `g/f.java:152-168`, `g/g.java:86-90`, `g/i.java:157-166` |
| Fallback | If `timeString` is empty or has odd length, `DateUtils.getDataTimeStringGMT()` is used | `g/e.java:190-192`, `g/g.java:141-143`, `g/i.java:364-366` |
| Encoding | `dexStringToBytes`: each 2 decimal digits → 1 byte (`Integer.parseInt`, *not* hex/BCD) | `com/ocleanble/lib/utils/ConverterUtils.java:127-143` |
| Wire | `02 01` + 8 bytes | `g/e.java:194-200` |
| Char | fbb85 | `g/e.java:200`, `g/g.java:151` |
| i2 | `L` → `super` → false (i2 uses 020E) | `g/i.java:391-392` |

Payload (offsets after prefix), built by `DateUtils.getDataTimeStringGMT()`
(`com/ocleanble/lib/utils/DateUtils.java:213-224`):

| Offset | Field | Range |
|---|---|---|
| 0 | year − 2000 (min 0) | 0–99 |
| 1 | month | 1–12 |
| 2 | day | 1–31 |
| 3 | hour | 0–23 |
| 4 | minute | 0–59 |
| 5 | second | 0–59 |
| 6 | weekday = `Calendar.DAY_OF_WEEK − 1` | 0 = Sunday … 6 = Saturday |
| 7 | time-zone index, 1-based into `timeZoneArray` | 1 = GMT-12:00, 14 = GMT+00:00, 15 = GMT+01:00, 16 = GMT+02:00 … 33 = GMT+13:00. Fallback 27 (= GMT+08:00) when the current offset string is not in the table |

Time zone details: the device's local calendar is used, despite the method
name "GMT" (`DateUtils.java:214`). The index is found by matching
`SimpleDateFormat("ZZZZ")` against the array (`DateUtils.java:131-155`, array
at `DateUtils.java:18`).

App call sites: connect queue item 17 (`androidx/appcompat/widget/l0.java:119-126`);
manual button `com/yunding/noopsychebrushforeign/databinding/InfoOtherPageImpl.java:153`.

### 020E – time calibration, BAIYAO_W1 (i2)

| Item | Value | Source |
|---|---|---|
| Entry | `B()` in i2 (default branch) | `g/i.java:167-176` |
| Payload | uint32 **big-endian** = `currentTimeMillis / 1000` (Unix seconds) | `g/i.java:169-172`; divisor `CAMERA_DEPRECATED_HAL = 1000` at `androidx/camera/camera2/internal/compat/a.java:12` |
| Char | fbb85 | `g/i.java:175` |
| Ack | STATE "OK" (020E is in the i2 ACK list) | `g/i.java:849-867`, `g/i.java:1638` |
| Other handlers | No `020E` anywhere in g/e, g/f, g/g (grep), and i0/i1 use 0201 | `g/i.java:159-166` |

### 0202 – clear stored sessions (`clearRunningDate`)

| Item | Value | Source |
|---|---|---|
| Method | `s0` | `OcleanBleManager.java:1199-1201`, `:2162-2164` |
| Wire | `02 02`, no payload, fbb85 | `g/e.java:403/407`, `g/f.java:464/468/472`, `g/g.java:297`, `g/i.java:834/838/842` |
| Supported | all nine handler/modes | same |
| Ack | STATE "OK" | ACK lists above |
| Call sites | connect queue item 19 (`com/yunding/noopsychebrushforeign/page/device/b.java:201` adds it, `androidx/appcompat/widget/l0.java:134-140` runs it); after every `0307` read whose reply has `size != 0` (`com/yunding/noopsychebrushforeign/page/device/OcleanDataService.java:730`, runnable `f8561v`, posted from the `readRunningData` listener's `onSucceed` at `OcleanDataService.java:350-370` when the local parser returns 1 or 2; not triggered by the cloud upload). `:686` is the same runnable class body as jadx inlines it for `f8557r`. That instance runs the `readDeviceInfo` branch, and it is never posted. Flow details: 02 | — |

### 0206 / 020B – set running scheme (`syncRunningScheme`)

The command pair is `{"0206", "020B"}` (`g/e.java:60/91`, `g/f.java:60/92/123`,
`g/g.java:58`, `g/i.java:65/100/128`). Builder for e0, e1, f0, f1, f2, g, i0, i1:
`androidx.fragment.app.q.x(scheme, cmds, mtu)` (`androidx/fragment/app/q.java:1078-1295`);
handler calls at `g/e.java:173/178`, `g/f.java:213/218/223`, `g/g.java:133`,
`g/i.java:265/270`. Returns `null` (→ error 103) when the scheme has no steps
(`q.java:1085-1088`, `g/d.java:637-638`).

Payload when `schemeType == 0` (`q.java:1093-1137`). Offsets after `0206`:

| Offset | Field | Encoding |
|---|---|---|
| 0 | pNum | `(byte) scheme.getPnum()` |
| 1 | n = step count | byte |
| 2 + 3k | voiceNum of step k | `parseInt(step.voiceNum)`, 0 if unparsable or outside 0–32 |
| 3 + 3k | gears of step k | byte |
| 4 + 3k | duration of step k | byte (no clamp) |
| 2 + 3n | inverterGear | 0 if outside 0–15 |
| 3 + 3n | inverterCycle | inverterGear ≥ 5: cycle if 0–240, 0 if cycle < 0, 5 if > 240; inverterGear < 5: 5 |

Payload when `schemeType != 0` (`q.java:1162-1272`): same header and per-step
layout, but the voice byte is derived:

- `hintType == 1` → 32.
- Otherwise it is mapped from the step's gear: 1→5, 2→6, 3→7, 4→8, 5→17, 6→18, 7→19, 8→20, 9→21, 10→22, 11→23, 12→24, any other → 0 (`q.java:1176-1260`).

The jadx output of this switch is damaged; `sources-simple/androidx/fragment/app/q.java:1174-1247` confirms the mapping and that each case writes the voice byte of its own step. Trailer: `0`, `5` (`q.java:1271-1272`).

Splitting (`q.java:1138-1160`, `q.java:1273-1294`):

| Case | Packets |
|---|---|
| total ≤ MTU − 3 | one packet `0206` + payload |
| total > MTU − 3 | packet 1 = first 16 wire bytes + `2A 2B` (`*+`), 18 bytes; packet 2 = `020B` + remaining wire bytes from offset 16 |

**i2 (BAIYAO_W1)** builds its own layout (`g/i.java:272-341`). Wire offsets
(prefix included):

| Wire byte | Content |
|---|---|
| 0–1 | `0206` |
| 2 | pNum |
| 3 | step count |
| 4 + 3k | duration (clamped to 255) |
| 5 + 3k | gears |
| 6 + 3k | totalTime (clamped to 255) for k = 0, else 0 |

It uses the same 16 + `*+` / `020B` split.

Ack: each packet expects STATE "OK" (0206/020B are in every ACK list).
App call sites: plan module, e.g.
`com/oclean/module/plan/page/custom/b.java:149`,
`com/oclean/module/plan/page/recommend/ToRecommendActivity.java:87`,
`com/oclean/module/plan/page/all/a.java:63`, `com/oclean/module/plan/page/all/c.java:74`,
`uf/b.java:72`.

**DIY name** (`setSchemeDiyName` → `b0`): no handler overrides it, so it is never sent (`g/d.java:445-449`).

### 0209 – "Wake-up mode" (`setRunningPattern`)

| Item | Value | Source |
|---|---|---|
| Payload | 1 byte: true → `0x01`, false → `0xEC` (236) | `g/e.java:375`, `g/f.java:438/445/452`, `g/g.java:279`, `g/i.java:723/730` |
| Supported | e0, f0, f1, f2, g, i0, i1 | `g/e.java:369-380`, `g/f.java:432-457`, `g/g.java:275-282`, `g/i.java:717-735` |
| Not supported | e1 (`super.m0` → false), i2 | `g/e.java:378-379`, `g/i.java:733-734` |
| UI | `DeviceInfoPageImpl.java:381` sends `!current` | `com/yunding/noopsychebrushforeign/databinding/DeviceInfoPageImpl.java:381` |
| Label | "Wake-up mode" (`device_info_text_wakeUpMode`) | `../resources/res/values/strings.xml:598` |
| Readback | 0302 `brushMode = byte != 236` (see 04) | `g/e.java:611`, `g/e.java:649` |

### 020D – area remind (`setAreaRemind`)

| Item | Value | Source |
|---|---|---|
| Payload | 1 byte `W(b)`: true → 1 (`f10189t`), false → 0 | `g/d.java:380-382`, `g/d.java:114` |
| Supported | e0, f1, f2, g, i0, i1 | `g/e.java:252-263`, `g/f.java:335-353`, `g/g.java:186-193`, `g/i.java:495-513` |
| Not supported | e1, f0, i2 | `g/e.java:261-262`, `g/f.java:351-352`, `g/i.java:511-512` |
| UI | `DeviceInfoPageImpl.java:394` | `com/yunding/noopsychebrushforeign/databinding/DeviceInfoPageImpl.java:394` |
| Readback | 0302 `areaRemind` (see 04) | `g/e.java:649` |

### 020F – brush-head reset (`clearHeadData`)

| Item | Value | Source |
|---|---|---|
| Wire | `02 0F`, no payload, fbb85 | `g/e.java:139`, `g/f.java:175`, `g/g.java:115`, `g/i.java:224/228` |
| Supported | e0, f2, g, i0, i1 | same |
| Not supported | e1, f0, f1, i2 | `g/e.java:141-142`, `g/f.java:177-178`, `g/i.java:230-231` |
| Ack | Reply on fbb86 with prefix `020F`. The last two payload bytes must be ASCII `"OK"`, otherwise error 78 (0x4e). No reply within `receiveTimeout` (15 s in the app) → timeout −102 (0x51). This is the generic `g/b` logic, not specific to 020F | `g/b.java:71-100`; 020F in the ACK lists |
| UI | Brush-head page | `com/yunding/noopsychebrushforeign/page/device/ui/brush_head/BrushHeaderActivity.java:101` |

### 0212 – over-pressure alarm (`setOverPressure`)

| Item | Value | Source |
|---|---|---|
| Payload | 1 byte `W(b)` (1/0) | `g/e.java:153/160`, `g/f.java:192/199`, `g/g.java:124`, `g/i.java:242/249` |
| Supported | e0, e1, f1, f2, g, i0, i1 | `g/e.java:147-165`, `g/f.java:183-205`, `g/g.java:120-127`, `g/i.java:236-255` |
| Exception | f1 returns false when `deviceType.protocol == 18` (`OCLEAN_A1D`, "OCLEANA1d") | `g/f.java:187-189`, `com/ocleanble/lib/device/DeviceType.java:174` |
| Not supported | f0, i2 | `g/f.java:202-203`, `g/i.java:252-253` |
| UI | `DeviceInfoPageImpl.java:407` | `com/yunding/noopsychebrushforeign/databinding/DeviceInfoPageImpl.java:407` |
| Readback | 0302 `overPressure` (see 04) | `g/e.java:649` |

### 0213 – binding confirm (`setBindingSuccess`) / gear (`syncRunningGears`, e1)

| Variant | Payload | Supported | Source |
|---|---|---|---|
| `setBindingSuccess(b)` → `i0` | 1 byte `p(b)`: true → `0x02` (`f10187r`), false → `0x03` (`f10188s`) | e0, f2, g, i0, i1 | `g/d.java:590-592`, `g/d.java:112-113`; `g/e.java:354-366`, `g/f.java:417-429`, `g/g.java:265-272`, `g/i.java:650-669` |
| `syncRunningGears(gear, _)` → `w` | 1 byte = gear (2nd int ignored) | e1 only | `g/e.java:1020-1032` |

- Not supported for `i0`: e1, f0, f1, i2 (`g/e.java:363-364`, `g/f.java:426-427`, `g/i.java:666-667`).
- Not supported for `w`: every handler except e1 (`g/d.java:741-744`).
- Call sites: binding in connect queue item 22 (`androidx/appcompat/widget/l0.java:157-163`). Gear: `rg/a.java:87`, `com/oclean/library/widget/xtc/CustomPowerSeekbar.java:188`.

### 0217 – brush-head limit (`setRunningHeadMaxTime`)

| Handler | Encoding | Source |
|---|---|---|
| e0 | uint16 **big-endian** | `g/e.java:1035-1046` |
| g | uint16 **big-endian** | `g/g.java:768-775` |
| i0, i1 | uint16 **big-endian** | `g/i.java:1719-1737` |
| f2 | uint16 **little-endian** | `g/f.java:1611-1622` |
| e1, f0, f1, i2 | not supported | `g/e.java:1044-1045`, `g/f.java:1620-1621`, `g/i.java:1735-1736` |

The value is cast `(short) i9`, so no range check (`g/e.java:1041`). The app never calls
`setRunningHeadMaxTime`: grep finds no caller outside `OcleanBleManager.java:1914`.
Readback: 0302 `headMaxTimeLong` (see 04). The unit is not stated in the APK.

### 0222 – "Toothbrush paused" (`setBrushPause`)

| Item | Value | Source |
|---|---|---|
| Payload | 1 byte 01/00 | `g/e.java:390`, `g/g.java:289`, `g/i.java:821` |
| Supported | e0, g, i0 | `g/e.java:384-396`, `g/g.java:285-292`, `g/i.java:815-827` |
| Not supported | e1, every g/f mode, i1, i2 | `g/e.java:393-394`, `g/i.java:824-825`; g/f has no `q0` |
| UI | `DeviceInfoPageImpl.java:316` sends `!current` | `com/yunding/noopsychebrushforeign/databinding/DeviceInfoPageImpl.java:316` |
| Label | `device_info_text_brush_suspend` = "Toothbrush paused" | `../resources/res/values/strings.xml:540` |
| Readback | 0302 `brushPause` (see 04) | `g/e.java:603`, `g/e.java:649` |

### 0223 – "Lift toothbrush to wake up" (`setRaiseWake`)

| Item | Value | Source |
|---|---|---|
| Payload | 1 byte 01/00 | `g/e.java:228`, `g/g.java:160`, `g/i.java:423` |
| Supported | e0, g, i0 | `g/e.java:222-234`, `g/g.java:156-163`, `g/i.java:417-429` |
| Not supported | e1, every g/f mode, i1, i2 | `g/e.java:231-232`, `g/i.java:426-427`; g/f has no `N0` |
| UI | `DeviceInfoPageImpl.java:329` | `com/yunding/noopsychebrushforeign/databinding/DeviceInfoPageImpl.java:329` |
| Label | `device_info_text_lift_the_wake_up` | `../resources/res/values/strings.xml:570` |
| Readback | 0302 `raiseWake` (see 04) | `g/e.java:604`, `g/e.java:649` |

### 0239 / 0240 – remind switch / running switch (i2 only)

| Cmd | API → method | Payload | Supported | Source |
|---|---|---|---|---|
| 0239 | `setRemindSwitch` → `R0` | 1 byte 01/00 | i2 | `g/i.java:480-492` |
| 0240 | `setRunningSwitch` → `T0` | 1 byte 01/00 | i2 | `g/i.java:536-548` |

No other handler overrides `R0`/`T0` (`g/d.java:333-336`, `g/d.java:353-356`).
The app never calls `setRemindSwitch` or `setRunningSwitch`: grep finds no caller outside `OcleanBleManager.java`.

### Other device-page switches

All take 1 byte 01/00 on fbb85. UI calls in `com/yunding/noopsychebrushforeign/databinding/DeviceInfoPageImpl.java`.

| Cmd | API → method | Supported | Source | UI line |
|---|---|---|---|---|
| 020C | `setPreventSplash` → `L0` | f1, f2 | `g/f.java:294-313` | 420 |
| 0224 | `setFillBrush` → `y0` | e0; g only if `OCLEAN_0003` | `g/e.java:1050-1062`, `g/g.java:778-788` | 342 |
| 0225 | `setAutoMode` → `d0` | e0; g only if `OCLEAN_0003` | `g/e.java:312-324`, `g/g.java:235-245` | 355 |
| 0228 | `setRemindFestival` → `P0` | g only if `OCLEAN_0003` | `g/g.java:166-176` | 368 |
| 0230 | `syncOverCross` → `D0` | g; for `OCLEAN_0003` only when FW ≥ 1.0.2.0 (`f10218x`) | `g/g.java:70`, `g/g.java:100-110` | 433 |

### Scheme-related writes besides 0206

| Cmd | API | Payload | Supported | Source |
|---|---|---|---|---|
| 0229 | `syncNursingPlan(list)` → `c0` | exactly 2 schemes, otherwise `null`. Data: for i = 1, 2: `i`, pNum, stepCount, then per step `00`, gears, duration. Packet header `0229`, seq (1-based), total data len, chunk len; ≤ 15 data bytes per packet, single packet if total ≤ 20 bytes | g | `g/g.java:227-232`, `androidx/fragment/app/q.java:32-104` |
| — | `setSchemeDiyName` → `b0` | never sent | none | `g/d.java:445-449` |

`syncNursingPlan` has no caller in the app (grep).

### Query commands

| Cmd | Wire | Char | Supported | Reply | Source |
|---|---|---|---|---|---|
| 0302 | `03 02 01` | fbb85 | e0 e1 f0 f1 f2 g i0 i1 | `#`-framed settings, reassembled by `w.a`; JSON with date/time/tz, pNum, switches, head counters, language, theme (layout: 04) | `g/e.java:282-294`, `g/f.java:376-392`, `g/g.java:203-207`, `g/i.java:551-560`; parse `g/e.java:590-656` |
| 0303 | `03 03` | fbb85 | all nine | `{status: payload[0], capacity: payload[3]}`, both read only when payload ≥ 4 bytes (see 04) | `g/e.java:237-249`, `g/f.java:316-332`, `g/g.java:179-183`, `g/i.java:461-477`; parse `g/e.java:658-671` |
| 0307 | `03 07` | **fbb89** | e0 e1 f0 f1 f2 g i0 i1 | `*B#` multi-packet stream on fbb90 via `w.b` (see 05) | `g/e.java:267-279`, `g/f.java:357-373`, `g/g.java:196-200`, `g/i.java:517-526`; parse `g/e.java:680-688` |
| 0308 | `03 08` | fbb85 | i2 (`readRunningData`) | multi-packet running data (`o1`, `x.a`) | `g/i.java:527-529`, `g/i.java:797-812`, `g/i.java:1656-1659` |
| 0308 | `03 08` | fbb85 | g (`readGrowthIncrement`) | `{tag: uint64 BE payload[2..9], value: uint16 BE payload[0..1], state}` | `g/g.java:220-224`, `g/g.java:572-579` |
| 0309 | `03 09` | fbb85 | i2 (`readDeviceInfo`) | `{pNum: payload[0], remindState: payload[1] == 1}` | `g/i.java:561-564`, `g/i.java:1661-1680` |
| 0309 | `03 09` | fbb85 | g (`readOtaState`) | `{batteryState: p[0], workState: p[1], buttonState: p[2]}` | `g/g.java:248-252`, `g/g.java:582-588` |
| 0313 | `03 13` | fbb85 | e1 (`readRunningGears`) | INFO hex | `g/e.java:342-351` |
| 030A / 030B / 030D | `03 0A` / `03 0B` / `03 0D` | fbb85 | i2 | device time (uint32 BE × 1000), hardware info, `{status}` | `g/i.java:604-625`, `g/i.java:570-579`, `g/i.java:1682-1700` |

App use of the queries: `readDeviceInfo` (connect queue, `androidx/appcompat/widget/l0.java:118`; sync loop `OcleanDataService.java:674/718`; brush-head page `BrushHeaderActivity.java:64`), `readBatteryLevel` (`l0.java:133`), `readRunningData` (`OcleanDataService.java:1863`), `readGrowthIncrement` (`OcleanDataService.java:1880`), `readRunningGears` (`l0.java:179`), `readOtaState` (`tg/b.java:211`).

**Note on 0307 on fbb86:** the base class `g/d.e0` handles a reply with prefix `0307` on the read characteristic as an ASCII `INFO` string (`g/d.java:491-495`). Only `*B#` data on fbb90 goes through `w.b` (`g/e.java:680-688`).

### Other commands (not used by the integration)

| Cmd | API → method | Payload | Supported | Source |
|---|---|---|---|---|
| 0211 | `setUserInfo(birthday, i)` → `a0` | 4 bytes from `DateUtils.getBirthdayInfo`: [0] = i clamped 0–2, [1] = age clamped 3–18, [2] = birth month (1–12), [3] = birth day of month (`sources-simple/com/ocleanble/lib/utils/DateUtils.java:27-50,76-100`) | e0 f1 f2 g i0 i1 | `g/e.java:297-309`, `com/ocleanble/lib/utils/DateUtils.java:70-94` |
| 0215 | `getTotalPoint` → `K0` | — | f2, i1 | `g/f.java:230-239`, `g/i.java:347-356` |
| 0216 | `changeDeviceUILanguage(n)` → `f0` | 1 byte | e0 g i0 i1 | `g/e.java:327-339`, `g/g.java:255-262`, `g/i.java:628-647`; mapping `ag/g0.java:30-31` → `OcleanBleManager.java:2546-2548` |
| 0221 | `changeDeviceTheme(n)` → `j0` | 1 byte | i1 | `g/i.java:687-699` |
| 0226 | `syncBaseGrowth(n)` → `v0` | uint16 BE | g | `g/g.java:758-765` |
| 0227 | `clearGrowthIncrement` → `C0` | — | g | `g/g.java:93-97`, reply `g/g.java:468-473` |
| 0214 | `syncWeatherInfo` → `P` | `0x23`, n (≤ 4), n × {weatherDay, tempDay, weatherNight, tempNight} | i1 for Y3/Y3T/Y3N only | `g/i.java:432-458` |
| 02A0 | `showImagesData` / `startDeviceUIImages` / `syncDeviceUIData` | `02` / `00` / image data | i1 | `g/i.java:672-714`, `g/i.java:182-216` |
| 0723 | `writeHardwareInfo` → `N` | hardware/serial | i2 | `g/i.java:397-414` |
| 09EDEF | `resetDevice` → base `d.I1111llI1` | — | base class, every handler (fbb85) | `g/d.java:226-229`, `OcleanBleManager.java:1748-1750` → `ag/r.java:23-24` → `OcleanBleManager.java:464-466`; UI `com/yunding/noopsychebrushforeign/page/device/ui/info/d.java:20` |
| 0307 (fbb85) | `readFirmwareVersion` → base `d.I1111l11I1` | — | base class only, no caller in the app | `g/d.java:221-224`, `OcleanBleManager.java:1656-1658` |

## Contradictions with CLAUDE.md

1. **0313 is used by a supported handler.** CLAUDE.md ("Extended command set") says `0313` is only used by handlers for the generic models 0008/0009/000E/000F. In 4.0.8, `g/e` mode 1 (A1E/A1F) sends `0313` for `readRunningGears` (`g/e.java:342-351`). The app calls it in connect queue item 32 (`androidx/appcompat/widget/l0.java:173-179`). That claim was probably based on 4.0.4.
2. **TYPE0 `020E` / `0308` / `0309` are not in the supported handlers.** CLAUDE.md's data flow uses `020E` + BE timestamp for calibration, `0308` as the session query and `0309` for pagination ("TYPE0"). In 4.0.8 the four BLE handlers do this instead:
   - `020E` (uint32 BE Unix seconds) is sent only by `g/i` mode 2 (BAIYAO_W1) (`g/i.java:167-176`).
   - `0308` is a running-data query only in `g/i` mode 2 (`g/i.java:527-529`). In `g/g` it is `readGrowthIncrement` (`g/g.java:220-224`).
   - `0309` is never a pagination command. In `g/i` mode 2 it reads `{pNum, remindState}` (`g/i.java:1661-1680`). In `g/g` it reads battery/work/button state (`g/g.java:582-588`).

   The TYPE0 path cannot be traced to e/f/g/i in this APK version.
3. **020F ACK is generic.** CLAUDE.md presents the `020F` + `"OK"` wait (`g/b.java:71-96`) as 020F-specific. The `g/b` logic applies to **every** command: all handler calls pass `wait=true`, and every prefix in a handler's ACK list must answer `"OK"` (`g/b.java:71-100`, ACK lists above). The timeout is the app's `receiveTimeout` = 15000 ms (`OcleanApplication.java:75`). This is a refinement rather than a conflict.
4. **0213 is not always "binding".** For A1E/A1F (`g/e` mode 1), `0213` + 1 byte is `syncRunningGears` (gear level), and `setBindingSuccess` is unsupported there (`g/e.java:1020-1032`, `g/e.java:363-364`). CLAUDE.md only describes `0213 02` (binding). This is not a direct conflict.
5. **No 0217 on `g/f` mode 0 either.** CLAUDE.md lists the A1 family (`g/f` mode 1, `g/e` mode 1) as lacking `0217`. `g/f` mode 0 (0002) and `g/i` mode 2 lack it as well (`g/f.java:1611-1622`, `g/i.java:1719-1737`). This is an omission, not a conflict.

## Open points

- Resolved: i0 and i1 have different ACK sets (table above; `sources-simple/g/i.java:1217-1325` vs. `:1708-1726,1907-1937`, exits checked in `jadx -m fallback`).
- Resolved: `g/g` acks `0230` with STATE "OK" (`sources-simple/g/g.java:392-394`).
- Resolved: the gear→voice mapping for `schemeType != 0` (`androidx/fragment/app/q.java:1176-1260`, damaged: `continue` before assignments) is confirmed by `sources-simple/androidx/fragment/app/q.java:1174-1247`: `hintType == 1` → 32 (`:1180-1181`), else the switch maps gear 1→5, 2→6, 3→7, 4→8, 5→17, 6→18, 7→19, …, 12→24, default 0 (`:1194-1247`); every case ends in the shared block that writes voice, gear, duration to bytes `4+3k`, `5+3k`, `6+3k` of the command (`:1184-1188`, i.e. offsets `2+3k`, `3+3k`, `4+3k` after the prefix).
- `0211` bytes [2]/[3] are birth month / day (resolved, see §Other commands). The `0216`/`0221` value ranges are not resolved here.
- The unit of the `0217` value (minutes vs. days) cannot be determined from the APK, because the setter is never called. See CLAUDE.md for the **[empirical]** (issue #172) argument for minutes.
- Semantics of "Wake-up mode" (`0209`, 01/EC): only the label exists (`../resources/res/values/strings.xml:598`).
- `syncBrushArea` → `E`, `readCounterModel` → `U0`, `syncCounterModel` → `X0`, `readRunningState` → `g1` and `readAreaState` → `O0` are not overridden by e/f/g/i, so these handlers never send them (`g/d.java`). Their wire bytes are not documented here.
