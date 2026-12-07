#!/usr/bin/env bash
# Build the Media Foundation capture shim (run inside the pinned build container).
# Output: <dir>/mf.dll, a stand-in for Wine's mf.dll that implements the two
# device-source calls and passes every other export through to the real one.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/build/AppDir/usr/lib/revoscan-mf-shim}"
WINE_MF="${WINE_MF_DLL:-/opt/wine-staging/lib/wine/x86_64-windows/mf.dll}"
CC="${MINGW_CC:-x86_64-w64-mingw32-gcc}"
OBJDUMP="${MINGW_OBJDUMP:-x86_64-w64-mingw32-objdump}"
if [[ ! -f "$WINE_MF" ]]; then
    printf 'Wine mf.dll not found at %s.\n' "$WINE_MF" >&2
    exit 2
fi
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

"$OBJDUMP" -p "$WINE_MF" > "$WORK/exports.txt"
python3 "$ROOT/scripts/mf_shim_exports.py" "$WORK/exports.txt" "$WORK/mf.def" "$WORK/mf_forward.c"

"$CC" -shared -O2 -Wall -Wextra -Werror -static-libgcc \
    -I"$ROOT/src/mf_shim" \
    "$ROOT/src/mf_shim/mf_shim.c" "$WORK/mf_forward.c" "$WORK/mf.def" \
    -o "$OUT/mf.dll" \
    -lmfplat -lmfuuid -lsetupapi -lole32 -lws2_32 -luuid
printf 'Built Media Foundation shim: %s\n' "$OUT/mf.dll"
