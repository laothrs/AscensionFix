#!/usr/bin/env bash
# try  = working setup (discord_sdk_skip.dll present)
# safe = Extensions can't resolve Discord import (no #132, critical files dialog)
set -euo pipefail

GAME="${GAME:-$HOME/Library/Application Support/CrossOver/Bottles/Ascension launcher/drive_c/Program Files/Ascension Launcher/resources/ascension-live}"
cd "$GAME" || { echo "GAME not found: $GAME" >&2; exit 1; }

case "${1:-}" in
  try)
    if [[ -f discord_sdk_skip.dll.off && ! -f discord_sdk_skip.dll ]]; then
      mv -f discord_sdk_skip.dll.off discord_sdk_skip.dll
    fi
    if [[ ! -f discord_sdk_skip.dll ]]; then
      echo "discord_sdk_skip.dll missing — run: python3 apply_patch.py" >&2
      exit 1
    fi
    echo "try: skip DLL on (expect login without critical files / #132)"
    ;;
  safe)
    if [[ -f discord_sdk_skip.dll ]]; then
      mv -f discord_sdk_skip.dll discord_sdk_skip.dll.off
    fi
    echo "safe: skip DLL off (expect critical files, no #132)"
    ;;
  status)
    if [[ -f discord_sdk_skip.dll ]]; then
      echo "mode: try (skip present, $(wc -c < discord_sdk_skip.dll) bytes)"
    elif [[ -f discord_sdk_skip.dll.off ]]; then
      echo "mode: safe (skip renamed to .off)"
    else
      echo "mode: unknown (no skip dll)"
    fi
    [[ -f Extensions.dll ]] && echo "Extensions.dll: $(wc -c < Extensions.dll) bytes"
    [[ -f discord_game_sdk.dll ]] && echo "discord_game_sdk.dll: $(wc -c < discord_game_sdk.dll) bytes"
    ;;
  *)
    echo "usage: $0 try|safe|status" >&2
    exit 1
    ;;
esac
