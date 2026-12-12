#!/bin/bash
# Run against every vendored archive in build/.
#
# The overflow cases must not come back with a region stride that steps
# outside the pixel buffer. They fail while libvips 8.12.1 is installed.
# Ordinary TIFFs must still load.
#
# Requires: gcc, pkg-config, libtiff, and the shared libraries the stack
# binaries were linked against (libtiff.so.5, libwebp.so.6, libpoppler-glib.so.8,
# libpoppler.so.97, and libpng12.so.0 for heroku-16). Put those directories
# on LD_LIBRARY_PATH.
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
BASE_LD=${LD_LIBRARY_PATH:-}
WORK=$(mktemp -d)
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

gcc -O2 -o "$WORK/make_scanline_tiff" "$ROOT/tests/make_scanline_tiff.c" -ltiff

# Width and sample count stay inside the loader's limits. The 8-bit scanline
# of the overflow images does not fit in a signed 32-bit length.
"$WORK/make_scanline_tiff" "$WORK/safe.tif" 32 8 3
# 1048576 * 2048 = 2147483648 bytes, which does not fit in a signed 32-bit length.
# Width stays below 10000000 and the sample count stays within 10000.
"$WORK/make_scanline_tiff" "$WORK/overflow.tif" 1048576 1 2048

fail=0
for archive in "$ROOT"/build/heroku-*.tar.gz; do
	name=$(basename "$archive" .tar.gz)
	dest="$WORK/$name"
	mkdir -p "$dest"
	tar -xzf "$archive" -C "$dest"

	cc=$(pkg-config --cflags glib-2.0 gobject-2.0)
	libs=$(pkg-config --libs glib-2.0 gobject-2.0)
	# Stack archives reference libraries that are present at dyno runtime.
	# Allow those shared-library symbols to stay unresolved until the
	# harness is executed with LD_LIBRARY_PATH.
	gcc -O2 -o "$WORK/stride-$name" "$ROOT/tests/tiff_scanline_stride.c" \
		-I"$dest/include" $cc \
		-L"$dest/lib" -Wl,--allow-shlib-undefined -lvips $libs

	export LD_LIBRARY_PATH="$dest/lib${BASE_LD:+:$BASE_LD}"

	if ! "$dest/bin/vips" --vips-version >/dev/null; then
		echo "FAIL $name: vendored vips did not start"
		fail=1
		continue
	fi

	echo "== $name ($("$dest/bin/vips" --vips-version)) =="

	if "$WORK/stride-$name" safe "$WORK/safe.tif"; then
		echo "PASS $name safe TIFF"
	else
		echo "FAIL $name safe TIFF"
		fail=1
	fi

	set +e
	"$WORK/stride-$name" overflow "$WORK/overflow.tif"
	status=$?
	set -eu
	if [ "$status" -eq 0 ]; then
		echo "PASS $name overflow scanline"
	else
		echo "FAIL $name overflow scanline (status $status)"
		fail=1
	fi
done

exit "$fail"
