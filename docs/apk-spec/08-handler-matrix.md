# 08 – Handler matrix (quick lookup)

One place to look up what each BLE handler/mode of APK 4.0.8 does. Every
cell is copied from `01`–`07`; the citation column names the APK lines those
files give (paths relative to `apk/oclean-project-4.0.8/sources/`). Nothing
here is new: if a cell and its source file disagree, the source file wins.
Where two source files disagree, the cell says so and names both.

Short names used in all tables:

| Short | Handler, mode | Constructed at |
|---|---|---|
| e0 | `g/e` mode 0 | `i/a.java:447`, `:533` |
| e1 | `g/e` mode 1 | `i/a.java:392`, `:406` |
| f0 | `g/f` mode 0 | `i/a.java:546` |
| f1 | `g/f` mode 1 | `i/a.java:378` |
| f2 | `g/f` mode 2 | `i/a.java:461` |
| g | `g/g` (no mode) | `i/a.java:560` |
| i0 | `g/i` mode 0 | `i/a.java:574` |
| i1 | `g/i` mode 1 | `i/a.java:432` |
| i2 | `g/i` mode 2 | `i/a.java:520` |

Legend: **Y** = supported/sent, **–** = not supported (base `g/d` method
returns `false`, nothing is written, app error 70; `g/d.java:124-780`,
`OcleanBleManager.java:1055-1060`), **[emp]** = empirical (logs), **[unc]** =
unconfirmed.

---

## 1. Devices, profiles, identification

| Short | `DeviceType`s | Match string (DIS 2A24 model or HH code) | Integration model IDs seen | `fc/a` profile(s) | Source |
|---|---|---|---|---|---|
| e0 | Y3P, Y3PD, OCLEAN_0001 | `OCLEANY3P`, `OCLEANY3PD`, HH `0001` | OCLEANY3P, OCLEANY3PD | `Y3P`, `Y3PD`, `YD0001` | 01 §4/§4.1: `i/a.java:434-448,522-534`; `DeviceType.java:176,186,210` |
| e1 | A1E, A1F | `OCLEANA1e`, `OCLEANA1f` | OCLEANA1e, OCLEANA1f | `A1E`, `A1F` | 01 §4.1: `i/a.java:380-407`; `DeviceType.java:200,204` |
| f0 | OCLEAN_0002 | HH `0002` | – | `YD0002` | 01 §4.1: `i/a.java:535-547`; `DeviceType.java:212` |
| f1 | A1, A1A, A1B, A1C, A1D | `OCLEANA1`, `OCLEANA1a` … `OCLEANA1d` | OCLEANA1, OCLEANA1a | `A1`, `A1A`–`A1D` | 01 §4.1: `i/a.java:362-379`; `DeviceType.java:149,151,168,172,174` |
| f2 | Y5 | `OCLEANY5` | OCLEANY5 | `Y5` | 01 §4.1: `i/a.java:449-462`; `DeviceType.java:160` |
| g | OCLEAN_0003, OCLEAN_000A | HH `0003`, HH `000A` | OCLEANY3PB (= HH `0003`) [emp] #155 | `YD0003`, `YD000A` | 01 §4.1, §4.2: `i/a.java:548-561`; `DeviceType.java:214,229` |
| i0 | OCLEAN_0004, OCLEAN_000B | HH `0004`, HH `000B` | OCLEANY3X (= HH `000B`) [emp] #154 | `YD0004`, `YD000B` | 01 §4.1, §4.2: `i/a.java:562-575`; `DeviceType.java:218,231` |
| i1 | Y3, Y3S, Y3T, Y3M, Y3MT, Y3N, Y3MN, Y3MTN, Y3MD, Y3D, Y3D1, Y3D2, R3L | `OCLEANY3`, `OCLEANY3S`, `OCLEANY3T`, `OCLEANY3M`, `OCLEANY3MT`, `OCLEANY3N`, `OCLEANY3MN`, `OCLEANY3MTN`, `OCLEANY3MD`, `OCLEANY3D`, `OCLEANY3D1`, `OCLEANY3D2`, `OCLEANR3L` | OCLEANY3, OCLEANY3M, OCLEANY3S, … | `Y3`, `Y3S`, `Y3T`, `Y3M`, `Y3MT`, `Y3N`, `Y3MN`, `Y3MTN`, `Y3MD`, `Y3D`, `Y3D1`, `Y3D2`, `R3L` | 01 §4.1: `i/a.java:408-433` |
| i2 | BAIYAO_W1 | `W1` | – (not supported) | `BY_W1` | 01 §4.1: `i/a.java:508-521`; `DeviceType.java:192` |

