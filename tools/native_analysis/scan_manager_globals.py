#!/usr/bin/env python3
"""Scan current libg data for plausible manager pointer chains."""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
from pathlib import Path

MAP = re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+([0-9a-f]+)\s+\S+\s+\S+\s*(.*)$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--adb", required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--package", default="com.supercell.clashroyale")
    ap.add_argument("--max-roots", type=int, default=2000)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    pre = [a.adb, "-s", a.serial]
    pid = int(subprocess.check_output([*pre, "shell", "pidof", a.package], text=True).split()[0])
    raw = subprocess.check_output([*pre, "shell", "cat", f"/proc/{pid}/maps"])
    rows = []
    for line in raw.decode(errors="replace").splitlines():
        m = MAP.match(line.strip())
        if m:
            rows.append((int(m.group(1), 16), int(m.group(2), 16), m.group(3), int(m.group(4), 16), m.group(5)))
    maps = [(s, e) for s, e, _, _, _ in rows]
    libs = [(s, e, o) for s, e, p, o, path in rows if path.endswith("/libg.so") and "r" in p]
    base = min(s - o for s, e, o in libs)

    def mapped(x):
        return any(s <= x < e for s, e in maps)

    candidates = []
    tested = 0
    for start, end, off in libs:
        cmd = f"dd if=/proc/{pid}/mem iflag=skip_bytes,count_bytes skip={start} count={end - start} status=none"
        data = subprocess.check_output([*pre, "exec-out", cmd], timeout=30)
        for i in range(0, len(data) - 7, 8):
            root = struct.unpack_from("<Q", data, i)[0]
            if not mapped(root):
                continue
            tested += 1
            if tested > a.max_roots:
                break
            chain = [root + 0x248]
            if not mapped(chain[0]):
                continue
            command = ";".join(
                f"dd if=/proc/{pid}/mem iflag=skip_bytes,count_bytes skip={addr} count=8 status=none" for addr in chain
            )
            try:
                context = struct.unpack("<Q", subprocess.check_output([*pre, "exec-out", command], timeout=8)[:8])[0]
            except Exception:
                context = 0
            battle = 0
            hp = 0
            if context and mapped(context + 0x90):
                try:
                    battle = struct.unpack(
                        "<Q",
                        subprocess.check_output(
                            [
                                *pre,
                                "exec-out",
                                f"dd if=/proc/{pid}/mem iflag=skip_bytes,count_bytes skip={context + 0x90} count=8 status=none",
                            ],
                            timeout=8,
                        ),
                    )[0]
                except Exception:
                    battle = 0
            if battle and mapped(battle + 0xA8):
                try:
                    hp = struct.unpack(
                        "<Q",
                        subprocess.check_output(
                            [
                                *pre,
                                "exec-out",
                                f"dd if=/proc/{pid}/mem iflag=skip_bytes,count_bytes skip={battle + 0xA8} count=8 status=none",
                            ],
                            timeout=8,
                        ),
                    )[0]
                except Exception:
                    hp = 0
            if context and battle and hp:
                candidates.append(
                    {
                        "offset": hex(start + i + off - base),
                        "global": hex(start + i + off),
                        "root": hex(root),
                        "context": hex(context),
                        "battle": hex(battle),
                        "hp_state": hex(hp),
                    }
                )
    result = {
        "pid": pid,
        "libg_base": hex(base),
        "tested_roots": tested,
        "candidate_count": len(candidates),
        "candidates": candidates[:200],
    }
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
