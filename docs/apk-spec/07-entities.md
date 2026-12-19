# 07 – Entities, callbacks and utilities

Source: APK 4.0.8, paths relative to `apk/oclean-project-4.0.8/sources/`.
Every row cites `file.java:line`. Byte offsets are 0-based. In the wire
tables in this file, offsets are **relative to the start of the written
packet, including the 2-byte command** (column "pkt off"), unless a table
says otherwise.

Scope: the data classes of the BLE library (`com/ocleanble/lib/entity`), the
callback interfaces, `DateUtils` (time encodings on the wire), `BrushAreaType`
(zone order), preset vs. DIY programme numbers (pNum), and the app's
session-record entity `BrushRecordEntity`.

---

## 1. `BrushScheme` – brushing programme sent to the brush

`com/ocleanble/lib/entity/BrushScheme.java` (Kotlin data class, all fields mutable).

| Field | Type | Default | Meaning / use on the wire | Cite |
|---|---|---|---|---|
| `pnum` | int | 0 | Programme number. Written as 1 byte at pkt off 2 of the scheme command | `BrushScheme.java:16`, `androidx/fragment/app/q.java:1101` |
| `totalTime` | int | 0 | Total programme length (s). Not used by `q.x` (the encoder of g/e, g/f, g/g, g/i modes 0/1). Only g/i mode 2 (BAIYAO_W1) writes it (clamped to 255) | `BrushScheme.java:19`, `g/i.java:285-288` |
| `schemeType` | int | 0 | Selects the step encoding in `q.x`: `0` = voice-number encoding, anything else = hint-type encoding (see 1.2). Every app caller sets `1` | `BrushScheme.java:17`, `androidx/fragment/app/q.java:1093`; callers `com/oclean/module/plan/page/recommend/ToRecommendActivity.java:79`, `com/oclean/module/plan/page/all/a.java:55`, `com/oclean/module/plan/page/custom/b.java:96` |
| `cleanPower` | int | 0 | Set from `schemeClearingFlag` by the callers; **never read by any encoder** (no `getCleanPower()` call in `g/` or `q.java`) | `BrushScheme.java:12`, `ToRecommendActivity.java:74` |
| `inverterGear` | int | 0 | Only in the `schemeType == 0` branch: written after the steps, clamped to 0..15 (else 0) | `BrushScheme.java:15`, `q.java:1126-1128` |
| `inverterCycle` | int | **5** | Only in the `schemeType == 0` branch: written as last byte; value used only if `inverterGear >= 5` and `0 <= cycle <= 240` (cycle < 0 → 0), otherwise 5 | `BrushScheme.java:14`, `BrushScheme.java:206`, `q.java:1129-1137` |
| `hintType` | int | 0 | Only in the `schemeType != 0` branch: `1` → every step's hint byte = 32; otherwise hint byte from the gear (table 1.3) | `BrushScheme.java:13`, `q.java:1171-1176`, `q.java:1259` |
| `steps` | `List<BrushSchemeStep>` | null | Programme steps. Null/empty → encoder returns null (nothing sent) | `BrushScheme.java:18`, `q.java:1085-1088` |

No-arg constructor = all defaults above (`BrushScheme.java:21-23`, `BrushScheme.java:205-207`).

### 1.1 `BrushSchemeStep`

`com/ocleanble/lib/entity/BrushSchemeStep.java` (immutable data class).

| Field | Type | Default | Meaning | Cite |
|---|---|---|---|---|
| `duration` | int | 0 | Step length in seconds; written as 1 byte (truncated by `(byte)` cast; g/i mode 2 clamps to 255) | `BrushSchemeStep.java:10`, `q.java:1121`, `g/i.java:304-308` |
| `gears` | int | 0 | Intensity gear (1..12 in the hint mapping); written as 1 byte | `BrushSchemeStep.java:11`, `q.java:1120` |
| `voiceNum` | String | `"0"` | Voice prompt number, parsed with `Integer.parseInt`; only used when `schemeType == 0`; out of 0..32 or unparsable → 0 | `BrushSchemeStep.java:12`, `BrushSchemeStep.java:89`, `q.java:1107-1118` |

### 1.2 Wire encoding `q.x(scheme, command, mtu)` (g/e, g/f, g/g, g/i modes 0/1)

All four handlers call `H(scheme)` → `q.x(scheme, {"0206","020B"}, mtu)`:
`g/e.java:168-179` (command array `g/e.java:60`), `g/f.java:208-224` (`g/f.java:60`),
`g/g.java:130-133` (`g/g.java:58`), `g/i.java:258-268` (`g/i.java:65`).
Public entry: `OcleanBleManager.syncRunningScheme` → `d.H` (`com/ocleanble/lib/OcleanBleManager.java:2080-2083`, `:2644-2646`).

Logical frame (N = number of steps, length = 3N + 6), pkt off includes the command:

