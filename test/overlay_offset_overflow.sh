#!/usr/bin/env bash
# Decode a HEIC overlay whose child image has an alpha plane and a negative
# horizontal offset, using each libheif that bin/compile vendors.
#
# libvips loads that file by calling heif_decode_image() on the primary item
# (see vips_foreign_load_heif_generate). This driver makes the same call.
#
# A fixed library may return an image or refuse the file. It must not abort
# or fault. A normal HEIC with an alpha plane must still decode.
#
# Usage, from the repository root:
#   bash test/overlay_offset_overflow.sh

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
BENIGN="$ROOT/test/fixtures/benign_alpha.heic"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

python3 "$ROOT/test/build_negative_overlay.py" "$BENIGN" "$WORK/overlay.heic"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# $1 decoder  $2 file  $3 chroma  $4 must|allow
expect_decode() {
  local decoder=$1 file=$2 chroma=$3 mode=$4
  set +e
  "$decoder" "$file" "$chroma" >"$WORK/out" 2>"$WORK/err"
  local status=$?
  set -e
  if [ "$status" -ge 128 ]; then
    echo "decoder output:" >&2
    cat "$WORK/err" >&2 || true
    fail "$file ($chroma) killed the decoder (exit $status)"
  fi
  if grep -E -q 'heap-buffer-overflow|AddressSanitizer|free\(\): invalid' "$WORK/err"; then
    cat "$WORK/err" >&2
    fail "$file ($chroma) corrupted the heap"
  fi
  if [ "$mode" = "must" ] && [ "$status" -ne 0 ]; then
    cat "$WORK/err" >&2
    fail "$file ($chroma) did not decode (exit $status)"
  fi
  if [ "$status" -gt 1 ]; then
    cat "$WORK/err" >&2
    fail "$file ($chroma) failed before decode (exit $status)"
  fi
}

shopt -s nullglob
tarballs=("$ROOT"/build/heroku-*.tar.gz)
if [ "${#tarballs[@]}" -eq 0 ]; then
  fail "no vendored archives under build/"
fi

for tarball in "${tarballs[@]}"; do
  name=$(basename "$tarball" .tar.gz)
  extract="$WORK/$name"
  mkdir -p "$extract"
  tar -xzf "$tarball" -C "$extract"
  if [ ! -e "$extract/lib/libheif.so" ]; then
    fail "$name does not contain libheif"
  fi
  decoder="$WORK/decode-$name"
  gcc -O1 -g -o "$decoder" "$ROOT/test/decode_heif.c" \
    -I"$extract/include" -L"$extract/lib" -lheif \
    -Wl,-rpath,"$extract/lib"
  echo "== $name =="
  expect_decode "$decoder" "$BENIGN" rgb must
  expect_decode "$decoder" "$BENIGN" rgba must
  expect_decode "$decoder" "$WORK/overlay.heic" rgb allow
  expect_decode "$decoder" "$WORK/overlay.heic" rgba allow
done

echo "overlay offset decode stayed inside the heap"
