#!/usr/bin/env python3
"""
Patch Ascension Extensions.dll for CrossOver / Wine (Apple Silicon).

Sites are found by PE import walking + byte signatures (with wildcards for
absolute addresses), not hardcoded file offsets / RVAs. Re-running on an
already-patched DLL is safe (idempotent).
"""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

DEFAULT_GAME = Path.home() / (
    "Library/Application Support/CrossOver/Bottles/Ascension launcher/"
    "drive_c/Program Files/Ascension Launcher/resources/ascension-live"
)

REPO = Path(__file__).resolve().parent
STUB = REPO / "discord_stub" / "out" / "discord_game_sdk_x86.dll"

IMPORT_OLD = b"discord_game_sdk.dll"
IMPORT_NEW = b"discord_sdk_skip.dll"
assert len(IMPORT_OLD) == len(IMPORT_NEW)

# Discord init: mov esi,[ebp+18] ; test esi,esi ; jnz +0x15 ; lea eax,[esi+4]
INIT_SIG = bytes.fromhex("8b751885f675158d4604")
INIT_SIG_PATCHED = bytes.fromhex("33f69085f675158d4604")
INIT_PATCH = bytes.fromhex("33f690")  # xor esi,esi ; nop

# Thread proc body replacements
THREAD_STUB = bytes.fromhex("33c0c20400")  # xor eax,eax ; ret 4
CND_STUB = bytes.fromhex("c39090909090")  # ret ; nops


@dataclass
class PeInfo:
    data: bytearray
    image_base: int
    sections: list[tuple[int, int, int, int]]  # va, vsize, raw_ptr, raw_size

    @classmethod
    def parse(cls, data: bytearray) -> "PeInfo":
        e = struct.unpack_from("<I", data, 0x3C)[0]
        if data[e : e + 4] != b"PE\0\0":
            raise ValueError("not a PE")
        opt = e + 24
        magic = struct.unpack_from("<H", data, opt)[0]
        if magic != 0x10B:
            raise ValueError("need PE32")
        image_base = struct.unpack_from("<I", data, opt + 28)[0]
        opth = struct.unpack_from("<H", data, e + 4 + 16)[0]
        nsec = struct.unpack_from("<H", data, e + 6)[0]
        sec = opt + opth
        sections = []
        for i in range(nsec):
            o = sec + i * 40
            vsize, va, rsize, rp = struct.unpack_from("<IIII", data, o + 8)
            sections.append((va, vsize, rp, rsize))
        return cls(data, image_base, sections)

    def rva_to_off(self, rva: int) -> int:
        for va, vsize, rp, rsize in self.sections:
            if va <= rva < va + max(vsize, rsize):
                return rp + (rva - va)
        raise ValueError(f"RVA not mapped: {rva:#x}")

    def va_to_off(self, va: int) -> int:
        return self.rva_to_off(va - self.image_base)

    def off_to_rva(self, off: int) -> Optional[int]:
        for va, vsize, rp, rsize in self.sections:
            if rp <= off < rp + rsize:
                return va + (off - rp)
        return None

    def is_code_va(self, va: int) -> bool:
        try:
            rva = va - self.image_base
        except Exception:
            return False
        if rva < 0:
            return False
        for sec_va, vsize, rp, rsize in self.sections:
            if sec_va <= rva < sec_va + max(vsize, rsize):
                # executable bit in Characteristics
                return True
        return False


def find_import_iat_rva(pe: PeInfo, dll_substr: bytes, func_name: bytes) -> int:
    """Return IAT slot RVA for an imported function (by name)."""
    e = struct.unpack_from("<I", pe.data, 0x3C)[0]
    opt = e + 24
    # DataDirectory[1] = import
    imp_rva = struct.unpack_from("<I", pe.data, opt + 96 + 8)[0]
    if not imp_rva:
        raise ValueError("no import directory")
    off = pe.rva_to_off(imp_rva)
    while True:
        ilt, _ts, _fwd, name_rva, iat = struct.unpack_from("<IIIII", pe.data, off)
        if name_rva == 0:
            break
        dll = pe.data[pe.rva_to_off(name_rva) :].split(b"\0")[0].lower()
        if dll_substr.lower() in dll:
            iat_off = pe.rva_to_off(iat)
            idx = 0
            while True:
                thunk = struct.unpack_from("<I", pe.data, iat_off + idx * 4)[0]
                if thunk == 0:
                    break
                if not (thunk & 0x80000000):
                    nm = pe.data[pe.rva_to_off(thunk) + 2 :].split(b"\0")[0]
                    if nm == func_name:
                        return iat + idx * 4
                idx += 1
        off += 20
    raise ValueError(f"import not found: {dll_substr!r}!{func_name!r}")


