#!/usr/bin/env python3
"""HEIC decode must not crash on a slice picture-parameter-set id of 64.

The buildpack vendors libde265 for HEIC decoding. That decoder keeps 64
picture-parameter sets (ids 0 through 63). A slice whose
slice_pic_parameter_set_id is 64 is one past that table. These tests feed
that slice through the libheif that bin/compile installs (the same
heif_decode_image call libvips makes) and require the process to keep running.

Run from the repository root:

    python3 tests/heic_pps_index_crash.py

The tests fail while the vendored decoder still indexes the table with 64.
"""

import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "benign_64x64.heic"
STACKS = ("heroku-16", "heroku-18", "heroku-20")


def exp_golomb(value):
    code = value + 1
    payload = bin(code)[2:]
    return ("0" * (len(payload) - 1)) + payload


def slice_nal(pps_id):
    """Non-IRAP slice header that names pps_id, plus rbsp_trailing_bits.

    first_slice_segment_in_pic_flag is 1. No other header fields are required:
    the decoder reads the picture-parameter-set id before the rest of the header.
    """
    bits = "1" + exp_golomb(pps_id) + "1"
    while len(bits) % 8:
        bits += "0"
    body = int(bits, 2).to_bytes(len(bits) // 8, "big")
    # nal_unit_type 1 (TRAIL_R), nuh_layer_id 0, nuh_temporal_id_plus1 1
    return bytes((0x02, 0x01)) + body


def top_level_boxes(data):
    boxes = []
    offset = 0
    while offset + 8 <= len(data):
        size = int.from_bytes(data[offset : offset + 4], "big")
        header = 8
        if size == 1:
            size = int.from_bytes(data[offset + 8 : offset + 16], "big")
            header = 16
        if size < header or offset + size > len(data):
            raise AssertionError("truncated ISOBMFF box at offset %d" % offset)
        boxes.append((data[offset + 4 : offset + 8], offset, size, header))
        offset += size
    if offset != len(data):
        raise AssertionError("trailing bytes after top-level boxes")
    return boxes


def child_boxes(data, parent_offset, parent_size, parent_header, full_box):
    start = parent_offset + parent_header + (4 if full_box else 0)
    end = parent_offset + parent_size
    boxes = []
    offset = start
    while offset + 8 <= end:
        size = int.from_bytes(data[offset : offset + 4], "big")
        header = 8
        if size == 1:
            size = int.from_bytes(data[offset + 8 : offset + 16], "big")
            header = 16
        if size < header or offset + size > end:
            raise AssertionError("truncated child box at offset %d" % offset)
        boxes.append((data[offset + 4 : offset + 8], offset, size, header))
        offset += size
    return boxes


def append_length_prefixed_nal(heic, nal):
    """Append one length-prefixed HEVC NAL to the single mdat sample."""
    extra = len(nal).to_bytes(4, "big") + nal
    boxes = top_level_boxes(heic)
    mdats = [box for box in boxes if box[0] == b"mdat"]
    metas = [box for box in boxes if box[0] == b"meta"]
    if len(mdats) != 1 or len(metas) != 1:
        raise AssertionError("fixture must be one meta and one mdat")
    _, mdat_off, mdat_size, _ = mdats[0]
    _, meta_off, meta_size, meta_header = metas[0]
    ilocs = [
        box
        for box in child_boxes(heic, meta_off, meta_size, meta_header, True)
        if box[0] == b"iloc"
    ]
    if len(ilocs) != 1:
        raise AssertionError("fixture must contain one iloc")
    _, iloc_off, iloc_size, iloc_header = ilocs[0]
    # version/flags, then offset_size/length_size, base_offset_size/index_size
    body = iloc_off + iloc_header + 4
    sizes = heic[body]
    offset_size = sizes >> 4
    length_size = sizes & 0x0F
    base_offset_size = heic[body + 1] >> 4
    if heic[iloc_off + iloc_header] != 0:
        raise AssertionError("fixture iloc version is not 0")
    if (offset_size, length_size, base_offset_size) != (4, 4, 4):
        raise AssertionError("unexpected iloc field sizes")
    cursor = body + 2
    item_count = int.from_bytes(heic[cursor : cursor + 2], "big")
    cursor += 2
    if item_count != 1:
        raise AssertionError("fixture must contain one iloc item")
    cursor += 2  # item_ID
    cursor += 2  # data_reference_index
    cursor += base_offset_size
    extent_count = int.from_bytes(heic[cursor : cursor + 2], "big")
    cursor += 2
    if extent_count != 1:
        raise AssertionError("fixture must contain one iloc extent")
    cursor += offset_size
    extent_length_at = cursor
    extent_length = int.from_bytes(heic[cursor : cursor + length_size], "big")
    payload_length = mdat_size - 8
    if extent_length != payload_length:
        raise AssertionError("iloc extent does not cover the mdat payload")

    out = bytearray(heic)
    out[mdat_off : mdat_off + 4] = (mdat_size + len(extra)).to_bytes(4, "big")
    out[extent_length_at : extent_length_at + 4] = (extent_length + len(extra)).to_bytes(
        4, "big"
    )
    out += extra
    return bytes(out)


def crashed(returncode):
    return returncode < 0 or returncode >= 128


def compile_driver(prefix):
    source = Path(__file__).resolve().parent / "heif_decode_driver.c"
    binary = prefix / "heif_decode_driver"
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = str(prefix / "lib")
    proc = subprocess.run(
        [
            "gcc",
            "-std=c11",
            "-I%s" % (prefix / "include"),
            "-L%s" % (prefix / "lib"),
            "-Wl,-rpath,%s" % (prefix / "lib"),
            str(source),
            "-lheif",
            "-lde265",
            "-o",
            str(binary),
        ],
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
    return binary


def decode(prefix, driver, src):
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = str(prefix / "lib")
    proc = subprocess.run(
        [str(driver), str(src)],
        env=env,
        capture_output=True,
        timeout=30,
        check=False,
    )
    return proc.returncode, proc.stderr


def main():
    if not FIXTURE.is_file():
        print("missing fixture %s" % FIXTURE, file=sys.stderr)
        return 2
    benign = FIXTURE.read_bytes()
    # Id 64 is one past the 64-entry picture-parameter-set table.
    malicious_nal = slice_nal(64)
    malicious = append_length_prefixed_nal(benign, malicious_nal)
    failures = []

    for stack in STACKS:
        archive = ROOT / "build" / ("%s.tar.gz" % stack)
        if not archive.is_file():
            print("missing vendored archive %s" % archive, file=sys.stderr)
            return 2
        with tempfile.TemporaryDirectory(prefix="vips-%s-" % stack) as tmp:
            root = Path(tmp)
            with tarfile.open(archive, "r:gz") as tar:
                tar.extractall(root)
            benign_path = root / "benign.heic"
            malicious_path = root / "pps64.heic"
            benign_path.write_bytes(benign)
            malicious_path.write_bytes(malicious)
            try:
                driver = compile_driver(root)
            except RuntimeError as exc:
                failures.append("%s: could not link the vendored libheif (%s)" % (stack, exc))
                continue

            benign_code, benign_err = decode(root, driver, benign_path)
            if benign_code != 0:
                failures.append(
                    "%s: benign HEIC did not decode (exit %s): %s"
                    % (stack, benign_code, benign_err.decode("utf-8", "replace"))
                )
                continue

            bad_code, bad_err = decode(root, driver, malicious_path)
            if crashed(bad_code):
                failures.append(
                    "%s: decoding a HEIC slice with picture-parameter-set id 64 "
                    "killed the process (exit %s)" % (stack, bad_code)
                )
            elif bad_code not in (0, 4):
                failures.append(
                    "%s: crafted HEIC never reached the decoder (exit %s): %s"
                    % (stack, bad_code, bad_err.decode("utf-8", "replace"))
                )

    if failures:
        print("FAIL")
        for item in failures:
            print(item)
        return 1
    print("PASS: HEIC slices with picture-parameter-set id 64 did not crash the vendored decoder")
    return 0


if __name__ == "__main__":
    sys.exit(main())
