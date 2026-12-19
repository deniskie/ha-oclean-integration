# 01 – Device identification

How the Oclean app (APK 4.0.8) turns what it reads from a brush into a
`DeviceType`, a BLE handler class (+ mode) and a feature profile
(`fc.a`, "FunctionType"), and which coverage threshold each profile gets.

All paths are relative to `apk/oclean-project-4.0.8/sources/` unless a
citation starts with `sources-simple/`, which means the 4.0.8 `jadx -m simple`
decompile in `apk/oclean-project-4.0.8/sources-simple/` (same paths, used
where the normal output of a method is broken).

Byte offsets in this file are 0-based offsets into the raw value of a GATT
characteristic (DIS values have no command prefix).

---

## 1. Pipeline overview

| Step | What happens | Citation |
|---|---|---|
| 1 | Connect, `discoverServices`, request MTU, then `j()` "CHECK_EQUIPMENT" | `a0/f.java:110-117` |
| 2 | After service discovery, every characteristic with UUID 2A24, 2A27, 2A28 or 2A19 is queued for reading (2A26 is **not** queued) | `j/h.java:395-405` |
| 3 | Each queued characteristic is read synchronously and stored in `ConnectedDeviceInfo` (see §2) | `i/a.java:216-264` |
| 4 | `DeviceType` is resolved from model number + HH protocol code (see §3) | `i/a.java:273-282` |
| 5 | `UNKNOWN` → connection fails with error code 2 (`connect_info_2`) | `i/a.java:283-285` |
| 6 | `connectedDeviceInfo.deviceId = deviceType.protocol` | `i/a.java:286` |
| 7 | Handler class (+ mode int) chosen by `switch (i/d.f10835a[deviceType.ordinal()])` (see §4) | `i/a.java:291-682` |
| 8 | OTA hook chosen from `OtaType` | `i/a.java:686-697` |
| 9 | App layer (`OcleanDataService.onCompleteConnection`) resolves the `fc.a` profile again; profile `DEFAULT` → "unknown device, please update the app", disconnect | `com/yunding/noopsychebrushforeign/page/device/OcleanDataService.java:2035-2045` |
| 10 | Battery: if the 2A19 value is not in 1..100, it is queried through the handler instead | `a0/f.java:120-125` |

---

## 2. DIS / characteristic reads

UUIDs: `h/b.java:22-34` (DIS), `h/c.java:16-21` (battery).

| UUID | Name | Queued? | Decoding | Stored as | Citation |
|---|---|---|---|---|---|
| `0x180A` | Device Information service | – | (service UUID only, unused) | – | `h/b.java:22` |
| `0x2A24` | Model Number | yes | whole value as ASCII | `deviceIdModelNumber` | `i/a.java:227-230` |
| `0x2A27` | Hardware Revision | yes | HH special case, see below | `protocol`, `otaType` | `i/a.java:232-245` |
| `0x2A26` | Firmware Revision | **no** (branch exists but never reached) | ASCII | `deviceIdFirmwareRevision` | read branch `i/a.java:248-251`; not queued `j/h.java:400` |
| `0x2A28` | Software Revision | yes | ASCII | `deviceIdSoftwareRevision` | `i/a.java:252-255` |
| `0x2A19` | Battery Level | yes | big-endian int | `butteryValue` | `i/a.java:256-259`, `h/c.java:19` |

### 2.1 HH hardware revision

| Condition | Result | Citation |
|---|---|---|
| bytes 0-1 as ASCII == `"HH"` **and** value length ≥ 6 | `protocol` = uppercase hex of bytes 2-3 (4 chars, e.g. `48 48 00 0B 00 01` → `"000B"`); `otaType` = `OtaType.getType(hex of bytes 4-5)` | `i/a.java:234-244` |
| otherwise | value is only logged as ASCII; `protocol` stays `""` (default) | `i/a.java:235-237`, `com/ocleanble/lib/entity/ConnectedDeviceInfo.java:28` |

- Hex is upper case, 2 digits per byte: `com/ocleanble/lib/utils/ConverterUtils.java:39-57`.
- `bytesToAscii(bArr, 2)` copies 2 bytes from offset 0 (`ConverterUtils.java:304-306`, `:27-31`); a value shorter than 2 bytes throws and ends in the generic "系统异常" connection error (`a0/f.java:137-138`) **[unconfirmed – inferred from code, never observed]**.
- Log line: `HardwareRevision:HH` + hex of bytes 2-5 (`i/a.java:240`).

`OtaType` values from bytes 4-5 (`com/ocleanble/lib/device/OtaType.java:11-15`, lookup `:26-33`, unmatched → `None`):

| Hex | OtaType |
|---|---|
| `0000` | None |
| `0001` | Dialog |
| `0002` | Cone |
| `0003` | Wone |
| `0004` | Goodix |

Handler cases 1–35 overwrite `otaType` with a fixed value; cases 36–55 (all
`OCLEAN_00xx` types) keep the value from the HH bytes 4-5 (no `setOtaType`
call in `i/a.java:522-651`).

