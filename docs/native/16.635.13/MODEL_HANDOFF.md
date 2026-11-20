# Model handoff: FirstLight CR / standard Clash Royale port

This file is the continuation brief for the next coding model. Read it before
changing the native port or attempting an offline install.

## Current objective

Port the offline engine to the supplied standard Clash Royale build, validate it
against the original game, and run `install_offline_engine.ps1` successfully.
Do not claim completion until the original-game check passes and the installer
returns success.

## Exact target

- Package: `com.supercell.clashroyale`
- Supplied XAPK: `Clash+Royale_160635013_APKPure.xapk`
- Version code/name: `160635013`
- Target ARM64 `libg.so` SHA-256: `29520171817babf1d5394932c8d4248515c86afd5285b8b146924c8724550c6d`
- ARM64 ELF Build ID: `1b0197946123c7b4a4e3f4a5d4154a9da18dddb7`
- MuMu instance used: Android 15, serial usually `emulator-5554` (sometimes `127.0.0.1:16384`), root ADB, ABIs `x86_64, arm64-v8a, x86`
- Current working runtime: x86_64 translated game. ARM64 Houdini launch was not stable.

## What was done

1. Read the installation docs and adapted the scripts for the standard package,
   split APK/XAPK handling, JDK/Android tooling, and build `16.635.13`.
2. Installed and launched the original game in MuMu. The lobby and real
   matches were observed; the game can deploy cards and finish matches.
3. Confirmed direct rooted `/proc/<pid>/mem` reads work when Frida is stopped.
   Captured live `libg.so` mappings and x86_64 runtime images.
4. Tested supplied Frida sources, official Frida 17.26.3 servers, and the
   supplied `libfrida-core.a`. Frida caused game exits/detection; the static
   core aborted on Android 15's libc layout. Do not make Frida the dependency.
5. Added `tools/native_analysis/capture_android_memory.py`, a root ADB reader
   for module/heap mappings, and `scan_android_state.py`, a polling/diff
   prototype for HP, elixir, card IDs, and entity candidates.
6. Ran controlled matches. A baseline showed 10 elixir and 1,400 HP towers;
   after deploying Minions, the screenshot showed 7 elixir, a 354-HP Princess
   Tower, and a 2,281-HP King Tower. Heap snapshots were compared, but the
   first pass was noisy and did not prove a pointer chain.
7. Cloned and tested the public `Jason-XII/cr-memory-reader` x86_64 project.
   Its helper streamed safely but reported no active battle/entities on this
   build because its profile is locked to an older client. Its holder/Scudo
   approach is still the correct Windows fallback.
8. Added the 16.635.13 profile skeleton and candidate-offset records. The
   profile intentionally leaves manager/HP/mana/hand offsets null until their
   signatures and live canaries pass.
9. Added `find_arm64_string_xrefs.py` and documented the static-analysis
   limitation: the supplied ARM64 binary is sectionless/packed enough that old
   offsets cannot be accepted just because they exist in the notes.
10. Added `run_memory_reader.ps1`, which validates root ADB and launches the
    public reader with explicit serial/package/ADB/log parameters.
11. Updated the README with the standard-vs-legacy build distinction and the
    Windows reader workflow.

## Public historical offsets (not verified for this build)

The cloned project's notes mention these for an older Null's/private-server
build: `hpComponentAccessor=0xf2db90`, hand index `0xf3dca0`, hand object
`0xf37da0`, next card `0xf3e1a8`, and tower getter `0xcf719c`. They were tested
as hypotheses and rejected for `160635013`; do not paste them into production
profiles without machine-code and runtime validation.

## Repository additions

- `docs/native/16.635.13/PORT_STATUS.md`: evidence and blockers.
- `docs/native/16.635.13/THIRD_PARTY_READER.md`: public reader integration.
- `docs/native/16.635.13/x86_64_profile.json`: fingerprint-locked calibration skeleton.
- `docs/native/16.635.13/candidate_offsets.json`: historical candidates only.
- `tools/native_analysis/capture_android_memory.py`: root memory capture.
- `tools/native_analysis/scan_android_state.py`: polling/diff scanner.
- `tools/native_analysis/find_arm64_string_xrefs.py`: bounded ARM64 string-xref helper.
- `tools/native_analysis/run_memory_reader.ps1`: Windows reader launcher.
- `native_runner/apk_bundle.py` and modified build/check/install scripts: XAPK/split handling and 16.635.13 gating.

## Current blockers

`check_original_game.ps1 -TargetBuild 16.635.13` fails closed with:
`Native hook port is not verified for 16.635.13`.

The exact ARM64 hook/layout offsets and matching updated content fingerprint
are not verified. Therefore do not run the offline build/install as if it were
ready. The existing x86_64 observations are useful for structure discovery but
are not final ARM64 proof.

## Next executable work

1. Clone `Jason-XII/cr-memory-reader` locally and keep MuMu rooted. Run:

   ```powershell
   .\tools\native_analysis\run_memory_reader.ps1 `
     -ReaderRoot C:\path\to\cr-memory-reader `
     -AdbPath "C:\Program Files\Netease\MuMuPlayer\nx_device\15.0\shell\adb.exe" `
     -Serial emulator-5554 -Package com.supercell.clashroyale `
     -Duration 60 -Log captures\native_entity_stream.jsonl
   ```

2. Recalibrate the x86_64 holder locator: capture battle start, deploy one
   known card, wait for elixir changes, and damage left/right/King towers.
   Require relational canaries (valid pointers, four distinct hand indices,
   elixir 0–10, plausible clock, HP <= max HP) rather than matching one value.
3. Record verified x86 offsets/signatures and controlled evidence in
   `x86_64_profile.json`; keep unknown fields null.
4. Obtain or generate a runtime-decrypted ARM64 image for this exact hash, then
   repeat the static signature search and port the native probe. Do not infer
   ARM64 offsets solely from x86 addresses.
5. Validate package/splits/assets and run:

   ```powershell
   .\check_original_game.ps1 -TargetBuild 16.635.13
   .\build_offline_engine.ps1 -InputApk .\user-provided\original.apk -OutputApk .\build\cr-ai-offline.apk
   .\install_offline_engine.ps1 -Apk .\build\cr-ai-offline.apk
   ```

6. Stop only after `install_offline_engine.ps1` succeeds. Commit the new
   profile, evidence summary, and probe changes; never commit raw emulator
   dumps or APKs.

## Git state

The published repository is `https://github.com/Reverbyyy/clash-royale-ai`.
Recent commits include `9b71dd2` (full import), `e3f11a7` (reader launcher),
and `46dc56c` (README). This handoff must be committed as the next change.
