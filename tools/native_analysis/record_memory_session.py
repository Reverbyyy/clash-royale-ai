#!/usr/bin/env python3
"""Record timestamped rooted heap snapshots while a match is played.

This is deliberately a coarse calibration recorder. It does not infer state;
it preserves reproducible snapshots for later correlation and never writes to
the Android process.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAPTURE = HERE / "capture_android_memory.py"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adb", required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--package", default="com.supercell.clashroyale")
    ap.add_argument("--module", default="scudo:secondary")
    ap.add_argument("--scudo-classes", default="")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--interval", type=float, default=30.0)
    ap.add_argument("--duration", type=float, default=0.0)
    args = ap.parse_args()
    if args.interval <= 0 or args.duration < 0:
        raise SystemExit("interval must be positive and duration non-negative")
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = args.output / "session.jsonl"
    started = time.monotonic()
    index = 0
    with manifest.open("w", encoding="utf-8") as log:
        while True:
            stamp = int(time.time() * 1000)
            folder = args.output / f"sample-{index:04d}"
            folder.mkdir(parents=True, exist_ok=True)
            command = [
                sys.executable,
                str(CAPTURE),
                "--adb",
                args.adb,
                "--serial",
                args.serial,
                "--package",
                args.package,
                "--module",
                args.module,
                "--output",
                str(folder / "snapshot.bin"),
                "--segments-dir",
                str(folder / "segments"),
            ]
            if args.scudo_classes:
                command += ["--scudo-classes", args.scudo_classes]
            result = subprocess.run(command, check=False)
            row = {"index": index, "t_ms": stamp, "returncode": result.returncode, "folder": str(folder)}
            log.write(json.dumps(row) + "\n")
            log.flush()
            index += 1
            if args.duration and time.monotonic() - started >= args.duration:
                break
            time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
