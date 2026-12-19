# 02 – Connection flow

What the Oclean app (APK 4.0.8) does from `connectGatt` to the periodic
session sync, per BLE handler, plus the pairing queue and the `0202`
(`clearRunningDate`) trigger.

All paths are relative to `apk/oclean-project-4.0.8/sources/`.
Abbreviations: `OBM` = `com/ocleanble/lib/OcleanBleManager.java`,
`ODS` = `com/yunding/noopsychebrushforeign/page/device/OcleanDataService.java`,
`CLU` = `com/yunding/noopsychebrushforeign/page/device/b.java` (jadx: "compiled from CommandLinkUtils.kt").

Byte convention in this file: command bytes are written as the full frame
(2-byte prefix + payload), e.g. `0213 02`. Payload offsets, where given, are
0-based and relative to the payload after the 2-byte prefix.

---

## 1. GATT identifiers

| Name in APK | UUID | Short | Role | Source |
|---|---|---|---|---|
| `OCLEAN_SERVICE_UUID` | `8082caa8-41a6-4021-91c6-56f9b954cc18` | – | Oclean primary service | `g/g.java:63` |
| `OCLEAN_WRITE_INFO_UUID` | `9d84b9a3-000c-49d8-9183-855b673fbb85` | fbb85 | Write char for all commands except `0307`; field `d.f10180k` | `g/g.java:66,73` |
| `OCLEAN_READ_INFO_UUID` | `5f78df94-798c-46f5-990a-855b673fbb86` | fbb86 | Notify; command replies (`02xx OK`, `0303`, `0302`, …) | `g/g.java:64,80` |
| `OCLEAN_SEND_BRUSH_CMD_UUID` | `5f78df94-798c-46f5-990a-855b673fbb89` | fbb89 | Write char for `0307` only | `g/g.java:67,75,198` |
| `OCLEAN_RECEIVE_BRUSH_UUID` | `5f78df94-798c-46f5-990a-855b673fbb90` | fbb90 | Notify; `0307` `*B#` record stream | `g/g.java:68,82,603` |
| `OCLEAN_CHANGE_INFO_UUID` | `6C290D2E-1C03-ACA1-AB48-A9B908BAE79E` | 6c290d2e | Notify; replaces fbb90 in `g/i` mode 2 only | `g/i.java:109-120` |
| `BATTERY_SERVICE_UUID` / `BATTERY_CHARACTER_UUID` | `0000180f-…` / `00002a19-…` | 2A19 | Battery level, read once + notify | `g/g.java:59-60,78`; `h/c.java:16-21` |
| DIS service | `0000180a-…` | – | Device Information Service | `h/b.java:22` |
| DIS Model Number | `00002A24-…` | 2A24 | `deviceIdModelNumber` | `h/b.java:23-25`; `i/a.java:227-230` |
| DIS Firmware Revision | `00002A26-…` | 2A26 | parsed if read, but never queued (see §2) | `h/b.java:26-28`; `i/a.java:248-251` |
| DIS Hardware Revision | `00002A27-…` | 2A27 | `HH`-protocol detection | `h/b.java:29-31`; `i/a.java:232-245` |
| DIS Software Revision | `00002A28-…` | 2A28 | `deviceIdSoftwareRevision` | `h/b.java:32-34`; `i/a.java:252-255` |

The same UUID strings are declared again in every handler constructor
(`g/e.java:61-71`, `g/f.java:61-71`, `g/i.java:66-76`).

---

## 2. Generic connect sequence (all handlers)

The connect task is `a0/f.run()` (template) implemented by `i/a.java`
(GATT steps). Each step blocks on a `LinkedBlockingQueue` filled by the GATT
callback `j/h.java`. Per-step timeout `f10831m = 5` s (`i/b.java:73`).