def find_all(data: bytes, needle: bytes) -> list[int]:
    out: list[int] = []
    start = 0
    while True:
        i = data.find(needle, start)
        if i < 0:
            return out
        out.append(i)
        start = i + 1


def find_calls_to_iat(pe: PeInfo, iat_rva: int) -> list[int]:
    """File offsets of `call [imm32]` / `jmp [imm32]` targeting preferred-base IAT VA."""
    target = struct.pack("<I", pe.image_base + iat_rva)
    hits = []
    data = pe.data
    for i in range(len(data) - 6):
        if data[i] == 0xFF and data[i + 1] in (0x15, 0x25) and data[i + 2 : i + 6] == target:
            hits.append(i)
    return hits


def thread_procs_from_beginthreadex(pe: PeInfo) -> list[int]:
    """
    Locate _beginthreadex call sites, recover the start-address push, return
    file offsets of those thread procedures.
    """
    iat = find_import_iat_rva(pe, b"api-ms-win-crt-runtime", b"_beginthreadex")
    calls = find_calls_to_iat(pe, iat)
    # also try ucrt / msvcr names if CRT import module string differs
    if not calls:
        raise ValueError("no call/jmp sites to _beginthreadex IAT")

    procs: list[int] = []
    for call_off in calls:
        # look back ~32 bytes for `push imm32` of a VA inside this image
        window = pe.data[max(0, call_off - 32) : call_off]
        found = None
        for j in range(len(window) - 5):
            if window[j] != 0x68:  # push imm32
                continue
            imm = struct.unpack_from("<I", window, j + 1)[0]
            if pe.image_base <= imm < pe.image_base + 0x2000000:
                try:
                    off = pe.va_to_off(imm)
                except ValueError:
                    continue
                # prefer pushes that look like function entries
                head = bytes(pe.data[off : off + 5])
                if head in (
                    THREAD_STUB,
                    bytes.fromhex("558bec6aff"),
                    bytes.fromhex("83ec085657"),
                ) or head.startswith(b"\x55\x8b\xec") or head.startswith(b"\x83\xec"):
                    found = off
        if found is None:
            print(f"warning: no thread proc push before beginthreadex @{call_off:#x}")
            continue
        procs.append(found)

    # unique, stable order
    return sorted(set(procs))


def patch_at(pe: PeInfo, off: int, new: bytes, label: str) -> None:
    old = bytes(pe.data[off : off + len(new)])
    if old == new:
        print(f"{label} @{off:#x}: already patched")
        return
    pe.data[off : off + len(new)] = new
    print(f"{label} @{off:#x}: {old.hex()} -> {new.hex()}")


def patch_discord_init(pe: PeInfo) -> None:
    hits = find_all(pe.data, INIT_SIG)
    if not hits:
        hits = find_all(pe.data, INIT_SIG_PATCHED)
        if len(hits) == 1:
            print(f"discord init @{hits[0]:#x}: already patched")
            return
        raise ValueError(
            "discord init signature not found "
            "(Extensions.dll build may have changed — update INIT_SIG)"
        )
    if len(hits) != 1:
        raise ValueError(f"discord init signature not unique ({len(hits)} hits)")
    patch_at(pe, hits[0], INIT_PATCH, "discord init")


def patch_workers(pe: PeInfo) -> None:
    procs = thread_procs_from_beginthreadex(pe)
    if len(procs) < 1:
        raise ValueError("no worker thread procs discovered via _beginthreadex")
    print(f"discovered {len(procs)} _beginthreadex start routines")
    for off in procs:
        # Only stub if it still looks like a real prologue or our stub
        head = bytes(pe.data[off : off + 5])
        if head == THREAD_STUB:
            print(f"worker @{off:#x}: already stubbed")
            continue
        if not (
            head.startswith(b"\x55\x8b\xec")
            or head.startswith(b"\x83\xec")
            or head[:2] == b"\x33\xc0"
        ):
            print(f"warning: skip @{off:#x}, unexpected head {head.hex()}")
            continue
        patch_at(pe, off, THREAD_STUB, "worker")


