# Ascension on CrossOver (macOS) — ERROR #132 fix

Notes from getting Ascension.gg (3.3.5 client) running under CrossOver / Wine on Apple Silicon without the `#132` crash or the fake "Critical game files are missing" wall.

## What’s going on

Two problems look related but aren’t the same:

1. **ERROR #132 (ACCESS_VIOLATION)**  
   When `Extensions.dll` loads, its worker threads + MSVC CRT (`_Cnd_do_broadcast_at_thread_exit` / `ucrtbase`) blow up under Wine. Stacks always pointed at `Extensions.dll` + `ucrtbase`. Easy to blame Discord; the real pain was those workers.

2. **"Critical game files are missing"**  
   Usually *not* missing MPQs. If `Extensions.dll` fails to load, Ascension’s C APIs never show up (`C_Realm`, etc.), glue dies, and you get that dialog.  
   So: no Extensions → critical files. Extensions + live workers → #132.

Goal: **load Extensions**, but **don’t let those workers do anything**.

## Working layout

Game dir (CrossOver bottle), referred to as `GAME` below:

```text
~/Library/Application Support/CrossOver/Bottles/Ascension launcher/drive_c/Program Files/Ascension Launcher/resources/ascension-live/
```

| File | Role |
|---|---|
| `Extensions.dll` | patched (see below) |
| `discord_sdk_skip.dll` | tiny x86 stub from this repo |
| `discord_game_sdk.dll` | original (~3MB), leave it on disk |
| `Extensions.dll.bak_*` | your backups — keep them |

```bash
# install stub
cp discord_stub/out/discord_game_sdk_x86.dll "$GAME/discord_sdk_skip.dll"

# or build it yourself (needs i686-w64-mingw32-gcc)
./discord_stub/build.sh
```

Toggle:

```bash
./mode.sh try    # working mode (skip DLL present)
./mode.sh safe   # Extensions won’t resolve Discord import → no #132, but critical files
```

Working mode = `try`.

## Patches on `Extensions.dll`

`apply_patch.py` does **not** hardcode file offsets / RVAs anymore. It resolves sites by:

| What | How it’s found |
|---|---|
| Discord import name | string `discord_game_sdk.dll` → `discord_sdk_skip.dll` (same length) |
| Discord init early-out | signature `8B 75 18 85 F6 75 15 8D 46 04` → `33 F6 90 …` |
| Worker thread procs | walk imports for `_beginthreadex`, find `call [IAT]`, recover the `push start` VA, stub that entry with `33 C0 C2 04 00` |
| CRT broadcast trampoline | import `_Cnd_do_broadcast_at_thread_exit`, find `jmp/call [IAT]`, replace with `C3 90…` |

So a rebuild that only slides sections around still works as long as the instruction patterns / import names stay the same. If Ascension rewrites the Discord init block or stops using `_beginthreadex`, the script fails loud instead of silently corrupting random bytes.

```bash
python3 apply_patch.py --dry-run   # scan only
python3 apply_patch.py             # backup + patch + install stub
```

### Do **not** touch `_beginthreadex` call sites

`_beginthreadex` is cdecl. After each `call` there’s already `add esp, 0x18` (one site uses `0x1C`). Nop’ing the call *and* adding another stack cleanup smashes the stack → Extensions fails to finish loading → garbage EIP like `0x79A477F0`.

Stub the **thread bodies**, leave the **calls** alone.

## Apply with the script

With the game closed:

```bash
export GAME="$HOME/Library/Application Support/CrossOver/Bottles/Ascension launcher/drive_c/Program Files/Ascension Launcher/resources/ascension-live"

python3 apply_patch.py
./mode.sh try
```

Then launch `Ascension.exe` via CrossOver / the Ascension launcher.

Optional WTF (harmless, not sufficient alone):

```text
SET DiscordFeaturesEnabled "0"
SET DiscordFeaturesOverlayEnabled "0"
```

## On-disk vs in-memory (honest limits)

This repo still **patches `Extensions.dll` on disk** and drops a tiny `discord_sdk_skip.dll`. That is the thing that actually ships and works under CrossOver today.

It is also the weak spot if Ascension ever adds real client integrity:

- file size / hash of `Extensions.dll` changes
- a loader stub is an obvious extra module

The “proper” endgame is **in-memory** work: leave the files on disk alone, inject (or load via their existing `dlls.txt` / `libDllLdr` path) a helper that signature-scans the mapped `Extensions.dll` and patches/hooks the same sites in RAM (MinHook/Detours-style). That removes the fake Discord DLL requirement too — you’d hook `DiscordCreate` / the workers at runtime instead.

Not implemented here yet. Signatures in `apply_patch.py` are the reusable part of that path; the injector would use the same finders against process memory.

## When it breaks again

| Symptom | Likely cause | Fix |
|---|---|---|
| #132, EIP `79A4…`, Extensions not loaded | call sites / stack smashed | restore backup; don’t touch calls |
| #132, ucrtbase + Extensions workers | stubs missing / launcher overwrote DLL | re-run `apply_patch.py` |
| Critical files, no crash | `discord_sdk_skip.dll` missing | `./mode.sh try` |
| Everything reset after update | new `Extensions.dll` | `python3 apply_patch.py` again (signatures) |
| `patch failed: … signature not found` | code gen changed | update the signature / import name in `apply_patch.py` |

Crash logs:

```text
GAME/Errors/YYYY-MM-DD HH.MM.SS Crash.txt
```

Even when the dialog is thin, the file is usually there.

## Why this combo

```text
discord_game_sdk.dll     (original, on disk)
        ↑ leave it there

Extensions.dll  --import-->  discord_sdk_skip.dll (stub)
        |
        +-- Discord init skipped
        +-- worker procs return immediately
        +-- Cnd trampoline = ret
        +-- beginthreadex CALLs untouched
```

- No stub / unresolved import → Extensions doesn’t load → critical files  
- Full Extensions + live workers → #132 under Wine  
- Middle path above is the one that works

## Repo layout

```text
README.md
apply_patch.py
mode.sh
discord_stub/
  discord_game_sdk_min.c
  discord_game_sdk.def
  build.sh
  out/discord_game_sdk_x86.dll
```

If your bottle path differs, only `GAME` changes. After a client update, re-run the script; if signatures miss, the import/code shape changed and the finders need a refresh — not a new table of magic offsets.
