#!/usr/bin/env bash
# Security property: saving a VIPS image whose metadata names an EXIF group
# outside the five groups libexif stores must not kill the process.
#
# The archives under build/ are the libraries bin/compile installs. JPEG save
# (jpegsave, and the buffer/target/mime savers, which call the same writer)
# and WebP save (webpsave and its buffer/target savers) rebuild EXIF from
# those names when metadata is kept, which is the default. This script drives
# that default. It does not pass an explicit strip flag.
#
# HEIF save in libvips 8.12.1 source calls the same EXIF rebuild, but only
# when an EXIF blob is already attached, and the vendored binaries do not
# register a heifsave operation. That path is not exercised here.
#
# These tests fail while the shipped libraries crash on an out-of-range group.
# A fixed library must finish the save (success or a normal error) for every
# group below, and must still save an in-range group.

set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

failures=0

note() { printf '%s\n' "$*"; }

fail() {
  note "FAIL $*"
  failures=$((failures + 1))
}

# Focal libwebp provides libwebp.so.6, which the heroku-20 archive was linked
# against. Newer hosts ship libwebp.so.7 only. The JPEG path does not need it.
ensure_webp() {
  if [ -e "$WORK/webp/libwebp.so.6" ]; then
    return 0
  fi
  mkdir -p "$WORK/webp" "$WORK/debs"
  local base="http://archive.ubuntu.com/ubuntu/pool/main/libw/libwebp"
  local deb
  for deb in \
    libwebp6_0.6.1-2ubuntu0.20.04.3_amd64.deb \
    libwebpmux3_0.6.1-2ubuntu0.20.04.3_amd64.deb \
    libwebpdemux2_0.6.1-2ubuntu0.20.04.3_amd64.deb
  do
    if ! curl -fsSL -A "Mozilla/5.0" -o "$WORK/debs/$deb" "$base/$deb"; then
      fail "could not download $deb (needed to run webpsave)"
      return 1
    fi
    dpkg-deb -x "$WORK/debs/$deb" "$WORK/webp-root"
  done
  find "$WORK/webp-root" -name 'libwebp*.so*' -exec cp -a {} "$WORK/webp/" \;
  if [ ! -e "$WORK/webp/libwebp.so.6" ]; then
    fail "libwebp.so.6 missing after extracting focal packages"
    return 1
  fi
}

# Empty stand-ins for libraries the JPEG/WebP save path does not call, so the
# vendored libvips can be loaded on a host that lacks the Heroku sonames.
stub_missing() {
  local libdir="$1"
  local so="$libdir/libvips.so.42"
  python3 - "$so" "$WORK/stubs" <<'PY'
import subprocess, sys, pathlib
so, stubdir = sys.argv[1], pathlib.Path(sys.argv[2])
stubdir.mkdir(parents=True, exist_ok=True)
ldd = subprocess.check_output(["ldd", so], text=True, stderr=subprocess.STDOUT)
missing = []
for line in ldd.splitlines():
    if "not found" in line:
        missing.append(line.split()[0])
if not missing:
    sys.exit(0)
readelf = subprocess.check_output(["readelf", "-Ws", so], text=True)
undef = []
for line in readelf.splitlines():
    parts = line.split()
    if "UND" not in parts:
        continue
    i = parts.index("UND")
    if i + 1 < len(parts) and not parts[i + 1].startswith("("):
        undef.append(parts[i + 1])

def emit(soname, symbols, version):
    if soname not in missing or not symbols:
        return
    base_names = []
    lines = ["void vips_loader_stub(void) {}"]
    for sym in symbols:
        base = sym.split("@")[0]
        if base in base_names:
            continue
        base_names.append(base)
        lines.append(f"void {base}(void) {{}}")
    c = stubdir / f"{soname}.c"
    c.write_text("\n".join(lines) + "\n")
    cmd = ["gcc", "-shared", "-fPIC", "-o", str(stubdir / soname), str(c),
           f"-Wl,-soname,{soname}"]
    if version:
        mapf = stubdir / f"{soname}.map"
        mapf.write_text(version + " {\n  global:\n" +
                        "".join(f"    {b};\n" for b in base_names) + "};\n")
        cmd.append(f"-Wl,--version-script,{mapf}")
    subprocess.check_call(cmd)
    print(f"stubbed {soname}")

emit("libtiff.so.5", [n for n in undef if n.split("@")[0].startswith("TIFF")], "LIBTIFF_4.0")
emit("libpoppler-glib.so.8", [n for n in undef if n.startswith("poppler_")], None)
emit("libpng12.so.0", [n for n in undef if n.split("@")[0].startswith("png_")], "PNG12_0")
still = [m for m in missing if m not in (
    "libtiff.so.5", "libpoppler-glib.so.8", "libpng12.so.0")]
if still:
    sys.stderr.write("unresolved libraries: %s\n" % " ".join(still))
    sys.exit(1)
PY
}

craft() {
  local base="$1" dest="$2" name="$3" value="$4"
  python3 - "$base" "$dest" "$name" "$value" <<'PY'
import pathlib, sys
base, dest, name, value = sys.argv[1:]
raw = pathlib.Path(base).read_bytes()
start = raw.find(b"<?xml")
if start < 0:
    sys.exit("base vips image has no XML trailer")
xml = raw[start:].decode()
needle = "<meta>\n"
if needle not in xml:
    sys.exit("base vips image has no meta element")
insert = needle + f'    <field type="VipsRefString" name="{name}">{value}</field>\n'
pathlib.Path(dest).write_bytes(raw[:start] + xml.replace(needle, insert, 1).encode())
PY
}

