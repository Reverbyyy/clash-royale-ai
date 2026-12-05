#!/usr/bin/env python3
"""Capture a mapped native module from a rooted Android process.

This deliberately uses the root ``/proc/<pid>/mem`` path instead of Frida.
MuMu's Android 15 image exits this client when Frida is present, while the
rooted x86_64 lobby remains readable.  The output is a sparse file whose
offsets match the module's on-disk ELF offsets, plus the observed map table.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

MAP_RE = re.compile(
    r"^(?P<start>[0-9a-f]+)-(?P<end>[0-9a-f]+)\s+"
    r"(?P<perm>\S+)\s+(?P<offset>[0-9a-f]+)\s+\S+\s+\S+\s*(?P<path>.*)$"
)


def adb(adb_path: str, serial: str, *args: str, check: bool = True) -> str:
    result = subprocess.run([adb_path, "-s", serial, *args], capture_output=True, check=False)
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    if check and result.returncode:
        raise RuntimeError(output.strip() or f"adb failed with exit code {result.returncode}")
    return output


def parse_maps(text: str, needle: str) -> list[dict[str, int | str]]:
    rows = []
    for line in text.splitlines():
        match = MAP_RE.match(line.strip())
        if not match or needle not in match.group("path"):
            continue
        row = {
            "start": int(match.group("start"), 16),
            "end": int(match.group("end"), 16),
            "perm": match.group("perm"),
            "offset": int(match.group("offset"), 16),
            "path": match.group("path"),
        }
        if row["end"] <= row["start"]:
            raise ValueError(f"invalid map range: {line}")
        rows.append(row)
    if not rows:
        raise ValueError(f"module {needle!r} is not mapped")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--package", default="com.supercell.clashroyale")
    parser.add_argument("--module", default="libg.so")
    parser.add_argument(
        "--scudo-classes", help="comma-separated relative Scudo primary classes to capture (for example 1,2,15,16)"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--segments-dir",
        type=Path,
        help="write each selected mapping separately instead of assembling one sparse image",
    )
    args = parser.parse_args()

    pid = args.pid
    if pid is None:
        value = adb(args.adb, args.serial, "shell", "pidof", args.package).strip()
        if not value.isdecimal():
            raise RuntimeError(f"no live PID for {args.package}: {value!r}")
        pid = int(value)
    maps = parse_maps(adb(args.adb, args.serial, "shell", "cat", f"/proc/{pid}/maps"), args.module)
    if args.scudo_classes:
        wanted = {int(value.strip(), 0) for value in args.scudo_classes.split(",") if value.strip()}
        primary = [row for row in maps if row["path"] == "[anon:scudo:primary]"]
        if not primary:
            raise ValueError("--scudo-classes requires [anon:scudo:primary] mappings")
        anchor = min(int(row["start"]) // 0x10000000 for row in primary)
        maps = [
            row
            for row in maps
            if row["path"] != "[anon:scudo:primary]" or int(row["start"]) // 0x10000000 - anchor in wanted
        ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.segments_dir:
        args.segments_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="firstlight-mem-") as temp:
        remote_dir = f"/data/local/tmp/{Path(temp).name}"
        adb(args.adb, args.serial, "shell", "mkdir", "-p", remote_dir)
        try:
            for index, row in enumerate(maps):
                count = int(row["end"]) - int(row["start"])
                remote = f"{remote_dir}/seg-{index}.bin"
                command = (
                    f"dd if=/proc/{pid}/mem of={remote} bs=4096 "
                    f"skip={int(row['start']) // 4096} count={(count + 4095) // 4096} 2>/dev/null"
                )
                # A live allocator can unmap a secondary segment between the
                # maps read and dd. Keep the other segments when that happens.
                capture_result = adb(args.adb, args.serial, "shell", command, check=False)
                if "No such file" in capture_result or "Permission denied" in capture_result:
                    row["capture_error"] = capture_result.strip()
                    continue
                if args.segments_dir:
                    local = args.segments_dir / f"segment-{index}-{int(row['start']):x}.bin"
                else:
                    local = args.output.with_name(f".{args.output.name}.seg-{index}")
                pull = subprocess.run(
                    [args.adb, "-s", args.serial, "pull", remote, str(local)], check=False, capture_output=True
                )
                if pull.returncode:
                    row["capture_error"] = (pull.stdout + pull.stderr).decode("utf-8", errors="replace").strip()
                    continue
                row["captured_file"] = str(local)
        finally:
            adb(args.adb, args.serial, "shell", "rm", "-rf", remote_dir, check=False)

    if not args.segments_dir:
        size = max(int(row["offset"]) + int(row["end"]) - int(row["start"]) for row in maps)
        image = bytearray(size)
        for row in maps:
            if "captured_file" not in row:
                continue
            local = Path(str(row["captured_file"]))
            data = local.read_bytes()
            offset = int(row["offset"])
            image[offset : offset + len(data)] = data[: int(row["end"]) - int(row["start"])]
            local.unlink()
        args.output.write_bytes(image)
    args.output.with_suffix(args.output.suffix + ".maps.json").write_text(
        json.dumps({"pid": pid, "module": args.module, "maps": maps}, indent=2) + "\n", encoding="utf-8"
    )
    result = {"pid": pid, "module": args.module, "segments": len(maps), "output": str(args.output)}
    if not args.segments_dir:
        result["size"] = size
    else:
        result["segments_dir"] = str(args.segments_dir)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
