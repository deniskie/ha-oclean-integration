# 06 – Evaluation and derived values

Values the app derives from a stored brushing record rather than reading
them from the device: the per-zone coverage diagram, `pressureCode`, the
locally computed score/clean (Air 1 and others), and the daily ratios on the
report page.

Source: APK 4.0.8, paths relative to `apk/oclean-project-4.0.8/sources/`.
Where the jadx output is garbled (uninitialised loop variables, wrong
branch order), the logic was checked against the 4.0.8 `-m simple`
decompile (`apk/oclean-project-4.0.8/sources-simple/`, same paths):

| `sources/` | `sources-simple/` | Content |
|---|---|---|
| `a2/b.java:218` `G(String[], int, fc.a)` | `sources-simple/a2/b.java:231` | 8-zone coverage |
| `fc/a.java` (enum `FunctionType`) | `sources-simple/fc/a.java` | profile enum |
| `og/b.java:139` `c(...)`, `:303` `d(...)` | `sources-simple/og/b.java:145`, `:302` | local score |
| `androidx/fragment/app/q.java:830` `l(int×5)` | `sources-simple/androidx/fragment/app/q.java:877` | `pressureCode` |

Caveat: the `simple` output sometimes drops an unconditional `goto` at the
end of a block, so the block appears to fall through into the next label
(e.g. `sources-simple/a2/b.java:272` after `L20` is missing `goto L21`;
`sources-simple/og/b.java:211` after `r28 = 10` is missing `goto L93`,
`:247` is missing `goto L97`, `:386` is missing `goto L134`). Conditional
gotos and the constants are reliable; where a fall-through looks wrong, the
readable `sources/` version (or a `jadx -m fallback` decompile, which keeps
every `goto`) decides.

Note: in 4.0.8 `cc/a.java` is `MMkvHelper` (`cc/a.java:6-8`), **not** the
profile enum. The enum with `isNewValidBrushTime` and the coverage
thresholds is `fc/a.java` (`fc/a.java:3-5`).

---

## 1. Inputs: `BrushRecordEntity` fields used here

All evaluation runs on a `BrushRecordEntity` built from the record JSON
(`gestureArray`, `pressureRatio`, `duration`, `validDuration`, `score`, …)
by one of the `og/*` compute classes (section 4.1).

| Entity field | Origin | Citation |
|---|---|---|
| `gestureArray` | JSON `gestureArray`, a `#`-joined string of 12 ints (e.g. g/e: record bytes 19-30 of the record, entries 0-11) | `g/e.java:946-954`, `og/a.java:105` |
| `pressureRatio` | JSON `pressureRatio`, `#`-joined 5 ints | `g/e.java:958-965`, `og/a.java:107` |
| `powerArray` | JSON `powerArray` | `og/a.java:106` |
| `timeLong` | **validDuration** (clamped, see 4.2/4.3) – set by every compute path | `og/b.java:260`, `og/a.java:379`, `OcleanDataService.java:947` |
| `score`, `clean`, `valid` | device score or local formula (section 4) | `og/a.java:389-404`, `og/b.java:260-273` |

Some handlers emit `gestureArray`/`pressureRatio` as JSON-style `[a,b,…]`
instead of `#`-joined when an internal flag `f10175f` is set
(`g/e.java:936-945`, formatter `androidx/fragment/app/q.java:914-929`).
The evaluation code below splits on `#` only.

---

## 2. Coverage diagram (per-zone level)

### 2.1 Dispatch

The same dispatch exists in three places:

| Caller | Citation |
|---|---|
| Personal report (`MineReportActivity`) | `com/yunding/noopsychebrushforeign/page/report/mine/MineReportActivity.java:960-1036` |
| Day report fragment | `com/yunding/noopsychebrushforeign/page/report/other/f.java:388-415` |
| Brush-record view model (`BrushRecordViewModel.kt`) | `xg/a.java:24-106` |

Steps (citations from `xg/a.java`; `MineReportActivity` is identical):

1. Profile: `fc.a p = BaseBleModel.o(entity.type, entity.at)` → `DeviceType.getDeviceType(model, at).getProtocol()` → `fc.a.getFunction(protocol)` (`xg/a.java:32-35`, `com/oclean/library/base/mvvm/BaseBleModel.java:40-46`; MineReport: `page/report/mine/q.java:477-486`).
2. `n = p.getDentalCast()`; if `n <= 0` → no diagram (`xg/a.java:36-40`).
3. Result array of `n` levels, all initialised to **4** (`xg/a.java:41-45`).
4. If `gestureArray` is non-empty: split on `#`, trailing empty strings dropped → `strArr` (`xg/a.java:46-66`).
5. `timeLong = entity.getTimeLong()` (`xg/a.java:30`; MineReport `MineReportActivity.java:962`).
6. Choose the rating function:

