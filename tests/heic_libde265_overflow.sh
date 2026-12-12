#!/usr/bin/env bash
# Fails while the vendored libde265 overflows on a crafted HEVC sample fed the
# way libheif pushes NALs for a HEIC/HEIF image. Passes once that decoder
# survives the sample (a normal libde265 error return is fine; a fatal signal
# is not).
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SAMPLE="$ROOT/tests/fixtures/hevc-length-prefixed.hevc"
STACKS=(heroku-16 heroku-18 heroku-20)

failures=0
fail() {
  echo "FAIL: $*" >&2
  failures=$((failures + 1))
}

[ -f "$SAMPLE" ] || fail "missing fixture $SAMPLE"
command -v cc >/dev/null || fail "cc is required"
command -v readelf >/dev/null || fail "readelf is required"

for stack in "${STACKS[@]}"; do
  before=$failures
  work=$(mktemp -d)
  app="$work/app"
  mkdir -p "$app" "$work/cache"
  (
    cd "$work"
    STACK="$stack" bash "$ROOT/bin/compile" "$app" "$work/cache"
  )

  prefix="$app/vendor/vips"
  [ -f "$prefix/lib/libde265.so" ] || fail "$stack did not install libde265"
  [ -f "$app/.profile.d/vips.sh" ] || fail "$stack did not write .profile.d/vips.sh"
  grep -q '/app/vendor/vips/lib' "$app/.profile.d/vips.sh" ||
    fail "$stack runtime profile does not put vendor/vips/lib on the library path"

  readelf -d "$prefix/lib/libheif.so" | grep -q 'libde265.so.0' ||
    fail "$stack libheif is not linked to libde265"
  readelf -d "$prefix/lib/libvips.so" | grep -q 'libheif.so.1' ||
    fail "$stack libvips is not linked to libheif"
  grep -q 'builtin_h265_decoder=yes' "$prefix/lib/pkgconfig/libheif.pc" ||
    fail "$stack libheif was built without the built-in HEVC decoder"

  cc -I"$prefix/include" "$ROOT/tests/heif_nal_decode.c" \
    -L"$prefix/lib" -lde265 -pthread \
    -Wl,-rpath,"$prefix/lib" \
    -o "$work/heif_nal_decode"

  benign="$work/empty-nals.bin"
  dd if=/dev/zero of="$benign" bs=32 count=1 status=none
  "$work/heif_nal_decode" "$benign" >"$work/benign.log" 2>&1 ||
    fail "$stack rejected a buffer of empty NAL units"

  set +e
  "$work/heif_nal_decode" "$SAMPLE" >"$work/crafted.log" 2>&1
  ec=$?
  set -e
  if [ "$ec" -ge 128 ]; then
    echo "---- $stack crafted sample log ----" >&2
    cat "$work/crafted.log" >&2
    fail "$stack libde265 died with status $ec while decoding the crafted HEVC sample"
  fi
  if [ "$failures" -eq "$before" ]; then
    echo "$stack: decoder survived the crafted sample (exit $ec)"
  fi
  rm -rf "$work"
done

if [ "$failures" -ne 0 ]; then
  echo "$failures check(s) failed" >&2
  exit 1
fi

echo "PASS"
