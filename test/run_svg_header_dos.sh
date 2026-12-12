#!/usr/bin/env bash
# Fail while the vendored libvips SVG header sniffer dereferences a null
# pointer. Passes once those archives reject the same bytes without dying
# on a signal.
#
# Usage (from the repository root):
#   bash test/run_svg_header_dos.sh

set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
FAILS=0

cleanup() {
	rm -rf "$WORK"
}
trap cleanup EXIT

say() {
	printf '%s\n' "$*"
}

record_failure() {
	FAILS=$((FAILS + 1))
	say "FAIL: $*"
}

record_ok() {
	say "PASS: $*"
}

# A shell reports a fatal signal as 128+signal (139 is SIGSEGV). Exit 255 is
# a normal vips error return, not a signal.
is_signal_status() {
	local status="$1"
	[ "$status" -gt 128 ] && [ "$status" -lt 192 ]
}

# Ubuntu 24.04 does not ship the sonames the committed heroku-16/18/20
# archives were linked against. Fetch those libraries from the Ubuntu
# archive and stage real ELF files under their SONAME.
stage_compat_libs() {
	local dest="$WORK/compat"
	local debs="$WORK/debs"
	local extract="$WORK/debroot"
	mkdir -p "$dest" "$debs" "$extract"

	local url deb
	for url in \
		"http://archive.ubuntu.com/ubuntu/pool/main/p/poppler/libpoppler-glib8_0.86.1-0ubuntu1.7_amd64.deb" \
		"http://archive.ubuntu.com/ubuntu/pool/main/p/poppler/libpoppler97_0.86.1-0ubuntu1.7_amd64.deb" \
		"http://archive.ubuntu.com/ubuntu/pool/main/t/tiff/libtiff5_4.1.0+git191117-2ubuntu0.20.04.14_amd64.deb" \
		"http://archive.ubuntu.com/ubuntu/pool/main/libw/libwebp/libwebp6_0.6.1-2ubuntu0.20.04.3_amd64.deb" \
		"http://archive.ubuntu.com/ubuntu/pool/main/libp/libpng/libpng12-0_1.2.54-1ubuntu1.1_amd64.deb"
	do
		deb="$debs/$(basename "$url")"
		curl -fsSL -o "$deb" "$url"
		dpkg-deb -x "$deb" "$extract"
	done

	local file soname
	while IFS= read -r file; do
		soname=$(readelf -d "$file" 2>/dev/null | awk -F'[][]' '/SONAME/{print $2; exit}')
		if [ -z "${soname:-}" ]; then
			soname=$(basename "$file")
		fi
		ln -sfn "$file" "$dest/$soname"
	done < <(find "$extract" -type f -name 'lib*.so*')
}

prepare_inputs() {
	mkdir -p "$WORK/inputs" "$WORK/outs"
	printf 'hello world this is not an image' > "$WORK/inputs/plain.bin"
	# '<' then three UTF-8 continuation bytes. The SVG sniffer matches the
	# first byte of "<svg", g_utf8_find_next_char walks to the end of the
	# buffer and returns NULL, and the next read uses that pointer.
	printf '<\200\200\200' > "$WORK/inputs/crafted.bin"
	printf 'ABCD<\200\200\200' > "$WORK/inputs/offset.bin"
	printf '<' > "$WORK/inputs/lead.bin"
	dd if=/dev/zero bs=1 count=200 status=none | tr '\000' '\200' >> "$WORK/inputs/lead.bin"
	printf '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>' \
		> "$WORK/inputs/tiny.svg"
}

# Print the exit status of a command. Stdout and stderr go to the log.
# FILE is replaced by the input path. OUT is replaced by a fresh output path.
# When stdin_file is non-empty, that file is the command's standard input.
status_of() {
	local log="$1"
	local input="$2"
	local stdin_file="$3"
	shift 3
	local args=()
	local arg out
	for arg in "$@"; do
		case "$arg" in
			FILE) args+=("$input") ;;
			OUT)
				out="$WORK/outs/out-${RANDOM}.png"
				args+=("$out")
				;;
			*) args+=("$arg") ;;
		esac
	done
	set +e
	if [ -n "$stdin_file" ]; then
		"${args[@]}" >"$log" 2>&1 < "$stdin_file"
	else
		"${args[@]}" >"$log" 2>&1
	fi
	local status=$?
	set +e
	echo "$status"
}