| pkt off | Size | `schemeType == 0` | `schemeType != 0` (what the app sends) | Cite |
|---|---|---|---|---|
| 0-1 | 2 | `02 06` | `02 06` | `q.java:1099-1100`, `q.java:1167-1168` |
| 2 | 1 | pNum | pNum | `q.java:1101`, `q.java:1169` |
| 3 | 1 | N | N | `q.java:1102`, `q.java:1170` |
| 4+3k | 1 | voiceNum of step k (0..32) | hint byte (table 1.3) | `q.java:1119`, `q.java:1263` |
| 5+3k | 1 | gears | gears | `q.java:1120`, `q.java:1264` |
| 6+3k | 1 | duration (s) | duration (s) | `q.java:1121`, `q.java:1265` |
| 3N+4 | 1 | inverterGear (0..15) | `0` | `q.java:1128`, `q.java:1271` |
| 3N+5 | 1 | inverterCycle (see table 1) | `5` | `q.java:1137`, `q.java:1272` |

Split: if the frame length ≤ MTU − 3 (`MtuSize.DEFAULT` = 23 → 20 bytes,
`MAXIMUM` = 123 → 120; `com/ocleanble/lib/device/MtuSize.java:8-9`), one packet
(`q.java:1138-1145`, `q.java:1273-1277`). Otherwise two packets
(`q.java:1146-1160`, `q.java:1279-1294`):

| Packet | Content |
|---|---|
| 1 (18 bytes) | frame bytes 0-15, then `2A 2B` (`*+`) |
| 2 (3N − 8 bytes) | `02 0B`, then frame bytes 16 … end |

### 1.3 Hint byte per gear (`schemeType != 0`, `hintType != 1`)

From `q.java:1176-1259` (the normal jadx output is garbled with `continue`
statements). Confirmed by `sources-simple/androidx/fragment/app/q.java:1173-1238`:
each case sets the hint byte of its own step, then the shared block writes
[hint, gear, duration]. Identical to the duplicate table the custom-plan
page builds, `com/oclean/module/plan/page/custom/b.java:100-143`.

| gears | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | other |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| hint byte | 5 | 6 | 7 | 8 | 17 | 18 | 19 | 20 | 21 | 22 | 23 | 24 | 0 |

`hintType == 1` → hint byte 32 for every step (`q.java:1258-1259`).

### 1.4 g/i mode 2 (BAIYAO_W1) – different layout

`g/i.java:270-336`: `02 06`, pNum, N, then per step `duration` (≤255), `gears`,
and `totalTime` (≤255) in the first step / 0 in the others; no trailing
inverter bytes. Not used by the supported families.

### 1.5 Nursing plan `0229` (`q.A`)

`q.A(List<BrushScheme>)` (`androidx/fragment/app/q.java:32-105`) encodes exactly two
schemes as `0229` + packet index + total length + chunk length; per scheme:
index (1/2), pNum, step count, then per step `00`, gears, duration. Used only by
handlers `g/b0`, `g/r`, `g/g`, `g/v0` (`g/g.java:230`, `g/b0.java:345`, `g/r.java:348`, `g/v0.java:518`).
Of the supported handlers only `g/g` implements it.

---

## 2. Preset vs. DIY programme numbers (pNum)

| Rule | Where | Effect | Cite |
|---|---|---|---|
| `pNum < 230` → preset, `>= 230` → DIY | session import, `og/a.java` (all three modes) | preset: `schemeType = 1`, scheme looked up in public `BrushPlanEntity` table (`h()`); DIY: `schemeType = 2`, looked up in user `CustomPlanEntity` table (`f()`) | `og/a.java:110-118`, `og/a.java:240-247`, `og/a.java:372-378` |
| same rule | inline session import in `OcleanDataService` | same | `com/yunding/noopsychebrushforeign/page/device/OcleanDataService.java:940`, `:1196`, `:1371`, `:1561` |
| `pNum > 230` → DIY (**strict**) | device settings → stored `device_scheme_type` | `9` if device reports `schemeType == 1`, else `2` if pNum > 230, else `1`; for profiles YD000C/YD0012/YD0013: `6` if pNum > 230 else `5` | `OcleanDataService.java:1731-1745`, `vc/b.java:74-77` |
| `pNum > 230` (**strict**) | custom-plan page, highlights the active DIY plan | only when `device_scheme_type == 2` | `com/oclean/module/plan/page/custom/f.java:81-89` |

pNum exactly 230 is DIY for the session import but preset for the settings /
plan-page check (inconsistency inside the APK).

Scheme lookup with fallbacks (`og/b.java`):

| Step | Preset `h()` | DIY `f()` |
|---|---|---|
| 1 | `BrushPlanEntity` by (pNum, device type) (`og/b.java:772`) | `CustomPlanEntity` by (pNum, MAC) (`og/b.java:623`) |
| 2 | by (stored current pNum `scheme_pnum<mac>`, type) (`og/b.java:781`, `vc/b.java:51-52`) | by (stored current pNum, MAC) (`og/b.java:631`) |
| 3 | by (pNum 0, type) (`og/b.java:783`, `:799`) | – |
| Sets | `schemeId`, `schemeTitle`, `planTimeLong = plan.times` (`og/b.java:828-830`) | `schemeId`, `schemeTitle`, `timeLong = Σ step lengthTime` (`og/b.java:657-662`) |
| Returns | string of distinct gear levels `(gears−1)/4+1` (`og/b.java:818`) | same (`og/b.java:646`) |

