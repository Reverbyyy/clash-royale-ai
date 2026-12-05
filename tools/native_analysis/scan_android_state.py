#!/usr/bin/env python3
"""Poll rooted Android native heap and report likely game-state changes.

This is the Windows/MuMu fallback for Frida. It intentionally reports
candidate addresses rather than pretending to know the final layout: the
same address must be correlated with controlled values before it is promoted
to a native probe field.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAPTURE = HERE / "capture_android_memory.py"
SEGMENT_RE = re.compile(r"segment-\d+-([0-9a-f]+)\.bin$")


def snapshot(adb: str, serial: str, package: str, module: str, root: Path) -> dict[int, bytes]:
    root.mkdir(parents=True, exist_ok=True)
    output = root / "snapshot.bin"
    segments = root / "segments"
    cmd = [
        sys.executable,
        str(CAPTURE),
        "--adb",
        adb,
        "--serial",
        serial,
        "--package",
        package,
        "--module",
        module,
        "--output",
        str(output),
        "--segments-dir",
        str(segments),
    ]
    subprocess.run(cmd, check=True)
    result: dict[int, bytes] = {}
    for path in segments.glob("segment-*.bin"):
        match = SEGMENT_RE.search(path.name)
        if match:
            result[int(match.group(1), 16)] = path.read_bytes()
    return result


def candidates(before: dict[int, bytes], after: dict[int, bytes]) -> list[dict[str, object]]:
    # Values observed in the supplied reverse-engineering notes and current
    # match screenshots. Search both integer and IEEE-754 representations.
    values = [10, 1400, 26000000, 28000000]
    needles: list[tuple[str, bytes]] = []
    for value in values:
        needles.append((f"u32:{value}", struct.pack("<I", value)))
        needles.append((f"f32:{value}", struct.pack("<f", float(value))))
    rows: list[dict[str, object]] = []
    for start in sorted(set(before) & set(after)):
        old, new = before[start], after[start]
        limit = min(len(old), len(new))
        changed = sum(a != b for a, b in zip(old[:limit], new[:limit]))
        if not changed:
            continue
        for label, needle in needles:
            pos = old.find(needle)
            while pos >= 0:
                end = pos + len(needle)
                if old[pos:end] != new[pos:end]:
                    rows.append({"address": hex(start + pos), "value": label, "changed_bytes": changed})
                pos = old.find(needle, pos + 1)
                if len(rows) >= 5000:
                    return rows
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--adb", required=True)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--package", default="com.supercell.clashroyale")
    parser.add_argument("--module", default="scudo:secondary")
    parser.add_argument("--interval", type=float, default=0.4)
    parser.add_argument("--samples", type=int, default=2)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.samples < 2:
        raise SystemExit("--samples must be at least 2")

    report = {"package": args.package, "module": args.module, "interval": args.interval, "samples": []}
    with tempfile.TemporaryDirectory(prefix="firstlight-scan-") as temp:
        previous = snapshot(args.adb, args.serial, args.package, args.module, Path(temp) / "s0")
        for index in range(1, args.samples):
            time.sleep(args.interval)
            current = snapshot(args.adb, args.serial, args.package, args.module, Path(temp) / f"s{index}")
            changed = candidates(previous, current)
            report["samples"].append(
                {
                    "index": index,
                    "segments_before": len(previous),
                    "segments_after": len(current),
                    "candidates": changed,
                }
            )
            previous = current
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "comparisons": len(report["samples"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