run_status() {
  set +e
  "$@" >"$WORK/cmd.out" 2>&1
  local ec=$?
  set -e
  printf '%s' "$ec"
}

expect_success() {
  local label="$1"
  shift
  local ec
  ec="$(run_status "$@")"
  if [ "$ec" -ne 0 ]; then
    fail "$label exited $ec"
    sed 's/^/    /' "$WORK/cmd.out"
  else
    note "ok $label"
  fi
}

expect_survives() {
  local label="$1"
  shift
  local ec
  ec="$(run_status "$@")"
  if [ "$ec" -gt 128 ]; then
    fail "$label killed by signal (status $ec)"
    sed 's/^/    /' "$WORK/cmd.out"
  else
    note "ok $label (status $ec)"
  fi
}

expect_field() {
  local label="$1" image="$2" field="$3" header="$4"
  if ! "$header" -a "$image" 2>"$WORK/cmd.out" | grep -F -q "$field"; then
    fail "$label did not load metadata field $field"
    sed 's/^/    /' "$WORK/cmd.out"
  else
    note "ok $label loaded $field"
  fi
}

shopt -s nullglob
archives=("$ROOT"/build/heroku-*.tar.gz)
if [ "${#archives[@]}" -eq 0 ]; then
  note "FAIL no vendored archives in build/"
  exit 1
fi

for archive in "${archives[@]}"; do
  name="$(basename "$archive" .tar.gz)"
  tree="$WORK/$name"
  rm -rf "$tree"
  mkdir -p "$tree" "$WORK/stubs"
  tar -xzf "$archive" -C "$tree"
  if [ ! -x "$tree/bin/vips" ]; then
    fail "$name has no bin/vips"
    continue
  fi

  export LD_LIBRARY_PATH="$tree/lib:$WORK/stubs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  if ! "$tree/bin/vips" --vips-version >"$WORK/cmd.out" 2>&1; then
    if grep -q 'libwebp.so.6' "$WORK/cmd.out"; then
      ensure_webp || true
      export LD_LIBRARY_PATH="$WORK/webp:$LD_LIBRARY_PATH"
    fi
    if ! stub_missing "$tree/lib"; then
      fail "$name failed to stub missing libraries"
      cat "$WORK/cmd.out"
      continue
    fi
    if ! "$tree/bin/vips" --vips-version >"$WORK/cmd.out" 2>&1; then
      # webp may be the remaining gap after stubs
      if grep -q 'libwebp.so.6' "$WORK/cmd.out"; then
        ensure_webp || true
        export LD_LIBRARY_PATH="$WORK/webp:$LD_LIBRARY_PATH"
      fi
    fi
  fi
  if ! "$tree/bin/vips" --vips-version >"$WORK/cmd.out" 2>&1; then
    fail "$name libvips failed to start"
    sed 's/^/    /' "$WORK/cmd.out"
    continue
  fi
  note "=== $name: $(cat "$WORK/cmd.out") ==="

  vips="$tree/bin/vips"
  header="$tree/bin/vipsheader"
  base="$WORK/$name-base.v"
  if ! "$vips" black "$base" 4 4 >"$WORK/cmd.out" 2>&1; then
    fail "$name could not create a base image"
    sed 's/^/    /' "$WORK/cmd.out"
    continue
  fi

  inrange="$WORK/$name-ifd0.v"
  group7="$WORK/$name-ifd7.v"
  group99="$WORK/$name-ifd99.v"
  craft "$base" "$inrange" "exif-ifd0-Make" "Canon"
  craft "$base" "$group7" "exif-ifd7-Make" "Crafted"
  craft "$base" "$group99" "exif-ifd99-Make" "Crafted"

  expect_field "$name in-range" "$inrange" "exif-ifd0-Make" "$header"
  expect_field "$name group 7" "$group7" "exif-ifd7-Make" "$header"
  expect_field "$name group 99" "$group99" "exif-ifd99-Make" "$header"

  expect_success "$name jpegsave in-range group" \
    "$vips" jpegsave "$inrange" "$WORK/$name-ifd0.jpg"
  expect_survives "$name jpegsave group 7" \
    "$vips" jpegsave "$group7" "$WORK/$name-ifd7.jpg"
  expect_survives "$name jpegsave group 99" \
    "$vips" jpegsave "$group99" "$WORK/$name-ifd99.jpg"

  if "$vips" --list 2>/dev/null | grep -q 'webpsave)'; then
    if [ ! -e "$WORK/webp/libwebp.so.6" ]; then
      ensure_webp || true
      export LD_LIBRARY_PATH="$WORK/webp:$LD_LIBRARY_PATH"
    fi
    expect_success "$name webpsave in-range group" \
      "$vips" webpsave "$inrange" "$WORK/$name-ifd0.webp"
    expect_survives "$name webpsave group 7" \
      "$vips" webpsave "$group7" "$WORK/$name-ifd7.webp"
    expect_survives "$name webpsave group 99" \
      "$vips" webpsave "$group99" "$WORK/$name-ifd99.webp"
  else
    note "skip $name webpsave (not registered in this archive)"
  fi
done

if [ "$failures" -ne 0 ]; then
  note "$failures check(s) failed"
  exit 1
fi
note "all checks passed"
exit 0