| # | Step (`ConnectionState`) | What happens | Timeout / failure | Source |
|---|---|---|---|---|
| 1 | `CONNECT_START` | Bluetooth adapter check; `connectTimeout` budget loaded | adapter off → error 0 | `a0/f.java:81,91`; `i/a.java:71-81` |
| 2 | – | `device.connectGatt(ctx, autoConnect=false, cb, TRANSPORT_LE=2, PHY_LE_1M=1)` (API ≥ 26); retried in a loop until connected or the connect budget is used up | budget ≤ 0 → error 1 | `a0/f.java:92-106`; `i/a.java:181-198`; `i/a.java:143-159` |
| 3 | `DISCOVER_SERVICES` | `discoverServices()`. In `onServicesDiscovered` every characteristic whose UUID is 2A24, 2A27, 2A28 or 2A19 is queued for reading | 5 s | `a0/f.java:110-111`; `i/a.java:85-107`; `j/h.java:375-415` |
| 4 | `CHANGE_MTU` | `requestMtu(123)` if the MTU flag is set, else `requestMtu(23)`; on failure MTU falls back to 23 | 5 s | `a0/f.java:80,112-115`; `i/a.java:162-178`; `com/ocleanble/lib/device/MtuSize.java:8-9` |
| 5 | `CHECK_EQUIPMENT` | Reads the queued DIS/battery characteristics one by one (5 s each). Hardware revision starting with ASCII `HH` and ≥ 6 bytes → `protocol` = hex of bytes 2-3, OTA type from bytes 4-5 | 5 s per read | `a0/f.java:116-117`; `i/a.java:213-264` |
| 5a | | `requestConnectionPriority`: LOW_POWER→2, BALANCE→0, LOW_LATENCY→1; the app uses `ConnectionType.NONE` → no call | – | `i/a.java:265-272`; `com/yunding/noopsychebrushforeign/OcleanApplication.java:75` |
| 5b | | `DeviceType` from model number + `protocol` (empty both → `UNKNOWN`/`SAFE_MODE`); `UNKNOWN` aborts with error 2 | – | `i/a.java:273-285` |
| 5c | | Handler instantiation by `DeviceType` (switch, §3). The handler constructor does the CCCD subscriptions (§4) | – | `i/a.java:291-680` |
| 6 | `COMPLETE` | `setConnected(true)`, sleep 200 ms | – | `a0/f.java:118-120` |
| 7 | – | If the 2A19 value is not in 1..100: battery fallback = `Q0()` → `0303` on fbb85, wait 5 s for capacity | 5 s → error 5 | `a0/f.java:121-126`; `i/a.java:57-68` |
| 8 | – | `onCompleteConnection` to the app (`OnOcleanConnectionListener`) | – | `a0/f.java:127`; `i/a.java:122-126` |

Notes:
- Firmware Revision (2A26) is **not** in the read queue (`j/h.java:400` lists only 2A24, 2A27, 2A28, 2A19), so the `FirmwareRevision` branch `i/a.java:248-251` is not reached through this path.
- MTU flag: `scanConnectionDevice(address, z8)` (`OBM:1758-1765`) → `i/b.java:86` → `a0/f.f28f` → `MtuSize.MAXIMUM` when true (`a0/f.java:80`). The app passes a per-device stored flag `vc.k.a(mac)` (`ODS:1792,1851`).
- No command is sent by the BLE library itself during connect, except the battery fallback `0303` in step 7.

### Command transport (applies to every command below)

| Property | Value | Source |
|---|---|---|
| Executor | one single-thread executor per handler instance; commands run strictly in submit order | `g/d.java:108,170-174,640`; `a4/n.java:25-26` |
| Max frame | data length must be ≤ MTU − 3, else error 104 | `g/b.java:39-41` |
| Write | `setValue` + `writeCharacteristic` on the char chosen by the handler | `g/b.java:55-56` |
| Write ack wait | `sendTimeout` (app: 3000 ms) for `onCharacteristicWrite` | `g/b.java:57-68`; `OcleanApplication.java:75` |
| Reply wait | `receiveTimeout` (app: 15000 ms) for a `NotifyResult` pushed by the handler's notification parser; all connect/sync commands here use `wait=true` | `g/b.java:70-75`; `OcleanApplication.java:75` |
| Library defaults (if the app did not override) | connect 15000 ms, send 3000 ms, receive 5000 ms, scan 20000 ms | `OBM:136-143,160-185` |
| App overrides | connect 10000 ms, send 3000 ms, receive 15000 ms, scan 20000 ms, `ConnectionType.NONE` | `OcleanApplication.java:75` |
| Notification routing | `onCharacteristicChanged` → `handler.v(uuid, value)` | `j/h.java:29-72` |

---

## 3. Handler selection

From the `switch (d.f10835a[deviceType.ordinal()])` in `i/a.java` (ordinal map `i/d.java:18-238`). Mode = last constructor argument.

| Handler | Mode | `DeviceType`s (switch case) | Source |
|---|---|---|---|
| `g/f` | 1 | A1, A1A, A1B, A1C, A1D (6-10) | `i/a.java:362-378`; `i/d.java:38-54` |
| `g/e` | 1 | A1E (11), A1F (12) | `i/a.java:380-406`; `i/d.java:58-62` |
| `g/i` | 1 | Y3, Y3S, Y3T, Y3M, Y3MT, Y3N, Y3MN, Y3MTN, Y3MD, Y3D, Y3D1, Y3D2, R3L (13-25) | `i/a.java:408-432`; `i/d.java:66-114` |
| `g/e` | 0 | Y3P, Y3PD (26-27) | `i/a.java:434-447`; `i/d.java:118-122` |
| `g/f` | 2 | Y5 (28) | `i/a.java:449-461`; `i/d.java:126` |
| `g/i` | 2 | BAIYAO_W1 (35) | `i/a.java:508-520`; `i/d.java:154` |
| `g/e` | 0 | OCLEAN_0001 (36) | `i/a.java:522-533`; `i/d.java:158` |
| `g/f` | 0 | OCLEAN_0002 (37) | `i/a.java:535-546`; `i/d.java:162` |
| `g/g` | – | OCLEAN_0003, OCLEAN_000A (38-39) | `i/a.java:548-560`; `i/d.java:166-170` |
| `g/i` | 0 | OCLEAN_0004, OCLEAN_000B (40-41) | `i/a.java:562-574`; `i/d.java:174-178` |