---

## 3. Model string + HH code → `DeviceType`

### 3.1 Resolution algorithm

Called with `modelNumber` (2A24) and `protocol` (HH code or `""`):
`i/a.java:273-282` → `DeviceType.Companion.getDeviceType(name, str)`
(`com/ocleanble/lib/device/DeviceType.java:107-127`).

```
if modelNumber empty AND protocol empty:                         # i/a.java:275-278
    type = SAFE_MODE if bleName.lower().startswith("dialog") else UNKNOWN
else:
    if name == "OCLEANY3D2": return OCLEAN_Y3D2                    # DeviceType.java:109-112
    if protocol not empty and protocol != "0000":                  # DeviceType.java:113
        return first entry whose deviceName == protocol, else UNKNOWN   # :114-118, :126
    else:
        return first entry whose deviceName == name, else UNKNOWN       # :120-126
```

Consequences:

| Case | Result | Citation |
|---|---|---|
| HH code present (≠ `0000`) | HH code **wins** over the model string | `DeviceType.java:113-118` |
| HH code present but not in the enum | `UNKNOWN` – **no fallback** to the model string → connection error 2 | `DeviceType.java:113-118,126`; `i/a.java:283-285` |
| Model string `OCLEANY3D2` | `OCLEAN_Y3D2` even if an HH code is present (only exception to HH precedence) | `DeviceType.java:109-112` |
| HH code `0000` or no HH | model string match | `DeviceType.java:119-124` |
| Match | exact, case-sensitive (`TextUtils.equals`), e.g. `OCLEANA1a` | `DeviceType.java:115,121` |
| `getDeviceType(int)` | lookup by `protocol` int, default `UNKNOWN` | `DeviceType.java:95-102` |

The same two-argument lookup is used everywhere the app later needs the
type/profile, with `(model, deviceAt)` from stored records/bind labels, e.g.
`com/oclean/library/base/mvvm/BaseBleModel.java:40-46`,
`com/yunding/noopsychebrushforeign/page/report/mine/q.java:477-485`,
`xg/a.java:32-35`. `OcleanDataService` persists the HH code per device as
`bind_device_protocol_type<mac>` (`OcleanDataService.java:2078-2080`).

### 3.2 `DeviceType` constructor

`DeviceType(name, ordinal, protocol, deviceName, isWifi, lowSide, smartAi)`
(`DeviceType.java:250-257`); the synthetic constructor's last int is a
default-mask: bit 4 → `isWifi=false`, bit 8 → `lowSide=false`, bit 16 →
`smartAi=false` (`DeviceType.java:291-293`). Mask 28 = all false, 24 = only
`isWifi` given, 16 = `isWifi`+`lowSide` given, 8 = `isWifi`+`smartAi` given.

---

## 4. Full device table

Columns:
- **ord / prot** – enum ordinal / `protocol` int (`DeviceType.java:137-243`, `:47-48`; order `:131`).
- **match string** – `deviceName` compared against the model number or HH code.
- **flags** – W = isWifi, L = lowSide, S = smartAi (per §3.2).
- **case** – value of `i/d.f10835a[ordinal]` (`i/d.java`) used by the switch in `i/a.java:291`.
- **handler (mode)** – class instantiated; mode = last constructor int (stored in `f10191u`/`f10207u`/`f10225u`/`f10305u`, `g/e.java:49-51`, `g/f.java:49-51`, `g/i.java:54-56`, `g/z0.java:48-50`).
- **OTA** – `OtaType` forced by the case (– = keeps HH bytes 4-5).
- **profile** – `fc.a` constant with the same `protocol` int (`fc/a.java:102-109`).