If `schemeId` stays empty, the record goes to `ErrorBrushRecordEntity`
instead of `BrushRecordEntity` (`og/a.java:420-430`).

---

## 3. `BrushRecordEntity` – stored session

`com/oclean/library/db/entity/user/BrushRecordEntity.java` (fields `:21-65`).
Two fill paths: (a) local import from the BLE record JSON (handler → JSON →
`OcleanDataService` → `og.*`), (b) download from the cloud via `copyData`
(`BrushRecordEntity.java:315-350`, from `BrushRecordResult`).

### 3.1 Which importer fills it (by `DeviceType`)

`OcleanDataService.java:799-1473` (switch map `:147-313`).

| DeviceType | Importer | Cite |
|---|---|---|
| A1, A1A–A1D | `og.a` mode 0 (local A1 score, see 06) | `OcleanDataService.java:831-841`, `:169-185` |
| A1E, A1F | `og.e` mode 1 | `:842-848`, `:189-193` |
| Y3, Y3S, Y3M, Y3D, **Y3P**, Y3T, Y3MT, Y3N, Y3MN, Y3MTN, **Y3PD**, Y3MD, R3L, Y3D1 | `og.a` mode 2 → `default` branch | `:849-869`, `:197-249`, `og/a.java:307` |
| Y5 | `og.a` mode 3, processed inline | `:870-874`, `:253` |
| **0001**, Y3D2, **0004**, 0005, 0006, 0007, **000A**, **000B** | inline, `og.d` helpers | `:1291-1302`, `:281-309` |
| **0003** | inline, `og.c` mode 2 | `:1469-1473`, `:313` |

### 3.2 Field list

"Local (Y3 family)" = `og/a.java` default branch (`:307-462`); JSON keys are
the ones the handler puts into the record JSON (see 05).

| Field | Type | Local (Y3 family) | Cloud (`copyData`) | Meaning |
|---|---|---|---|---|
| `_id` | int | DB autoincrement | – | local row id |
| `id` (`@b("Id")`) | String | – | arg `str` (`:317`) | cloud id |
| `localId` | String | random id (`og/a.java:414`) | `appLocalId` (`:322`) | app-side id |
| `date` | String | JSON `date` `yyyy-MM-dd` (`og/a.java:391`) | parsed from cloud date in GMT+08:00 (`:384`, `:398`) | session date |
| `timer` | String | JSON `time` `HH:mm:ss` (`og/a.java:392`) | same (`:398`) | session time |
| `amorpm` | int | 1 if hour < 12 else 2 (`og/a.java:393`) | same rule (`:398`) | AM/PM |
| `second` | int | seconds part of `time` (`og/a.java:394`) | – | |
| `schemeId` / `schemeTitle` | String | from `h()`/`f()` (sect. 2) | `schemeId` (`:325`) / arg (`:327`) | programme |
| `schemeType` | int | 1 preset / 2 DIY (`og/a.java:373-377`) | `schemeType` (`:326`) | |
| `planTimeLong` | int | plan `times` (preset only, `og/b.java:830`) | `schemeTimeLong` (`:343`) | planned length |
| `planType` | int | – | `nurseSchemeNum` (`:342`) | |
| `timeLong` | int | JSON **`validDuration`** (`og/a.java:323`, `:379`); `duration` is read and discarded (`og/a.java:322`) | `timeLong` (`:334`) | brushed seconds |
| `score` | int | JSON `score`, clamped ≤ 100 (`og/a.java:389`) | `score` (`:329`) | |
| `speckle` | int | = score, clamped ≤ 100 (`og/a.java:388`) | `speckle` (`:336`) | |
| `clean` | int | `min(score + round(random()*2) + 1, 100)` (`og/a.java:399-400`) | `clean` (`:335`) | coverage % shown in the app |
| (short-session rule) | – | if `timeLong <= 5`: `clean = 0`, `score = 1` (`og/a.java:401-403`) | – | |
| `isValid` (`@b("IsValid")`) | int | 1 if `score > 1` and `validDuration >= 15`, else 2 (`og/a.java:390`) | `isValid` (`:331`) | |
| `pressure` | int | JSON `pressureCode`, clamped ≤ 100 (`og/a.java:326`, `:380-383`) | `pressure` (`:332`) | |
| `gesture` | int | JSON `gestureCode`, clamped ≤ 100 (`og/a.java:324`, `:384-387`) | `gesture` (`:333`) | |
| `gestureArray` | String | JSON `gestureArray` (`og/a.java:367`) | **`time12`** (`:339`) | per-zone values, `#`-separated (split on `#` in `xg/a.java:46-47`) |
| `powerArray` | String | JSON `powerArray` (`og/a.java:368`) | **`pressure12`** (`:340`) | per-zone values |
| `pressureRatio` | String | JSON `pressureRatio` (`og/a.java:369`), 5 ints split on `#` (`og/a.java:347-365`) | `pressureRatio` (`:341`) | pressure buckets |
| `point` | int | – | `point` (`:330`) | |
| `y3_Point` | int | JSON `point` (`og/a.java:321`, `:413`) | – | |
| `type` | String | device type name (`og/a.java:371`) | `typeName` (`:338`) | |
| `deviceMac` | String | address (`og/a.java:398`) | upper-cased `deviceMac` (`:318-320`) | |
| `deviceName`, `deviceKind`, `at`, `ota` | String/int | from bound-label entity (`og/a.java:416-419`) | cloud (`:321`, `:346-348`) | |
| `userTagId` | String | user tag (`og/a.java:396`) | arg (`:349`) | |
| `c_TimeZone` | String | phone TZ `GMT+hh:mm` minus `GMT` (`og/a.java:405-407`) | – | |
| `b_TimeZone` | String | JSON `timeZone` minus `GMT` (`og/a.java:408-411`) | – | brush TZ |
| `b_DateTime` | String | JSON `brushTime` (`og/a.java:412`) | – | |
| `overPullNum`, `pressureDistribution` | int/String | – | cloud (`:344-345`) | |
| `childId` | String | – (inline paths set `""`, `OcleanDataService.java:1394`) | – | |
| `isOnload` (`@b("isOnload")`) | int | – | arg (`:337`) | upload flag |