After instantiation: `a1Var.f10186q = listener`, `connectedDeviceInfo.setCommand(a1Var)` (`i/a.java:684-685`).

---

## 4. Per-handler connect behaviour (constructor)

Every handler subscribes in its constructor via `d.X(service, char)`:
`setCharacteristicNotification(char, true)` and then, for **every** descriptor
of that characteristic, `writeDescriptor(ENABLE_NOTIFICATION_VALUE)` (if the
char has NOTIFY) or `ENABLE_INDICATION_VALUE` (if INDICATE)
(`g/d.java:389-407`). The three subscriptions are issued back-to-back without
waiting for `onDescriptorWrite` (`j/h.java:245-268` only forwards to the OTA hook).

| Handler / mode | Write char `f10180k` | `0307` char | Subscribed (in order) | Source |
|---|---|---|---|---|
| `g/e` mode 0 | fbb85 | fbb89 (`f10195y`) | 2A19, fbb86, fbb90 | `g/e.java:96-114` |
| `g/e` mode 1 | fbb85 | fbb89 (`f10195y`) | 2A19, fbb86, fbb90 | `g/e.java:61-83` |
| `g/f` mode 0 | fbb85 | fbb89 (`f10211y`) | 2A19, fbb86, fbb90 | `g/f.java:124-146` |
| `g/f` mode 1 | fbb85 | fbb89 (`f10211y`) | 2A19, fbb86, fbb90 | `g/f.java:61-83` |
| `g/f` mode 2 | fbb85 | fbb89 (`f10211y`) | 2A19, fbb86, fbb90 | `g/f.java:93-115` |
| `g/g` | fbb85 | fbb89 (`f10219y`) | 2A19, fbb86, fbb90 | `g/g.java:59-82` |
| `g/i` mode 0 | fbb85 | fbb89 (`f10229y`) | 2A19, fbb86, fbb90 | `g/i.java:129-151` |
| `g/i` mode 1 | fbb85 | fbb89 (`f10229y`) | 2A19, fbb86, fbb90 | `g/i.java:66-88` |
| `g/i` mode 2 | fbb85 | none (`f10229y` is an `x.b` reassembler, not a char) | 2A19, fbb86, 6c290d2e | `g/i.java:95-120` |

`g/g` extra: for `OCLEAN_0003`, flag `f10218x` = software revision ≥ `1.0.2.0` (`g/g.java:70`); it only gates `0230` (`g/g.java:102`).

Notification dispatch inside a handler (example `g/g`): 2A19 → `ChangeType.BATTERY` (`g/g.java:398-400`); fbb86 → `e0()` pre-parse then per-prefix switch (`g/g.java:401-416`; `g/d.java:477-496`); fbb90 → `w.b` `*B#` reassembly, JSON `{…,"size":<header count>,"data":[records]}` pushed as `ReceivedType.INFO` when complete (`g/g.java:603-606,745-752`). Record layout: see `05-session-records.md`.

---

## 5. Commands used on connect/sync, per handler

`OcleanBleManager` public methods dispatch to `g.d` methods through lambdas
(`OBM:1014-1062` `I1111(mac, onError, call)`): if the handler method returns
`false` (not overridden for that mode) the listener gets error 70
`command_info_0x46` ("not supported") (`OBM:1055-1060`).

### 5.1 Entry points