| Condition (in order) | Function | Citation |
|---|---|---|
| `n == 4 && len >= 4 && p.type == YD000E.type` (178) | `a2.b.K(strArr)` – raw, 4 zones | `xg/a.java:84-89` |
| `n == 4 && len >= 4 && p.type == A1F.type` (10 = A1E, A1F) | `a2.b.K(strArr)` | `xg/a.java:90-95` |
| `n == 4 && len >= 4` (other) | `a2.b.H(strArr, timeLong)` – normalised, 4 zones | `xg/a.java:96-101` |
| `n == 8 && len >= 12 && p.type == YD0005.type` (17) | `a2.b.I(strArr)` – raw, 8 zones | `xg/a.java:69-70` |
| `n == 8 && len >= 12` (other) | `a2.b.G(strArr, timeLong, p)` – 8 zones, normalised or raw | `xg/a.java:69-70` |
| `n == 12 && len >= 12 && p == K1` | `a2.b.F(strArr, powerArray, timeLong)` – normalised, 12 zones | `xg/a.java:76-77` |
| `n == 12 && len >= 12` (other) | `a2.b.J(strArr)` – raw, 12 zones | `xg/a.java:76-77` |
| anything else | levels stay 4 | `xg/a.java:41-45` |

The day fragment passes `pressure12` instead of `powerArray` to `F`
(`page/report/other/f.java:395`).

### 2.2 Level codes

| Level | Set by | Meaning (inferred from use) |
|---|---|---|
| 1 | all functions | not covered / lowest |
| 2 | `F`, `H`, `I`, `J`, `K` | partly covered |
| 3 | all functions | covered |
| 4 | initial value | no data for this zone |
| 6-8 | `F` only (level + 5) | K1: zone flagged by `powerArray[k] == 3` |

The detail view (`xg/c.java`) renders the levels in a WebView
(`resources/assets/3dmode_loader.html`, colours from `mf/c.java:32`):