# Crafted headers must be rejected with the same non-signal status as a
# benign non-image. A signal status (such as 139) is the null dereference.
assert_rejects_like_plain() {
	local label="$1"
	local stdin_mode="$2"
	shift 2
	local plain_log="$WORK/plain.log"
	local crafted_log="$WORK/crafted.log"
	local offset_log="$WORK/offset.log"
	local lead_log="$WORK/lead.log"
	local plain_status crafted_status offset_status lead_status
	local stdin_file=""

	if [ "$stdin_mode" = "stdin" ]; then
		stdin_file="$WORK/inputs/plain.bin"
	fi
	plain_status=$(status_of "$plain_log" "$WORK/inputs/plain.bin" "$stdin_file" "$@")
	if [ "$stdin_mode" = "stdin" ]; then
		stdin_file="$WORK/inputs/crafted.bin"
	fi
	crafted_status=$(status_of "$crafted_log" "$WORK/inputs/crafted.bin" "$stdin_file" "$@")
	if [ "$stdin_mode" = "stdin" ]; then
		stdin_file="$WORK/inputs/offset.bin"
	fi
	offset_status=$(status_of "$offset_log" "$WORK/inputs/offset.bin" "$stdin_file" "$@")
	if [ "$stdin_mode" = "stdin" ]; then
		stdin_file="$WORK/inputs/lead.bin"
	fi
	lead_status=$(status_of "$lead_log" "$WORK/inputs/lead.bin" "$stdin_file" "$@")

	if [ "$plain_status" -eq 127 ] || is_signal_status "$plain_status"; then
		record_failure "$label: benign header did not run (status $plain_status)"
		cat "$plain_log"
		return
	fi

	local name status log
	for name in crafted offset lead; do
		case "$name" in
			crafted) status=$crafted_status; log=$crafted_log ;;
			offset) status=$offset_status; log=$offset_log ;;
			lead) status=$lead_status; log=$lead_log ;;
		esac
		if [ "$status" != "$plain_status" ]; then
			record_failure "$label: $name header status $status, benign header status $plain_status"
			cat "$log"
			return
		fi
	done
	record_ok "$label (status $plain_status)"
}

assert_svg_still_detected() {
	local label="$1"
	shift
	local log="$WORK/svg.log"
	local status

	status=$(status_of "$log" "$WORK/inputs/tiny.svg" "" "$@")
	if [ "$status" -ne 0 ]; then
		record_failure "$label: valid svg header status $status"
		cat "$log"
		return
	fi
	if ! grep -q 'svgload' "$log"; then
		record_failure "$label: valid svg header was not identified as svgload"
		cat "$log"
		return
	fi
	record_ok "$label"
}

assert_explicit_svgload_does_not_signal() {
	local label="$1"
	local vips="$2"
	local libpath="$3"
	local log="$WORK/explicit.log"
	local status

	# Selecting svgload directly never calls the header sniffer. It must
	# still refuse this buffer without a signal.
	status=$(status_of "$log" "$WORK/inputs/crafted.bin" "" \
		env LD_LIBRARY_PATH="$libpath" "$vips" svgload FILE "$WORK/outs/explicit.png")
	if is_signal_status "$status"; then
		record_failure "$label: explicit svgload died with status $status"
		cat "$log"
		return
	fi
	record_ok "$label (status $status)"
}

