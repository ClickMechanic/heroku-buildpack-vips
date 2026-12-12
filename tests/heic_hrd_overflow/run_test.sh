#!/usr/bin/env bash
# Decode a HEIC whose HEVC sequence header sets cpb_cnt_minus1 far above the
# 32-entry HRD tables, using the libheif and libde265 archives this buildpack
# installs (bin/compile vendors build/${STACK}.tar.gz).
#
# Fails while that decoder writes past the sequence-parameter object and
# crashes. Passes when the same file is decoded without the process dying.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${TMPDIR:-/tmp}/heic-hrd-overflow-test"
mkdir -p "$WORK"

STDLIBXX="$(gcc -print-file-name=libstdc++.so)"

python3 "$HERE/make_heic.py" 1 "$WORK/in-range.heic"
python3 "$HERE/make_heic.py" 120000 "$WORK/oversize.heic"

decode_one() {
  local stack="$1"
  local tree="$WORK/$stack"
  rm -rf "$tree"
  mkdir -p "$tree"
  tar -xzf "$ROOT/build/${stack}.tar.gz" -C "$tree"

  gcc -std=c11 -O1 -g -I"$tree/include" -o "$WORK/decode_heic" \
    "$HERE/decode_heic.c" \
    -L"$tree/lib" -Wl,-rpath,"$tree/lib" -lheif -lde265 "$STDLIBXX" -pthread -lm

  echo "=== ${stack}: HRD count inside the rate tables ==="
  LD_LIBRARY_PATH="$tree/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
    "$WORK/decode_heic" "$WORK/in-range.heic"

  echo "=== ${stack}: HRD count past the rate tables ==="
  LD_LIBRARY_PATH="$tree/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
    "$WORK/decode_heic" "$WORK/oversize.heic"
}

for stack in heroku-16 heroku-18 heroku-20; do
  decode_one "$stack"
done

echo "HEIC HRD count did not crash the vendored decoder"