| `OcleanBleManager` method | `g.d` method | Dispatch chain | Source |
|---|---|---|---|
| `calibrationTime(mac, l)` | `B(l)` | `ag/d` case 7 → `OBM.I1111(l,d)` | `OBM:1099-1102`; `ag/d.java:44-45`; `OBM:2629-2632` |
| `calibrationTime(mac, timeString, l)` | `L(timeString, l)` | `ag/z` case 0 | `OBM:2267-2271`; `ag/z.java:27-28`; `OBM:2634-2637` |
| `readDeviceInfo(mac, l)` | `W0(l)` | `ag/p` case 1 | `OBM:1641-1644`; `ag/p.java:26-27`; `OBM:392-395` |
| `readBatteryLevel(mac, l)` | `Q0(l)` | `ag/d` case 2 | `OBM:1631-1634`; `ag/d.java:29-30`; `OBM:378-381` |
| `readRunningData(mac, l)` | `S0(l)` | `ag/k` case 4 | `OBM:1681-1684`; `ag/k.java:35-36`; `OBM:449-452` |
| `setBindingSuccess(mac, b, l)` | `i0(b, l)` | `ag/m` case 4 | `OBM:1803-1806`; `ag/m.java:39-40`; `OBM:2132-2135` |
| `clearRunningDate(mac, l)` | `s0(l)` | `ag/p` case 5 | `OBM:1199-1202`; `ag/p.java:38-39`; `OBM:2162-2165` |
| `setUserInfo(mac, birthday, sex, l)` | `a0(birthday, sex, l)` | `ag/l` case 0 | `OBM:1947-1950`; `ag/l.java:17-18`; `OBM:2654-2657` |
| `changeDeviceUILanguage(mac, n, l)` | `f0(n, l)` | `ag/g0` case 1 | `OBM:1154-1156`; `OBM:2546-2549` |
| `readRunningGears(mac, l)` | `f1(l)` | `ag/k` case 6 | `OBM:1686-1688`; `OBM:454-457` |
| `readGrowthIncrement(mac, l)` | `b1(l)` | `ag/k` case 2 | `OBM:1661-1663`; `OBM:2394-2396` |
| `readOtaState(mac, l)` | `e1(l)` | `ag/p` case 4 | `OBM:1676-1678`; `OBM:2404-2406` |
| `readFirmwareVersion(mac, l)` | `I1111l11I1(l)` (base: `0307` on fbb85, not overridden by e/f/g/i) | `ag/k` case 1 | `OBM:1656-1658`; `OBM:411-415`; `g/d.java:221-224` |
| `connectionDevice(dev, mtuFlag)` / `connectionDevices(…)` | – (starts §2) | `j/g.f11056b.a(...)` | `OBM:1232-1241`; `OBM:1243` |
| `scanConnectionDevice(mac, mtuFlag)` / `scanConnectionDevices(…)` | – (scan, then §2) | `i/b.b(...)` | `OBM:1758-1765`; `OBM:1767-1770` |
| `isConnected(mac)` / `disConnectDevice(mac)` | – | – | `OBM:1377`; `OBM:1257` |

### 5.2 Bytes and characteristic per handler/mode

"–" = method not overridden for that mode → returns `false` → error 70.

| Call | `g/e` m0 | `g/e` m1 | `g/f` m0 | `g/f` m1 | `g/f` m2 | `g/g` | `g/i` m0 | `g/i` m1 | `g/i` m2 |
|---|---|---|---|---|---|---|---|---|---|
| `B` (calibrationTime) | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | **`020E`+4B** |
| `L` (calibrationTime w/ string) | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | `0201`+8B | – |
| `W0` (readDeviceInfo) | `030201` | `030201` | `030201` | `030201` | `030201` | `030201` | `030201` | `030201` | **`0309`** |
| `Q0` (readBatteryLevel) | `0303` | `0303` | `0303` | `0303` | `0303` | `0303` | `0303` | `0303` | `0303` |
| `S0` (readRunningData) | `0307` @fbb89 | `0307` @fbb89 | `0307` @fbb89 | `0307` @fbb89 | `0307` @fbb89 | `0307` @fbb89 | `0307` @fbb89 | `0307` @fbb89 | **`0308` @fbb85** |
| `i0` (setBindingSuccess) | `0213`+1B | – | – | – | `0213`+1B | `0213`+1B | `0213`+1B | `0213`+1B | – |
| `s0` (clearRunningDate) | `0202` | `0202` | `0202` | `0202` | `0202` | `0202` | `0202` | `0202` | `0202` |
| `a0` (setUserInfo) | `0211`+4B | – | – | `0211`+4B | `0211`+4B | `0211`+4B | `0211`+4B | `0211`+4B | – |
| `f0` (changeDeviceUILanguage) | `0216`+1B | – | – | – | – | `0216`+1B | `0216`+1B | `0216`+1B | – |
| `b1` (readGrowthIncrement) | – | – | – | – | – | `0308` | – | – | – |
| `e1` (readOtaState) | – | – | – | – | – | `0309` | – | – | – |
| `f1` (readRunningGears) | – | `0313` | – | – | – | – | – | – | – |

All writes go to fbb85 unless marked @fbb89.