Identification rules that apply to every row (01 §3.1): an HH code ≠ `0000`
wins over the model string, except model `OCLEANY3D2`
(`DeviceType.java:109-118`); an HH code not in the enum gives `UNKNOWN` with
no fallback (`DeviceType.java:113-118,126`); HH needs ≥ 6 bytes
(`i/a.java:234-244`). OCLEANX20 / OCLEANV1a / OCLEANV20 are not `DeviceType`
names; their handler is unknown (01 §4.2, [unc]).

---

## 2. Connection: GATT, calibration, binding, on-connect queue

All handlers write to fbb85 and subscribe 2A19 + fbb86 + fbb90, except i2
(6c290d2e instead of fbb90, no fbb89) (02 §4: `g/e.java:61-114`,
`g/f.java:61-146`, `g/g.java:59-82`, `g/i.java:66-151`).

| Short | Time calibration | `0213` + 1 byte means | `0213 02` in the connect queue (`CLU` item 22) | Every-connection sequence (02 §8) | Source |
|---|---|---|---|---|---|
| e0 | `0201` + 8 B datetime | `setBindingSuccess` (`02` true / `03` false) | Y3P, Y3PD (CLU 4-14), 0001 (CLU 15-17) | `030201`, `0201`, `0303`, [`0216`], [`0211`], `0213 02`, `0307`@fbb89 | calib `g/e.java:120-132`; 0213 `g/e.java:354-366`, `g/d.java:590-592`; queue `CLU:212-230` |
| e1 | `0201` + 8 B | **`syncRunningGears` (gear level)**; binding not supported | – (CLU 40-41 appends only `32` = `0313`) | `030201`, `0201`, `0303`, `0313`, `0307`@fbb89 | calib `g/e.java:120-132`; 0213 `g/e.java:1020-1032`, `:363-364`; queue `CLU:274-277` |
| f0 | `0201` + 8 B | – | – (0002 not mapped) | `030201`, `0201`, `0303`, `0307`@fbb89 | calib `g/f.java:152-168`; 0213 `g/f.java:426-427`; queue `CLU:23-189` |
| f1 | `0201` + 8 B | – | – (A1–A1D not mapped) | `030201`, `0201`, `0303`, `0307`@fbb89 | calib `g/f.java:152-168`; 0213 `g/f.java:426-427`; queue `CLU:23-189` |
| f2 | `0201` + 8 B | `setBindingSuccess` | – (Y5 = CLU 19-20, appends only `21` = `0211`) | `030201`, `0201`, `0303`, [`0211`], `0307`@fbb89 | calib `g/f.java:152-168`; 0213 `g/f.java:417-429`; queue `CLU:242-245` |
| g | `0201` + 8 B | `setBindingSuccess` | 0003 (CLU 18), 000A (CLU 4-14) | `030201`, `0201`, `0303`, [`0216`], [`0211`], `0213 02`, [`0308` growth, 0003 only], `0307`@fbb89 | calib `g/g.java:86-90`; 0213 `g/g.java:265-272`; queue `CLU:212-241` |
| i0 | `0201` + 8 B | `setBindingSuccess` | 0004, 000B (CLU 15-17) | `030201`, `0201`, `0303`, [`0216`], `0213 02`, `0307`@fbb89 | calib `g/i.java:157-166`; 0213 `g/i.java:650-669`; queue `CLU:226-230` |
| i1 | `0201` + 8 B | `setBindingSuccess` | Y3, Y3T, Y3N (CLU 1-3); Y3S, Y3M, Y3MT, Y3MTN, Y3MN, Y3MD, Y3D, Y3D1 (CLU 4-14); **not** Y3D2, R3L | `030201`, `0201`, `0303`, [`0216`], [`0211`], `0213 02`, `0307`@fbb89 (Y3D2/R3L: no `0213`) | calib `g/i.java:157-166`; 0213 `g/i.java:650-669`; queue `CLU:205-225` |
| i2 | **`020E` + uint32 BE Unix seconds** | – | – | `0309`, `020E`, `0303`, `0308`@fbb85 | calib `g/i.java:167-176`; 0213 `g/i.java:666-667` |

