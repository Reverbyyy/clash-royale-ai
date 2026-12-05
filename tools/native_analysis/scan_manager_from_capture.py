#!/usr/bin/env python3
"""Find pointer-shaped manager roots in a captured module image."""

from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", type=Path, required=True)
    ap.add_argument("--maps", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--max-candidates", type=int, default=5000)
    a = ap.parse_args()
    meta = json.loads(a.maps.read_text())
    data = a.image.read_bytes()
    maps = meta["maps"]
    base = min(int(r["start"]) - int(r["offset"]) for r in maps)
    candidates = []
    # Android x86_64 user mappings in MuMu occupy this canonical range. Exact
    # heap-map validation is performed by the live verifier in the next phase.
    ranges = [(0x700000000000, 0x800000000000)]

    def mapped(x):
        return any(s <= x < e for s, e in ranges)

    for off in range(0, len(data) - 8, 8):
        root = struct.unpack_from("<Q", data, off)[0]
        if not mapped(root):
            continue
        # Pointer-shaped roots are retained for live-chain validation. The holder
        # offsets are intentionally not assumed here.
        candidates.append({"module_offset": hex(off), "global": hex(base + off), "root": hex(root)})
        if len(candidates) >= a.max_candidates:
            break
    result = {"image": str(a.image), "base": hex(base), "candidate_count": len(candidates), "candidates": candidates}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"base": hex(base), "candidate_count": len(candidates), "output": str(a.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