| DeviceType | ord / prot | match string | flags | DeviceType.java | case (i/d.java) | handler (mode) (i/a.java) | OTA | profile (fc/a.java) |
|---|---|---|---|---|---|---|---|---|
| `UNKNOWN` | 0 / 0 | `OTHER` | – | 137 | none → `default` (`:674-682`) | – (rejected `:283-285`) | – | `DEFAULT` (6) |
| `OCLEAN_ONE` | 1 / 1 | `OCLEANX1` | – | 139 | 1 (18) | `g/a1` (304) | Dialog | `ONE` (7) |
| `OCLEAN_SE` | 2 / 2 | `OCLEANY2` | – | 141 | 2 (22) | `g/e1` (318) | Dialog | `SE` (8) |
| `OCLEAN_ONE_PRO` | 3 / 3 | `OCLEANX1+` | – | 143 | 3 (26) | `g/z0` mode 0 (332) | Dialog | `ONE_PRO` (9) |
| `OCLEAN_SE_PRO` | 4 / 4 | `OCLEANY2+` | – | 145 | 4 (30) | `g/z0` mode 1 (346) | Dialog | `SE_PRO` (10) |
| `OCLEAN_K1` | 5 / 5 | `OCLEANK1` | – | 147 | 5 (34) | `g/x0` (360) | Dialog | `K1` (11) |
| `OCLEAN_A1` | 6 / 6 | `OCLEANA1` | – | 149 | 6 (38) | `g/f` mode 1 (378) | Dialog | `A1` (12) |
| `OCLEAN_A1A` | 7 / 7 | `OCLEANA1a` | – | 151 | 7 (42) | `g/f` mode 1 (378) | Dialog | `A1A` (13) |
| `OCLEAN_Y3` | 8 / 8 | `OCLEANY3` | – | 153 | 13 (66) | `g/i` mode 1 (432) | Dialog | `Y3` (14) |
| `OCLEAN_Y3S` | 9 / 9 | `OCLEANY3S` | – | 155 | 14 (70) | `g/i` mode 1 (432) | Dialog | `Y3S` (15) |
| `OCLEAN_Y3T` | 10 / 10 | `OCLEANY3T` | – | 157 | 15 (74) | `g/i` mode 1 (432) | Dialog | `Y3T` (16) |
| `OCLEAN_Y5` | 11 / 11 | `OCLEANY5` | – | 160 | 28 (126) | `g/f` mode 2 (461) | Dialog | `Y5` (17) |
| `OCLEAN_W1` | 12 / 12 | `OCLEANW1` | – | 162 | 29 (130) | `g/b1` (476) | Wone | `W1` (18) |
| `OCLEAN_C1` | 13 / 13 | `OCLEANC1` | – | 164 | 34 (150) | `g/y0` (506) | Cone | `C1` (19) |
| `OCLEAN_Y3M` | 14 / 14 | `OCLEANY3M` | – | 166 | 16 (78) | `g/i` mode 1 (432) | Dialog | `Y3M` (20) |
| `OCLEAN_A1B` | 15 / 15 | `OCLEANA1b` | – | 168 | 8 (46) | `g/f` mode 1 (378) | Dialog | `A1B` (21) |
| `OCLEAN_W1A` | 16 / 16 | `OCLEANW1a` | – | 170 | 31 (138) | `g/b1` (492) | Dialog | `W1A` (22) |
| `OCLEAN_A1C` | 17 / 17 | `OCLEANA1c` | – | 172 | 9 (50) | `g/f` mode 1 (378) | Dialog | `A1C` (23) |
| `OCLEAN_A1D` | 18 / 18 | `OCLEANA1d` | – | 174 | 10 (54) | `g/f` mode 1 (378) | Dialog | `A1D` (24) |
| `OCLEAN_Y3P` | 19 / 19 | `OCLEANY3P` | – | 176 | 26 (118) | `g/e` mode 0 (447) | Dialog | `Y3P` (25) |
| `OCLEAN_Y3MT` | 20 / 25 | `OCLEANY3MT` | – | 178 | 17 (82) | `g/i` mode 1 (432) | Dialog | `Y3MT` (26) |
| `OCLEAN_Y3N` | 21 / 28 | `OCLEANY3N` | – | 179 | 18 (86) | `g/i` mode 1 (432) | Dialog | `Y3N` (27) |
| `OCLEAN_Y3MN` | 22 / 27 | `OCLEANY3MN` | – | 182 | 19 (90) | `g/i` mode 1 (432) | Dialog | `Y3MN` (28) |
| `OCLEAN_Y3MTN` | 23 / 26 | `OCLEANY3MTN` | – | 184 | 20 (94) | `g/i` mode 1 (432) | Dialog | `Y3MTN` (29) |
| `OCLEAN_Y3PD` | 24 / 29 | `OCLEANY3PD` | – | 186 | 27 (122) | `g/e` mode 0 (447) | Dialog | `Y3PD` (30) |
| `OCLEAN_Y3MD` | 25 / 30 | `OCLEANY3MD` | – | 188 | 21 (98) | `g/i` mode 1 (432) | Dialog | `Y3MD` (32) |
| `OCLEAN_W1B` | 26 / 31 | `OCLEANW1b` | – | 190 | 32 (142) | `g/b1` (492) | Dialog | `W1B` (33) |
| `BAIYAO_W1` | 27 / 100 | `W1` | – | 192 | 35 (154) | `g/i` mode 2 (520) | Dialog | `BY_W1` (34) |
| `OCLEAN_Y3D` | 28 / 32 | `OCLEANY3D` | – | 194 | 22 (102) | `g/i` mode 1 (432) | Dialog | `Y3D` (35) |
| `OCLEAN_W1D` | 29 / 34 | `OCLEANW1d` | – | 196 | 30 (134) | `g/b1` (476) | Wone | `W1D` (36) |
| `OCLEAN_Y3D1` | 30 / 33 | `OCLEANY3D1` | – | 198 | 23 (106) | `g/i` mode 1 (432) | Dialog | `Y3D1` (37) |
| `OCLEAN_A1E` | 31 / 35 | `OCLEANA1e` | – | 200 | 11 (58) | `g/e` mode 1 (392) | Dialog | `A1E` (38) |
| `OCLEAN_R3L` | 32 / 38 | `OCLEANR3L` | – | 201 | 25 (114) | `g/i` mode 1 (432) | Dialog | `R3L` (39) |
| `OCLEAN_A1F` | 33 / 36 | `OCLEANA1f` | – | 204 | 12 (62) | `g/e` mode 1 (406) | Goodix | `A1F` (40) |
| `BAIYAO_YD_01` | 34 / 101 | `W-YD-01` | – | 206 | 33 (146) | `g/b1` (492) | Dialog | `BY_YD_01` (41) |
| `SAFE_MODE` | 35 / 500 | `Dialog BLE` | – | 208 | 56 (238) | `g/d1` (669), `safeMode=true` (`:655`) | Dialog | none → `DEFAULT` |
| `OCLEAN_0001` | 36 / 40 | `0001` | – | 210 | 36 (158) | `g/e` mode 0 (533) | – | `YD0001` (42) |
| `OCLEAN_0002` | 37 / 41 | `0002` | – | 212 | 37 (162) | `g/f` mode 0 (546) | – | `YD0002` (43) |
| `OCLEAN_0003` | 38 / 42 | `0003` | – | 214 | 38 (166) | `g/g` (560) | – | `YD0003` (44) |
| `OCLEAN_Y3D2` | 39 / 43 | `OCLEANY3D2` | – | 216 | 24 (110) | `g/i` mode 1 (432) | Dialog | `Y3D2` (45) |
| `OCLEAN_0004` | 40 / 44 | `0004` | – | 218 | 40 (174) | `g/i` mode 0 (574) | – | `YD0004` (46) |
| `OCLEAN_0005` | 41 / 45 | `0005` | W | 220 | 42 (182) | `g/r` (589) | – | `YD0005` (47) |
| `OCLEAN_0006` | 42 / 46 | `0006` | W | 222 | 43 (186) | `g/r` (589) | – | `YD0006` (48) |
| `OCLEAN_0007` | 43 / 47 | `0007` | W | 223 | 46 (198) | `g/b0` (602) | – | none → `DEFAULT` |
| `OCLEAN_0008` | 44 / 48 | `0008` | W | 225 | 47 (202) | `g/k0` (617) | – | none → `DEFAULT` |
| `OCLEAN_0009` | 45 / 49 | `0009` | W | 227 | 48 (206) | `g/k0` (617) | – | none → `DEFAULT` |
| `OCLEAN_000A` | 46 / 50 | `000A` | – | 229 | 39 (170) | `g/g` (560) | – | `YD000A` (49) |
| `OCLEAN_000B` | 47 / 51 | `000B` | – | 231 | 41 (178) | `g/i` mode 0 (574) | – | `YD000B` (50) |
| `OCLEAN_000C` | 48 / 52 | `000C` | W | 233 | 50 (214) | `g/v0` (634) | – | `YD000C` (51) |
| `OCLEAN_000D` | 49 / 53 | `000D` | W | 235 | 44 (190) | `g/r` (589) | – | `YD000D` (52) |
| `OCLEAN_000E` | 50 / 54 | `000E` | W | 236 | 49 (210) | `g/k0` (617) | – | `YD000E` (53) |
| `OCLEAN_000F` | 51 / 55 | `000F` | W L | 239 | 55 (234) | `g/w0` (650) | – | `YD000F` (54) |
| `OCLEAN_0010` | 52 / 56 | `0010` | W | 241 | 51 (218) | `g/v0` (634) | – | `YD00010` (55) |
| `OCLEAN_0011` | 53 / 57 | `0011` | W S | 242 | 45 (194) | `g/r` (589) | – | `YD0011` (56) |
| `OCLEAN_0012` | 54 / 58 | `0012` | W S | 243 | 52 (222) | `g/v0` (634) | – | `YD0012` (57) |
| `OCLEAN_0013` | 55 / 59 | `0013` | W S | 47 | 53 (226) | `g/v0` (634) | – | `YD0013` (58) |
| `OCLEAN_0014` | 56 / 60 | `0014` | W S | 48 | 54 (230) | `g/v0` (634) | – | `YD0014` (59) |

