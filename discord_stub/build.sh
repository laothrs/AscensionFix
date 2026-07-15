#!/usr/bin/env bash
# Freestanding x86 Discord stub used as discord_sdk_skip.dll
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p out

command -v i686-w64-mingw32-gcc >/dev/null || {
  echo "need i686-w64-mingw32-gcc (brew install mingw-w64)" >&2
  exit 1
}

i686-w64-mingw32-gcc -shared -O2 -nostdlib -ffreestanding \
  -Wl,--entry,_DllMain@12 \
  -Wl,--enable-stdcall-fix \
  discord_game_sdk_min.c discord_game_sdk.def \
  -lkernel32 \
  -o out/discord_game_sdk_x86.dll

ls -la out/discord_game_sdk_x86.dll
echo "copy to GAME as: discord_sdk_skip.dll"
