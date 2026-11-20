# Third-party x86_64 reader integration

Source: `work/third_party/cr-memory-reader` (Jason-XII, cloned from the public repository).

Upstream: `https://github.com/Jason-XII/cr-memory-reader`. The published
Windows entry point is `tools/native_analysis/run_memory_reader.ps1`; pass it
the local upstream checkout, MuMu serial, package name, and ADB path.

The project supplies the Windows/MuMu design needed here: a read-only native
stream over `/proc/<pid>/mem`, a Scudo size-class locator, `holder + 0x290`
relationship, and a Python reducer for elixir, clock, hand cards, entities,
and HP. Its supplied helper was run against the current MuMu instance using
package `com.supercell.clashroyale` and serial `emulator-5554`.

The helper itself streamed successfully, but reported `battle_active: false`
and no entities during a visible 16.635.13 battle. This is expected until its
locked 15.535.022 profile is ported: the published profile fingerprint and
machine-code signatures do not match the current `libg.so`. The result is
therefore a safe compatibility test, not evidence that the old offsets work.

Porting order:

1. Preserve the helper's build-fingerprint rejection and read-only boundary.
2. Recalibrate the Scudo holder locator against the 16.635.13 heap captures.
3. Derive current x86_64 function signatures/offsets for the UI and HP paths.
4. Validate entity/HP and hand/elixir records with controlled actions.
5. Only then translate/verify the ARM64 native probe required by the offline APK.