`0201` payload (all rows except i2): `[YY−2000, MM, DD, hh, mm, ss, weekday
(0 = Sunday), tz index 1-33 (fallback 27)]`, binary not BCD, phone local time
(02 §5.3, 03 §0201, 07 §8.3: `DateUtils.java:18,131-155,213-224`,
`ConverterUtils.java:127-144`).

Pairing adds `0202` after `0303` on every row (CLU item 19, `CLU:195-203`,
`l0.java:134-140`). After every `0307` reply with header `size != 0` the app
sends `0202` (02 §6.3: `OcleanDataService.java:334-379,700-737`).

---

## 3. Session records (`0307`)

| Short | Query / char | Reassembly (`w/b`) | Record variant (05 §4) | Stride | gestureCode | powerArray | gestureArray (`#` form) | Score source | Extra fields | Source |
|---|---|---|---|---|---|---|---|---|---|---|
| e0 | `0307` @fbb89 | **`w.b.e`**: count bytes 5-6, no length byte, data from byte 7 | A (`q.F`) | 42 | **absent** | **absent** | 13 el.: 5 zeros + bytes 23-30 | device, byte 33 | point 34 | `g/e.java:267-279,680-688`; `w/b.java:285-351`; `q.java:295-399` (no key `q.java:391`) |
| e1 | `0307` @fbb89 | **`w.b.b`**: length byte 7, data from byte 8 | E | header byte 7 | byte **19** | absent | bytes 19-30 | device, byte 33 (`og.e` m1) | – | `g/e.java:845-1012` (`:847,850,858,903,935,982`); `w/b.java:83-149`; `og/e.java:241-250` |
| f0 | `0307` @fbb89 | `w.b.b`, but stride fixed 42 | F | 42 | absent | absent | absent (no pressure either) | device, byte 33; **no consumer** in `OcleanDataService` | – | `g/f.java:621-694` (`:623,633,659,676`); `OcleanDataService.java:800,1661` |
| f1 | `0307` @fbb89 | `w.b.e` | D | 42 | byte **18** | bytes 30-32 | 12 el.: bytes 18-29 | **local** `og/b.c()` (record has no score) | – | `g/f.java:872-1036` (`:874,884,927,956-971,1024`); `og/a.java:121,130`; `og/b.java:139` |
| f2 | `0307` @fbb89 | `w.b.e` | C | 42 | byte **18** | bytes 30-32 | 13 el.: bytes 18-30 | device, byte 33 (inline Y5 code) | point 34 | `g/f.java:1411-1600` (`:1413,1423,1466,1574,1576`); `OcleanDataService.java:870-1037` |
| g | `0307` @fbb89 | `w.b.e` | B | 42 | **absent** | **absent** | 13 el.: 5 zeros + bytes 23-30 | device, byte 33 (inline) | point 34, schemeType 35, crossNumber 36 (0003: FW ≥ 1.0.2.0) | `g/g.java:603-750` (`:605,617,679,683-684,726-728`); `OcleanDataService.java:1291-1468` (000A), `:1469-1659` (0003) |
| i0 | `0307` @fbb89 | `w.b.e` | A (`q.F`) | 42 | **absent** | **absent** | 13 el.: 5 zeros + bytes 23-30 | device, byte 33 (inline) | point 34 | `g/i.java:1012-1024`; `q.java:295-399`; `OcleanDataService.java:1291-1468` |
| i1 | `0307` @fbb89 | `w.b.e` | C | 42 | byte **18** | bytes 30-32 (`#` form; `[…]` form 31-32) | 13 el.: bytes 18-30 | device, byte 33 (`og.a` m2) | point 34 | `g/i.java:1214-1393` (`:1216,1226,1269,1298-1317,1304,1383`); `og/a.java:307-404` |
| i2 | **`0308` @fbb85** | `x.a` (no `*B#`) | irrigator records (`q.o`) | – | – | – | – | none (not a toothbrush record) | startTime/endTime LE, water | `g/i.java:526-529,784-810`; `q.java:888-912` |

Common to all 42-byte variants: bytes 0-5 date/time, 6 pNum, 7-8 duration,
9-10 validDuration, 11-15 pressureRatio (not in F), 17 tz index
(05 §3.1, §4: `q.java:307-337`). Records are cut at a fixed stride; no
parser detects short or `0xFF` records (05 §4.7). Stored `timeLong` =
**validDuration** in every compute path (06 §1: `og/a.java:379`,
`og/b.java:260`, `og/e.java:246`). Validity `isValid = 1` iff
`score > 1 && validDuration ≥ 15` (05 §5.2: `og/a.java:390`).