Import filters (`og/a.java`, `og/b.java`):

| Check | Result | Cite |
|---|---|---|
| `schemeId` empty | → `ErrorBrushRecordEntity` (raw JSON kept) | `og/a.java:420-430` |
| year < 2017 or > current year, month/day out of range | → `ErrorBrushRecordEntity` | `og/a.java:434`, `og/b.java:91-118` |
| same `date` + `timer` already in this batch | dropped | `og/a.java:448`, `og/b.java:120-131` |
| same (`date`, `timer`, `userTagId`) already in DB | not inserted | `og/b.java:834-850` |

The inline paths for `0001`/`000A`/`000B`/`0004` and `0003` use the same
`clean = score + round(random*2) + 1` rule (`OcleanDataService.java:1398-1402`,
`:1590-1593`) and the same ≤5 s rule (`:1403-1405`, `:1594-1596`).

### 3.3 Upload encoding (`reportList`)

`OcleanDataService.java:452-520`: records joined with `|`; per record, comma-separated:

| # | Value |
|---|---|
| 1 | `deviceMac` |
| 2 | packed long A = `((((((timeLong<<6 \| yy%100)<<4 \| MM)<<5 \| dd)<<8 \| hh)<<8 \| mm)<<8 \| speckle)<<1 \| (amorpm−1)` (`:485`) |
| 3 | packed long B = `schemeType<<40 \| clean<<32 \| score<<24 \| pressure<<16 \| gesture<<8 \| (_id − offset)` (`:486`) |
| 4-5 | `schemeId`, `type` |
| 6-7 | `gestureArray`, `powerArray` |
| 8-9 | `pressureRatio`, `second` (`:496`, `a7/k.java:71-75`) |
| 10-13 | `childId`, `c_TimeZone`, `b_TimeZone`, `b_DateTime` |
| 14-15 | `y3_Point`, `localId` |
| 16-19 | `isValid`, `planType`, `planTimeLong`, `overPullNum` |

Posted with `appTime` and `timeZone` (`:526-527`).

---

## 4. `BrushAreaType` – zone enum

`com/ocleanble/lib/device/BrushAreaType.java:9-17`. "LIFT" is the APK's spelling of "LEFT".

| Enum | value | Zone |
|---|---|---|
| `AREA_LIFT_UP_OUT` | 1 | left upper outer |
| `AREA_LIFT_UP_IN` | 2 | left upper inner |
| `AREA_LIFT_DOWN_OUT` | 3 | left lower outer |
| `AREA_LIFT_DOWN_IN` | 4 | left lower inner |
| `AREA_RIGHT_UP_OUT` | 5 | right upper outer |
| `AREA_RIGHT_UP_IN` | 6 | right upper inner |
| `AREA_RIGHT_DOWN_OUT` | 7 | right lower outer |
| `AREA_RIGHT_DOWN_IN` | 8 | right lower inner |
| `AREA_STOP` | 255 | stop / unknown (fallback of `getBrushAreaType`, `:28-35`) |

Uses: only command `0315` + `value` (`syncBrushArea` → `E()`), implemented by
handlers `g/b0`, `g/r`, `g/v0`, `g/w0` (`g/b0.java:149-156`,
`com/ocleanble/lib/OcleanBleManager.java:1993`); base `g/d.java:164-168`
returns false, so g/e, g/f, g/g, g/i do not support it. The guidance UI uses a
different index order (0 LU-out, 1 LD-out, 2 RU-out, 3 RD-out, 4 LU-in, 5 LD-in,
6 RU-in, 7 RD-in, 8 stop) (`com/yunding/noopsychebrushforeign/page/device/ui/guidance/BrushDeadGuidance2Fragment.java:132`).
The enum is **not** referenced by any record parser or by `BrushRecordEntity`.