Notes:
- `g/z0`, `g/a1`, `g/e1`, `g/x0`, `g/b1`, `g/y0`, `g/r`, `g/b0`, `g/k0`,
  `g/v0`, `g/w0`, `g/d1` are imported as `g.a1`, `g.b0`, … in `i/a.java:23-34`.
- `OCLEAN_0007/0008/0009` get a BLE handler but no `fc.a` profile, so
  `OcleanDataService` disconnects them right after connecting
  (`OcleanDataService.java:2035-2045`).
- `fc.a.ONE_PLUS` (protocol 37, `fc/a.java:31`) has no `DeviceType` and is
  unreachable through this lookup.

### 4.1 Handler summary (devices the integration cares about)

| Handler (mode) | DeviceTypes | i/a.java |
|---|---|---|
| `g/i` mode 1 | Y3, Y3S, Y3T, Y3M, Y3MT, Y3N, Y3MN, Y3MTN, Y3MD, Y3D, Y3D1, Y3D2, R3L | 408-433 |
| `g/i` mode 0 | 0004, 000B | 562-575 |
| `g/i` mode 2 | BAIYAO_W1 | 508-521 |
| `g/e` mode 0 | Y3P, Y3PD, 0001 | 434-448, 522-534 |
| `g/e` mode 1 | A1E (OTA Dialog), A1F (OTA Goodix) | 380-407 |
| `g/f` mode 1 | A1, A1A, A1B, A1C, A1D | 362-379 |
| `g/f` mode 2 | Y5 | 449-462 |
| `g/f` mode 0 | 0002 | 535-547 |
| `g/g` (no mode) | 0003, 000A | 548-561 |