`0307` on fbb86 is not a record: `g/d.e0()` turns it into an ASCII INFO
string (`g/d.java:491-495`).

---

## 4. Evaluation (coverage diagram)

Dispatch `xg/a.java:35-101`; profile flags `fc/a.java` (01 §5–6, 06 §2).
The normalised path multiplies by `timeLong` = validDuration (06 §2.4).

| Short | Profile → dentalCast / `isNewValidBrushTime` | Function | Value compared | Covered (level 3) when | Source |
|---|---|---|---|---|---|
| e0 | Y3P → 8 / false | `a2/b.G` | normalised `raw·validDuration/sum` | ≥ 9 | `fc/a.java:25`; `a2/b.java:231,244-257,268-292`; `sources-simple/a2/b.java:292` |
| e0 | Y3PD → 8 / false | `G` | normalised | **≥ 10** | `fc/a.java:30`; `sources-simple/a2/b.java:262-266` |
| e0 | YD0001 → 8 / true | `G` | raw | ≥ 9 | `fc/a.java:42`; `a2/b.java:295-302`; `sources-simple/a2/b.java:236,292` |
| e1 | A1E, A1F → 4 / false (type 10) | `a2/b.K` | raw, entries 0-3 | ≤ 3 → 1, < 16 → 2, else 3 | `fc/a.java:38,40`; `xg/a.java:90-95`; `a2/b.java:434-452` |
| f0 | YD0002 → 0 | none | – | no diagram | `fc/a.java:43`; `xg/a.java:36-39` |
| f1 | A1, A1A–A1D → 0 | none | – | no diagram | `fc/a.java:12-13,21,23-24`; `xg/a.java:36-39` |
| f2 | Y5 → 8 / false | `G` | normalised | ≥ 9 | `fc/a.java:17` |
| g | YD0003 → 8 / true | `G` | raw | **≥ 8** | `fc/a.java:44`; `a2/b.java:326-333`; `sources-simple/a2/b.java:236,276-280` |
| g | YD000A → 8 / true | `G` | raw | ≥ 9 | `fc/a.java:49` |
| i0 | YD0004, YD000B → 8 / true | `G` | raw | ≥ 9 | `fc/a.java:46,50` |
| i1 | Y3 family → 8 / false (Y3D1 type 9) | `G` | normalised | ≥ 9 | `fc/a.java:14-16,20,26-29,32,35,37,39,45` |
| i2 | BY_W1 → 0 | none | – | no diagram | `fc/a.java:34` (01 §5 table) |

`G` never produces level 2 (`< thr → 1`, else 3). The 8 zones are `#` array
entries `off+4 … off+11` (`off = 1` if > 12 entries), i.e. record bytes
23-30 for variants A, B and C (05 §4.3, 06 §2.4: `a2/b.java:230-243`).

`pressureCode` is computed the same way in every handler that has
pressureRatio (`q.l`, `androidx/fragment/app/q.java:830-886`; 05 §3.3, 06 §3).
Displayed `clean` on local import = `score + round(random·2) + 1`, ≤ 100
(07 §3.2: `og/a.java:399-400`), except f1 (local formula, 06 §4.2).

---

## 5. `0302` settings reply – fields per handler

Request `030201` on fbb85, reply `#`-framed and reassembled by `w/a`
(04 §3.1-3.2). Data offsets (after `#` + LL).