---

## 5. `ConnectedDeviceInfo`

`com/ocleanble/lib/entity/ConnectedDeviceInfo.java:13-30`. Filled in
`a0/f.java` (connect) and `i/a.java` (DIS read + type resolution).

| Field | Type | Default | Source | Cite |
|---|---|---|---|---|
| `deviceBleMac` | String | `""` | connection key MAC | `a0/f.java:82` |
| `deviceBleName` | String | `""` | `BluetoothDevice.getName()` | `a0/f.java:88`, `:99`, `:109` |
| `deviceRandomMac` | String | `""` | Android address | `a0/f.java:89` |
| `deviceIdModelNumber` | String | `""` | DIS 0x2A24, ASCII | `i/a.java:227-230`, `h/b.java:23-25` |
| `protocol` | String | `""` | DIS 0x2A27 Hardware Revision, only if it starts with `HH` and is ≥ 6 bytes: hex of bytes 2-3 (e.g. `"000B"`) | `i/a.java:232-243`, `h/b.java:29-31` |
| `otaType` | `OtaType` | `None` | HH revision bytes 4-5 → `OtaType.Factory.getType`; overridden per device type | `i/a.java:244`, `:297-513` |
| `deviceIdFirmwareRevision` | String | null | DIS 0x2A26 | `i/a.java:248-251`, `h/b.java:26-28` |
| `deviceIdSoftwareRevision` | String | null | DIS 0x2A28 | `i/a.java:252-255`, `h/b.java:32-34` |
| `butteryValue` (sic) | int | 0 | Battery Level 0x2A19 read at connect, BE int; updated on `onBatteryChange` | `i/a.java:256-259`, `h/c.java:19-21`, `j/g.java:257` |
| `deviceId` | int | 0 | `DeviceType.getProtocol()` of the resolved type | `i/a.java:286` |
| `supportUpgradeUrl` | boolean | false | `CheckDeviceVision.upgradeUrlProtocol(swRev, type)` | `i/a.java:287` |
| `safeMode` | boolean | false | set true for safe-mode (Dialog bootloader) devices | `i/a.java:655` |
| `mtuSize` | `MtuSize` | `DEFAULT` (23) | `MAXIMUM` (123) when the option is set | `a0/f.java:80`, `:90` |
| `command` | `g.d` | null | the protocol handler instance | `i/a.java:685` |
| `otaHook` | OTA hook | null | | `i/a.java:696` |
| `bluetoothGatt` | `BluetoothGatt` | null | | `a0/f.java:94` |
| `isConnected`, `isOTAUpgrade` | boolean | false | state flags | `I1111ll/I1111.java:39` |

Type resolution: model number and protocol both empty → `SAFE_MODE` if the
BLE name contains `dialog`, else `UNKNOWN`; otherwise
`DeviceType.getDeviceType(modelNumber, protocol)`; `UNKNOWN` aborts the
connection (`i/a.java:273-285`). Details in 01.

---

## 6. `OcleanBluetoothDevice` – scan result

`com/ocleanble/lib/entity/OcleanBluetoothDevice.java:12-17`, built in `z/a.java:159`.

| Field | Type | Source | Cite |
|---|---|---|---|
| `name` | String | AD type `0x09` (Complete Local Name) from the raw scan record | `z/a.java:74-79`, `:104` |
| `address` | String | AD type `0xFF` (manufacturer data) bytes **reversed**, upper-case hex, `:`-separated | `z/a.java:81-99`, `:105` |
| `bleAddress` | String | `BluetoothDevice.getAddress()` | `z/a.java:106-109` |
| `bleName` | String | `BluetoothDevice.getName()` trimmed, `"null"` if empty | `z/a.java:111-118` |
| `rssi` | int | scan RSSI; sort order = descending RSSI | `z/a.java:159`, `OcleanBluetoothDevice.java:177-179` |
| `bluetoothDevice` | `BluetoothDevice` | | `z/a.java:159` |

Default name filter (no explicit filter set): BLE name contains one of
`oclean`, `crest`, `baiyao`, `w-yd`, `xtc`, `dialog`, `oral-b` (case-insensitive) (`z/a.java:153-155`).

---

## 7. Callbacks

### 7.1 `ChangeType` → callback dispatch

`g.d.t(ChangeType, obj)` (`g/d.java:649-720`) calls the `OnOcleanChangeCallback`
implementation `j.g` (`j/g.java:35`), which forwards to every registered
`OnOcleanDataChangeListener`.