### 4.2 Integration model IDs that are not DeviceType names

The following model IDs appear in the integration/issue logs but are not a
`deviceName` in `DeviceType.java:137-243`. In the app they can only resolve
through an HH code; with no/unknown HH code they would be `UNKNOWN`.

| Model ID (2A24) | HH code | DeviceType | Source |
|---|---|---|---|
| `OCLEANY3X` | `000B` | `OCLEAN_000B` → `g/i` mode 0, `YD000B` | **[empirical]** #154 |
| `OCLEANY3PB` | `0003` | `OCLEAN_0003` → `g/g`, `YD0003` | **[empirical]** #155 |
| `OCLEANX20`, `OCLEANV1a`, `OCLEANV20` | unknown | unknown | **[unconfirmed]** – no HH data in CLAUDE.md |

---

## 5. Feature profiles (`fc/a.java`, FunctionType)

Constructor order (`fc/a.java:81-100`): `protocol, type, hasPoint,
dentalCast, hasWeather, hasCustom, hasUser, hasHead, hasTheme,
hasBrushPattern, hasPreventSplash, hasOverPressure, hasAreaRemind,
hasRaiseWake, hasFillBrush, hasAutoMode, hasLanguageMode,
isNewValidBrushTime`. `hasBrushPause` is a field fixed to `false`
(`fc/a.java:65`).

Mapping device → profile: `fc.a.getFunction(deviceType.protocol)` – first
constant with equal `protocol`, else `DEFAULT` (`fc/a.java:102-109`). The
device's `protocol` comes from §3, so HH devices map to the `YDxxxx`
profiles.

Abbreviations: Pt hasPoint, dC dentalCast, We hasWeather, Cu hasCustom, Us
hasUser, He hasHead, Th hasTheme, BP hasBrushPattern, PS hasPreventSplash,
OP hasOverPressure, AR hasAreaRemind, RW hasRaiseWake, FB hasFillBrush, AM
hasAutoMode, LM hasLanguageMode, **NV isNewValidBrushTime**.