Sources: `g/e`: B `120-132`, L `185-219`, Q0 `237-249`, S0 `267-279`, W0 `282-294`, a0 `297-307`, f0 `327-337`, f1 `342-351`, i0 `354-366`, s0 `399-411`.
`g/f`: B `152-168`, L `242-291`, Q0 `316-330`, S0 `357-371`, W0 `376-390`, a0 `397-413`, i0 `417-429`, s0 `460-474` (no `f0` override).
`g/g`: B `86-90`, L `138-153`, Q0 `179-183`, S0 `196-200`, W0 `203-207`, a0 `210-217`, b1 `220-224`, e1 `248-252`, f0 `255-262`, i0 `265-272`, s0 `295-299`.
`g/i`: B `157-179`, L `359-394`, Q0 `461-477`, S0 `517-533`, W0 `551-567`, a0 `584-599`, f0 `628-645`, i0 `650-669`, s0 `830-844`.
Handlers without `b1`/`e1`/`f0`/`f1`/`i0`/`a0` overrides fall back to `g/d.java` defaults returning `false` (`g/d.java:451-454,498-501,503-506,508-511,534-537,434-438`).
No `020E`, `0308` or `0309` literal exists in `g/e.java` or `g/f.java` (grep); in `g/g.java` they appear only in `b1`/`e1` and the reply parser, in `g/i.java` only in mode 2 paths.

### 5.3 Payload encodings

| Command | Payload | Encoding | Source |
|---|---|---|---|
| `0201` time | 8 bytes: `[YY, MM, DD, hh, mm, ss, wd, tz]` | Each byte binary (not BCD): string `"%02d"×8` parsed 2 digits at a time with `Integer.parseInt`. `YY` = year − 2000 (min 0), `MM` 1-12, `wd` = `DAY_OF_WEEK − 1` (Sunday = 0), `tz` = 1-based index of the current offset (`"GMT+01:00"`-style, from `SimpleDateFormat("ZZZZ")`) in a 33-entry table `GMT-12:00 … GMT+13:00`; not found → 27 (`GMT+08:00`). Local time of the phone, despite the name `getDataTimeStringGMT`. | `com/ocleanble/lib/utils/DateUtils.java:18,131-155,213-224`; `com/ocleanble/lib/utils/ConverterUtils.java:127-144`; `g/g.java:141-151` |
| `0201` with explicit string | caller string used as-is if non-empty and of even length, else as above | same parsing | `g/g.java:141-143` |
| `020E` time (`g/i` m2) | 4 bytes | `(int)(currentTimeMillis / 1000)` big-endian (Unix seconds) | `g/i.java:169-175`; `androidx/camera/camera2/internal/compat/a.java:12` (constant 1000) |
| `0213` binding | 1 byte | `p(b)`: `true` → `0x02`, `false` → `0x03` | `g/d.java:112-113,590-592`; `g/g.java:265-272` |
| `0211` user info | 4 bytes `[sex 0..2, age clamped 3..18, birth month, birth day]` | binary | `com/ocleanble/lib/utils/DateUtils.java:70-92`; `sources-simple/com/ocleanble/lib/utils/DateUtils.java:27-50,76-100` |

---

## 6. App sync loop (`OcleanDataService`)

### 6.1 Timers / runnables

| Runnable | Action | Period / trigger | Source |
|---|---|---|---|
| `c` (`f8563x`) | `d(false, true)` → auto-connect the selected device: `scanConnectionDevice(mac, mtuFlag)` if BT on, not connected, not connecting | reposts every 20 s; started by LiveEvent `connectAllDevices` (20 s delay) | `ODS:321-331,1748-1852`; `com/oclean/library/base/mvvm/a.java:119-126` |
| `e(this,0)` | `d(true,false)` → `scanConnectionDevices(all bound, non-low-side MACs)` | once on `connectAllDevices` | `com/yunding/noopsychebrushforeign/page/device/e.java:21-24`; `ODS:1757-1799` |
| `f` (`f8556q`) | if connected: `e()` = `readRunningData` (`0307`), listener `d` | every 30 s (reposts itself whether connected or not) | `ODS:416-428,1854-1871` |
| `l0(7)` (`f8560u`) | drains the command queue `f8546g` (§7) | posted on connect complete, `RefreshChildId`, `AutoCommand` | `androidx/appcompat/widget/l0.java:106-331` |
| `g` (`f8558s`) | cloud upload of not-yet-uploaded DB records (coroutine `d0` → `jg.a.G`, result `SubmitBrushResult`) | every 300 s; also 5 s after `k()`, on `SubmitBrushData`, and after a sync with new records | `ODS:432-631`; `ODS:1977-1980`; `com/oclean/module/plan/page/custom/a.java:140-152`; `com/yunding/noopsychebrushforeign/page/device/d0.java:58-65,102-140` |
| `d`-runnable #0 (`f8557r`) | `readDeviceInfo` (`0302`) | created but never posted (only `removeCallbacks`) | `ODS:656-681,2178` |
| `d`-runnable #1 (`f8561v`) | `clearRunningDate` (`0202`) | after a `0307` sync, see §6.3 | `ODS:700-737` |
| `e(this,1)` (`f8562w`) | `f()` → `readGrowthIncrement` only if the profile's `protocol == 42` | 1 s after a sync with new records | `ODS:739,1873-1885,369` |
| `k0(7)` (`f8559t`) | cloud upload of error records | every 120 s while none; posted by `k()` | `androidx/appcompat/widget/k0.java:236-261`; `ODS:1981-1984` |

