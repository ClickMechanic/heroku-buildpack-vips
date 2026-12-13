#!/bin/bash
# Decode a HEIC whose HEVC item reuses a coding-tree grid with a new stride.
# Fails while libde265 writes slice addresses past that metadata buffer.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
DIR="$ROOT/tests/coding_tree_overflow"
CACHE=${CACHE:-/tmp/coding-tree-overflow-test}
mkdir -p "$CACHE"

version_from_header() {
  local archive=$1 header=$2 macro=$3
  tar -xOf "$archive" "$header" | sed -n "s/.*${macro} \"\\([^\"]*\\)\".*/\\1/p"
}

de265_versions=()
heif_version=$(version_from_header build/heroku-20.tar.gz include/libheif/heif_version.h LIBHEIF_VERSION)
add_de265() {
  local v=$1
  local existing
  for existing in "${de265_versions[@]+"${de265_versions[@]}"}"; do
    if [ "$existing" = "$v" ]; then
      return
    fi
  done
  de265_versions+=("$v")
}

for stack in 16 18 20; do
  add_de265 "$(version_from_header "build/heroku-${stack}.tar.gz" include/libde265/de265-version.h LIBDE265_VERSION)"
  stack_heif=$(version_from_header "build/heroku-${stack}.tar.gz" include/libheif/heif_version.h LIBHEIF_VERSION)
  if [ "$stack_heif" != "$heif_version" ]; then
    echo "heroku-${stack} libheif ${stack_heif} differs from heroku-20 ${heif_version}" >&2
    exit 1
  fi
done
add_de265 "$(sed -n 's/^ARG DE265_VERSION=\(.*\)/\1/p' container/Dockerfile)"
dockerfile_heif=$(sed -n 's/^ARG HEIF_VERSION=\(.*\)/\1/p' container/Dockerfile)
if [ "$dockerfile_heif" != "$heif_version" ]; then
  heif_version=$dockerfile_heif
fi

fetch() {
  local url=$1 dest=$2
  if [ ! -f "$dest" ]; then
    curl -fsSL -o "$dest" "$url"
  fi
}

build_de265() {
  local ver=$1 prefix=$2
  if [ -f "$prefix/lib/libde265.so" ]; then
    return
  fi
  local tar="$CACHE/libde265-${ver}.tar.gz"
  local src="$CACHE/libde265-${ver}"
  fetch "https://github.com/strukturag/libde265/releases/download/v${ver}/libde265-${ver}.tar.gz" "$tar"
  rm -rf "$src"
  tar -xzf "$tar" -C "$CACHE"
  (
    cd "$src"
    CC=gcc CXX=g++ ./configure --prefix="$prefix" --disable-sherlock \
      CFLAGS="-fsanitize=address -fno-omit-frame-pointer -g -O1" \
      CXXFLAGS="-fsanitize=address -fno-omit-frame-pointer -g -O1" \
      LDFLAGS="-fsanitize=address"
    make -j"$(nproc)"
    make install
  )
}

build_heif() {
  local heif_ver=$1 de265_prefix=$2 prefix=$3
  if [ -f "$prefix/lib/libheif.so" ]; then
    return
  fi
  local tar="$CACHE/libheif-${heif_ver}.tar.gz"
  local src="$CACHE/libheif-${heif_ver}-de265"
  fetch "https://github.com/strukturag/libheif/releases/download/v${heif_ver}/libheif-${heif_ver}.tar.gz" "$tar"
  rm -rf "$src"
  mkdir -p "$src"
  tar -xzf "$tar" -C "$CACHE"
  rm -rf "$src"
  mv "$CACHE/libheif-${heif_ver}" "$src"
  (
    cd "$src"
    PKG_CONFIG_PATH="${de265_prefix}/lib/pkgconfig" CC=gcc CXX=g++ ./configure \
      --prefix="$prefix" --disable-go --disable-gdk-pixbuf --disable-examples \
      CFLAGS="-fsanitize=address -fno-omit-frame-pointer -g -O1" \
      CXXFLAGS="-fsanitize=address -fno-omit-frame-pointer -g -O1" \
      LDFLAGS="-fsanitize=address"
    make -j"$(nproc)"
    make install
  )
}

work=$(mktemp -d)
python3 "$DIR/make_heic.py" "$DIR/four_picture_hevc.lp" "$work/overflow.heic"
# vips selects heifload when the first box is a short ftypheic.
python3 - << PY
data=open("$work/overflow.heic","rb").read(12)
assert data[4:12]==b"ftypheic", data
assert int.from_bytes(data[0:4],"big") % 4 == 0
PY

fail=0
for ver in "${de265_versions[@]}"; do
  echo "decoding with libde265 ${ver} and libheif ${heif_version}"
  de265_prefix="$CACHE/de265-${ver}"
  heif_prefix="$CACHE/heif-${heif_version}-de265-${ver}"
  build_de265 "$ver" "$de265_prefix"
  build_heif "$heif_version" "$de265_prefix" "$heif_prefix"
  gcc -fsanitize=address -fno-omit-frame-pointer -g -O1 \
    -o "$work/decode_heic" "$DIR/decode_heic.c" \
    -I"$heif_prefix/include" -L"$heif_prefix/lib" -L"$de265_prefix/lib" \
    -lheif -lde265 -Wl,-rpath,"$heif_prefix/lib" -Wl,-rpath,"$de265_prefix/lib"
  set +e
  ASAN_OPTIONS=detect_leaks=0:halt_on_error=1:abort_on_error=1 \
    "$work/decode_heic" "$work/overflow.heic"
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "libde265 ${ver} wrote past the coding-tree metadata buffer (exit ${rc})" >&2
    fail=1
  else
    echo "libde265 ${ver} stayed inside the coding-tree metadata buffer"
  fi
done

rm -rf "$work"
exit "$fail"