| Profile | line | prot | type | Pt | dC | We | Cu | Us | He | Th | BP | PS | OP | AR | RW | FB | AM | LM | NV |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `DEFAULT` | 6 | 0 | 0 | - | 8 | - | - | - | - | - | Y | - | - | Y | - | - | - | - | - |
| `ONE` | 7 | 1 | 1 | - | 4 | - | Y | - | - | - | Y | Y | - | Y | - | - | - | - | - |
| `SE` | 8 | 2 | 2 | - | 0 | - | Y | - | - | - | Y | - | Y | Y | - | - | - | - | - |
| `ONE_PRO` | 9 | 3 | 1 | - | 4 | - | Y | - | - | - | Y | Y | - | Y | - | - | - | - | - |
| `SE_PRO` | 10 | 4 | 2 | - | 0 | Y | Y | - | - | - | Y | - | Y | Y | - | - | - | - | - |
| `K1` | 11 | 5 | 5 | - | 12 | - | - | Y | - | - | Y | - | Y | Y | - | - | - | - | - |
| `A1` | 12 | 6 | 6 | - | 0 | - | Y | - | - | - | Y | - | Y | Y | - | - | - | - | - |
| `A1A` | 13 | 7 | 6 | - | 0 | - | Y | - | - | - | Y | - | Y | Y | - | - | - | - | - |
| `Y3` | 14 | 8 | 3 | Y | 8 | Y | Y | Y | Y | - | Y | - | Y | Y | - | - | - | Y | - |
| `Y3S` | 15 | 9 | 3 | - | 8 | - | Y | Y | Y | - | Y | - | Y | Y | - | - | - | Y | - |
| `Y3T` | 16 | 10 | 3 | - | 8 | Y | Y | Y | Y | - | Y | - | Y | Y | - | - | - | - | - |
| `Y5` | 17 | 11 | 4 | - | 8 | - | Y | - | Y | - | Y | - | Y | - | - | - | - | - | - |
| `W1` | 18 | 12 | 7 | - | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - |
| `C1` | 19 | 13 | 8 | - | 0 | - | Y | Y | - | - | Y | Y | Y | Y | - | - | - | - | - |
| `Y3M` | 20 | 14 | 3 | Y | 8 | - | Y | Y | Y | Y | Y | - | Y | - | - | - | - | Y | - |
| `A1B` | 21 | 15 | 6 | - | 0 | - | Y | - | - | - | Y | - | Y | Y | - | - | - | - | - |
| `W1A` | 22 | 16 | 7 | - | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - |
| `A1C` | 23 | 17 | 6 | - | 0 | - | Y | - | - | - | Y | - | Y | Y | - | - | - | - | - |
| `A1D` | 24 | 18 | 6 | - | 0 | - | Y | - | - | - | Y | - | - | Y | - | - | - | - | - |
| `Y3P` | 25 | 19 | 3 | Y | 8 | - | Y | Y | Y | - | Y | - | Y | - | - | - | - | Y | - |
| `Y3MT` | 26 | 25 | 3 | Y | 8 | - | Y | Y | Y | Y | Y | - | Y | - | - | - | - | - | - |
| `Y3N` | 27 | 28 | 3 | Y | 8 | Y | Y | Y | Y | - | Y | - | Y | Y | - | - | - | - | - |
| `Y3MN` | 28 | 27 | 3 | Y | 8 | - | Y | Y | Y | Y | Y | - | Y | - | - | - | - | Y | - |
| `Y3MTN` | 29 | 26 | 3 | Y | 8 | - | Y | Y | Y | Y | Y | - | Y | - | - | - | - | - | - |
| `Y3PD` | 30 | 29 | 3 | Y | 8 | - | Y | Y | Y | - | Y | - | Y | - | Y | - | - | Y | - |
| `ONE_PLUS` | 31 | 37 | 12 | - | 0 | - | Y | - | - | - | - | - | - | - | - | - | - | - | - |
| `Y3MD` | 32 | 30 | 3 | Y | 8 | - | Y | Y | Y | Y | Y | - | Y | - | - | - | - | - | - |
| `W1B` | 33 | 31 | 7 | - | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - |
| `BY_W1` | 34 | 100 | 11 | - | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - |
| `Y3D` | 35 | 32 | 3 | Y | 8 | - | Y | Y | Y | Y | Y | - | Y | - | - | - | - | Y | - |
| `W1D` | 36 | 34 | 7 | - | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - |
| `Y3D1` | 37 | 33 | 9 | Y | 8 | - | Y | Y | Y | - | Y | - | Y | - | - | - | - | - | - |
| `A1E` | 38 | 35 | 10 | - | 4 | - | - | - | - | - | - | - | Y | - | - | - | - | - | - |
| `R3L` | 39 | 38 | 3 | - | 8 | - | Y | Y | Y | - | Y | - | Y | - | - | - | - | - | - |
| `A1F` | 40 | 36 | 10 | - | 4 | - | - | - | - | - | - | - | Y | - | - | - | - | - | - |
| `BY_YD_01` | 41 | 101 | 7 | - | 0 | - | - | - | - | - | - | - | - | - | - | - | - | - | - |
| `YD0001` | 42 | 40 | 13 | - | 8 | - | Y | - | Y | - | Y | - | - | Y | Y | - | Y | Y | **Y** |
| `YD0002` | 43 | 41 | 14 | - | 0 | - | Y | - | - | - | Y | - | - | - | - | - | - | - | - |
| `YD0003` | 44 | 42 | 15 | - | 8 | - | Y | Y | Y | - | - | - | - | Y | Y | Y | Y | Y | **Y** |
| `Y3D2` | 45 | 43 | 3 | Y | 8 | - | Y | Y | Y | - | Y | - | Y | - | - | - | - | Y | - |
| `YD0004` | 46 | 44 | 16 | Y | 8 | - | Y | - | Y | - | Y | - | Y | - | Y | - | - | Y | **Y** |
| `YD0005` | 47 | 45 | 17 | - | 8 | - | Y | - | - | - | - | - | - | Y | Y | - | Y | Y | **Y** |
| `YD0006` | 48 | 46 | 17 | - | 8 | - | Y | - | - | - | - | - | - | Y | Y | - | Y | Y | **Y** |
| `YD000A` | 49 | 50 | 15 | - | 8 | - | Y | Y | Y | - | - | - | - | Y | Y | - | - | Y | **Y** |
| `YD000B` | 50 | 51 | 16 | - | 8 | - | Y | - | Y | - | - | - | Y | - | Y | - | - | Y | **Y** |
| `YD000C` | 51 | 52 | 17 | - | 12 | - | Y | - | - | - | - | - | - | Y | Y | - | - | Y | **Y** |
| `YD000D` | 52 | 53 | 17 | - | 12 | - | Y | - | - | - | - | - | - | Y | Y | - | Y | Y | **Y** |
| `YD000E` | 53 | 54 | 178 | - | 4 | - | - | - | Y | - | Y | - | - | Y | Y | - | - | Y | **Y** |
| `YD000F` | 54 | 55 | 19 | - | 12 | - | - | - | - | Y | - | - | - | - | - | - | - | Y | **Y** |
| `YD00010` | 55 | 56 | 17 | - | 12 | - | Y | - | Y | - | Y | - | - | Y | Y | - | - | Y | **Y** |
| `YD0011` | 56 | 57 | 17 | - | 12 | - | Y | - | - | - | - | - | - | Y | Y | - | Y | Y | **Y** |
| `YD0012` | 57 | 58 | 17 | - | 12 | - | Y | - | - | - | - | - | - | Y | Y | - | - | Y | **Y** |
| `YD0013` | 58 | 59 | 17 | - | 12 | - | Y | - | - | - | - | - | - | Y | Y | - | - | Y | **Y** |
| `YD0014` | 59 | 60 | 17 | - | 12 | - | Y | - | Y | - | Y | - | - | Y | Y | - | - | Y | **Y** |