- **4 zones** (`xg/c.java:279-292`): level 3 → colour 1 `#FFFFFF` (white),
  every other level → colour 3 `#FF7878` (red), passed to `drawColor4`.
  `colors[0..3]` = upper left, lower left, upper right, lower right
  (`3dmode_loader.html:64-112`, labels 左上/左下/右上/右下). For the One the
  entries come from record bytes 17-20 (`#` gestureArray entries 1-4,
  `q.java:479-489`). Coverage % = level-3 zones × 25 (`xg/c.java:194-201`).
  Confirmed on an OCLEANX1 (issue #221): 10/45/15/28 over 119 s → upper
  jaw red, lower white, 50 %.
- A session with score 100 is drawn all white, whatever the levels
  (`xg/c.java:271-277`).
- 8 and 12 zones: not traced here; `drawColor8` uses the same left/right
  order (`colors[0..7]` = UL out, UL in, LL out, LL in, UR out, UR in,
  LR out, LR in).

### 2.3 Profile table (`fc/a.java`) – fields that matter here

Constructor: `(protocol, type, hasPoint, dentalCast, …, isNewValidBrushTime)`;
`isNewValidBrushTime` is the 18th (last) argument (`fc/a.java:81-99`).

| Enum | protocol | type | dentalCast | isNewValidBrushTime | Coverage function | Citation |
|---|---|---|---|---|---|---|
| Y3, Y3S, Y3T, Y3M, Y3P, Y3MT, Y3N, Y3MN, Y3MTN, Y3MD, Y3D, Y3D2, R3L | various | 3 | 8 | false | `G` normalised, threshold 9 | `fc/a.java:14-16,20,25-29,32,35,39,45` |
| Y3D1 | 33 | 9 | 8 | false | `G` normalised, 9 | `fc/a.java:37` |
| Y3PD | 29 | 3 | 8 | false | `G` normalised, **10** | `fc/a.java:30` |
| Y5 | 11 | 4 | 8 | false | `G` normalised, 9 | `fc/a.java:17` |
| DEFAULT | 0 | 0 | 8 | false | `G` normalised, 9 | `fc/a.java:6` |
| YD0001 | 40 | 13 | 8 | true | `G` raw, 9 | `fc/a.java:42` |
| YD0003 | 42 | 15 | 8 | true | `G` raw, **8** | `fc/a.java:44` |
| YD0004 | 44 | 16 | 8 | true | `G` raw, 9 | `fc/a.java:46` |
| YD000A | 50 | 15 | 8 | true | `G` raw, 9 (the `== YD0003` check is by identity, not by type) | `fc/a.java:49` |
| YD000B | 51 | 16 | 8 | true | `G` raw, 9 | `fc/a.java:50` |
| YD0005, YD0006 | 45, 46 | 17 | 8 | true | `I` raw (0 / ≤7 / >7) | `fc/a.java:47-48` |
| YD000C, YD000D, YD000F, YD00010–YD0014 | 52–60 | 17/19 | 12 | true | `J` raw | `fc/a.java:51-59` |
| YD000E | 54 | 178 | 4 | true | `K` raw | `fc/a.java:53` |
| K1 | 5 | 5 | 12 | false | `F` normalised | `fc/a.java:11` |
| ONE, ONE_PRO | 1, 3 | 1 | 4 | false | `H` normalised | `fc/a.java:7,9` |
| A1E, A1F | 35, 36 | 10 | 4 | false | `K` raw | `fc/a.java:38,40` |
| A1, A1A–A1D, SE, SE_PRO, C1, ONE_PLUS, W1*, YD0002, … | – | – | 0 | – | no diagram | `fc/a.java:8,10,12-13,18-19,21-24,31,33-34,36,41,43` |

### 2.4 8-zone function `G` (`a2/b.java:218-344`)

Input: `strArr` (12 or 13 entries), `timeLong`, profile `p`.
`off = 1 if len(strArr) > 12 else 0` (`a2/b.java:230`). The 8 zone values
are `strArr[off+4 .. off+11]` (`a2/b.java:232-243`, `a2/b.java:295-302`),
i.e. gestureArray entries 4-11 (record bytes 23-30 in the g/e layout,
`g/e.java:926-954`).

```
raw[k] = int(strArr[off + 4 + k])            for k = 0..7

if not p.isNewValidBrushTime:                # normalised path
    s = sum(raw)                             # int
    v[k] = raw[k] * 1.0 * timeLong / s  if s > 0 else 0.0   # float
else:                                        # raw-seconds path
    v[k] = float(raw[k])

thr = 10 if p == Y3PD else 8 if p == YD0003 else 9
level[k] = 1 if v[k] < thr else 3
```

| Step | Citation (`sources/`) | Citation (`sources-simple/a2/b.java`) |
|---|---|---|
| `isNewValidBrushTime` branch | `a2/b.java:231` | `:236` (`== false` → `L10`, normalised path) |
| normalisation `raw*1.0*timeLong/sum` (helper `a0/b.java:31-33` = `a*b*c/d`) | `a2/b.java:244-257` | `:300-326` (`sum <= 0` → `L9`, all zeros, `:314`), then `goto L13` (`:327`) |
| raw path | `a2/b.java:295-302` | `:237-244`, then falls into `L13` (`:252`) |
| thresholds 10 / 8 / 9, `< thr → 1 else 3` | `a2/b.java:268-292` (normalised), `a2/b.java:318-342` (raw, broken loops) | shared block `L13` (`:252`): `:262-266` (Y3PD, 10.0f), `:276-280` (YD0003, 8.0f), `:292` (else 9.0f) |

The jadx output of the raw path has uninitialised loop counters
(`a2/b.java:318-342`). The `simple` decompile shows both paths reaching the
same threshold block `L13` (`sources-simple/a2/b.java:236` (branch), `:252`
(`L13`), `:262-292` (thresholds), `:327` (normalised path `goto L13`)). The
thresholds therefore apply per profile in **both** paths. (The missing
`goto L21` after `:272` is a `simple`-mode artefact; the readable normalised
loop at `a2/b.java:268-275` and a `-m fallback` decompile both loop over all
8 zones.)

`timeLong` is `BrushRecordEntity.getTimeLong()` (`MineReportActivity.java:962`,
`xg/a.java:30`), which every compute path sets to the (clamped)
**validDuration**, not `duration` (section 4.2-4.4).

### 2.5 Other zone functions

| Function | Zones | Inputs | Formula | Levels | Citation |
|---|---|---|---|---|---|
| `F(strArr, str, t)` | 12 | if `len > 12`: entries 1-12, else 0-11; `str` split on `#` | `v[k] = raw[k]*t/sum` (0 if sum = 0) | `v ≤ 2.0 → 1`, `v < 5.5 → 2`, else 3; `+5` if `str[k] == 3` (missing entry counts as 1) | `a2/b.java:130-203` |
| `H(strArr, t)` | 4 | entries 1-4 | `v[k] = raw[k]*t/sum` | `< 3 → 1`, `< 20 → 2`, else 3 | `a2/b.java:346-377` |
| `I(strArr)` | 8 | entries `off+4 .. off+11` | raw | `== 0 → 1`, `≤ 7 → 2`, else 3 | `a2/b.java:379-402` |
| `J(strArr)` | 12 | if `len > 12`: entries 1-12, else all; parsed as float | raw | `< 1 → 1`, `< 5 → 2`, else 3 | `a2/b.java:404-432` |
| `K(strArr)` | 4 | entries 0-3 | raw | `≤ 3 → 1`, `< 16 → 2`, else 3 | `a2/b.java:434-452` |

### 2.6 Coverage percentage

The diagram only classifies zones. No `clean` % is derived from it. The
`clean` value comes from the compute classes (section 4); for the X family it
is `score + 1..3` (section 4.4).

---

## 3. `pressureCode` (`androidx/fragment/app/q.java:830-886`)

Called by every record parser with the 5 `pressureRatio` values in record
order, e.g. `g/e.java:982` (`l(Be50, Be51, Be52, Be53, Be54)`, assigned at
`g/e.java:937-941`), `g/i.java:1383`, `g/f.java:1024`, `g/z0.java:611`,
`g/x0.java:647`. The result is stored as JSON `pressureCode`.

```
pressureCode(p0, p1, p2, p3, p4):           # raw values, not percentages
    if p0 >= 85: return 0
    idx = indices of the maximum value among p0..p4 (ties kept, in order)
    if len(idx) == 1:
        return {0: 60, 1: 60, 2: 70, 3: 80, 4: 90}[idx[0]]
    if len(idx) == 2:
        s = idx[0] + idx[1]
        return {1: 50, 2: 50, 3: 60, 4: 60, 5: 70, 6: 70, 7: 80}[s]
    if len(idx) == 3: return 80
    if len(idx) in (4, 5): return 90
    return 0
```

| Rule | Citation |
|---|---|
| `p0 >= 85 → 0` | `q.java:832,885` |
| maximum search with ties | `q.java:833-845` |
| single maximum | `q.java:847-860` |
| two tied maxima by index sum | `q.java:862-875` |
| 3 tied → 80, 4/5 tied → 90 | `q.java:877-882` |

Use: the compute classes store it as `BrushRecordEntity.pressure`
(capped at 100) – X family `og/a.java:380-383`; `og/b.c()` stores it
except when `p0 share >= 85 %` (then 0, section 4.2). No user-facing label
was found **[unconfirmed]**.

---

## 4. Score, clean and validity per device

### 4.1 Dispatch (`OcleanDataService.java:799-1473`)

`DeviceType` comes from the sync JSON `protocol` (`OcleanDataService.java:781,799`);
ordinal map `OcleanDataService.java:141-316`.

| DeviceType | Compute class / mode | Score source | Citation |
|---|---|---|---|
| OCLEAN_ONE | `og.d` (`OneCompute.kt`) | `og/d.k`: `steps` format → `og/b.e/g`, else `og/d.l` → `og/b.d()` (local) | `OcleanDataService.java:801-806`, `og/d.java:28-31,104-116,175,248` |
| OCLEAN_ONE_PRO | `og.a` mode 1 | local, `og/b.d()` | `OcleanDataService.java:807-812`, `og/a.java:178,251` |
| OCLEAN_SE | `og.e` mode 0 | not analysed | `OcleanDataService.java:813-818` |
| OCLEAN_SE_PRO | `og.c` mode 1 (default branch) | local, `og/b.c()` | `OcleanDataService.java:819-824`, `og/c.java:182,255,264` |
| OCLEAN_K1 | `og.c` mode 0 | `og/b.c()` is run, then score is replaced with the device score | `OcleanDataService.java:825-830`, `og/c.java:44,109,118-124` |
| OCLEAN_A1, A1A, A1B, A1C, A1D | `og.a` mode 0 (`AirCompute.kt`) | **local, `og/b.c()`** | `OcleanDataService.java:831-841`, `og/a.java:48,121,130` |
| OCLEAN_A1E, A1F | `og.e` mode 1 | device score | `OcleanDataService.java:842-848`, `og/e.java:176,189,242-250` |
| OCLEAN_Y3, Y3S, Y3M, Y3D, Y3P, Y3T, Y3MT, Y3N, Y3MN, Y3MTN, Y3PD, Y3MD, R3L, Y3D1 | `og.a` mode 2 | device score | `OcleanDataService.java:849-869`, `og/a.java:307-404` |
| OCLEAN_Y5 | inline, `og.a` mode 3 only for scheme lookup | device score | `OcleanDataService.java:870-1037` (`:889,947,957-974`) |
| W1, W1A, W1B, W1D, BAIYAO_YD_01 | `og.d` | not analysed | `OcleanDataService.java:1038-1047` |
| OCLEAN_C1 | inline in `OcleanDataService` (`og.e` mode 2 instance used for `h()`/`f()`/`d()`); `og/b.d()` runs, then score is replaced with the device score | device score | `OcleanDataService.java:1131-1290` (`:1209` `d()`, `:1216-1224` score/clean) |
| OCLEAN_0001, Y3D2, 0004, 0005, 0006, 0007, 000A, 000B | inline in `OcleanDataService`; the `og.d` instance is used only for `h()`/`f()`/`j()`/`i()` (`og.d.k()` is **not** called) | **device score** (JSON `score`, ≤ 100), same rules as 4.4 | `OcleanDataService.java:1291-1468` (`:1318`, `:1378`, `:1387-1389`, `:1398-1405`) |
| OCLEAN_0003 | inline in `OcleanDataService`; the `og.c` mode 2 instance is used only for `h()`/`f()`/`j()`/`i()` (`og.c.k()` is **not** called) | **device score** (JSON `score`, ≤ 100) | `OcleanDataService.java:1469-1659` (`:1488`, `:1568`, `:1578-1579`, `:1593-1596`) |

### 4.2 Local score `og/b.c()` (Air 1, SE Pro, K1 before override)

Signature `c(entity, gears, gestureCode, pressureCode, duration, validDuration, pr[5])`
(`og/b.java:139`); call `og/a.java:121` with JSON `gestureCode`,
`pressureCode`, `duration`, `validDuration` and the `#`-split
`pressureRatio` (`og/a.java:63-69,85-102`).

**Gear string** `gears` (`og/b.java:617-664` DIY, `og/b.java:764-832` preset):
for each step of the programme, `str((gear - 1) // 4 + 1)` (so gear 1-4 →
`"1"`, 5-8 → `"2"`, 9-12 → `"3"`), appended once per distinct value
(`og/b.java:646-651`, `og/b.java:818-823`). Programme lookup: `pNum < 230`
→ preset (`schemeType = 1`, `h()`), else DIY (`schemeType = 2`, `f()`)
(`og/a.java:110-118`). Preset fallback: pNum → default pNum → pNum 0
(`og/b.java:772-813`). `f()` sets `timeLong = Σ step.lengthTime`
(`og/b.java:655-662`); `h()` sets `planTimeLong = plan.times`
(`og/b.java:830`).

```
# 1. duration factor f
if schemeType == 1:                                   # preset
    times = plan(schemeId).times or 120               # og/b.java:149-155
    if duration > 300 and duration != times: duration = times
    vd = min(validDuration, duration)
    f  = vd / duration                                # float
else:                                                 # DIY
    if entity.timeLong != duration: duration = entity.timeLong   # Σ step lengths
    vd = min(validDuration, duration)
    f  = min(vd, 120) / 120
valid = 1 if vd >= 15 else 2                          # og/b.java:173

# 2. pressure shares (integer percent)
S = sum(pr)
if S == 0:
    score = int(f * 100 * 0.95); clean = int(f * 100); pressure = pressureCode
else:
    q[i] = pr[i] * 100 // S                           # i = 0..4
    if q[0] >= 85:                                    # mostly bucket 0
        score = 1; clean = 0; pressure = 0; valid = 2
    else:
        k = offset(gears, q[0])                       # table below
        r = round(random() * 3)                       # 0..3
        g = gestureCode // 20
        if k == 0:
            score = int(100 - 0.15*q[1] - 0.15*q[3] - 0.2*q[4]*(f*0.95))
            clean = int((100 - 0.1*q[1]) * (f*0.95))
        else:
            d = q[0] - k
            score = int((100 - 0.15*q[1] - 0.1*q[3] - 0.15*q[4] - d) * (f*0.95))   # double
            clean = int((100 - 0.1*q[1] - d) * (f*0.95))
        score += r + g; clean += r + g
        pressure = pressureCode

# 3. store
entity.timeLong = vd
if vd <= 5: clean = 0; score = 1
entity.score = min(score, 100); entity.clean = min(clean, 100)
entity.gesture = min(gestureCode, 100); entity.speckle = min(clean, 100)
entity.pressure = min(pressure, 100); entity.valid = valid
```

Note the operator precedence in the `k == 0` score: only the `q[4]` term is
multiplied by `f*0.95`. This is not a jadx artefact: both decompiles agree
(`og/b.java:243-244`, `sources-simple/og/b.java:228-229`: `(q4 * 0.2f) * (f * 0.95f)`).
`q[2]` is never used.

**Offset `k`** = `offset(gears, q0)`; `contains` = substring test
(`kotlin.text.q.e0`, `kotlin/text/q.java:16`):

| gears contains | k |
|---|---|
| 1, 2 and 3 | `q0 > 21 → 21`; `11 ≤ q0 < 21 → 10`; `7 ≤ q0 < 10 → 6`; else 0 |
| 1 and 2 (not 3) | `7 ≤ q0 < 21 → 6`; `q0 > 21 → 21`; else 0 |
| 1 and 3 (not 2) | `7 ≤ q0 < 10 → 6`; `q0 > 10 → 10`; else 0 |
| 2 and 3 (not 1) | `11 ≤ q0 < 21 → 10`; `q0 > 21 → 21`; else 0 |
| only 1 | `q0 > 6 → 6`; else 0 |
| only 2 | `q0 > 21 → 21`; else 0 |
| only 3 | `q0 > 10 → 10`; else 0 |
| none (empty) | 0 |

| Step | `sources/` | `sources-simple/og/b.java` |
|---|---|---|
| method | `og/b.java:139` | `:145` |
| plan `times`, default 120 | `og/b.java:149-155` | `:148-155` |
| duration factor | `og/b.java:156-172` | `:157-164` (preset, `300`), `:290-298` (DIY) |
| valid by `vd >= 15` | `og/b.java:173` | `:166-167`, `:287-289` |
| shares, `q0 >= 85` | `og/b.java:175-189` | `:170-184` (`85` at `:182`) |
| offset table | `og/b.java:191-236` | `:203-221`, `:248-281` (see caveat at the top) |
| `round(random()*3)`, `gestureCode/20` | `og/b.java:238-239` | `:223`, `:224` |
| `k == 0` formulas | `og/b.java:240-245` | `:226-230` |
| `k != 0` formulas | `og/b.java:246-255` | `:240-247` (`0.95d` at `:243`) |
| sum, `pressure = pressureCode`, `valid` | `og/b.java:256-258` | `:231-238` (`L97`, `L98`) |
| `vd <= 5`, caps, store | `og/b.java:260-273` | `:185-201` (`L100`) |
| `S == 0` branch | `og/b.java:275-293` | `:176` (branch), `:282-286` (`L99` → `L98`) |

The `sources/` output of `c()` leaves `valid` unassigned and `pressure = 0`
on the computed branch and places the `S == 0` branch after the method body
(`og/b.java:273-293`). The `simple` decompile resolves it: the computed
branch and the `S == 0` branch both pass through `L98`, which sets
`pressure = pressureCode` and `valid = (vd >= 15 ? 1 : 2)`
(`sources-simple/og/b.java:235-238`, `:282-286`); only `q0 >= 85` stores
`score = 1`, `clean = 0`, `pressure = 0`, `valid = 2`
(`sources-simple/og/b.java:182-184`; `score` = `r13 = 1` from `:149`,
`pressure` = `r18 = 0` from `:169`). The pseudo-code
above follows this.

After `c()`, `og/a` mode 0 caps score at 100 again (`og/a.java:130`).

### 4.3 Local score `og/b.d()` (One Pro, One via `og/d.l`, C1 before override)

`d()` (`og/b.java:303-532`) is `c()` with these differences:

| Difference | `sources/` | `sources-simple/og/b.java` |
|---|---|---|
| `pressure = min(pressureCode, 100)` in every branch (also when `q0 >= 85`) | `og/b.java:441,515` | `:350` (shared block `L108`; `q0 >= 85` reaches it via `:340-343`) |
| after storing: `valid = 2` if `score <= 1` | `og/b.java:444-447` | `:353-356` |
| zone bonus (below), applied unless `q0 >= 85` | `og/b.java:448-498` | `:357-395` (`q0 >= 85` sets `r2 = true` at `:342`, skip at `:389`) |

Zone bonus (follows `sources-simple/og/b.java:357-395`; the conditions in
`og/b.java:449,477` are inverted in the `sources/` output: there
`gestureArray != null` and `strArr != null` skip the bonus, in
`sources-simple` `null` skips it, `:358`, `:360`, `:372`, and
`length <= 5` returns, `:375`):

```
a = gestureArray split on '#' (trailing empties dropped)
if a is not None and len(a) > 5:
    z = [int(a[1]), int(a[2]), int(a[3]), int(a[4])]
    s = sum(z)
    bonus = 0
    if s > 0:
        for v in z:
            if v * vd // s >= 15: bonus += 25       # integer arithmetic
    if not light_dominant:                           # q0 < 85
        score = max(int(score*0.8 + bonus*0.2), 1)
        clean = max(int(clean*0.8 + bonus*0.2), 1)
```

Constants: `+25` at `sources-simple/og/b.java:384` (threshold `15` at
`:383`), `0.2f` at `:390`, `0.8f` at `:391-392`, `max(…, 1)` at `:393-394`
(same in `og/b.java:484-497`). The bonus reads gestureArray entries 1-4 (a 4-zone
layout). For 12-entry gestureArrays of 8-zone devices this reads entries
that are not the 8 zones of section 2.4. HH devices (0001/0003/0004/000A/000B)
do not reach this path: they are imported inline with the device score
(section 4.1).

### 4.4 Device score (X family, Y5, HH devices 0001/0003/0004/000A/000B, A1E/A1F, C1)

`og/a` mode 2 (`og/a.java:307-404`), identical in the inline Y5 code
(`OcleanDataService.java:947-974`) and the inline HH code
(`OcleanDataService.java:1378-1405`; 0003: `:1568-1596`):

```
entity.timeLong = validDuration                     # og/a.java:379
entity.pressure = min(pressureCode, 100)            # og/a.java:380-383
entity.gesture  = min(gestureCode, 100)             # og/a.java:384-387
entity.speckle  = min(score, 100)                   # og/a.java:388
entity.score    = min(score, 100)                   # og/a.java:389
entity.valid    = 1 if score > 1 and validDuration >= 15 else 2   # og/a.java:390
entity.clean    = min(score + round(random()*2) + 1, 100)        # og/a.java:399-400
if entity.timeLong <= 5: clean = 0; score = 1       # og/a.java:401-404
```

`b8.a.H(double)` is a rounding helper (`b8/a.java:244-252`), so `clean` is
`score + 1 .. score + 3`. A device score of 1 (or ≤ 1) makes the record
invalid (`og/a.java:390`); invalid records are left out of the day sums
(section 5).

`og/e` mode 1 (A1E/A1F, `default` branch) keeps the device score, sets `speckle = 0`,
`timeLong = validDuration`, and the same `valid` rule
(`og/e.java:241-250`). C1 is imported inline (section 4.1).

---

## 5. Daily ratios (report "three-leaf" view)

Day list: `SELECT * FROM BrushRecord WHERE IsValid = 1 AND isOnload != 2 AND Date = ? AND userTagId = ?`
(`df/f.java:198-203`, DAO `xc/i.java:320-322`, called as
`f9203b.n(date, userTag)`). Only **valid** records count.

```
timeLongSum = Σ record.timeLong        # validDuration-based, seconds
scoreSum    = Σ record.score
count       = number of records

timesRatio    = count / 2.0
timeLongRatio = timeLongSum / 240.0
scoreRatio    = scoreSum / 180.0
```

| Value | Calendar cells | Report header | Display cap |
|---|---|---|---|
| times | `MineReportModel.java:93-96` | `page/report/mine/m.java:49`, `MineReportActivity.java:355` (`e / 2.0f`) | `"2+"` if > 2 (`MineReportActivity.java:349-353`) |
| timeLong | `MineReportModel.java:85-97` | `m.java:41-45`, `MineReportActivity.java:355` (`f9204c / 240.0f`) | `"4:00+"` if > 240 s (`MineReportActivity.java:339-343`) |
| score | `MineReportModel.java:87,98` | `m.java:42-46`, `MineReportActivity.java:355` (`f9205d / 180.0f`) | `"200+"` if > 200 (`MineReportActivity.java:344-348`) |

The same `/240`, `/2`, `/180` scaling is used in the day fragment
(`page/report/other/f.java:465-488`) and the week view
(`page/report/week/a.java:135,152`). The ratios are not capped before
being passed to `ThreeLeafView.b(...)`.

Weekly helper (`m.java:73-86`): sums `timeLong`, `score`, `overPullNum` and
`E(record)` = number of `pressureDistribution` entries with `v * 4 > 400`
(`MineReportModel.java:112-159`) over the week's records.

---

## Contradictions with CLAUDE.md

1. **Enum name.** CLAUDE.md calls the profile enum `cc.a`/`EnumC1322a`.
   In 4.0.8 it is `fc/a.java` (`FunctionType`); `cc/a.java` is `MMkvHelper`
   (`cc/a.java:6-8`, `fc/a.java:3-5`); `isNewValidBrushTime()` is
   `fc/a.java:205`. `cc.a` is an older obfuscated name that 4.0.8 no longer uses for the enum.
2. **YD0003 on the raw-seconds path uses threshold 8, not 9.** CLAUDE.md:
   "Profiles with `isNewValidBrushTime` … covered when `raw >= 9`". Source:
   the per-profile threshold block (Y3PD 10, YD0003 8, else 9) applies to
   both paths (`a2/b.java:316-342`; `sources-simple/a2/b.java:236`,
   `:252`, `:262-292`), and YD0003 has
   `isNewValidBrushTime = true` (`fc/a.java:44`). So OCLEANY3PB (YD0003) is
   covered at `raw >= 8`. The "YD0003 → 8" entry in CLAUDE.md's normalised
   list never applies: YD0003 never takes the normalised path.
3. **Not every `isNewValidBrushTime` profile uses `raw >= 9`.** YD0005/YD0006
   use `I()` (0 → 1, ≤ 7 → 2, > 7 → 3, `a2/b.java:379-402`, dispatch
   `xg/a.java:70`); the 12-zone YD000C… profiles use `J()`
   (`a2/b.java:404-432`); YD000E uses `K()` (`a2/b.java:434-452`).
4. **"No literal 7 s threshold anywhere in the APK" is wrong.** `a2/b.I()`
   uses `<= 7.0f` (`a2/b.java:395-396`) – only for the type-17 8-zone
   profiles (YD0005/YD0006), not for the X family.
5. **The normalisation multiplier is validDuration, not the session
   duration.** CLAUDE.md: "`getTimeLong()` (the session duration in
   seconds)". Every compute path sets `timeLong` from `validDuration`
   (`og/a.java:379`, `og/b.java:260`, `og/e.java:246`,
   `OcleanDataService.java:947`). The integration uses `duration`.
