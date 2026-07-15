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

32-bit PE, preferred base `0x10000000`. Offsets are for **this** Ascension build — a launcher update can move them.

### 1) Rename the Discord import

```text
discord_game_sdk.dll  →  discord_sdk_skip.dll
```

Same length (`sdk` ↔ `skip`). Extensions loads our stub instead of the real SDK. Keep the real `discord_game_sdk.dll` in the folder anyway.

### 2) Bail out of Discord init early

File offset `0x880F8`:

```text
was:  8B 75 18      mov esi, [ebp+0x18]
now:  33 F6 90      xor esi, esi ; nop
```

Never walks into `DiscordCreate`. CVars (`DiscordFeaturesEnabled "0"`) were not enough.

### 3) Kill the four `_beginthreadex` workers

At each thread-proc RVA, patch the entry to:

```text
33 C0 C2 04 00      xor eax, eax ; ret 4
```

| RVA |
|---|
| `0x917240` |
| `0x2C4050` |
| `0x220960` |
| `0x0B5130` |

Threads still get created; they return immediately. No work, no CRT death spiral.

### 4) Neutralize the CRT thread-exit trampoline

RVA `0x9C1956` was a jmp to `_Cnd_do_broadcast_at_thread_exit`. Replace with:

```text
C3 90 90 90 90 90    ret ; nops
```

### 5) Do **not** touch `_beginthreadex` call sites

`_beginthreadex` is cdecl. After each `call` there’s already `add esp, 0x18` (one site uses `0x1C`). If you nop the call *and* add another stack cleanup, you smash the stack → Extensions fails to finish loading → garbage EIP like `0x79A477F0`.

**Leave the call sites alone.** Patch only the thread-proc bodies + the trampoline above.

## Apply with the script

With the game closed:

```bash
export GAME="$HOME/Library/Application Support/CrossOver/Bottles/Ascension launcher/drive_c/Program Files/Ascension Launcher/resources/ascension-live"

# backup + patch Extensions, install stub, restore original discord DLL on disk
python3 apply_patch.py

./mode.sh try
```

Then launch `Ascension.exe` via CrossOver / the Ascension launcher.

Optional WTF (harmless, not sufficient alone):

```text
SET DiscordFeaturesEnabled "0"
SET DiscordFeaturesOverlayEnabled "0"
```

## Manual checklist (hex)

1. String `discord_game_sdk.dll` → `discord_sdk_skip.dll`
2. Offset `0x880F8`: `33 F6 90`
3. RVAs `917240`, `2C4050`, `220960`, `B5130`: `33 C0 C2 04 00`
4. RVA `9C1956`: `C3 90 90 90 90 90`
5. Confirm four `FF 15 0C 55 9F 10` (`call [_beginthreadex]`) still present — not nop’d

Map RVA → file offset via the PE section table (`.text`). Wrong offset = instant #132.

## When it breaks again

| Symptom | Likely cause | Fix |
|---|---|---|
| #132, EIP `79A4…`, Extensions not loaded | call sites / stack smashed | restore backup; don’t touch calls |
| #132, ucrtbase + Extensions workers | stubs missing / launcher overwrote DLL | re-run `apply_patch.py` |
| Critical files, no crash | `discord_sdk_skip.dll` missing | `./mode.sh try` |
| Everything reset after update | new `Extensions.dll` | backup again, patch again |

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

If your bottle path differs, only `GAME` changes. After a client update, addresses move — same idea: find the import string, Discord init, `_beginthreadex` procs, re-apply.