`isNewValidBrushTime = true` for exactly: YD0001, YD0003, YD0004, YD0005,
YD0006, YD000A–YD000F, YD00010, YD0011–YD0014. All Y3/Y3M/Y3P/Y3PD/Y3D*/R3L
profiles are `false`.

Derived predicates (protocol/type identity checks, `fc/a.java`):

| Method | True for | Line |
|---|---|---|
| `isWifiDevice()` | `type` ∈ {17, 19 (YD000F), 178 (YD000E)}; type 17 = YD0005, YD0006, YD000C, YD000D, YD00010, YD0011–YD0014 | 217-219 |
| `isWashDevice()` | W1, W1A, W1B, W1D | 213-215 |
| `hasNewThemeDeviceType()` | YD000C, YD0012, YD0013, YD0014 | 123-126 |
| `hasPrivatePlanDeviceType()` | YD000C, YD0012, YD0013, YD0014, YD00010 | 128-131 |
| `isBrushRecommend()` | YD000C, YD0012, YD0013 | 133-135 |
| `isHasFestivalRemind()` | YD0003, YD0005, YD0006, YD000C, YD0011, YD000D | 157-159 |
| `isHasScienceRecommend()` | YD0005, YD0006, YD0011, YD000D | 189-191 |
| `isV20DistrictChangeReminder()` | YD000D, YD0011 | 209-211 |

Other profile checks found: `BaseBleModel.A()` = type == A1F.type,
`B()` = YD0003, `C()` = YD000A (`com/oclean/library/base/mvvm/BaseBleModel.java:48-58`).

---

## 6. Coverage diagram: function and threshold per profile

The diagram classifier is chosen from the profile in `xg/a.java:35-101`
(same dispatch in
`com/yunding/noopsychebrushforeign/page/report/mine/MineReportActivity.java:1000,1006`
and `com/yunding/noopsychebrushforeign/page/report/other/f.java:388`).
`timeLong` = session duration (`BrushRecordEntity.getTimeLong()`,
`xg/a.java:30`). Details of the gesture array layout belong in
`06-evaluation.md`; here only which profile gets which rule.

| dentalCast | Condition | Function | Rule (level 1/2/3; 3 = covered) | Citation |
|---|---|---|---|---|
| ≤ 0 | – | none (no diagram) | – | `xg/a.java:36-39` |
| 8 | `type == 17` (YD0005 type) | `a2/b.I` | raw value: `== 0` → 1, `≤ 7` → 2, else 3 | `xg/a.java:70`, `a2/b.java:379-401` |
| 8 | otherwise | `a2/b.G(strArr, timeLong, profile)` | see §6.1 | `xg/a.java:70`, `a2/b.java:218-344` |
| 12 | profile == K1 | `a2/b.F` | normalised; `≤ 2.0` → 1, `< 5.5` → 2, else 3 | `xg/a.java:76-77`, `a2/b.java:130-214` |
| 12 | otherwise | `a2/b.J` | raw: `< 1` → 1, `< 5` → 2, else 3 | `xg/a.java:77`, `a2/b.java:404-432` |
| 4 | `type == 178` (YD000E) or `type == 10` (A1E/A1F) | `a2/b.K` | raw: `≤ 3` → 1, `< 16` → 2, else 3 | `xg/a.java:84-95`, `a2/b.java:434-452` |
| 4 | otherwise (ONE, ONE_PRO) | `a2/b.H(strArr, timeLong)` | normalised 4-zone | `xg/a.java:96-100`, `a2/b.java:346-377` |

### 6.1 `a2/b.G` – 8-zone threshold

```
if not profile.isNewValidBrushTime:            # a2/b.java:231
    v[k] = raw[k] * timeLong / sum(raw)        # a2/b.java:244-258 (0 if sum == 0)
else:
    v[k] = raw[k]                               # a2/b.java:295-302
threshold = 10 if profile == Y3PD else 8 if profile == YD0003 else 9   # a2/b.java:268-290 / 318-340
level[k] = 1 if v[k] < threshold else 3         # never 2
```

The threshold selection is applied to **both** branches. The jadx output of
the raw branch (`a2/b.java:318-340`) has broken loop counters. The jadx
`simple`-mode decompile of 4.0.8 shows both branches reaching one block that
compares against `Y3PD` → 10.0f, `YD0003` → 8.0f, else 9.0f
(`sources-simple/a2/b.java:236` (branch), `:252` (`L13`, shared block), `:262-266` (Y3PD → 10.0f), `:276-280` (YD0003 → 8.0f), `:292` (else 9.0f), `:327` (normalised path `goto L13`)).

