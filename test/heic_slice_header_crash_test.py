#!/usr/bin/env python3
"""Security tests for HEIC decoding with the libraries this buildpack ships.

A picture that decodes, followed by a slice whose picture-parameter-set id is
outside the HEVC range, must not kill the process. An ordinary HEIC must still
decode. The driver calls heif_decode_image(), which is the call libvips makes
to turn a HEIC into pixels. The packaged heif-convert and heif-thumbnailer
tools are checked on stacks whose shared libraries load here, and dec265 is
checked on the same HEVC units.

These tests fail while that crash is still present.
"""

import os
import struct
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
DRIVER_SOURCE = Path(__file__).resolve().parent / "heif_decode_driver.c"
STACK_TARBALLS = (
    REPO_ROOT / "build" / "heroku-16.tar.gz",
    REPO_ROOT / "build" / "heroku-18.tar.gz",
    REPO_ROOT / "build" / "heroku-20.tar.gz",
)

# HEVC picture-parameter-set ids are 0..63. One past that is not a set.
INVALID_PPS_ID = 64
FRAME_SIZE = 64


def fail(message):
    print("FAIL: " + message, file=sys.stderr)
    return False


def run(cmd, env, timeout=60):
    try:
        return subprocess.run(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        print("FAIL: timed out: " + " ".join(cmd), file=sys.stderr)
        raise SystemExit(1) from exc


def killed_by_signal(completed):
    return completed.returncode < 0


def tool_can_start(path, env):
    completed = run(["ldd", str(path)], env)
    text = completed.stdout.decode(errors="replace") + completed.stderr.decode(errors="replace")
    return completed.returncode == 0 and "not found" not in text


def u32(value):
    return struct.pack(">I", value)


def u16(value):
    return struct.pack(">H", value)


def box(box_type, payload):
    return u32(8 + len(payload)) + box_type + payload


def fullbox(box_type, payload, version=0, flags=0):
    header = struct.pack(">I", (version << 24) | flags)
    return box(box_type, header + payload)


def ue_bits(value):
    code = value + 1
    width = code.bit_length() - 1
    bits = [0] * width
    for shift in range(width, -1, -1):
        bits.append((code >> shift) & 1)
    return bits


def rbsp(bits):
    bits = bits + [1]
    while len(bits) % 8:
        bits.append(0)
    out = bytearray()
    for offset in range(0, len(bits), 8):
        byte = 0
        for bit in bits[offset : offset + 8]:
            byte = (byte << 1) | bit
        out.append(byte)
    return bytes(out)


def nal(nal_type, payload):
    return bytes([(nal_type << 1) & 0x7E, 0x01]) + payload


def slice_nal(pps_id):
    # first_slice_segment_in_pic_flag = 1, no_output_of_prior_pics_flag = 0,
    # then the picture-parameter-set id. NAL type 20 is an IDR slice.
    return nal(20, rbsp([1, 0] + ue_bits(pps_id)))


def split_annex_b(data):
    return [part for part in data.split(b"\x00\x00\x01") if part]


def length_prefixed(units):
    out = b""
    for unit in units:
        out += u32(len(unit)) + unit
    return out


def hvc_configuration(parameter_sets):
    # lengthSizeMinusOne = 3, so sample NAL lengths are 4 bytes, matching
    # the length libheif passes to the HEVC decoder.
    config = bytearray()
    config += b"\x01\x60\x00\x00\x00\x00"
    config += b"\x00" * 6
    config += b"\x5d\xf0\x00\xfc\xfd\xf8\xf8\x00\x00\x0f"
    config.append(len(parameter_sets))
    for unit in parameter_sets:
        nal_type = (unit[0] >> 1) & 0x3F
        config.append(nal_type)
        config += u16(1)
        config += u16(len(unit))
        config += unit
    return box(b"hvcC", bytes(config))


def heic_file(parameter_sets, slices):
    sample = length_prefixed(slices)
    ftyp = box(b"ftyp", b"heic" + u32(0) + b"mif1" + b"heic")
    hdlr = fullbox(b"hdlr", u32(0) + b"pict" + b"\x00" * 12 + b"\x00")
    pitm = fullbox(b"pitm", u16(1))
    ispe = fullbox(b"ispe", u32(FRAME_SIZE) + u32(FRAME_SIZE))
    ipco = box(b"ipco", ispe + hvc_configuration(parameter_sets))
    ipma = fullbox(b"ipma", u32(1) + u16(1) + bytes([2, 0x81, 0x82]))
    iprp = box(b"iprp", ipco + ipma)
    infe = fullbox(b"infe", u16(1) + u16(0) + b"hvc1" + b"\x00", version=2)
    iinf = fullbox(b"iinf", u16(1) + infe)

    def iloc(offset, length):
        body = u16((4 << 12) | (4 << 8))
        body += u16(1) + u16(1) + u16(0) + u16(1)
        body += u32(offset) + u32(length)
        return fullbox(b"iloc", body)

    placeholder = iloc(0, len(sample))
    meta = fullbox(b"meta", hdlr + pitm + placeholder + iinf + iprp)
    payload_offset = len(ftyp) + len(meta) + 8
    meta = fullbox(
        b"meta", hdlr + pitm + iloc(payload_offset, len(sample)) + iinf + iprp
    )
    return ftyp + meta + box(b"mdat", sample)


def encode_frame(prefix, env, work):
    yuv = work / "frame.yuv"
    yuv.write_bytes(bytes([128]) * (FRAME_SIZE * FRAME_SIZE * 3 // 2))
    bitstream = work / "frame.bin"
    completed = run(
        [
            str(prefix / "bin" / "enc265"),
            "-i",
            str(yuv),
            "-o",
            str(bitstream),
            "-w",
            str(FRAME_SIZE),
            "-h",
            str(FRAME_SIZE),
            "-f",
            "1",
            "--sop-structure",
            "intra",
            "-q",
            "32",
        ],
        env,
    )
    if killed_by_signal(completed) or completed.returncode != 0 or bitstream.stat().st_size == 0:
        detail = completed.stderr.decode(errors="replace").strip()
        raise SystemExit("encoder did not produce a bitstream: " + detail)
    units = split_annex_b(bitstream.read_bytes())
    types = [(unit[0] >> 1) & 0x3F for unit in units]
    if types[:3] != [32, 33, 34] or len(units) < 4:
        raise SystemExit("encoder bitstream missing VPS, SPS, PPS, or a slice: %s" % types)
    return units[:3], units[3:]


def compile_driver(prefix, work, env):
    driver = work / "heif_decode_driver"
    completed = run(
        [
            "gcc",
            "-O2",
            "-I",
            str(prefix / "include"),
            str(DRIVER_SOURCE),
            "-L",
            str(prefix / "lib"),
            "-lheif",
            "-o",
            str(driver),
        ],
        env,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode(errors="replace").strip()
        raise SystemExit("could not compile HEIC decode driver: " + detail)
    return driver


def assert_decodes(name, completed):
    text = completed.stdout.decode(errors="replace")
    if killed_by_signal(completed):
        return fail("%s crashed decoding an ordinary HEIC (signal %s)" % (name, -completed.returncode))
    if completed.returncode != 0 or not text.startswith("decoded ") or " 0x" in text or text.startswith("decoded 0x"):
        detail = (completed.stderr.decode(errors="replace") + text).strip()
        return fail("%s did not decode an ordinary HEIC: %s" % (name, detail))
    return True


def assert_image_written(name, completed, output_path):
    if killed_by_signal(completed):
        return fail("%s crashed decoding an ordinary HEIC (signal %s)" % (name, -completed.returncode))
    if completed.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        detail = completed.stderr.decode(errors="replace").strip()
        return fail("%s did not decode an ordinary HEIC: %s" % (name, detail))
    return True


def assert_survives(name, completed):
    if killed_by_signal(completed):
        return fail(
            "%s crashed (signal %s) decoding a HEIC whose slice names "
            "picture parameter set %s"
            % (name, -completed.returncode, INVALID_PPS_ID)
        )
    return True


def test_stack(tarball):
    print("== %s" % tarball.name, file=sys.stderr)
    ok = True
    with tempfile.TemporaryDirectory(prefix="vips-heic-") as tmp:
        root = Path(tmp)
        prefix = root / "vips"
        with tarfile.open(tarball, "r:gz") as archive:
            archive.extractall(prefix)
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = str(prefix / "lib")
        parameter_sets, slices = encode_frame(prefix, env, root)
        benign = root / "benign.heic"
        crafted = root / "crafted.heic"
        benign.write_bytes(heic_file(parameter_sets, slices))
        crafted.write_bytes(heic_file(parameter_sets, slices + [slice_nal(INVALID_PPS_ID)]))

        driver = compile_driver(prefix, root, env)
        ok = assert_decodes("heif_decode_driver", run([str(driver), str(benign)], env)) and ok
        ok = assert_survives("heif_decode_driver", run([str(driver), str(crafted)], env)) and ok

        for tool, output_name in (
            ("heif-convert", "out.jpg"),
            ("heif-thumbnailer", "out.png"),
        ):
            binary = prefix / "bin" / tool
            if not tool_can_start(binary, env):
                print("skip %s: shared libraries are not installed here" % tool, file=sys.stderr)
                continue
            extra = ["-p"] if tool == "heif-thumbnailer" else []
            benign_out = root / ("benign-" + output_name)
            crafted_out = root / ("crafted-" + output_name)
            ok = assert_image_written(
                tool,
                run([str(binary)] + extra + [str(benign), str(benign_out)], env),
                benign_out,
            ) and ok
            ok = assert_survives(
                tool,
                run([str(binary)] + extra + [str(crafted), str(crafted_out)], env),
            ) and ok

        annex_b = root / "crafted.bin"
        annex_b.write_bytes(
            b"".join(
                b"\x00\x00\x01" + unit
                for unit in parameter_sets + slices + [slice_nal(INVALID_PPS_ID)]
            )
        )
        ok = assert_survives("dec265", run([str(prefix / "bin" / "dec265"), "-q", str(annex_b)], env)) and ok
    return ok


def main():
    missing = [str(path) for path in STACK_TARBALLS if not path.is_file()]
    if missing:
        print("FAIL: missing stack tarballs: " + ", ".join(missing), file=sys.stderr)
        return 1
    ok = True
    for tarball in STACK_TARBALLS:
        ok = test_stack(tarball) and ok
    if ok:
        print("PASS")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
