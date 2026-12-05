#!/usr/bin/env python3
"""Sample sparse pages from selected Scudo primary classes."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

MAP = re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+([0-9a-f]+)\s+\S+\s+\S+\s*(.*)$")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adb", required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--package", default="com.supercell.clashroyale")
    ap.add_argument("--classes", default="1,2,15,16")
    ap.add_argument("--stride-pages", type=int, default=512)
    ap.add_argument("--page-size", type=int, default=4096)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    a.output.mkdir(parents=True, exist_ok=True)
    adb = [a.adb, "-s", a.serial]
    pid = subprocess.check_output([*adb, "shell", "pidof", a.package], text=True).strip().split()[0]
    maps = subprocess.check_output([*adb, "shell", "cat", f"/proc/{pid}/maps"], text=True, errors="replace")
    rows = []
    for line in maps.splitlines():
        m = MAP.match(line.strip())
        if m and m.group(5) == "[anon:scudo:primary]" and "rw" in m.group(3):
            rows.append((int(m.group(1), 16), int(m.group(2), 16)))
    anchor = min(s // 0x10000000 for s, _ in rows)
    wanted = {int(x, 0) for x in a.classes.split(",") if x.strip()}
    selected = [(s, e) for s, e in rows if s // 0x10000000 - anchor in wanted]
    meta = {
        "pid": int(pid),
        "classes": sorted(wanted),
        "stride_pages": a.stride_pages,
        "page_size": a.page_size,
        "mappings": [],
    }
    for mi, (start, end) in enumerate(selected):
        mapping = {"start": start, "end": end, "pages": 0, "file": f"map-{mi:03d}.bin"}
        blob = bytearray()
        addresses = []
        for addr in range(start, end, a.page_size * a.stride_pages):
            cmd = f"dd if=/proc/{pid}/mem iflag=skip_bytes,count_bytes skip={addr} count={a.page_size} status=none"
            r = subprocess.run([*adb, "exec-out", cmd], capture_output=True)
            if len(r.stdout) == a.page_size:
                addresses.append(addr)
                blob.extend(r.stdout)
        (a.output / mapping["file"]).write_bytes(blob)
        (a.output / (mapping["file"] + ".json")).write_text(json.dumps({"addresses": addresses}) + "\n")
        mapping["pages"] = len(addresses)
        meta["mappings"].append(mapping)
    (a.output / "maps.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