| Short | Min data len | brushPause (1) | raiseWake (2) | brushMode (12, `!= 0xEC`) | headUsedTimeLong | headMaxTimeLong (25-26) | headUsedDays (27-28) | headUsedTimes (29-30) | deviceLanguage (31) | Handler-specific | Source |
|---|---|---|---|---|---|---|---|---|---|---|---|
| e0 | 34 | Y | Y | Y | u16 BE 14-15 | Y | Y | Y | Y | fillBrush 3, autoMode 4 | `g/e.java:600,602-628,649` |
| e1 | 25 | – (0-3 ign) | – | Y | – | – | – | – | – | voice u32 4-7 | `g/e.java:746,748-768` |
| f0 | 27 | – | – | Y | – | – (**25 factorySettings, 26 pvModel**) | – | – | – | no splashPrevent | `g/f.java:759,761-781,807` |
| f1 | 25 | – | – | Y | – | – | – | – | – | voice u32 4-7 | `g/f.java:1142,1144-1163` |
| f2 | 32 | – | – | Y | **u8 at 15** (14 ign) | Y | Y | Y | Y | voice u32 4-7 | `g/f.java:1305,1308-1333` |
| g | 34 | Y | Y | Y | u16 BE 14-15 | Y | Y | Y | Y | remindFestival 10, schemeType 13, overCross 33 | `g/g.java:495,497-523,544` |
| i0 | 34 | Y | Y | Y | u16 BE 14-15 | Y | Y | Y | Y | fillBrush 3, autoMode 4 | `g/i.java:1066,1068-1094` |
| i1 | 32 | – | – | Y | **u8 at 15** (14 ign) | Y | Y | Y | Y | voice u32 4-7 | `g/i.java:1430,1432-1454` |
| i2 | no `0302`: `W0` sends `0309` → `{pNum, remindState}` | | | | | | | | | `x.a` reassembler | `g/i.java:95,563,1661-1680` |

Common to e0 … i1: 11 pNum, 16-21 device clock, 22 overPressure, 23
areaRemind, 24 tz index, 8/9 volume switch/volume (04 §3.4). No battery
byte. `0303` reply is the same in every handler: `{status: p[0], capacity:
p[3]}`, no `ChangeType`, except i2 (unsolicited `0303` on 6c290d2e →
`ChangeType.STATE`/`ERROR`) (04 §2.2: `g/e.java:658-671` … `g/i.java:1609-1621`).

---

## 6. Write commands per handler

All on fbb85. Payload = bytes after the prefix. Source: 03 master table and
per-command sections.

### 6.1 Device switches and settings

| Short | `0209` wake-up mode (`01`/`EC`) | `020C` splash | `020D` area remind | `0212` over-pressure | `0222` brush pause | `0223` lift to wake | `0224` fill brush | `0225` auto mode |
|---|---|---|---|---|---|---|---|---|
| e0 | Y | – | Y | Y | Y | Y | Y | Y |
| e1 | – | – | – | Y | – | – | – | – |
| f0 | Y | – | – | – | – | – | – | – |
| f1 | Y | Y | Y | Y (not A1D) | – | – | – | – |
| f2 | Y | Y | Y | Y | – | – | – | – |
| g | Y | – | Y | Y | Y | Y | 0003 only | 0003 only |
| i0 | Y | – | Y | Y | Y | Y | – | – |
| i1 | Y | – | Y | Y | – | – | – | – |
| i2 | – | – | – | – | – | – | – | – |
| Source | `g/e.java:369-380`, `g/f.java:432-457`, `g/g.java:275-282`, `g/i.java:717-735` | `g/f.java:294-313` | `g/e.java:252-263`, `g/f.java:335-353`, `g/g.java:186-193`, `g/i.java:495-513` | `g/e.java:147-165`, `g/f.java:183-205` (A1D `:187-189`), `g/g.java:120-127`, `g/i.java:236-255` | `g/e.java:384-396`, `g/g.java:285-292`, `g/i.java:815-827` | `g/e.java:222-234`, `g/g.java:156-163`, `g/i.java:417-429` | `g/e.java:1050-1062`, `g/g.java:778-788` | `g/e.java:312-324`, `g/g.java:235-245` |

### 6.2 Brush head, time, user, language

| Short | `020F` head reset | `0217` head max (uint16) | `0211` user info | `0216` language | `0213` | `0202` clear sessions | `0206`/`020B` scheme |
|---|---|---|---|---|---|---|---|
| e0 | Y | Y, **BE** | Y | Y | binding | Y | Y |
| e1 | – | – | – | – | **gear** | Y | Y |
| f0 | – | – | – | – | – | Y | Y |
| f1 | – | – | Y | – | – | Y | Y |
| f2 | Y | Y, **LE** | Y | – | binding | Y | Y |
| g | Y | Y, BE | Y | Y | binding | Y | Y |
| i0 | Y | Y, BE | Y | Y | binding | Y | Y |
| i1 | Y | Y, BE | Y | Y | binding | Y | Y |
| i2 | – | – | – | – | – | Y | Y (own layout, `g/i.java:272-341`) |
| Source | `g/e.java:139-142`, `g/f.java:175-178`, `g/g.java:115`, `g/i.java:224-231` | `g/e.java:1035-1046`, `g/f.java:1611-1622`, `g/g.java:768-775`, `g/i.java:1719-1737` | `g/e.java:297-309`; 02 §5.2 | `g/e.java:327-339`, `g/g.java:255-262`, `g/i.java:628-647` | see §2 | `g/e.java:403/407`, `g/f.java:464-472`, `g/g.java:297`, `g/i.java:834-842` | `androidx/fragment/app/q.java:1078-1295` |

