#!/usr/bin/env python3
"""Find simple ARM64 ADRP/ADD references to literal strings."""

from __future__ import annotations

import argparse
from pathlib import Path

import lief
from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs


def fileoff_to_va(binary, off: int):
    for segment in binary.segments:
        if segment.file_offset <= off < segment.file_offset + segment.physical_size:
            return segment.virtual_address + off - segment.file_offset
    return None


def imm(op: str):
    for token in op.replace("[", " ").replace("]", " ").split(","):
        token = token.strip()
        if token.startswith("#"):
            token = token[1:]
            try:
                return int(token, 0)
            except ValueError:
                return None
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("elf", type=Path)
    ap.add_argument("patterns", nargs="+")
    ap.add_argument("--window", type=int, default=8)
    args = ap.parse_args()
    data = args.elf.read_bytes()
    binary = lief.parse(str(args.elf))
    targets = {}
    for pattern in args.patterns:
        start = 0
        found = []
        raw = pattern.encode()
        while True:
            off = data.find(raw, start)
            if off < 0:
                break
            va = fileoff_to_va(binary, off)
            if va is not None:
                found.append((off, va))
                targets.setdefault(va & ~0xFFF, []).append((pattern, off, va))
            start = off + 1
        print(f"\npattern {pattern!r}: {len(found)} literal matches")
        for off, va in found[:20]:
            print(f"  fileoff=0x{off:x} va=0x{va:x} page=0x{va & ~0xFFF:x} low=0x{va & 0xFFF:x}")
    if not targets:
        return 0
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = False
    for segment in binary.segments:
        if "X" not in str(segment.flags) or segment.physical_size == 0:
            continue
        begin = segment.file_offset
        end = begin + segment.physical_size
        chunk_size = 0x100000
        for chunk_start in range(begin, end, chunk_size):
            chunk_end = min(end, chunk_start + chunk_size)
            code = data[chunk_start:chunk_end]
            base_va = segment.virtual_address + chunk_start - begin
            insns = list(md.disasm_lite(code, base_va))
            for index, (address, size, mnemonic, op_str) in enumerate(insns):
                if mnemonic != "adrp":
                    continue
                page = imm(op_str)
                if page not in targets:
                    continue
                reg = op_str.split(",", 1)[0].strip()
                for _, _, next_mnemonic, next_op in insns[index + 1 : index + 1 + args.window]:
                    if next_mnemonic == "add" and next_op.replace(" ", "").startswith(f"{reg},{reg},#"):
                        low = imm(next_op)
                        for pattern, off, va in targets[page]:
                            if low == (va & 0xFFF):
                                print(
                                    f"  xref {pattern!r}: adrp=0x{address:x} add_target=0x{address:x} page=0x{page:x} string_va=0x{va:x}"
                                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
