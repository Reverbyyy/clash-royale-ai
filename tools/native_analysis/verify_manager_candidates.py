#!/usr/bin/env python3
"""Bounded verifier for candidate manager-global pointer chains."""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
from pathlib import Path

MAP = re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+\S+\s+([0-9a-f]+)\s+\S+\s+\S+\s*(.*)$")


def run(cmd, timeout=8):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--adb", required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--package", default="com.supercell.clashroyale")
    ap.add_argument("--candidates", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    pre = [a.adb, "-s", a.serial]
    pid = run([*pre, "shell", "pidof", a.package]).stdout.decode(errors="replace").strip().split()
    result = {"package": a.package, "candidates": []}
    if not pid:
        result["error"] = "no live process"
        a.output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result))
        return 1
    pid = int(pid[0])
    maps = run([*pre, "shell", "cat", f"/proc/{pid}/maps"]).stdout.decode(errors="replace").splitlines()
    libs = []
    for line in maps:
        m = MAP.match(line.strip())
        if m and m.group(4).endswith("/libg.so"):
            libs.append((int(m.group(1), 16), int(m.group(3), 16)))
    base = min(s - o for s, o in libs) if libs else None
    for raw_off in json.loads(a.candidates.read_text()):
        off = int(raw_off, 0) if isinstance(raw_off, str) else int(raw_off)
        row = {"offset": hex(off)}
        if base is None:
            row["error"] = "libg.so not mapped"
            result["candidates"].append(row)
            continue
        cmd = f"dd if=/proc/{pid}/mem iflag=skip_bytes,count_bytes skip={base + off} count=8 status=none"
        r = run([*pre, "exec-out", cmd], 12)
        row["base"] = hex(base)
        row["bytes"] = len(r.stdout)
        if len(r.stdout) == 8:
            ptr = struct.unpack("<Q", r.stdout)[0]
            row["manager_ptr"] = hex(ptr)
            mapped = False
            for line in maps:
                m = MAP.match(line.strip())
                if m and int(m.group(1), 16) <= ptr < int(m.group(2), 16):
                    mapped = True
                    break
            row["status"] = "pointer_in_mapped_range" if mapped else "non_pointer_value"
        else:
            row["status"] = "unreadable"
        result["candidates"].append(row)
    result["pid"] = pid
    result["libg_base"] = hex(base) if base else None
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
