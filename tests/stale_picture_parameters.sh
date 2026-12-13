#!/usr/bin/env bash
# Decode a HEVC stream that replaces a sequence parameter set and keeps the
# previous picture parameters. libheif forwards those NAL units to libde265
# when an application loads a HEIC through the libvips this buildpack installs.
#
# The decoder under test is the libde265 version named in container/Dockerfile
# and the version embedded in each published stack tarball. Both are built with
# AddressSanitizer. A vulnerable decoder aborts on the stale-parameter stream.
# A fixed decoder returns after producing the picture that preceded the
# replacement sequence header.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"

DOCKERFILE="$ROOT/container/Dockerfile"
BENIGN="$ROOT/tests/fixtures/benign_32.hevc"
STALE="$ROOT/tests/fixtures/stale_sps.hevc"
CACHE="${TMPDIR:-/tmp}/heroku-buildpack-vips-de265-tests"

dockerfile_version() {
  awk -F= '/^ARG DE265_VERSION=/{print $2; exit}' "$DOCKERFILE"
}

dockerfile_url() {
  awk -F= '/^ARG DE265_URL=/{print $2; exit}' "$DOCKERFILE"
}

tarball_version() {
  local stack="$1"
  tar -xOf "build/heroku-${stack}.tar.gz" include/libde265/de265-version.h \
    | sed -n 's/.*LIBDE265_VERSION "\([^"]*\)".*/\1/p'
}

build_decoder() {
  local version="$1"
  local prefix="$CACHE/$version"
  local lib="$prefix/libde265/.libs/libde265.so"
  local harness="$prefix/decode_hevc"

  if [[ -x "$harness" && -e "$lib" ]]; then
    printf '%s\n' "$harness"
    return
  fi

  local base_url
  base_url=$(dockerfile_url)
  local tarball="$CACHE/libde265-${version}.tar.gz"
  mkdir -p "$CACHE"
  if [[ ! -f "$tarball" ]]; then
    curl -fsSL -o "$tarball" "${base_url}/v${version}/libde265-${version}.tar.gz"
  fi

  rm -rf "$prefix"
  mkdir -p "$prefix"
  tar -xzf "$tarball" -C "$prefix" --strip-components=1

  local sanitizer="-fsanitize=address -fno-omit-frame-pointer -g -O1"
  (
    cd "$prefix"
    ./configure --disable-sherlock265 --disable-dec265 \
      CFLAGS="$sanitizer" CXXFLAGS="$sanitizer" LDFLAGS="-fsanitize=address" \
      >configure.log
    make -C libde265 -j"$(nproc)" >build.log
  )

  g++ $sanitizer -I"$prefix" -o "$harness" "$ROOT/tests/decode_hevc.cc" \
    -L"$prefix/libde265/.libs" -lde265

  if ! ldd "$harness" | grep -q 'libasan'; then
    echo "decoder harness for ${version} was not linked with AddressSanitizer" >&2
    exit 2
  fi

  printf '%s\n' "$harness"
}

expect_clean_decode() {
  local harness="$1"
  local version="$2"
  local input="$3"
  local label="$4"
  local min_nals="$5"
  local out rc

  set +e
  out=$(LD_LIBRARY_PATH="$(dirname "$harness")/libde265/.libs" \
    ASAN_OPTIONS="detect_leaks=0:abort_on_error=1:halt_on_error=1" \
    "$harness" "$input" 2>&1)
  rc=$?
  set -e

  printf '%s\n' "$out"
  if [[ "$rc" -ge 128 ]] || printf '%s\n' "$out" | grep -q 'AddressSanitizer'; then
    echo "FAIL: libde265 ${version} aborted while decoding ${label}" >&2
    exit 1
  fi
  if [[ "$rc" -ne 0 ]]; then
    echo "FAIL: libde265 ${version} could not run the ${label} decoder (exit ${rc})" >&2
    exit 1
  fi
  if ! printf '%s\n' "$out" | grep -q "pushed ${min_nals} nals"; then
    echo "FAIL: ${label} was not fully submitted to libde265 ${version}" >&2
    exit 1
  fi
  if ! printf '%s\n' "$out" | grep -q '^picture '; then
    echo "FAIL: libde265 ${version} produced no picture for ${label}" >&2
    exit 1
  fi
}

version=$(dockerfile_version)
if [[ -z "$version" ]]; then
  echo "DE265_VERSION is missing from container/Dockerfile" >&2
  exit 2
fi

versions=("$version")
for stack in 16 18 20; do
  shipped=$(tarball_version "$stack")
  if [[ -z "$shipped" ]]; then
    echo "build/heroku-${stack}.tar.gz has no libde265 version" >&2
    exit 2
  fi
  echo "heroku-${stack} ships libde265 ${shipped}"
  already=0
  for seen in "${versions[@]}"; do
    if [[ "$seen" == "$shipped" ]]; then
      already=1
    fi
  done
  if [[ "$already" -eq 0 ]]; then
    versions+=("$shipped")
  fi
done

echo "container/Dockerfile builds libde265 ${version}"

for ver in "${versions[@]}"; do
  echo "building libde265 ${ver}"
  harness=$(build_decoder "$ver")
  libdir=$(cd "$(dirname "$harness")/libde265/.libs" && pwd)
  echo "checking benign HEVC with libde265 ${ver}"
  LD_LIBRARY_PATH="$libdir" expect_clean_decode "$harness" "$ver" "$BENIGN" "benign HEVC" 4
  echo "checking sequence-header replacement with libde265 ${ver}"
  LD_LIBRARY_PATH="$libdir" expect_clean_decode "$harness" "$ver" "$STALE" "stale picture parameters" 6
done

echo "sequence-header replacement did not corrupt the decoder heap"
