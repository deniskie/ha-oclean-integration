# 09 – Open questions and contradictions with CLAUDE.md

Collected from the "Open points" sections and every **[unconfirmed]** marker
in `01`–`07`, deduplicated. "From" names the file and section. "Settle by"
says what evidence would close the question: a **log** (`oclean_ble.log`
with debug on), a **BLE capture** (Android HCI snoop of the official app), a
**hardware test**, or **decompile** (where the normal jadx output is
damaged: `apk/oclean-project-4.0.8/sources-simple/` holds the full
`jadx -m simple` output; `-m simple` can drop the unconditional `goto` at the
end of a block, so control-flow conclusions were cross-checked against
`jadx -m fallback` (raw register code, not stored in the repo). Only 4.0.8 is
cited.

Part 2 lists every contradiction with `CLAUDE.md` found in `01`–`07` and
checks `custom_components/oclean_ble/` against it.

---

## Part 1 – Open questions

### 1.1 Identification

| # | Question | Why the APK cannot answer it | Settle by | From |
|---|---|---|---|---|
| ID-1 | Which HH code (if any) do OCLEANX20, OCLEANV1a, OCLEANV20 send, and which handler would the app use? | Not `DeviceType` names (`DeviceType.java:137-243`); the app would only accept them through an HH code, which is firmware data | DIS dump (2A24 + 2A27 hex) from such a brush (log) | 01 §4.2 [unc], 01 Open points |
| ID-2 | Does an HH revision shorter than 2 bytes really end in the generic connect error? | Inferred from `bytesToAscii` throwing (`ConverterUtils.java:27-31,304-306`); never observed | Not needed for the integration (no such device known) | 01 §2.1 [unc] |
| ID-3 | Is the 2A26 firmware-revision branch dead, so `bind_device_version` is always empty? | 2A26 is not queued (`j/h.java:400`); the UI path that would show it was not traced | Trace the device-info page; irrelevant to BLE behaviour | 01 Open points [unc], 02 §2 note |
| ID-4 | Where is `BindLabelEntity.deviceAt` (HH code used in later profile lookups) filled? | Not traced; only `bind_device_protocol_type` MMKV key found (`OcleanDataService.java:2078-2080`) | Further jadx trace | 01 Open points |
| ID-5 | ~~Is the `a2/b.G` threshold block applied to the raw branch in 4.0.8 too?~~ **Resolved 2026-12-19: yes.** | — | jadx `simple` mode: `sources-simple/a2/b.java:236` (branch), `:252` (`L13`, shared block), `:276-280` (YD0003 → 8.0f), `:327` (normalised path `goto L13`) | 01 Open points, 06 §2.4 |
| ID-6 | `fc.a.YD000E.type = 178` – typo for 18? `OCLEAN_0007/0008/0009` have handlers but no profile – intended? | App-internal intent | Not needed (unsupported WiFi devices) | 01 Open points |

### 1.2 Connection

| # | Question | Why the APK cannot answer it | Settle by | From |
|---|---|---|---|---|
| CO-1 | Can back-to-back CCCD writes (no wait for `onDescriptorWrite`) drop subscriptions on some Android stacks? | Platform behaviour, not app code (`g/d.java:389-407`, `j/h.java:245-268`) | BLE capture of the app connecting | 02 Open points [unc] |
| CO-2 | ~~What happens in `g/b` when a handler posts `state=false` (multi-packet `0302` or `*B#` still incomplete)?~~ **Resolved 2026-12-19:** the result is dropped and the loop polls the result queue again with a fresh `receiveTimeout` (15 s in the app). The command ends only on a `state=true` result, an exception, or 15 s without any result (→ −102 / `0x51`, `onTimeout`). So the timeout is per notification, not per command | — | `sources-simple/g/b.java:62-68` (`if (state == false) goto L19`, L19 = `poll(d.e)`), `:154-162` (null → −102), `sources-simple/a0/g.java:132-134` (`l.e` → `onTimeout`); confirmed in `jadx -m fallback` (`L22f: goto L9b`, loop flag unchanged) | 04 §1.2, 04 Open points, 05 §2.4, 05 Open points |
| CO-3 | ~~A `*B#` stream that contains only short (24-byte) records: is it cleared without being stored?~~ **Resolved 2026-12-19 (app side): no, it times out.** `w.b.e` completes only when at least `count × 42` bytes arrived; until then every fbb90 packet posts `state=false` (CO-2), so a shorter stream ends in −102 after 15 s without a packet → `onTimeout` is empty → nothing stored, no `0202`. The "`g/g` skips records < 42 bytes" reading of 02 was wrong: the buffer is always exactly `count × 42` bytes and is cut at a fixed 42-byte stride; the `< 42` branch never advances and is unreachable. Still open (firmware): whether an OCLEANY3X really sends fewer than `count × 42` bytes ([emp] #154 says yes) | — | `sources-simple/w/b.java:334-345,357-373`; `sources-simple/g/g.java:647-666,794-802`; `sources-simple/g/i.java:1483-1502,1676-1682`; CO-2; `OcleanDataService.java:343-347,374-378` | 02 Open points, 05 §4.7, 05 Open points |
| CO-4 | Queue item `34` (0003 during pairing) has no branch in the dispatcher – what was it meant to do? | Dead code (`l0.java:110-328`) | Not needed | 02 Open points |
| CO-5 | In which order do the pairing `AutoCommand` queue and the service's own `onCompleteConnection` queue run on the same connection? | Two independent LiveEvent paths (`ODS:2091-2100`, `ODS:2201-2240`) | BLE capture during pairing | 02 Open points |
| CO-6 | What is the per-device MTU flag `vc.k.a(mac)` and when is it set? | Not traced (`ODS:1792,1851`) | Further jadx trace / capture (MTU 123 vs 23) | 02 Open points |
| CO-7 | Public API that reaches `g/e` mode 1 `w(int,int)` (`0213` + raw byte). **Answered by 03**: `syncRunningGears` → `w` (`OcleanBleManager.java:2070-2077`, `:2676-2678`) | – | closed | 02 Open points; 03 §0213 |

### 1.3 Commands

| # | Question | Why the APK cannot answer it | Settle by | From |
|---|---|---|---|---|
| CM-1 | ~~Exact ACK prefix sets of `g/i` mode 0 vs mode 1.~~ **Resolved 2026-12-19:** they differ. **i0:** 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0216 0217 0222 0223. **i1:** 0201 0202 0206 0209 020B 020D 020F 0211 0212 0213 0214 0216 0217 0221 02A0 (no 0222/0223; `0215` is INFO). A prefix whose hash matches but whose string does not goes to the INFO default (fallback output) | — | i0: `sources-simple/g/i.java:1708-1726,1907-1937`; i1: `sources-simple/g/i.java:1217-1325` (STATE push `:1225`, `0215` INFO `:1271-1273`) | 03 §ACK, 03 Open points, 04 §4.1, 04 Open points |
| CM-2 | ~~Does `g/g` answer `0230` with a STATE ack?~~ **Resolved 2026-12-19: yes**, `0230` → STATE "OK" like 0201…0229 (`0227` is INFO `{tag,state}`) | — | `sources-simple/g/g.java:357-394` (`0230` at `:392`, STATE push `:394`) | 03 §master table, 03 Open points, 04 §4.1 |
| CM-3 | ~~`i2` ack list: does it include `0723`?~~ **Resolved 2026-12-19: yes.** i2: 0202 0206 020B 020E 0239 0240 0723 (BAIYAO_W1, unsupported) | — | `sources-simple/g/i.java:1081-1112,1179-1190` | 03 §ACK, 04 §4.1 |
| CM-4 | ~~Gear → hint byte mapping of `0206` for `schemeType != 0`.~~ **Resolved 2026-12-19:** as 03/07 state: `hintType == 1` → 32; otherwise gear 1→5, 2→6, 3→7, 4→8, 5→17, 6→18, 7→19, 8→20, 9→21, 10→22, 11→23, 12→24, other → 0; step = [hint, gear, duration]; trailer `00 05`. Matches `_GEAR_ENCODE` (`coordinator.py:286`) | — | `sources-simple/androidx/fragment/app/q.java:1173-1238` | 03 Open points; 07 §1.3 |
| CM-5 | ~~Meaning of `0211` payload bytes 2/3.~~ **Resolved 2026-12-19:** byte 0 = `i` clamped 0–2, byte 1 = age in years clamped 3–18, byte 2 = birth month (1–12), byte 3 = birth day of month. A birthday in the future gives age 0 → 3. Empty string → 4 zero bytes. 07 §8.2 is right | — | `sources-simple/com/ocleanble/lib/utils/DateUtils.java:27-50` (`getAgeByDate` returns (age, month, day)), `:76-100` (`getBirthdayInfo`) | 02 §5.3, 03 §Other commands, 03 Open points, 07 §8.2 |
| CM-6 | Value ranges of `0216` (language) and `0221` (theme) | UI tables not traced | jadx trace of the language/theme pages | 02 Open points, 03 Open points |
| CM-7 | Unit of the `0217` brush-head limit (minutes vs days) | The app never calls `setRunningHeadMaxTime` and never displays `headMaxTimeLong`/`headUsedTimeLong` (03 §0217) | [emp] #172 already argues minutes (14 after 6 × 150 s, limit 240); a hardware test (write a small value, brush past it, watch for a reminder) would confirm | 03 §0217, 03 Open points, 04 §3.6 |
| CM-8 | Semantics of `0209` "Wake-up mode" (`01` / `EC`) | Only the label `device_info_text_wakeUpMode` exists (`strings.xml:598`) | Hardware test: toggle and observe | 03 §0209, 03 Open points, README |
| CM-9 | Wire bytes of `syncBrushArea` (`0315`), `readCounterModel`, `syncCounterModel`, `readRunningState`, `readAreaState` | Not overridden by e/f/g/i (`g/d.java`) | Not needed for supported handlers | 03 Open points |
| CM-10 | Which firmware expects `0206` with `schemeType == 0` (voice-number encoding), and is `cleanPower` needed by newer handlers? | No app caller sets `schemeType = 0`; `cleanPower` is never read (`q.java`, `g/`) | Not needed | 07 Open points |
| CM-11 | Behaviour of a brush that gets tz index 27 (GMT+08:00) because the phone's DST offset is not in the 33-entry table | Firmware behaviour (`DateUtils.java:143-155`) | Hardware test / log of the `0302` clock after calibration | 07 Open points |

### 1.4 State and settings

| # | Question | Why the APK cannot answer it | Settle by | From |
|---|---|---|---|---|
| ST-1 | Meaning of `0303` byte 0 values (`0x01` charger, `0x02` off, `0x03` docked + full?) | The app never interprets byte 0 for e/f/g/i m0/m1; `onChargingStateChange` has no implementation (`OnOcleanDataChangeListener.java:11`) | Log on the dock with a full battery (`0x03` not seen yet) | 04 §2.4 [emp], 04 Open points, README |
| ST-2 | `0303` bytes 1-2 (battery mV) and byte 4 | Not read by the APK | Already [emp] (86 replies); nothing more from the APK | 04 §2.4 |
| ST-3 | Value tables of `deviceTheme`, `deviceLanguage`, `schemeType`, `factorySettings`, `pvModel`; meaning of the u32 voice word (data 4-7) beyond 3 flags | UI code not traced | jadx trace | 04 Open points |
| ST-4 | Does Android's `Calendar` roll over invalid clock bytes (month 0) leniently? Relevant to OCLEANY3PB month = 0 (#155) | JDK/Android behaviour, not APK code | Not needed: the integration does its own date handling | 04 §3.5 [unc], 04 Open points, 05 §3.1 |
| ST-5 | ~~Does `g/i` m0/m1 and `g/g` really post two results per reply (parsed + hex)?~~ **Resolved 2026-12-19: no**, exactly one result per reply. Every `d.u(…)` in `v()` is followed by `return` (checked in `jadx -m fallback` for `g/g` and `g/i`); the extra hex push in the normal output is a jadx artefact | — | e.g. `sources-simple/g/i.java:1332` (i1 `0303`), `:1467` (i1 `0302`), `:1901` (i0 `0302`); `sources-simple/g/g.java:406-407` (`0227`), `:628` (`0302`) | 04 §4.2 |
| ST-6 | Why does OCLEANY3PB lose its clock between connections, and does `0213 02` fix it? | Firmware behaviour; the app sends `0201` + `0213 02` on every connection (02 §8) | Clock-probe log (`grep "clock probe\|0302 device clock"`) | README, 04 §3.6 |

### 1.5 Session records

| # | Question | Why the APK cannot answer it | Settle by | From |
|---|---|---|---|---|
| RE-1 | Meaning of variant C bytes 19-22 (gesture elements 1-4) and of variant A bytes 16, 18-22, 31-32 | Read or skipped without a label (`q.java:336`, `g/i.java:1264-1298`) | Correlate logs with brushing behaviour | 05 Open points |
| RE-2 | Variant C byte 30: both the 8th zone and the first 4 `powerArray` entries – real, or an app off-by-one? (the `[…]` form uses bytes 31-32) | App code is the only reference (`g/i.java:1306-1317,1328`) | Logs: check whether byte 30 behaves like a zone value or like 2-bit levels | 05 Open points |
| RE-3 | `gestureCode` labels (0…255 / 2-bit?) | No mapping found in sources or strings (CLAUDE.md search); 05 shows it is a whole byte (18 or 19), not a 2-bit field | Not settleable from the APK | README, 05 §4.3 |
| RE-4 | `powerArray` meaning: power intensity (CLAUDE.md lead) or per-zone **pressure** levels? The cloud field it is filled from is `pressure12` | Never displayed or switched on (`BrushRecordEntity.java:340`, `BrushRecordResult.java:31`) | Correlate with the official app's report / cloud data | 07 Open points [unc], README |
| RE-5 | OCLEAN_0002 records (variant F) are parsed but not stored by `OcleanDataService.a()` – is there another consumer? | Not traced | Not needed (no supported device) | 05 Open points |
| RE-6 | Y5 inline import (`OcleanDataService.java:870-1037`) not traced field by field | – | jadx trace if Y5 users report issues | 05 Open points |
| RE-7 | What is `f10175f` and can the `[…]` encoding occur? **Answered by 05 §3.2**: manifest meta-data `VALIDATE = false` (`resources/AndroidManifest.xml:168-170`) → `#` encoding only | – | closed | 06 Open points; 05 §3.2, 05 Open points |
| RE-8 | Does the X-family `gestureArray` have exactly 12 entries (`off = 0`)? **Answered by 05**: `#` form has 13 entries for variants A/B/C (`off = 1`), 12 for D/E | – | closed | 06 Open points; 05 §4.1-4.5 |

### 1.6 Evaluation

| # | Question | Why the APK cannot answer it | Settle by | From |
|---|---|---|---|---|
| EV-1 | Labels of diagram levels 1/2/3/4 (and K1's +5) | Renderer `MineReportActivity.Y(...)` not traced | jadx trace of the renderer | 06 §2.2 [unc], 06 Open points |
| EV-2 | User-facing labels of `pressureCode` (0/50/…/90) | Not found in the traced paths | jadx trace of report UI | 06 §3 [unc], 06 Open points |
| EV-3 | `og.d.k()` `oneProtocol` / `steps` path, `og.e` mode 0, `d()` zone bonus | Not analysed | Not needed (One / One Pro / SE / C1 only) | 06 Open points |

### 1.7 Entities

| # | Question | Why the APK cannot answer it | Settle by | From |
|---|---|---|---|---|
| EN-1 | Zone order of the 8 `gestureArray` values (index → tooth zone). `BrushAreaType` is not linked to any record parser; the guidance UI uses a different order (`BrushDeadGuidance2Fragment.java:132`) | Needs the diagram renderer | jadx trace of `MineReportActivity` diagram, or a hardware test (brush one zone only) | 07 Open points, 07 Contradiction 5 |

---

## Part 2 – Contradictions with CLAUDE.md

Each row: the claim in `CLAUDE.md`, what `01`–`07` found, and the impact on
the integration (checked by grep in `custom_components/oclean_ble/`, no
code changed). Impact classes:

- **Potential bug** – the code follows the CLAUDE.md version and that changes behaviour.
- **Matches APK** – the code already does what the APK does.
- **Doc only** – a wrong comment/docstring, behaviour unaffected.
- **Unaffected** – the topic is not implemented or only concerns unsupported devices.

### 2.1 Connection and commands

| # | CLAUDE.md says | APK 4.0.8 (01–07) | From | Impact on integration |
|---|---|---|---|---|
| X-1 | `0202` is posted in the `onSucceed` of the **cloud upload** when the server answers 1 or 2 | `onSucceed` of the `readRunningData` (`0307`) listener; 1/2 are results of the local parser `a()`; `0202` after every `0307` reply with `size != 0`, cloud upload runs in parallel and never triggers it (`OcleanDataService.java:334-379,769-780,1661,1863`) | 02 C1, 03 §0202, 05 C6 | **Matches APK** for the `*B#` path: `_clear_stored_sessions` clears only for header count > 0, complete stream, newest session imported (`coordinator.py:1448-1461`). **Doc only**: docstring still cites the cloud upload (`coordinator.py:1429-1430`). **Deliberate deviation**: `INLINE_STORE_CLEAR_MODELS` (OCLEANV20) clears on a count-0 reply (`const.py:265`, `coordinator.py:1416-1419,1448-1452`); the app never sends `0202` for `size == 0` (`OcleanDataService.java:774-776`), but V20 has no APK handler (ID-1) |
| X-2 | "TYPE0": `020E` + BE timestamp, `0303/0302/0308` via fbb85, `0309` pagination; OCLEANA1 = LEGACY, session via fbb86 READ | No e/f/g/i m0/m1 handler sends `020E`, `0308` or `0309` for sessions. A1–A1D (f1) use `0201`, `0307`@fbb89, `*B#` on fbb90. `020E` only in i2; `0308`/`0309` only in g (growth / OTA state) and i2 | 02 C2, 03 C2, 05 C5, 05 §6 | **Matches APK** for Air 1: `LEGACY` uses `0201`, `0307`@fbb89, fbb90 (`protocol.py:120-139`). **Potential bug (low)**: the `UNKNOWN` profile (used when the model ID is absent, i.e. before the first DIS read) still sends `020E` (`uses_t1_calibration` false → `coordinator.py:2093,2138`), `0308` on fbb85 and `0309` pagination (`protocol.py:148-163`, `coordinator.py:2407`). `TYPE0` (`protocol.py:66-75`) is unused. **Doc only**: `const.py:58,63,65` and the `DeviceProtocol` docstring (`protocol.py:36-46`) describe the TYPE0 path as real |
| X-3 | `0313` is only used by handlers for 0008/0009/000E/000F | `g/e` mode 1 (A1E/A1F) sends `0313` = `readRunningGears` in connect queue item 32 (`g/e.java:342-351`, `l0.java:173-179`) | 03 C1 | **Unaffected** (code never sends `0313`). **Doc only**: comment claims A1e/A1f reset the brush head with `0313` (`protocol.py:231-232`); `0313` is a read, and e1 has no `020F` at all |
| X-4 | The `020F` + `"OK"` wait (`g/b.java:71-96`) is presented as `020F`-specific | Generic: every command waits `receiveTimeout` (15 s in the app, restarted for every `state=false` packet, CO-2) and every prefix in the handler's ACK list must answer `OK` (`g/b.java:71-100`, `OcleanApplication.java:75`) | 03 C3, 08 §7 | **Partly matches**: only `020F` (`coordinator.py:792-793`) and `0202` (`coordinator.py:1466`) wait for `OK`; other writes do not. `BRUSH_HEAD_RESET_ACK_TIMEOUT = 3.0` s (`const.py:175`) vs the app's 15 s – a slow brush could be reported as failed. Not a behaviour bug, a refinement |
| X-5 | Only `0213 02` (binding) is described | On A1E/A1F (e1) `0213` + 1 byte is `syncRunningGears`; binding is unsupported there (`g/e.java:1020-1032,363-364`) | 03 C4 | **Unaffected**: `0213 02` goes only to OCLEANY3PB (`BINDING_CONFIRM_MODELS`, `protocol.py:288`). Note (not a CLAUDE.md claim): the app sends `0213 02` on every connection to many more models (08 §2) |
| X-6 | `0217` missing only for the Air 1 family (`g/f` m1, `g/e` m1) | Also missing in `g/f` m0 (0002) and `g/i` m2 (`g/f.java:1611-1622`, `g/i.java:1719-1737`) | 03 C5 | **Unaffected** (0002 and BAIYAO_W1 are not supported; `NO_BRUSH_HEAD_MAX_MODELS`, `protocol.py:379-381`) |
| X-28 | (not a CLAUDE.md claim) "The stream is also complete once `record_count` records are split, since it is shorter than count × 42" (issue #154 short records) | The app never accepts such a stream: `w.b.e` needs ≥ `count × 42` bytes, so it times out after 15 s without a packet, stores nothing and sends no `0202` (CO-3) | 05 §2.4, §4.7 | **Deliberate deviation**: `_STORED_STREAM_COMPLETE = len(records) >= count` (`coordinator.py:1591`) also counts a split short-record stream as complete, so with `clear_after_import` the integration sends `0202` where the app would not (`coordinator.py:1450-1456`). Data is imported first, so nothing is lost; the app would just keep the sessions on the brush |
| X-29 | (not a CLAUDE.md claim) "each command waits for a reply before the next one, as the APK does (g/b.java)" (`coordinator.py:2363-2366`) | The app waits for the *complete* reply: a multi-packet `0302` frame posts `state=false` per packet and `g/b` keeps waiting, 15 s per packet (CO-2) | 04 §1.2 | **Refinement**: `reply_received` is set on any notification (`coordinator.py:1624-1625`), so `0307` can be written after the first `0302` packet. Per-characteristic routing (#172) keeps the streams apart; not a known bug |

### 2.2 Identification

| # | CLAUDE.md says | APK 4.0.8 (01–07) | From | Impact on integration |
|---|---|---|---|---|
| X-7 | The HH code is resolved *before* the model string | Two exceptions: model `OCLEANY3D2` always wins; an HH code not in the enum gives `UNKNOWN` (no fallback); HH `0000` is ignored; HH needs ≥ 6 bytes (`DeviceType.java:109-118,126`, `i/a.java:235`) | 01 C5, C6 | **Minor deviation, no practical bug**: `hh_device_code` accepts ≥ 4 chars, has no `0000` or `OCLEANY3D2` exception (`protocol.py:333-337`). `0000` is in no code set, so it acts like "no HH". An unknown HH code falls back to the model map (more lenient than the app) |
| X-8 | Threshold enum is `cc.a` / `EnumC1322a` | In 4.0.8 the enum is `fc/a.java` (FunctionType); `cc/a.java` is `MMkvHelper` (`cc/a.java:6-27`) | 01 C1, 06 C1 | **Unaffected** (no reference in code; only CLAUDE.md text) |

### 2.3 State and settings

| # | CLAUDE.md says | APK 4.0.8 (01–07) | From | Impact on integration |
|---|---|---|---|---|
| X-9 | `g/i.java:1620` forwards `0303` byte 0 as `ChangeType.STATE` → `onChargingStateChange` (`g/c.java`) | Only `g/i` mode 2 (BAIYAO_W1) on 6c290d2e; in e/f/g/i m0/m1 `0303` is a command result `{status, capacity}`; dispatch is `g/d.t()`, `g/c` is only the switch map | 04 C1, 07 C1 | **Unaffected**: `charging` is parsed from empirical data (`parser.py:470-486`) |
| X-10 | "Like the app, it is taken only when byte 3 (capacity) is > 0" | The `capacity ≤ 0` → `ERROR` rule exists only in `g/i` mode 2 (`g/i.java:1617-1618`) | 04 C2 | **Doc only**: comment `parser.py:481` ("The app treats capacity <= 0 as an error"); the gate itself is harmless |
| X-11 | `0302` offsets are the same in g/e, g/f, g/g, g/i | Head counters (25-31) and `deviceLanguage` absent in e1, f0, f1 (min data 25/27); `headUsedTimeLong` is u8 at 15 in i1 and f2; f0 bytes 25/26 are `factorySettings`/`pvModel`; i2 has no `0302` | 04 C3, C5 | **Matches APK in practice**: `parse_device_settings_frame` reads the same offsets for all models but gates by length (`parser.py:1541-1545`), so the 26-byte OCLEANA1a frame yields no head fields; `headUsedTimeLong` is not read at all. Latent: a ≥ 27-byte frame from an Air 1 model would be read as head max. **Doc only**: docstring `parser.py:1521-1525` repeats "same offsets in every handler" |
| X-12 | Readback bytes 1 brushPause / 2 raiseWake / 12 brushMode "same in g/e, g/g, g/i, g/f" | Byte 12 everywhere; bytes 1/2 only in e0, g, i0 (others read a voice word at 4-7 and ignore 0-3) | 04 C4 | **Matches APK in effect**: bytes 1/2 are parsed for every model (`parser.py:1531-1533`), but the switch entities are gated per handler exactly as the APK (`device_switch_keys`, `protocol.py:407-439`) |

### 2.4 Session records

| # | CLAUDE.md says | APK 4.0.8 (01–07) | From | Impact on integration |
|---|---|---|---|---|
| X-13 | `*B#` header = `"0307*B#"` + count[2] + **RecordLen[1-2]** + data (4.0.4 `p352w/C5733b`) | TYPE1 handlers (e0, g, i0, i1) and f1/f2 use `w.b.e`: no length byte, fixed 42, data from byte 7. A length byte (byte 7) exists only in `w.b.b`: e1 (A1E/A1F) and f0 (`w/b.java:83-149,285-351`) | 05 C1 | **Matches APK** for TYPE1/Air 1: `expected = count × 42` (`reassembly.py:101`). **Potential bug**: OCLEANA1e/OCLEANA1f are mapped to `TYPE1` (`protocol.py:234-235`) and parsed with the 42-byte `C3385w0` parser (`reassembly.py:64`). The app reads them with `w.b.b` (length byte at 7, data from 8) and variant E (gestureCode 19, zones 19-30, no powerArray, 4-zone `K` coverage). Records from these models would be off by one byte. No A1e/A1f log is known |
| X-14 | `gestureCode` = 2-bit value at byte 30 | Whole byte 18 in i1, f1, f2; byte 19 in e1; **not emitted** by `q.F` (e0 = Y3P/Y3PD, i0) and g (`g/i.java:1269,1383`; `g/f.java:927,1024,1466,1574`; `g/e.java:903,943`; `q.java:391`; `g/g.java:726-728`) | 05 C2 | **Potential bug** (diagnostic field `last_brush_gesture_code`): `(record[30] >> 2) & 0x3` in `_apply_m18f_metrics` (`parser.py:234`) and the inline parser (`parser.py:665`). Wrong byte for the Y3/Y3M family and Y5 (should be byte 18); a made-up value for Y3P/Y3PD/Y3PB/HH 000A (no such field). `parse_a1_record` already uses byte 18 (`parser.py:962`) – **matches APK** |
| X-15 | X-family records carry `powerArray` (bytes 30-32) | Only i1, f1, f2 emit it; `q.F` (Y3P/Y3PD/0004/000B) and g (0003/000A) do not (`g/i.java:1383`, `g/f.java:1026,1576`, `q.java:391`, `g/g.java:726-728`) | 05 C3 | **Potential bug** (diagnostic field `last_brush_power_array`): `include_gesture_power` is false only for HH 0004/000B (`NO_GESTURE_POWER_CODES`, `protocol.py:330`), so Y3P, Y3PD (e0) and HH 0003/000A (g) still get a `powerArray` from bytes 30-32 (`parser.py:235-237`, `:669-671`) |
| X-16 | All three TYPE1 parsers take areas from bytes 23-30 | Zone values are bytes 23-30 for variants A, B, C (`a2/b.java:230-243`); the stored i1 field is wider (bytes 18-30) | 05 C4 | **Matches APK** for the zone values (`parser.py:238`) |

### 2.5 Evaluation

| # | CLAUDE.md says | APK 4.0.8 (01–07) | From | Impact on integration |
|---|---|---|---|---|
| X-17 | Normalisation multiplier = `getTimeLong()` = **session duration** | `timeLong` = **validDuration** (record bytes 9-10) in every compute path (`og/a.java:322-323,379`, `og/b.java:260`, `og/e.java:246`, `OcleanDataService.java:947,1378`) | 06 C5, 07 C3 | **Potential bug**: coverage uses `scheduled_s` = bytes 7-8 (`duration`) as the multiplier: `parse_t1_c3385w0_record` (`parser.py:786`), `parse_t1_c3352g_record` (`parser.py:1079`), `parse_y3p_stream_record` (`parser.py:1178`) → `share = threshold / duration_s` (`parser.py:247`). Zones are rated too generously whenever validDuration < duration. Comments `parser.py:784,1076-1077,1176` and `const.py:280-284` follow CLAUDE.md |
| X-18 | `isNewValidBrushTime` profiles: covered when `raw >= 9` | YD0003 (OCLEAN_0003 = OCLEANY3PB) uses **raw ≥ 8**: the Y3PD/YD0003/else threshold block applies to the raw branch too (`a2/b.java:326-333`; `sources-simple/a2/b.java:236,262-297`, confirmed in `jadx -m fallback`); CLAUDE.md's "YD0003 → 8" in the normalised list never applies | 01 C2, 06 C2 | **Potential bug**: `_record_parse_kwargs` passes 9 to every model except OCLEANY3PD (`coordinator.py:1695-1697`); the raw branch rates `raw > 8` (= ≥ 9) (`parser.py:242-245`). For HH `0003` the app uses ≥ 8, so zones with exactly 8 s show as not covered. `const.py:282-283` notes YD0003 "not distinguished yet". ID-5 resolved: confirmed in 4.0.8. Fixed on branch `fix/coverage-valid-duration` |
| X-19 | Every `isNewValidBrushTime` profile uses `raw >= 9` | YD0005/YD0006 use `I()` (0 / ≤ 7 / > 7), dentalCast-12 profiles `J()`, YD000E `K()` (`a2/b.java:379-452`, `xg/a.java:70-95`) | 01 C2, 06 C3 | **Unaffected in practice**: `RAW_AREA_SECONDS_CODES` includes 0005, 0006, 000C–0014 (`protocol.py:325-329`) and would rate them with `G` raw ≥ 9, but these are WiFi models with other handlers (`g/r`, `g/v0`, `g/w0`, `g/k0`, 01 §4) and no `*B#` path here |
| X-20 | "No literal 7 s threshold anywhere in the APK" | `a2/b.I()` uses `<= 7.0f` (`a2/b.java:393-398`), only for YD0005/YD0006 | 01 C3, 06 C4 | **Unaffected** (not the X family) |
| X-21 | 12-zone path: `<= 2.0 → 1, < 5.5 → 2, else 3` | Only K1 (`a2/b.F`); other 12-zone profiles use `J()` raw `< 1 / < 5` (`a2/b.java:183-187,423-429`) | 01 C4, 06 C6 | **Unaffected** (no 12-zone coverage in the code) |
| X-22 | `pressureCode` from `a.b.m14b` (`a/b.smali`) | In 4.0.8 `androidx/fragment/app/q.java:830-886` (`l`); logic identical | 06 C8 | **Matches APK** (`parser.py:168-196`). **Doc only**: references `a.b.m14b` (`parser.py:162,169,211`, `const.py:234`) |
| X-23 | Duration rating = today's total brushing time / 240 s | Only valid records (`IsValid = 1`: `score > 1 && validDuration ≥ 15`) count, summing `timeLong` = validDuration (`df/f.java:198-203`, `og/a.java:390`) | 06 C9 | **Potential bug (minor)**: `_add_daily_brush_time` adds every new session's `DATA_LAST_BRUSH_DURATION` (`coordinator.py:1256-1262`), including voided ones (score 1, < 15 s). The summed value is validDuration-based (`_real_duration_s`, `parser.py:565-599`) – **matches** on that point |
| X-24 | The displayed coverage % is a cloud-only `clean` field, not reproducible offline | On local import `clean = min(score + round(random·2) + 1, 100)` (0 if `timeLong ≤ 5`) (`og/a.java:399-403`, `OcleanDataService.java:1398-1405,1590-1596`); the cloud only replaces it on download | 07 C2 | **Unaffected**: the integration reproduces the diagram classification, not `clean`. **Doc only**: `const.py:291-294` |
| X-25 | "X-family records carry the score at byte 33 and do not use the local-score path" | Confirmed, and also true for HH devices 0001/0003/0004/000A/000B (inline import with device score) | 06 C7 | **Matches APK** (no contradiction; listed because 06 records it) |

### 2.6 Entities

| # | CLAUDE.md says | APK 4.0.8 (01–07) | From | Impact on integration |
|---|---|---|---|---|
| X-26 | `pNum < 230` preset, `>= 230` DIY; new custom programmes are allocated from 230 | Session import uses `< 230` / `>= 230`, but the settings and plan-page code use `> 230` (`OcleanDataService.java:1731-1745`, `custom/f.java:81-89`), so pNum 230 is DIY in one place and preset in the other. No allocation code found | 07 C4 | **Follows CLAUDE.md, edge case**: `APP_DIY_MIN_PNUM = 230` (`program_utils.py:13-16`), allocation from 230 (`programs.py:72`). A programme on pNum 230 may be treated as preset by the app's settings page. Allocating from 231 would be safe for both checks. `parse_a1_record` uses `< 230` like the session import (`parser.py:866-867`) – matches |
| X-27 | The 8 `gestureArray` values map 1:1 onto `TOOTH_AREA_NAMES` in `BrushAreaType` order | `BrushAreaType` is only used by `0315` in other handlers and the guidance UI (different order); no record or report code links index k to value k+1 | 07 C5 | **Unverified**: `TOOTH_AREA_NAMES` (`const.py:305`) assumes that order. Not disproven; see EN-1 |

### 2.7 Summary: code that follows the CLAUDE.md version

| # | Topic | Location | Severity |
|---|---|---|---|
| X-17 | Coverage normalised by `duration` instead of validDuration | `parser.py:786`, `:1079`, `:1178` (→ `:247`) | affects the coverage sensor and diagram for every normalised-path model |
| X-18 | OCLEANY3PB (HH 0003) raw threshold 9 instead of 8 | `coordinator.py:1695-1697`, `parser.py:242-245` | coverage for Y3PB; ID-5 resolved, fixed on branch `fix/coverage-valid-duration` |
| X-14 | `gestureCode` from byte 30 bits instead of byte 18 / absent | `parser.py:234`, `:665` | diagnostic field only |
| X-15 | `powerArray` emitted for Y3P/Y3PD/HH 0003/000A | `protocol.py:330`, `parser.py:235-237`, `:669-671` | diagnostic field only |
| X-13 | OCLEANA1e/A1f parsed as 42-byte `w.b.e` records | `protocol.py:234-235`, `reassembly.py:64,101` | wrong records if such a brush is used; no log known |
| X-23 | Daily duration includes voided sessions | `coordinator.py:1256-1262` | minor |
| X-2 | `UNKNOWN` profile sends `020E`, `0308`, `0309` before DIS | `protocol.py:148-163`, `coordinator.py:2093,2138,2407` | low (first poll only) |
| X-26 | DIY allocation starts at 230 | `program_utils.py:16` | edge case |
| X-28 | Short-record `*B#` stream counted as complete → `0202` sent where the app times out | `coordinator.py:1591`, `:1455` | deliberate; sessions are imported first |
| X-29 | Next query written after the first packet of a multi-packet reply | `coordinator.py:1625`, `:2386-2394` | refinement, no known bug |
