#!/usr/bin/env python3
"""Patch Ascension Extensions.dll for CrossOver / Wine (Apple Silicon)."""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import sys
from pathlib import Path

DEFAULT_GAME = Path.home() / (
    "Library/Application Support/CrossOver/Bottles/Ascension launcher/"
    "drive_c/Program Files/Ascension Launcher/resources/ascension-live"
)

REPO = Path(__file__).resolve().parent
STUB = REPO / "discord_stub" / "out" / "discord_game_sdk_x86.dll"

IMPORT_OLD = b"discord_game_sdk.dll"
IMPORT_NEW = b"discord_sdk_skip.dll"
assert len(IMPORT_OLD) == len(IMPORT_NEW)

INIT_OFF = 0x880F8
INIT_OLD = bytes.fromhex("8b7518")
INIT_NEW = bytes.fromhex("33f690")

THREAD_RVAS = [0x917240, 0x2C4050, 0x220960, 0x0B5130]
THREAD_STUB = bytes.fromhex("33c0c20400")  # xor eax,eax ; ret 4

CND_RVA = 0x9C1956
CND_STUB = bytes.fromhex("c39090909090")  # ret ; nops

BEGIN_CALL = bytes.fromhex("ff150c559f10")  # call [0x109f550c]


def rva_to_off(data: bytes, rva: int) -> int:
    e = struct.unpack_from("<I", data, 0x3C)[0]
    opt = e + 24
    opth = struct.unpack_from("<H", data, e + 4 + 16)[0]
    nsec = struct.unpack_from("<H", data, e + 6)[0]
    sec = opt + opth
    for i in range(nsec):
        o = sec + i * 40
        vsize, va, rsize, rp = struct.unpack_from("<IIII", data, o + 8)
        if va <= rva < va + max(vsize, rsize):
            return rp + (rva - va)
    raise ValueError(f"RVA not in any section: {rva:#x}")


def patch_extensions(path: Path, *, force: bool) -> None:
    raw = bytearray(path.read_bytes())

    if IMPORT_OLD in raw:
        raw = bytearray(raw.replace(IMPORT_OLD, IMPORT_NEW))
        print(f"import: {IMPORT_OLD.decode()} -> {IMPORT_NEW.decode()}")
    elif IMPORT_NEW in raw:
        print(f"import: already {IMPORT_NEW.decode()}")
    else:
        sys.exit("discord import string not found — wrong Extensions.dll build?")

    cur_init = bytes(raw[INIT_OFF : INIT_OFF + 3])
    if cur_init == INIT_NEW:
        print(f"init @{INIT_OFF:#x}: already patched")
    elif cur_init == INIT_OLD or force:
        raw[INIT_OFF : INIT_OFF + 3] = INIT_NEW
        print(f"init @{INIT_OFF:#x}: {cur_init.hex()} -> {INIT_NEW.hex()}")
    else:
        sys.exit(
            f"unexpected bytes at init @{INIT_OFF:#x}: {cur_init.hex()} "
            f"(expected {INIT_OLD.hex()}). Pass --force to overwrite."
        )

    for rva in THREAD_RVAS:
        off = rva_to_off(raw, rva)
        old = bytes(raw[off : off + 5])
        raw[off : off + 5] = THREAD_STUB
        print(f"thread {rva:#x}: {old.hex()} -> {THREAD_STUB.hex()}")

    off = rva_to_off(raw, CND_RVA)
    old = bytes(raw[off : off + 6])
    raw[off : off + 6] = CND_STUB
    print(f"cnd   {CND_RVA:#x}: {old.hex()} -> {CND_STUB.hex()}")

    n_begin = sum(
        1
        for i in range(len(raw) - 6)
        if raw[i : i + 6] == BEGIN_CALL
    )
    if n_begin != 4:
        print(
            f"warning: expected 4 beginthreadex calls, found {n_begin} "
            "(build may have changed — do NOT nop call sites)"
        )
    else:
        print("beginthreadex call sites: 4 intact (good)")

    path.write_bytes(raw)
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
        "--force",
        action="store_true",
        help="overwrite init bytes even if they are not the expected original",
    )
    ap.add_argument(
        "--no-stub",
        action="store_true",
        help="only patch Extensions.dll; skip copying discord_sdk_skip.dll",
    )
    args = ap.parse_args()
    game: Path = args.game

    ext = game / "Extensions.dll"
    if not ext.is_file():
        sys.exit(f"missing {ext}")

    bak = game / "Extensions.dll.bak_before_apply_patch"
    if not bak.exists():
        shutil.copy2(ext, bak)
        print(f"backup: {bak.name}")
    else:
        print(f"backup exists: {bak.name}")

    patch_extensions(ext, force=args.force)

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

    print("done. launch Ascension (mode: try — keep discord_sdk_skip.dll in place).")


if __name__ == "__main__":
    main()