6. **The 12-zone thresholds `<=2.0 → 1, <5.5 → 2, else 3` apply to K1
   only** (`a2/b.F`, `xg/a.java:77`); other 12-zone profiles use `J()` on
   raw values (`< 1 → 1`, `< 5 → 2`).
7. **"The X-family records carry the score at byte 33 and do not use this
   path" – confirmed, also for the HH devices.** (Corrected by the verifier:
   an earlier draft claimed 0003 and 0001/0004/000A/000B use a local score.)
   OCLEAN_0001/Y3D2/0004–0007/000A/000B (`OcleanDataService.java:1291-1468`)
   and OCLEAN_0003 (`:1469-1659`) are imported inline with the JSON `score`
   (`:1318`, `:1388`; `:1488`, `:1578`); the `og.d`/`og.c` instances there
   are used only for the programme lookup and the DB write, their `k()`
   (which would run `og/b.d()`/`og/b.c()`) is never called.
8. **`pressureCode` location.** CLAUDE.md cites `a.b.m14b` (an older
   obfuscated name). In 4.0.8 it is `androidx/fragment/app/q.java:830-886`
   (`l`; `sources-simple/androidx/fragment/app/q.java:877`). The logic
   matches CLAUDE.md's description.
9. **Day duration rating counts only valid records** (`IsValid = 1`,
   `df/f.java:203`) and sums `timeLong` (= validDuration). CLAUDE.md says
   "today's total brushing time / 240 s" without either restriction.