### 6.2 On connection complete

`onCompleteConnection(address, info, …)` (`ODS:2031-2101`):

1. Unknown profile (`fc.a.DEFAULT`) → disconnect and "unknown device" event (`ODS:2035-2045`).
2. Stores MAC, model, firmware, software revision, protocol, OTA type, battery in prefs (`ODS:2061-2085`).
3. If `address` is the currently selected device (`f8554o`): builds the queue with `CLU.a(deviceType, false)` (`f8578a = f8555p`), assigns it to `f8546g`, then posts `l0` (queue) and `f` (`0307`) each with 200 ms delay, `l0` first (`ODS:2091-2100`).

Because all commands go through the handler's single-thread executor (§2), the
effective BLE order on every connection is: **queue items (§7) first, then `0307`**.

### 6.3 `0307` result handling and the `0202` trigger

Listener `d` of `readRunningData` (`ODS:334-379`, created at `ODS:1863`):

1. Logs `"提交刷牙数据返回 :" + msg` (`ODS:357`). `msg` is the handler's JSON from the `0307` reply (§4), not a server response.
2. `iA = a(service, msg)` (`ODS:359`; `ODS:750-1661`); `JSONException` → `iA = 0` (`ODS:360-363`).
3. Branch (`ODS:364-370`):

| `iA` | Condition in `a()` | Action | Source |
|---|---|---|---|
| 0 | JSON `size == 0` (header record count 0), or parse error | nothing (no `0202`) | `ODS:774-776,360-363` |
| 1 | `msg` empty, or `data` array empty, or records parsed but none newly stored | post `f8561v` → `0202` after 300 ms | `ODS:769-771,777-780,1661,364-365` |
| 2 | at least one record newly stored in the local DB (`og.*.k(data)` returned true) | post `g` (cloud upload) +100 ms, `f8561v` (`0202`) +100 ms, `f8562w` +1000 ms | `ODS:800-868,1661,366-369` |

4. Posts LiveEvent `refresh_home_data` with `iA == 2` (`ODS:371`).

So the app sends `0202` after **every** `0307` read whose reply announces `size != 0`, as soon as the records are in the phone's local DB. It does not wait for the cloud upload: the upload runnable `g` is only posted at the same time, and its server reply (`d0.java:102-140`) does not trigger `0202`. Timeout or error of `0307` → listener `onError`/`onTimeout` are empty (`ODS:343-347,374-378`) → no `0202`.

Record parsing in `a()` by `DeviceType` from the JSON `protocol` field: `og.d`, `og.a` (modes 0-3), `og.e`, `og.c` (`ODS:799-874`); see `05-session-records.md` / `06-evaluation.md`.

---

## 7. Command queue (`CLU.a(deviceType, isPairing)`)

### 7.1 Queue construction (`CLU:193-279`)

Common prefix, always in this order: `16, 17, 18, 40`, then `19` **only if `isPairing`**, then `35` (`CLU:195-203`). Then per device (ordinal map `CLU:23-189`):

| `CLU` case | `DeviceType`s | Appended | Source |
|---|---|---|---|
| 1-3 | Y3, Y3T, Y3N | 25, 21, 22 | `CLU:205-211` |
| 4-14 | Y3S, Y3M, Y3P, Y3MT, Y3MTN, Y3MN, Y3PD, Y3MD, Y3D, Y3D1, 000A | 21, 22 | `CLU:212-225` |
| 15-17 | 0001, 0004, 000B | 22 | `CLU:226-230` |
| 18 | 0003 | 21, 22, then `34` if `isPairing`; else `33` if `!f8578a`, else `34` | `CLU:231-241` |
| 19-20 | Y5, C1 | 21 | `CLU:242-245` |
| 21-31 | 0005, 0007, 000C, 000D, 000E, 000F, 0012, 0013, 0011, 0014, 0010 | 22, 21 | `CLU:246-259` |
| 32 | 0006 | 22, 37 | `CLU:260-263` |
| 33-34 | 0008, 0009 | 22, 38, 39 | `CLU:264-269` |
| 35-38 | W1, W1A, W1B, W1D | (nothing) | `CLU:161-175` (no case body) |
| 39 | K1 | 21, 23 | `CLU:270-273` |
| 40-41 | A1E, A1F | 32 | `CLU:274-277` |
| not mapped | A1–A1D, Y3D2, R3L, 0002, BAIYAO_W1, others | common prefix only | `CLU:23-189` |

`f8578a` = `OcleanDataService.f8555p` = first value of the `RefreshChildId` pair (`ODS:2094`; `com/yunding/noopsychebrushforeign/page/device/u.java:27,39`).

### 7.2 Queue item → action (`l0.java:106-331`)

