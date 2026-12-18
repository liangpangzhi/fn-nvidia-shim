#!/bin/bash
# Compile the LD_PRELOAD shim (fnnv_shim.c) into fnnv_shim.so.
#
# Target: x86_64 Linux with glibc (fnOS / Debian). The shim only uses libc + libdl,
# so any x86_64 Linux toolchain works; building inside Docker on a non-Linux host
# is supported too:
#
#   ./tools/build_shim.sh                      # native gcc -> fpk/app/bin/fnnv_shim.so
#   USE_DOCKER=1 ./tools/build_shim.sh         # debian:bookworm-slim container
#   OUT=/tmp/fnnv_shim.so ./tools/build_shim.sh
#
# On a fnOS NAS the mediasrv runtime is 64-bit Debian, so the container build
# matches the ABI exactly without needing a local compiler.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/fnnv_shim.c"
OUT="${OUT:-$ROOT/fpk/app/bin/fnnv_shim.so}"
CFLAGS="${CFLAGS:--O2 -fPIC -shared}"

mkdir -p "$(dirname "$OUT")"

if [ "${USE_DOCKER:-0}" = "1" ] || ! command -v gcc >/dev/null 2>&1; then
    if ! command -v docker >/dev/null 2>&1; then
        echo "gcc not found and docker unavailable; install build-essential (gcc, libc6-dev) first" >&2
        exit 1
    fi
    echo "[build_shim] compiling in debian:bookworm-slim -> $OUT"
    docker run --rm -v "$ROOT:/w" -w /w debian:bookworm-slim sh -c \
        "apt-get update -qq && apt-get install -y -qq gcc libc6-dev >/dev/null && \
         gcc $CFLAGS -o '$(basename "$OUT")' fnnv_shim.c -ldl"
    if [ "$(dirname "$OUT")" != "$ROOT" ]; then
        mv -f "$ROOT/$(basename "$OUT")" "$OUT"
    fi
else
    echo "[build_shim] compiling with $(gcc --version | head -1) -> $OUT"
    gcc $CFLAGS -o "$OUT" "$SRC" -ldl
fi

chmod 755 "$OUT"
ls -la "$OUT"
md5sum "$OUT"
