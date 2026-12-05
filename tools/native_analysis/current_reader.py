#!/usr/bin/env python3
"""Configurable read-only native state reader skeleton.

This keeps the reliable part of the upstream Windows reader (rooted ADB and
``/proc/<pid>/mem``) while moving all build-specific offsets into a profile.
It deliberately refuses to guess an unverified manager-global offset.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
from pathlib import Path

MAP = re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+([0-9a-f]+)\s+\S+\s+\S+\s*(.*)$")


def adb(path: str, serial: str, *args: str) -> bytes:
    return subprocess.check_output([path, "-s", serial, *args])


def maps(path: str, serial: str, pid: int) -> list[dict[str, int | str]]:
    rows = []
    for line in adb(path, serial, "shell", "cat", f"/proc/{pid}/maps").decode(errors="replace").splitlines():
        m = MAP.match(line.strip())
        if m:
            rows.append(
                {
                    "start": int(m.group(1), 16),
                    "end": int(m.group(2), 16),
                    "perm": m.group(3),
                    "offset": int(m.group(4), 16),
                    "path": m.group(5),
                }
            )
    return rows


def read_mem(path: str, serial: str, pid: int, address: int, size: int) -> bytes:
    command = f"dd if=/proc/{pid}/mem iflag=skip_bytes,count_bytes skip={address} count={size} status=none"
    data = adb(path, serial, "exec-out", command)
    if len(data) != size:
        raise RuntimeError(f"short read at 0x{address:x}: {len(data)}/{size}")
    return data


def u64(data: bytes) -> int:
    return struct.unpack("<Q", data)[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adb", required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--package", default="com.supercell.clashroyale")
    ap.add_argument("--profile", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    profile = json.loads(a.profile.read_text(encoding="utf-8"))
    pid = int(adb(a.adb, a.serial, "shell", "pidof", a.package).decode().split()[0])
    rows = maps(a.adb, a.serial, pid)
    libs = [r for r in rows if str(r["path"]).endswith("/libg.so")]
    base = min(int(r["start"]) - int(r["offset"]) for r in libs) if libs else None
    result = {
        "package": a.package,
        "pid": pid,
        "libg_base": (hex(base) if base else None),
        "profile": profile.get("profile_id"),
        "status": "unverified",
    }
    offsets = profile.get("offsets", {})
    manager = offsets.get("manager_global")
    if not isinstance(manager, int):
        result["diagnostic"] = "manager_global is not verified for this build; no pointer chain was guessed"
    else:
        address = base + manager
        manager_ptr = u64(read_mem(a.adb, a.serial, pid, address, 8))
        result["manager_ptr"] = hex(manager_ptr)
        result["status"] = "manager_read"
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
