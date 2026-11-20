# 16.635.13 port status

## Live MuMu validation (2026-11-20)

The exact 16.635.13 package was relaunched on rooted MuMu Android 15 at
`127.0.0.1:16384`. A controlled screenshot confirmed a real match in progress
(battle clock, elixir, hand cards, and a deployed Knight were visible). Rooted
`/proc/<pid>/mem` reads completed and a fresh live `libg.so` image was captured.

The upstream x86_64 reader was run against that same live match. It produced
399 snapshots, but reported `battle_active=false` and no entities throughout.
This is a calibration failure: its historical manager-global/holder offsets
are not valid for 16.635.13. It must not be used as bot state until the
manager/holder chain is recovered with controlled elixir, hand-rotation, and
tower-damage canaries.

## Verified target identity

- Supplied input is the standard package `com.supercell.clashroyale`, version code `160635013`, with `base`, `arm64_v8a`, `en`, `mdpi`, and install-time asset-pack splits.
- The split set installed in MuMu Android 15 matches the supplied XAPK byte-for-byte. Android reports `primaryCpuAbi=arm64-v8a`.
- The ARM64 `libg.so` SHA-256 is `29520171817babf1d5394932c8d4248515c86afd5285b8b146924c8724550c6d` (Build ID `1b0197946123c7b4a4e3f4a5d4154a9da18dddb7`).
- The standard game reached its normal lobby in MuMu's x86_64 mode. With the supplied ARM64 split set under MuMu's ARM translation layer, launch exited with status 1; no native hook runtime was observed.

## Outstanding evidence

- On-disk ARM64 code is encrypted/high-entropy, so static relocation fingerprints cannot be recovered from this file. The existing 16.635.1 layout is for a different package/library hash and cannot be reused.
- MuMu wrote a 16.635.8 fingerprint. Its 11,469 declared files can be assembled from the supplied install-time asset pack plus device overlay except for `assets.scdb`. The device copy is still the APK's 16.635.1 base file. Therefore the `.8` content is not complete/verified for offline installation.
- `check_original_game.ps1 -TargetBuild 16.635.13` fails closed. No offline APK was built or installed.

## Required to continue the port

1. A runtime-decrypted ARM64 `libg.so` (or a MuMu/Android 15 ARM64 runtime where this exact ARM64 game reaches the lobby and allows a memory image to be captured). This is needed to map the probe hooks and verify their prologues against this exact binary.
2. The 16.635.8 `assets.scdb` matching the device fingerprint, or a complete 16.635.8 asset pack whose fingerprint and all file hashes validate.
3. After those inputs exist: port the hook/layout tables and probe compile target, validate behavior/parity, mark the target verified, then rerun the original-game check before building.

## Additional runtime findings supplied for this port

- Game traffic uses the server endpoint on port 9339. Observed packet families include client-to-server `18411` for card deployment, server-to-client `26349` at match start, and `26915`/`23877` at match end; heartbeat synchronization occurs about every five seconds.
- The live engine exposes integer elixir state, a BattleClock that runs about five seconds ahead of the displayed timer, and a card-holder array at holder plus `0x290` containing four hand slots plus the queued card. Playing the leftmost card shifts the deck-index sequence.
- Live entity reads must reject dead entries. Troop DataIDs use the `26000000` range and spell DataIDs use the `28000000` range; card level is stored next to the card entry as a level index plus one.

These findings describe the structures and message IDs but do not include the exact 16.635.13 code offsets, pointer-chain offsets, or hook prologues. Those numeric values are still required before they can be added to a build layout or used by the native probe.

The simulator architecture is useful as a parity oracle, but it cannot replace the native port. The smallest actionable artifact from the live-game work is the Frida JavaScript/Python hook pair (or its exported JSON) containing the `HPComponentAccessor` address, module base, and captured object fields. A Windows memory-scanner script without the corresponding address/value captures would not be enough to recover the target layout.

## Frida attach attempt

The supplied `undetected-frida-17.26.3` directory contains only the source README and release workflow, not a server binary. Matching official Frida 17.26.3 ARM64 and x86_64 servers were tested locally. The x86_64 server was able to enumerate the Android process list, but both the ARM64 and x86_64 game launches exited before a stable game PID could be attached. The ARM64 server ran through MuMu's Houdini translation layer. The exact ARM64 split set was restored afterward and the server was stopped.

The newer `undetected-frida-master` directory contains community patch files and a Magisk installer template, but no `files/frida-server-arm64`, `files/frida-server-x86_64`, release archive, or Frida hook script. Its installer cannot be used until one of those built server binaries is supplied.

The supplied `libfrida-core.a` is a valid AArch64 static library. I linked a small on-device memory reader from it and ran it as root, but Frida aborted during local attach with `frida-helper-backend: assertion failed: (local_libc != null)`. MuMu maps libc from `/apex/com.android.runtime/lib64/bionic/libc.so`; this Android 15 layout is not recognized by that core build. The temporary reader and server files were removed from the device.

The working x86_64 lobby can be read directly as root without Frida. With Frida stopped, `/proc/<pid>/mem` returned the live `libg.so` mappings for game PID `6431`. A sparse runtime image was assembled at `work/standard-16.635.13/libg-live-runtime.bin` (ELF x86_64, 30,150,656 bytes) from six mapped segments; the first RWX segment is 27,615,232 bytes. This proves the direct memory path works, but it is the x86_64 client and cannot supply final ARM64 offsets.

The reusable capture tool is `tools/native_analysis/capture_android_memory.py`. It resolves a live package PID, parses `/proc/<pid>/maps`, reads each selected module mapping with root `dd` from `/proc/<pid>/mem`, and reconstructs a sparse ELF image with matching file offsets. A fresh capture from the lobby completed successfully; the output changes between captures because live writable pages are mutable.

Controlled match-state capture also completed: `work/standard-16.635.13/heap-match3-before` and `heap-match3-after` contain 229 and 194 readable `scudo:secondary` segments. The shared segments include 33 with about 2.27M changed bytes across the match transition. These are candidate-state snapshots only; HP, elixir, hand-card, and entity pointer chains are not verified for 16.635.13 yet.

The Windows-compatible polling prototype is `tools/native_analysis/scan_android_state.py`. It uses the rooted capture tool at roughly 400 ms or slower, compares aligned heap values, and emits candidate addresses for observed HP/elixir/card/entity values. A smoke run produced 254 candidates; those still require controlled value changes to distinguish real state from allocator/UI noise.

A controlled card deployment was completed in a live match. The baseline showed 10 elixir and 1,400 HP towers; after deploying Minions, the screenshot showed 7 elixir, a 354-HP right Princess Tower, and a 2,281-HP King Tower. The before/after heap pair is `work/standard-16.635.13/controlled-before` and `controlled-after`. Exact-value correlation found only two 354 candidates that changed to zero, so more repeated trials are needed before assigning a pointer chain.

Public research found `Jason-XII/cr-memory-reader`, an x86_64 read-only `/proc/<pid>/mem` implementation. Its locked profile is build `150535022`, SHA `db2b55ca...`, not our `160635013` binary, and explicitly rejects mismatched builds. Its published leads include `hpComponentAccessor=0xf856a0`, `manaGetter=0xf93df0`, and hand/deck helpers near `0xf8fc70`/`0xf962a0`; probing those offsets in our current module produced different machine-code bytes, so they are useful scan anchors only—not verified offsets for 16.635.13.