Resulting threshold per profile (dentalCast 8, type ≠ 17):

| Profile(s) | Value compared | Threshold |
|---|---|---|
| `Y3PD` | normalised seconds | **10** |
| `Y3`, `Y3S`, `Y3T`, `Y3M`, `Y3MT`, `Y3N`, `Y3MN`, `Y3MTN`, `Y3MD`, `Y3P`, `Y3D`, `Y3D1`, `Y3D2`, `R3L`, `Y5`, `DEFAULT` | normalised seconds | 9 |
| `YD0003` (OCLEAN_0003, e.g. OCLEANY3PB) | **raw** seconds | **8** |
| `YD0001`, `YD0004`, `YD000A`, `YD000B` | raw seconds | 9 |
| `YD0005`, `YD0006` | raw seconds via `I` | > 7 (not `G`) |

---

## Contradictions with CLAUDE.md

1. **`cc/a` is not the device enum in 4.0.8.** CLAUDE.md calls the
   threshold enum `cc.a`/`EnumC1322a`. In 4.0.8 `cc/a.java` is an MMKV
   helper (`cc/a.java:6-27`); the FunctionType enum is `fc/a.java`. `cc/a`
   is an older obfuscated name; in 4.0.8 `isNewValidBrushTime()` is
   `fc/a.java:205`.
2. **Raw-seconds threshold is not 9 for every `isNewValidBrushTime` profile.**
   CLAUDE.md: "covered when `raw >= 9` (a2/b.java)" for YD0001/3/4/5/6,
   YD000A–YD0014. Source: the Y3PD/YD0003/else threshold switch applies
   to the raw branch too, so `YD0003` (OCLEAN_0003 → OCLEANY3PB) uses
   **raw ≥ 8** (`a2/b.java:326-333`; `sources-simple/a2/b.java:236`, `:252`, `:276-280`).
   Also YD0005/YD0006 do not use `G` at all but `a2/b.I` (> 7 → covered),
   and the dentalCast-12 YD profiles use `J`.
3. **A literal 7 s threshold exists.** CLAUDE.md: "There is **no literal
   '7 s' threshold anywhere** in the APK". `a2/b.I` uses `f10 <= 7.0f` →
   level 2, else level 3 (`a2/b.java:393-398`), for profiles of type 17
   with dentalCast 8 (YD0005, YD0006). It does not apply to the Y3 family,
   so the old v1.3.1 note was still wrong for the supported brushes.
4. **12-zone rule is per profile.** CLAUDE.md: "12-zone path uses
   `<=2.0 → 1, <5.5 → 2, else 3`". That is only `a2/b.F` for `K1`
   (`a2/b.java:183-187`); every other dentalCast-12 profile uses `a2/b.J`
   with `< 1 → 1, < 5 → 2, else 3` on raw values (`a2/b.java:423-429`).
5. **HH precedence has two exceptions** (refinement of "resolves the type
   from bytes 2-3 … *before* the model string"): model `OCLEANY3D2` always
   wins over an HH code (`DeviceType.java:109-112`), and an HH code that is
   not in the enum yields `UNKNOWN` without falling back to the model
   string (`DeviceType.java:113-118,126`). An HH code of `0000` is ignored.
6. **HH requires ≥ 6 bytes** (`i/a.java:235`); CLAUDE.md does not mention
   the length check. Not a contradiction, listed for completeness.

## Open points

- Model IDs `OCLEANX20`, `OCLEANV1a`, `OCLEANV20` are not `DeviceType`
  names. Which HH code they send (if any) is not in the APK; without one
  the app would reject them as `UNKNOWN`. Needs a DIS dump from such a
  device.
- `fc.a.YD000E.type = 178` (`fc/a.java:53`) breaks the otherwise
  sequential type numbering (… 17, 19); probably a typo for 18 in the app.
  It still works as an identity check (`isWifiDevice`, 4-zone `K`).
- `OCLEAN_0007/0008/0009` get BLE handlers (`g/b0`, `g/k0`) but no profile,
  so the app disconnects them; whether that is intentional is unknown.
- The firmware revision (2A26) branch in `i/a.java:248-251` is dead
  because 2A26 is never queued (`j/h.java:400`); `bind_device_version` is
  therefore always empty/null for BLE devices **[unconfirmed]** – not
  traced further.
- Where `BindLabelEntity.deviceAt` (the HH code used in later lookups such
  as `BaseBleModel.o`) is filled from `ConnectedDeviceInfo.protocol` was not
  traced; only the `bind_device_protocol_type` MMKV key was found
  (`OcleanDataService.java:2078-2080`).
- ~~The jadx output of `a2/b.G`'s raw branch is broken~~ Resolved
  2026-12-19 with the jadx `simple`-mode decompile (see README, "Damaged
  jadx output").
