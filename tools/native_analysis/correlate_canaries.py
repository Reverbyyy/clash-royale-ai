#!/usr/bin/env python3
"""Correlate a controlled before/after heap change.

This intentionally reports candidates only. Absolute addresses are ASLR
dependent; promote a candidate to a profile only after it survives repeated
canaries and a process restart.
"""

from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path


def load_segments(root: Path) -> dict[int, bytes]:
    result: dict[int, bytes] = {}
    for path in root.glob("segment-*.bin"):
        try:
            start = int(path.stem.rsplit("-", 1)[1], 16)
        except (IndexError, ValueError):
            continue
        result[start] = path.read_bytes()
    if not result:
        raise SystemExit(f"no segment-*.bin files found in {root}")
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", type=Path, required=True)
    ap.add_argument("--after", type=Path, required=True)
    ap.add_argument("--old", type=int, required=True)
    ap.add_argument("--new", type=int, required=True)
    ap.add_argument("--width", type=int, choices=(4, 8), default=4)
    ap.add_argument("--max-candidates", type=int, default=200)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()

    before = load_segments(args.before)
    after = load_segments(args.after)
    pack = "<i" if args.width == 4 else "<q"
    needle = struct.pack(pack, args.old)
    candidates: list[dict[str, int | str]] = []
    changed_regions = 0
    for start in sorted(before.keys() & after.keys()):
        left, right = before[start], after[start]
        limit = min(len(left), len(right))
        changed = sum(a != b for a, b in zip(left[:limit], right[:limit]))
        if not changed:
            continue
        changed_regions += 1
        pos = left.find(needle)
        while pos >= 0 and len(candidates) < args.max_candidates:
            if pos + args.width <= limit:
                raw = right[pos : pos + args.width]
                value = struct.unpack(pack, raw)[0]
                if value == args.new:
                    candidates.append(
                        {
                            "address": f"0x{start + pos:x}",
                            "before": args.old,
                            "after": args.new,
                            "changed_bytes_in_segment": changed,
                        }
                    )
            pos = left.find(needle, pos + 1)

    report = {
        "before": str(args.before),
        "after": str(args.after),
        "expected": {"old": args.old, "new": args.new, "width": args.width},
        "shared_segments": len(before.keys() & after.keys()),
        "changed_segments": changed_regions,
        "candidate_count": len(candidates),
        "candidates": candidates,
        "warning": "Candidates require repeated canaries and restart validation; absolute addresses are not offsets.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "shared_segments": report["shared_segments"],
                "changed_segments": report["changed_segments"],
                "candidate_count": report["candidate_count"],
                "output": str(args.output),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