| ChangeType | Callback | Payload | Cite |
|---|---|---|---|
| `BATTERY` | `onBatteryChange` | int | `g/d.java:658` |
| `STATUS` | `onStatusChange` | int | `g/d.java:665` |
| `INFO` | `onSchemeChange` | int | `g/d.java:672` |
| `BRUSH` | `onRunningData` | String (JSON) | `g/d.java:679` |
| `STATE` | `onChargingStateChange` | int | `g/d.java:686` |
| `RUNNING` | `onRunningState` | int | `g/d.java:693` |
| `K3MODEL` | `onK3ModeChange` | int | `g/d.java:700` |
| `K3GUIDE` | `onK3AreasGuide` | String | `g/d.java:707` |
| `ERROR` | `onErrorInfo` | int | `g/d.java:714` |

`g/c.java:30-66` holds only the ordinal switch map.

`t(ChangeType.*)` calls in the supported handlers:

| Handler | ChangeTypes emitted | Cite |
|---|---|---|
| `g/e` | `BATTERY` | `g/e.java:693`, `:1013` |
| `g/f` | `BATTERY` | `g/f.java:851`, `:1231`, `:1604` |
| `g/g` | `BATTERY` | `g/g.java:399` |
| `g/i` modes 0/1 | `BATTERY` | `g/i.java:1003`, `:1589` |
| `g/i` mode 2 (BAIYAO_W1, `default` of the switch at `g/i.java:1000`, starting `:1592`) | `BATTERY`, `STATUS` (`030D`), `INFO` (`0309`), `ERROR` (0303 capacity ≤ 0), `STATE` (0303 byte 0), `BRUSH` (`0308`/`2A42` via `n1()`, `g/i.java:790`, called only at `:1611`, `:1613`) | `g/i.java:1594`, `:1606`, `:1608`, `:1618`, `:1620` |

For g/e, g/f, g/g and g/i modes 0/1, `0303` is not a ChangeType: it is sent as
`ReceivedType.INFO` JSON `{"status":<byte0>,"capacity":<byte3>}`
(`g/e.java:670`, `:821`; `g/f.java:840`, `:1220`, `:1396`; `g/g.java:569`; `g/i.java:1183`, `:1580`).

`onGestureChanged` has no producer: no call site outside `j/g.java:345` and its
forwarder `g1/d.java:79`.

**No app code registers an `OnOcleanDataChangeListener`**: the only
`addDataChangeListener` call is the library-internal delegate
(`com/ocleanble/lib/OcleanBleManager.java:1084-1086`); no class outside the library
implements the interface. The app receives data through the command
listeners and `ReceivedType` streams instead.

### 7.2 Interface reference

| Interface | Methods (args) | Cite |
|---|---|---|
| `OnOcleanDataChangeListener` (all default no-ops) | `onBatteryChange(address, int)`, `onChargingStateChange(address, int)`, `onErrorInfo(address, int)`, `onGestureChanged(address, json)`, `onRunningData(address, value)`, `onSchemeChange(address, int)`, `onStatusChange(address, int)` | `callback/OnOcleanDataChangeListener.java:7-35` |
| `OnOcleanChangeCallback` | the 7 above (minus none) plus `onCheckConnection`, `onCompleteConnection(addr, bleAddr, ConnectedDeviceInfo, bool)`, `onErrorConnection`, `onK3AreasGuide`, `onK3ModeChange`, `onRunningState`, `onStartConnection`, `onStateChange(addr, bleAddr, ConnectionState)` | `callback/OnOcleanChangeCallback.java:9-37` |
| `OnOcleanAbsListener` | `onStart`, `onSendData(address, hex, int)`, `onComplete` (defaults); `onError(addr, code, msg)`, `onTimeout(addr, code, msg)` | `callback/OnOcleanAbsListener.java:7-22` |
| `OnOcleanCommandListener` ⊂ Abs | `onSucceed(address, value)` | `callback/OnOcleanCommandListener.java:5` |
| `OnOcleanProgressListener` / `Progress2` ⊂ Command | `onProgress(addr, float)` / `onProgress(addr, int, float)` | `callback/OnOcleanProgressListener.java:5`, `callback/OnOcleanProgress2Listener.java:5` |
| `OnOcleanConnectionListener` | `onCompleteConnection`, `onConnectionStateChange`, `onError`, `onTimeout` | `callback/OnOcleanConnectionListener.java:8-14` |
| `OnOcleanConnectionStateListener` | `onStateChange(addr, bleAddr, int)` | `callback/OnOcleanConnectionStateListener.java:5` |
| `OnOcleanScanListener` | `onStartScan`, `onFoundDevice(OcleanBluetoothDevice)`, `onEndScan(int)` | `callback/OnOcleanScanListener.java:7-11` |
| `OnOcleanBatteryChangeListener`, `OnOcleanRunningChangeListener`, `OnOcleanModeChangeListener` | `onChange(addr, int)` / `onModeChange(addr, int)` | `callback/OnOcleanBatteryChangeListener.java:5`, `callback/OnOcleanRunningChangeListener.java:5`, `callback/OnOcleanModeChangeListener.java:5` |
| `OnOcleanAreaGuideListener` | `onAreaGuide(addr, str)` | `callback/OnOcleanAreaGuideListener.java:5` |
| `OnOcleanOtaUpgradeListener` | `onStart`, `onProgress`, `onComplete`, `onCancel`, `onError` | `callback/OnOcleanOtaUpgradeListener.java:5-13` |
| Wi-Fi (`ScanWifi`, `WifiConnection`, `WifiInfo`, `CloseWifi`, `DeviceVersion`), `AuthenticationCallback` | Wi-Fi / Blufi only, not BLE brushing | `callback/OnOcleanScanWifiListener.java:8`, `callback/OnOcleanWifiConnectionListener.java:7-9`, `callback/OnOcleanWifiInfoListener.java:7`, `callback/OnOcleanCloseWifiListener.java:5`, `callback/OnOcleanDeviceVersionListener.java:7`, `callback/AuthenticationCallback.java:5-7` |

