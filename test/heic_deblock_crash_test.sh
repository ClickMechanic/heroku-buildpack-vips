#!/bin/bash
# Decode HEIC with the libheif and libde265 binaries this buildpack vendors.
#
# A normal HEIC must decode to pixels. A HEIC whose HEVC picture leaves a
# slice header empty on part of the frame must not kill the process. An
# error return from the decoder is acceptable. Dying with a signal is not.
#
# Usage: test/heic_deblock_crash_test.sh

set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
unset LD_PRELOAD

python3 "$ROOT/test/wrap_annexb_heic.py" \
  "$ROOT/test/fixtures/benign_64x64.hevc" 64 64 "$WORK/benign.heic"
python3 "$ROOT/test/wrap_annexb_heic.py" \
  "$ROOT/test/fixtures/null_slice_header.hevc" 512 256 "$WORK/crash.heic"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

for archive in "$ROOT"/build/heroku-*.tar.gz; do
  stack=$(basename "$archive" .tar.gz)
  dest="$WORK/$stack"
  mkdir -p "$dest"
  tar -xzf "$archive" -C "$dest"

  if [ ! -f "$dest/include/libde265/de265-version.h" ] || [ ! -f "$dest/lib/libheif.so" ]; then
    fail "$stack tarball is missing libde265 or libheif"
  fi

  gcc -o "$WORK/decode_heic" "$ROOT/test/decode_heic.c" \
    -I"$dest/include" -L"$dest/lib" -lheif \
    -Wl,-rpath,"$dest/lib" -Wl,-rpath-link,"$dest/lib"

  export LD_LIBRARY_PATH="$dest/lib"
  if ! ldd "$WORK/decode_heic" | grep -q "$dest/lib/libheif.so"; then
    ldd "$WORK/decode_heic" >&2
    fail "$stack test linked a libheif other than the vendored one"
  fi
  if ! LD_LIBRARY_PATH="$dest/lib" ldd "$dest/lib/libheif.so" | grep -q "$dest/lib/libde265.so"; then
    LD_LIBRARY_PATH="$dest/lib" ldd "$dest/lib/libheif.so" >&2
    fail "$stack libheif is not using the vendored libde265"
  fi

  benign_log="$WORK/$stack-benign.log"
  if ! "$WORK/decode_heic" "$WORK/benign.heic" >"$benign_log" 2>&1; then
    cat "$benign_log" >&2
    fail "$stack rejected a normal HEIC before a successful decode"
  fi
  if ! grep -Eq '^decoded [1-9][0-9]* [1-9][0-9]*$' "$benign_log"; then
    cat "$benign_log" >&2
    fail "$stack did not return pixels for a normal HEIC"
  fi

  crash_log="$WORK/$stack-crash.log"
  set +e
  "$WORK/decode_heic" "$WORK/crash.heic" >"$crash_log" 2>&1
  status=$?
  set -e
  if [ "$status" -ge 128 ]; then
    cat "$crash_log" >&2
    fail "$stack died with signal $((status - 128)) while decoding a HEIC whose slice header is empty"
  fi
  if [ "$status" -ne 0 ]; then
    cat "$crash_log" >&2
    fail "$stack rejected the HEIC before deblocking"
  fi
  if ! grep -Eq '^(decoded [0-9]+ [0-9]+|decode error )' "$crash_log"; then
    cat "$crash_log" >&2
    fail "$stack did not report a decode result"
  fi

  echo "PASS: $stack decoded a normal HEIC and survived the empty slice-header HEIC"
done