probe_modes_for_stack() {
	local stack="$1"
	local prefix="$2"
	local libpath="$3"
	local probe="$WORK/probe-$stack"

	if ! gcc -Wall -Wextra -o "$probe" "$ROOT/test/svg_header_null_deref.c" \
		-I"$prefix/include" \
		$(pkg-config --cflags glib-2.0 gobject-2.0 gio-2.0) \
		-L"$prefix/lib" -lvips \
		-Wl,-rpath,"$prefix/lib" \
		$(pkg-config --libs glib-2.0 gobject-2.0 gio-2.0)
	then
		record_failure "$stack: failed to compile the loader probe"
		return
	fi

	local mode
	for mode in buffer thumbnail-buffer source thumbnail-source file; do
		assert_rejects_like_plain "$stack $mode" file \
			env LD_LIBRARY_PATH="$libpath" "$probe" "$mode" FILE
	done

	local svg_status svg_log="$WORK/svg-buffer.log"
	svg_status=$(status_of "$svg_log" "$WORK/inputs/tiny.svg" "" \
		env LD_LIBRARY_PATH="$libpath" "$probe" buffer FILE)
	if [ "$svg_status" -ne 1 ]; then
		record_failure "$stack buffer: valid svg was not accepted (status $svg_status)"
		cat "$svg_log"
	else
		record_ok "$stack buffer: valid svg accepted"
	fi
}

run_stack() {
	local stack="$1"
	local archive="$ROOT/build/heroku-${stack}.tar.gz"
	local prefix="$WORK/heroku-$stack"
	local libpath="$WORK/compat:$prefix/lib"

	if [ ! -f "$archive" ]; then
		record_failure "missing archive $archive"
		return
	fi

	mkdir -p "$prefix"
	tar -xzf "$archive" -C "$prefix"

	local version_log="$WORK/version-$stack.log"
	local version_status
	version_status=$(status_of "$version_log" "" "" \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vips" --vips-version)
	if [ "$version_status" -ne 0 ]; then
		record_failure "$stack: vips --vips-version failed ($version_status)"
		cat "$version_log"
		return
	fi
	say "INFO: $stack $(tr -d '\n' < "$version_log")"

	assert_rejects_like_plain "$stack vipsheader" file \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vipsheader" FILE
	assert_rejects_like_plain "$stack vipsheader stdin" stdin \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vipsheader" stdin
	assert_rejects_like_plain "$stack vipsthumbnail" file \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vipsthumbnail" FILE -o OUT
	assert_rejects_like_plain "$stack vips copy" file \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vips" copy FILE OUT
	assert_svg_still_detected "$stack vipsheader svg" \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vipsheader" FILE
	assert_explicit_svgload_does_not_signal "$stack explicit svgload" \
		"$prefix/bin/vips" "$libpath"

	probe_modes_for_stack "$stack" "$prefix" "$libpath"
}

# bin/compile is what a dyno build runs. It extracts the stack archive and
# points the library path at it. The resulting vipsheader must reject the
# crafted header the same way it rejects a benign non-image.
run_compile_install() {
	local build_dir="$WORK/slug"
	local cache_dir="$WORK/cache"
	local log="$WORK/compile.log"
	mkdir -p "$build_dir" "$cache_dir"
	local compile_status
	compile_status=$(status_of "$log" "" "" \
		env STACK=heroku-20 bash "$ROOT/bin/compile" "$build_dir" "$cache_dir")
	if [ "$compile_status" -ne 0 ]; then
		record_failure "bin/compile failed for heroku-20 (status $compile_status)"
		cat "$log"
		return
	fi
	local prefix="$build_dir/vendor/vips"
	local libpath="$WORK/compat:$prefix/lib"
	assert_rejects_like_plain "compile-installed vipsheader" file \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vipsheader" FILE
	assert_svg_still_detected "compile-installed vipsheader svg" \
		env LD_LIBRARY_PATH="$libpath" "$prefix/bin/vipsheader" FILE
}

stage_compat_libs
prepare_inputs
run_stack 16
run_stack 18
run_stack 20
run_compile_install

say ""
if [ "$FAILS" -ne 0 ]; then
	say "$FAILS assertion(s) failed"
	exit 1
fi
say "all assertions passed"
exit 0