Library error codes before a write: 102 "Characteristic abnormal", 103 "Command data is null" (`g/d.java:619-621`, `:636-638`).

---

## 8. `DateUtils` – time encodings on the wire

`com/ocleanble/lib/utils/DateUtils.java`. Helper `ConverterUtils.dexStringToBytes`
turns each **2-digit decimal** group into one **binary** byte (`"26"` → `0x1A`;
not BCD) (`com/ocleanble/lib/utils/ConverterUtils.java:127-142`).

### 8.1 Time-zone index table

`timeZoneArray` (`DateUtils.java:18`); the wire uses the **1-based** index.

| idx | TZ | idx | TZ | idx | TZ |
|---|---|---|---|---|---|
| 1 | GMT-12:00 | 12 | GMT-02:00 | 23 | GMT+05:45 |
| 2 | GMT-11:00 | 13 | GMT-01:00 | 24 | GMT+06:00 |
| 3 | GMT-10:00 | 14 | GMT+00:00 | 25 | GMT+06:30 |
| 4 | GMT-09:00 | 15 | GMT+01:00 | 26 | GMT+07:00 |
| 5 | GMT-08:00 | 16 | GMT+02:00 | 27 | GMT+08:00 |
| 6 | GMT-07:00 | 17 | GMT+03:00 | 28 | GMT+09:00 |
| 7 | GMT-06:00 | 18 | GMT+03:30 | 29 | GMT+09:30 |
| 8 | GMT-05:00 | 19 | GMT+04:00 | 30 | GMT+10:00 |
| 9 | GMT-04:00 | 20 | GMT+04:30 | 31 | GMT+11:00 |
| 10 | GMT-03:30 | 21 | GMT+05:00 | 32 | GMT+12:00 |
| 11 | GMT-03:00 | 22 | GMT+05:30 | 33 | GMT+13:00 |

`getLocalTimeZoneIndex`: formats the phone's *current* offset (DST included)
as `GMT±hh:mm` (`SimpleDateFormat("ZZZZ")`, `DateUtils.java:131-141`) and
looks it up; **not found → 27 (GMT+08:00)** (`DateUtils.java:143-155`).
`getTimeZoneString(i)`: 1..33 → table, else the phone's own zone string (`DateUtils.java:195-203`).

### 8.2 Functions

| Function | Output | Used for | Cite |
|---|---|---|---|
| `getDataTimeStringGMT()` | 16 decimal digits `YY MM DD hh mm ss ww tz`: YY = year−2000 (≥0), MM 1-12, ww = `DAY_OF_WEEK−1` (0 = Sunday … 6 = Saturday), tz = local index (8.1); phone local time | default time string of `0201` | `DateUtils.java:213-224` |
| `getDataTimeStringGMT(millis, tzIdx)` | same 8 fields, for `millis` rendered in zone `tzIdx` | – | `DateUtils.java:117-129` |
| `getDataTime(y,M,d,h,m,s,tzIdx)` | 12 digits `YY MM DD hh mm ss` (fields unchanged, weekday/tz dropped) | 6-byte `0201` of `q.E` (handlers `g/a1`, `g/e1` only) | `DateUtils.java:97-108`, `androidx/fragment/app/q.java:251-284`, `g/a1.java:111`, `g/e1.java:111` |
| `getDataTimeNew(y,M,d,h,m,s,tzIdx)` | Unix seconds (the given wall time in zone `tzIdx`), int | `020E` + 4-byte BE (`q.u`; handlers `g/a1`, `g/e1`, `g/z0`) | `DateUtils.java:110-115`, `q.java:1026-1059`, `g/z0.java:177` |
| `timeInMillisForDate(y,M,d,h,m,s,tz)` | epoch ms | decoding device timestamps with a TZ string | `DateUtils.java:205-211`, e.g. `g/b1.java:349-350` |
| `getBirthdayInfo(gender, "yyyy-MM-dd")` | 4 bytes: gender (0..2), age clamped 3..18, birth month, birth day | user-profile write in several handlers | `DateUtils.java:70-95`, e.g. `g/g.java:214` |

### 8.3 `0201` time calibration (g/e, g/f, g/g, g/i modes 0/1)