The dispatcher polls the whole list in one run (`l0.java:110-111`); BLE items are only *submitted*, then executed serially by the handler executor. Local constants `i11 = 21`, `i12 = 16` (`l0.java:54-55`).

| Item | Action | BLE frame (by handler, §5.2) | Source |
|---|---|---|---|
| 16 | `readDeviceInfo` | `030201` (`g/i` m2: `0309`) | `l0.java:112-118` |
| 17 | `calibrationTime(mac, l)` → `B` | `0201`+8B (`g/i` m2: `020E`+4B) | `l0.java:119-126` |
| 18 | `readBatteryLevel` | `0303` | `l0.java:127-133` |
| 19 | `clearRunningDate` | `0202` | `l0.java:134-140` |
| 21 | `setUserInfo(birthday, sex)` only if a birthday is stored (`f8551l != null`); sex > 2 → 1 | `0211`+4B | `l0.java:142-156`; `ODS:1992-1993` |
| 22 | `setBindingSuccess(true)` | `0213 02` | `l0.java:157-163` |
| 23 | `setChildMusicRandom([2,3,4,5,6])` | see `03-commands.md` | `l0.java:164-170` |
| 24 | `e()` → `readRunningData` | `0307` | `l0.java:171-172` |
| 25 | location permission check, then coroutine `x` (no BLE) | – | `l0.java:180-199` |
| 32 | `readRunningGears` | `0313` (`g/e` m1) | `l0.java:173-179` |
| 33 | `f()` → `readGrowthIncrement` if profile `protocol == 42` | `0308` (`g/g`) | `l0.java:233-234`; `ODS:1873-1885` |
| 34 | no branch → ignored | – | `l0.java:110-328` (absent) |
| 35 | cloud request with stored hardware version (coroutine `r`), no BLE | – | `l0.java:200-232` |
| 37 | `setMagneticInfo(...)` from stored region info | see `03-commands.md` | `l0.java:235-263` |
| 38 | `readMusicInfo` | see `03-commands.md` | `l0.java:264-270` |
| 39 | `syncCounterModel(stored flag)` | see `03-commands.md` | `l0.java:271-293` |
| 40 | `changeDeviceUILanguage(n)` only if device language ≠ app setting and language mode off; 18/19 → 3 unless profile YD000B | `0216`+1B (`g/g.java:255-262`) | `l0.java:294-324` |

### 7.3 Who builds which queue

| Caller | `isPairing` | Trigger | Source |
|---|---|---|---|
| `OcleanDataService.onCompleteConnection` | `false` | every connection of the selected device | `ODS:2091-2100` |
| `DeviceToBindFragment` (bind success) | `true` | posted as LiveEvent `AutoCommand` → `ODS` observer sets `f8546g`, posts `l0` | `com/yunding/noopsychebrushforeign/page/device/ui/search/DeviceToBindFragment.java:221-231`; `ODS:2201-2240` |
| `ui/search/e.java` (bind success, other path) | `true` | same, LiveEvent `AutoCommand` | `com/yunding/noopsychebrushforeign/page/device/ui/search/e.java:488-494` |

Both bind paths post `RefreshChildId` (`(true,false)`) before `AutoCommand` (`DeviceToBindFragment.java:225-231`; `e.java:483-494`); its observer also posts `f` (`0307`) and `l0` (`u.java:57-61`).

---

## 8. Resulting BLE sequences (derived from §5–§7)

Characteristic: fbb85 unless noted. Conditional items in brackets.

| Device family (handler) | Every connection (sync, `isPairing=false`) | Pairing adds |
|---|---|---|
| Y3P, Y3PD (`g/e` m0) | `030201`, `0201`+8B, `0303`, [`0216` n], [`0211`], `0213 02`, then `0307`@fbb89; `0307` again every 30 s | `0202` after `0303` (item 19) |
| 0001 (`g/e` m0) | `030201`, `0201`, `0303`, [`0216`], `0213 02`, `0307`@fbb89 | `0202` |
| A1E, A1F (`g/e` m1) | `030201`, `0201`, `0303`, `0313`, `0307`@fbb89 | `0202` |
| A1–A1D (`g/f` m1) | `030201`, `0201`, `0303`, `0307`@fbb89 | `0202` |
| Y5 (`g/f` m2) | `030201`, `0201`, `0303`, [`0211`], `0307`@fbb89 | `0202` |
| 0002 (`g/f` m0) | `030201`, `0201`, `0303`, `0307`@fbb89 | `0202` |
| 0003 (`g/g`) | `030201`, `0201`, `0303`, [`0216`], [`0211`], `0213 02`, [`0308` if item 33 and protocol 42], `0307`@fbb89 | `0202` |
| 000A (`g/g`) | `030201`, `0201`, `0303`, [`0216`], [`0211`], `0213 02`, `0307`@fbb89 | `0202` |
| Y3, Y3T, Y3N (`g/i` m1) | `030201`, `0201`, `0303`, [`0216`], [`0211`], `0213 02`, `0307`@fbb89 | `0202` |
| Y3S, Y3M, Y3MT, Y3MN, Y3MTN, Y3MD, Y3D, Y3D1 (`g/i` m1) | same as above | `0202` |
| Y3D2, R3L (`g/i` m1) | `030201`, `0201`, `0303`, [`0216`], `0307`@fbb89 (no `0213`) | `0202` |
| 0004, 000B (`g/i` m0) | `030201`, `0201`, `0303`, [`0216`], `0213 02`, `0307`@fbb89 | `0202` |
| BAIYAO_W1 (`g/i` m2) | `0309`, `020E`+4B, `0303`, `0308`@fbb85 | `0202` |