## Open points

- Meaning of level codes 1/2/3/4 (and K1's +5) in the diagram view: the
  renderer of `MineReportActivity.Y(score, profile, levels)` was not traced.
- What the `f10175f` flag in `g/e.java:936` is; with it set, gestureArray
  and pressureRatio are emitted as `[a,b,…]`, which the `#`-split coverage
  and score code cannot parse (coverage would stay at level 4).
- `og.d.k()` (OCLEAN_ONE only) chooses `og/d.l` (→ `d()`) or the `steps`
  path via `CheckDeviceVision.oneProtocol(f12994i)` (`og/d.java:28-31`,
  `og/b.java:88`); not analysed. HH devices do not use `og.d.k()`
  (section 4.1).
- `d()` zone bonus reads gestureArray entries 1-4 (a 4-zone layout); it only
  affects One / One Pro / C1 (before C1's score override).
- `og.e` mode 0 (SE) and `og.d` `steps` path (`og/b.e/g`, `og/b.java:534-615`,
  `og/b.java:666-762`) were not documented; not relevant to supported
  devices.
- Whether the X-family `gestureArray` always has exactly 12 entries (so
  `off = 0`) is a record-layout question for `05-session-records.md`.
- Labels for `pressureCode` values (0/50/…/90) are not in the code paths
  traced.