`calibrationTime` → `B()` → `L("")` (`g/e.java:120-124`, `g/f.java:152-156`,
`g/g.java:86-88`, `g/i.java:157-161`); an empty or odd-length string is replaced
by `getDataTimeStringGMT()`, then `0201` + `dexStringToBytes` (`g/e.java:184-199`,
`g/g.java:137-149`, `g/f.java:244-258`, `g/i.java:359-374`). g/i mode 2 falls back
to the base class (`g/i.java:391-392`).

| pkt off | Value | Range |
|---|---|---|
| 0-1 | `02 01` | |
| 2 | year − 2000 | binary |
| 3 | month | 1-12 |
| 4 | day | 1-31 |
| 5 | hour | 0-23, phone local time |
| 6 | minute | 0-59 |
| 7 | second | 0-59 |
| 8 | weekday | 0 = Sunday … 6 = Saturday |
| 9 | time-zone index | 1-33 (table 8.1), 27 if unknown |

---

## Contradictions with CLAUDE.md

1. **0303 STATE / `onChargingStateChange`.** CLAUDE.md: "`g/i.java:1620` forwards byte 0 as `ChangeType.STATE`, which `g/c.java` maps to `onChargingStateChange`." Source: line 1620 lies in the `default` branch (mode 2 = BAIYAO_W1) of the mode switch at `g/i.java:1000`/`:1592`; the ChangeType → callback mapping is in `g/d.java:649-720` (`g/c.java` holds only the ordinal array). In g/e, g/f, g/g and g/i modes 0/1, byte 0 is delivered as `"status"` in a `ReceivedType.INFO` JSON (`g/i.java:1183`, `:1580`; `g/e.java:670`; `g/g.java:569`). The conclusion "the app never uses it" still holds: no app code registers an `OnOcleanDataChangeListener` (sect. 7.1).
2. **Coverage `clean` field.** CLAUDE.md: "the coverage % the official app displays is a separate `clean` field sourced from the cloud … cannot be reproduced offline." Source: on local import the app computes `clean = min(score + round(random()*2) + 1, 100)`, and sets it to 0 when `timeLong <= 5` (`og/a.java:399-403` for the Y3 family; `OcleanDataService.java:1398-1405` for 0001/000A/000B/0004; `:1590-1596` for 0003). The cloud value replaces it only when records are downloaded (`BrushRecordEntity.java:335`). So the displayed % of a locally imported session is score + 1..3, not a coverage measurement.
3. **`BrushRecordEntity.getTimeLong()` = "session duration".** CLAUDE.md (coverage section) calls it the session duration in seconds. Source: for the Y3 family and the inline paths it is the record's **`validDuration`**; `duration` is read and discarded (`og/a.java:322-323`, `:379`; `OcleanDataService.java:1322`, `:1378`). For DIY programmes in `og.a` modes 0/1, `f()` sets it to the sum of the programme's step lengths (`og/b.java:657-662`) [the later `c()` call may overwrite it; see 06].
4. **DIY threshold.** CLAUDE.md: "the app treats `pNum < 230` as a preset and `>= 230` as DIY (`og/a.java:110`)." True for the session import, but the settings and plan-page code use `pNum > 230` (`OcleanDataService.java:1732`, `:1740`; `com/oclean/module/plan/page/custom/f.java:83`), so pNum 230 counts as DIY in one place and as preset in the other. "New custom programmes are allocated from 230" could not be confirmed: no allocation code was found in the plan module (it only reads `planEntity.getNum()`, `custom/b.java:90`).
5. **gestureArray ↔ `BrushAreaType`.** CLAUDE.md maps the 8 `gestureArray` values onto zones "in BrushAreaType enum order". `BrushAreaType` is used only by the `0315` command in other handlers and by the guidance UI (which uses a different order, `BrushDeadGuidance2Fragment.java:132`); no record parser or report code within this file's scope links `gestureArray` index k to `BrushAreaType` value k+1. Not disproven, but not supported by this enum.

## Open points

- `powerArray` meaning: the cloud field it is filled from is called **`pressure12`** (`BrushRecordEntity.java:340`, `com/oclean/library/entrys/user/BrushRecordResult.java:31`) and `gestureArray` comes from `time12` (`:339`). This suggests that `powerArray` holds per-zone *pressure* levels rather than motor power **[unconfirmed]**; CLAUDE.md's lead ("power intensity") was not checked further here.
- Zone index order of `gestureArray` (index → zone): needs the report/diagram code (`xg/a.java`, `MineReportActivity`), see 06.
- `cleanPower` (`schemeClearingFlag`) is set but never sent; whether newer handlers need it is unknown.
- `q.x` with `schemeType == 0` (voice-number encoding) has no caller in the app; which firmware expects it is unknown.
- `DateUtils` uses the phone's current offset, DST included; a DST offset that is not in the table (e.g. GMT+02:00 is listed, GMT-02:30 is not) falls back to index 27 (GMT+08:00). How the brush behaves with that fallback is unknown.
- The `og.a` modes 0/1 branches compute `score` locally via `c()` (JSON `score` is read and ignored, `og/a.java:61`, `:191`); that logic is documented in 06, not here.
