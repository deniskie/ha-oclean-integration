# Oclean APK 4.0.8 – protocol specification (outline)

Goal: the integration's logic can be checked against this spec without
reading the decompiled APK. The APK stays the source of truth; every
statement here cites it.

## Conventions

- Source: APK 4.0.8, paths relative to `apk/oclean-project-4.0.8/sources/`.
- Cite APK 4.0.8 only, never 4.0.4. Every fact carries a citation
  `file.java:line` (from `sources/`); for methods whose normal jadx output is
  broken ("Code restructure failed", "code lost", uninitialised loop
  counters) cite `sources-simple/path/File.java:line` instead.
  Facts that come from logs only are marked **[empirical]** with the issue
  number; guesses are marked **[unconfirmed]**.
- Byte offsets: 0-based, relative to the payload *after* the 2-byte
  command prefix unless stated otherwise.
- Tables over prose. One file per topic, not per APK class.
- `apk/oclean-project-4.0.8/sources-simple/` holds the full jadx `-m simple`
  decompile (same paths as `sources/`), which prints labels and gotos
  instead of rebuilding loops and has no broken methods. Caveat: it
  sometimes drops an unconditional `goto` at the end of a block, so the
  block seems to fall through into the next label (examples in
  `06-evaluation.md`). Conditional jumps and constants are reliable; when a
  fall-through looks wrong, check `sources/` or decompile the class with
  `-m fallback` (keeps every `goto`). To regenerate one class:
  ```bash
  JAVA_OPTS="-Djava.io.tmpdir=$TMPDIR" jadx --single-class a2.b -m simple \
    --single-class-output apk/oclean-project-4.0.8/sources-simple/a2/b.java \
    apk/oclean-project-4.0.8/xapk/com.yunding.noopsychebrushforeign.apk
  ```
- The old 4.0.4 docs (obfuscated names such as `p105g/C3385w0`) are in
  `apk/archive-4.0.4/` and are not maintained.

## Files

| # | File | Content | APK sources | LOC |
|---|------|---------|-------------|-----|
| 1 | `01-device-identification.md` | Model ID → `DeviceType` → handler + mode; HH hardware revision; profiles (`isNewValidBrushTime`); `fc/a` FunctionType enum (`cc/a` is only an MMKV helper in 4.0.8) and coverage thresholds | `DeviceType`, `i/a`, `i/d`, `fc/a`, `cc/a` | ~1.300 |
| 2 | `02-connection-flow.md` | Per handler: what is sent on connect (calibration, `0213` binding, queries) and in which order; pairing queue; sync loop incl. `0202` after cloud upload | `g/e`, `g/f`, `g/g`, `g/i` (connect parts), `page/device/b`, `OcleanDataService` (excerpts) | excerpts |
| 3 | `03-commands.md` | Every write command: bytes, characteristic, payload encoding (BE/LE), which handler/mode supports it, ack/timeout | `g/d`, `g/b`, `OcleanBleManager` (public API), `DeviceInfoPageImpl` (3 call sites) | ~800 + excerpts |
| 4 | `04-state-and-settings.md` | `0303` STATE (byte 0 charging, byte 3 capacity); `0302` `#`-frame reassembly and all data offsets | `w/a`, `g/c`, handlers (0302/0303 parts) | ~150 + excerpts |
| 5 | `05-session-records.md` | `0307` `*B#` stream header and reassembly; 42-byte record layout per handler (date, pNum, durations, pressureRatio, gestureArray, gestureCode, powerArray, score); short 24-byte records; A1 record | `g/e`, `g/g`, `g/i`, `g/f` (record parts) | excerpts |
| 6 | `06-evaluation.md` | Coverage (normalised vs. raw seconds, thresholds); `pressureCode`; A1 local score; daily duration rating | `a2/b`, `og/a`, `og/b`, `xg/a`, `MineReportActivity`/`MineReportModel` (excerpts), `androidx/fragment/app/q` (`l`) | ~2.400 |
| 7 | `07-entities.md` | `BrushScheme`, `BrushSchemeStep`, preset vs. DIY pNum, `ConnectedDeviceInfo`, `DateUtils` (time encoding) | entity/util classes | ~960 |
| 8 | `08-handler-matrix.md` | One matrix: handler/mode × feature (commands, switches, record fields, profile) – the quick lookup | derived from 1–5 | – |
| 9 | `09-open-questions.md` | Not resolvable from the APK: gestureCode labels, powerArray meaning, STATE `0x03`, "wake-up mode" semantics, Y3PB clock loss | – | – |

## Follow-up once the spec exists

- [ ] Move the APK detail sections out of `CLAUDE.md` into links to this
      spec (shorter context per session).
- [ ] Update `docs/APK-ANALYSIS-GUIDE.md`: "check the spec first, read the
      APK only for gaps, then add the result to the spec".
- [ ] On a new APK version: diff the cited files, update only the affected
      sections.