`0217` is never called by the app (`OcleanBleManager.java:1914` only); the
unit is not in the APK (03 §0217). `0213` binding = `02` true / `03` false.

### 6.3 Handler-specific extras

| Short | Commands only this handler sends | Source |
|---|---|---|
| e1 | `0313` readRunningGears → `{gears, overPressure}` (connect queue item 32) | `g/e.java:342-351,824-831`; `l0.java:173-179` |
| f2 | `0215` getTotalPoint (STATE ack) | `g/f.java:230-239` |
| g | `0226` syncBaseGrowth (uint16 BE), `0227` clearGrowthIncrement, `0228` remindFestival (0003), `0229` nursing plan, `0230` overCross (0003: FW ≥ 1.0.2.0), `0308` readGrowthIncrement, `0309` readOtaState | `g/g.java:93-110,166-176,220-232,248-252,758-765` |
| i1 | `0214` weather (Y3/Y3T/Y3N), `0215` getTotalPoint (INFO), `0221` theme, `02A0` UI images (`0214`/`0221`/`02A0` ack with STATE "OK", 09 CM-1) | `g/i.java:347-356,432-458,672-714,687-699` |
| i2 | `020E`, `0239`, `0240`, `0308`, `0309`, `030A`, `030B`, `030D`, `0723` | `g/i.java:167-176,397-414,480-492,536-548,561-625` |
| all | `09EDEF` resetDevice (base class) | `g/d.java:226-229` |

---

## 7. Acknowledgement ("OK") behaviour

Generic for all handlers (`g/b.java:57-100`, 03 "How a command is sent"):
write ack wait `sendTimeout` 3000 ms; every call passes `wait=true` and waits
`receiveTimeout` 15000 ms for a reply (`OcleanApplication.java:75`). Prefixes
in a handler's ACK list must answer with the last two payload bytes = ASCII
`OK`, else error 78 (0x4e); no reply → −102 (0x51). Any other prefix is an
INFO success. This is not `020F`-specific. A result with `state=false` (incomplete multi-packet `0302` or `*B#`) restarts the 15 s wait (`sources-simple/g/b.java:62-68`, 09 CO-2). Every reply produces exactly one result (09 ST-5). A prefix whose hash matches a case but whose string does not is INFO (`jadx -m fallback`).

| Short | Prefixes answered as STATE "OK" | Source | Files disagree? |
|---|---|---|---|
| e0 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 0224 0225 | `sources-simple/g/e.java:906-982` | no |
| e1 | 0201 0202 0206 020B 0212 0213 | `sources-simple/g/e.java:505-542` | no |
| f0 | 0201 0202 0206 0209 020B | `sources-simple/g/f.java:1478-1511` | no |
| f1 | 0201 0202 0206 0209 020B 020C 020D 0211 0212 | `sources-simple/g/f.java:1061-1110` | no |
| f2 | 0201 0202 0206 0209 020B 020C 020D 020F 0211 0212 0213 0215 0217 | `sources-simple/g/f.java:600-664` | no |
| g | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 0224 0225 0226 0228 0229 0230 | `sources-simple/g/g.java:357-458` (`0230` `:392`) | resolved (09 CM-2) |
| i0 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223 | `sources-simple/g/i.java:1708-1726,1907-1937` | resolved (09 CM-1) |
| i1 | 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0214 0216 0217 0221 02A0 (no 0222/0223; `0215` is INFO) | `sources-simple/g/i.java:1217-1325` | resolved (09 CM-1) |
| i2 | 0202 0206 020B 020E 0239 0240 0723 | `sources-simple/g/i.java:1081-1112,1179-1190` | resolved (09 CM-3) |

Non-ack replies: `0302` (`#` frame), `0303` (`{status, capacity}`), `0307`
stream, `0308`/`0309` (g, i2), `0227` (g), `0313` (e1), `0215` (i1) are INFO
(03, 04 §4.2).