def patch_cnd_broadcast(pe: PeInfo) -> None:
    iat = find_import_iat_rva(pe, b"msvcp", b"_Cnd_do_broadcast_at_thread_exit")
    sites = find_calls_to_iat(pe, iat)
    # Prefer jmp [iat] trampoline (FF 25); fall back to call [iat] (FF 15).
    jmps = [o for o in sites if pe.data[o + 1] == 0x25] or sites
    if not jmps:
        # Already patched: the FF25/FF15 to this IAT is gone. Treat as OK.
        print("cnd trampoline: no IAT refs left (already patched or inlined)")
        return
    for off in jmps:
        patch_at(pe, off, CND_STUB, "cnd trampoline")


def patch_import_name(pe: PeInfo) -> None:
    if IMPORT_OLD in pe.data:
        pe.data[:] = pe.data.replace(IMPORT_OLD, IMPORT_NEW)
        print(f"import: {IMPORT_OLD.decode()} -> {IMPORT_NEW.decode()}")
    elif IMPORT_NEW in pe.data:
        print(f"import: already {IMPORT_NEW.decode()}")
    else:
        raise ValueError("discord import DLL name string not found")


def verify_beginthreadex_calls_intact(pe: PeInfo) -> None:
    """Ensure we did not nop call sites (that stack-smashes DllMain)."""
    iat = find_import_iat_rva(pe, b"api-ms-win-crt-runtime", b"_beginthreadex")
    calls = [o for o in find_calls_to_iat(pe, iat) if pe.data[o + 1] == 0x15]
    print(f"_beginthreadex call sites intact: {len(calls)}")
    if len(calls) == 0:
        print(
            "warning: zero call [_beginthreadex] sites — someone may have nop'd them "
            "(that causes the empty-EIP #132). Restore a clean Extensions.dll."
        )


def patch_extensions(path: Path) -> None:
    pe = PeInfo.parse(bytearray(path.read_bytes()))
    patch_import_name(pe)
    patch_discord_init(pe)
    patch_workers(pe)
    patch_cnd_broadcast(pe)
    verify_beginthreadex_calls_intact(pe)
    path.write_bytes(pe.data)
    print(f"wrote {path}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--game",
        type=Path,
        default=Path(os.environ["GAME"]) if os.environ.get("GAME") else DEFAULT_GAME,
        help="ascension-live directory (or set GAME=)",
    )
    ap.add_argument(
        "--no-stub",
        action="store_true",
        help="only patch Extensions.dll; skip copying discord_sdk_skip.dll",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="scan and print what would be patched; do not write",
    )
    args = ap.parse_args()
    game: Path = args.game

    ext = game / "Extensions.dll"
    if not ext.is_file():
        sys.exit(f"missing {ext}")

    if args.dry_run:
        pe = PeInfo.parse(bytearray(ext.read_bytes()))
        print("image_base", hex(pe.image_base))
        print("init hits", len(find_all(pe.data, INIT_SIG)) or len(find_all(pe.data, INIT_SIG_PATCHED)))
        try:
            procs = thread_procs_from_beginthreadex(pe)
            print("workers", [hex(o) for o in procs])
        except ValueError as e:
            print("workers:", e)
        try:
            iat = find_import_iat_rva(pe, b"msvcp", b"_Cnd_do_broadcast_at_thread_exit")
            print("cnd iat", hex(iat), "sites", [hex(x) for x in find_calls_to_iat(pe, iat)])
        except ValueError as e:
            print("cnd:", e)
        return

    bak = game / "Extensions.dll.bak_before_apply_patch"
    if not bak.exists():
        shutil.copy2(ext, bak)
        print(f"backup: {bak.name}")
    else:
        print(f"backup exists: {bak.name}")

    try:
        patch_extensions(ext)
    except ValueError as e:
        sys.exit(f"patch failed: {e}")

    if not args.no_stub:
        if not STUB.is_file():
            sys.exit(f"missing stub {STUB} — run discord_stub/build.sh")
        dest = game / "discord_sdk_skip.dll"
        shutil.copy2(STUB, dest)
        print(f"stub -> {dest} ({dest.stat().st_size} bytes)")

    orig = game / "discord_game_sdk.dll.bak.dll"
    live = game / "discord_game_sdk.dll"
    if orig.is_file():
        shutil.copy2(orig, live)
        print(f"restored original discord_game_sdk.dll from {orig.name}")
    elif live.is_file():
        print(f"discord_game_sdk.dll present ({live.stat().st_size} bytes)")
    else:
        print("warning: no discord_game_sdk.dll on disk")

    print("done. keep discord_sdk_skip.dll in place (./mode.sh try).")


if __name__ == "__main__":
    main()