`[0216]` = item 40, sent only when the language differs (§7.2); in rows without it the handler/mode has no `f0` override, so item 40 ends in error 70 without a write. After each `0307` reply with `size != 0`: `0202` (§6.3).

---

## Contradictions with CLAUDE.md

1. **`0202` trigger.** CLAUDE.md: `OcleanDataService.java:349-369` is "`onSucceed` of the cloud upload 提交刷牙数据返回" and `0202` is sent "when the server answers 1 or 2", "after every successful sync … after each upload". Source: the listener at `ODS:334-379` is the `readRunningData` (`0307`) callback (`ODS:1863`); `1`/`2` are return values of the local parser `a()` (`ODS:769-780,1661`): `1` = reply empty / no records / nothing new, `2` = new records stored locally; `size == 0` → `0`, no `0202`. The cloud upload (`g` → `d0`) is posted in parallel and its reply never triggers `0202` (§6.3). Net effect: the app clears the brush after every `0307` read with `size != 0`, including reads that added nothing new.
2. **"TYPE0" / Air 1 path.** CLAUDE.md data flow: "TYPE0: 020E + BE timestamp", "TYPE0: 0303/0302/0308 all via fbb85", "`_paginate_sessions()` CMD 0309 … (TYPE0 only)", and the protocol table lists OCLEANA1 as LEGACY "fbb85 / fbb86 READ". Source: A1–A1D use `g/f` mode 1, which calibrates with `0201`+8B, reads sessions with `0307` on fbb89 and subscribes fbb90 like the X family (`g/f.java:61-83,242-291,357-371`). `020E`, `0308` and `0309` do not occur in `g/e.java`/`g/f.java`; `020E` exists only in `g/i` mode 2 (BAIYAO_W1) as Unix seconds BE; `0308`/`0309` exist only in `g/g` (as `readGrowthIncrement`/`readOtaState`) and `g/i` mode 2 (as `readRunningData`/`readDeviceInfo`) (§5.2). Whether the A1 firmware also answers `0308`/`0309` is not visible in the APK (empirical claims in CLAUDE.md are not re-checked here).

---

## Open points

- `d.X()` issues up to three `writeDescriptor` calls back-to-back without waiting for `onDescriptorWrite` (`g/d.java:389-407`, `j/h.java:245-268`). Android allows one outstanding GATT operation, so later CCCD writes may be dropped on some stacks **[unconfirmed]**; the APK has no retry.
- Queue item `34` (0003 during pairing or with `f8555p == true`) has no branch in the dispatcher (`l0.java:110-328`) and is silently ignored; its intended action is unknown.
- `g/e` mode 1 overrides `d.w(int, int)` to send `0213` + raw byte (`g/e.java:1020-1032`); the public `OcleanBleManager` method that reaches it was not traced.
- Resolved 2026-12-19: a stream of only short records (issue #154 **[empirical]**, 24-byte records) is **not** cleared. `a()` would return `1` for `size > 0` with empty `data`, but the app never gets there: `w.b.e` completes only after `count × 42` bytes, every earlier packet posts `state=false`, and `g/b` waits a fresh 15 s per packet, then ends with −102 → `onTimeout` (empty, §6.3) → no `0202` (`sources-simple/w/b.java:334-345`, `sources-simple/g/b.java:62-68,154-162`). The `< 42` branch in the stride loop (`g/g.java:617`) is not a short-record skip; it is unreachable because the buffer is always `count × 42` bytes (`sources-simple/g/g.java:655-666`). See 09 CO-3.
- Ordering between the pairing `AutoCommand` queue and the service's own `onCompleteConnection` queue (both can run for the same connection) is not deterministic from the source.
- Meaning of the per-device MTU flag `vc.k.a(mac)` (`ODS:1792,1851`) and when it is set was not traced.
- Resolved: `0211` bytes 2-3 are birth month / birth day (`sources-simple/com/ocleanble/lib/utils/DateUtils.java:27-50,76-100`; 09 CM-5).
- Item 40 (`0216`) payload semantics (language index values) are left to `03-commands.md`.
