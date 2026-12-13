#!/usr/bin/env python3
"""Wrap a 4-byte-length-prefixed HEVC item in a one-image HEIC file.

libheif prepends the hvcC parameter sets and then appends this item before
calling libde265. The item itself is the whole multi-picture bitstream.
"""
import sys


def nals_from_length_prefixed(data):
    out = []
    i = 0
    while i + 4 <= len(data):
        n = int.from_bytes(data[i:i + 4], "big")
        i += 4
        if i + n > len(data):
            raise SystemExit("truncated NAL in HEVC item")
        out.append(data[i:i + n])
        i += n
    return out


def box(typ, body):
    return (8 + len(body)).to_bytes(4, "big") + typ + body


def fullbox(typ, body, version=0, flags=0):
    head = bytes([version]) + flags.to_bytes(3, "big")
    return box(typ, head + body)


def hvcc(vps, sps, pps):
    # Fixed header through lengthSizeMinusOne. NAL lengths in the item are 4 bytes.
    header = bytes([
        1,
        1,
        0x60, 0, 0, 0,
        0, 0, 0, 0, 0, 0,
        120,
        0xF0, 0x00,
        0xFC,
        0xFD,
        0xF8,
        0xF8,
        0, 0,
        0x0F,
        3,
    ])

    def arr(nal_type, nal):
        return bytes([nal_type, 0, 1]) + len(nal).to_bytes(2, "big") + nal

    return box(b"hvcC", header + arr(32, vps) + arr(33, sps) + arr(34, pps))


def main():
    src, dst = sys.argv[1], sys.argv[2]
    item = open(src, "rb").read()
    by_type = {}
    for nal in nals_from_length_prefixed(item):
        by_type.setdefault((nal[0] >> 1) & 0x3F, nal)
    vps, sps, pps = by_type[32], by_type[33], by_type[34]

    ftyp = box(b"ftyp", b"heic" + b"\x00\x00\x00\x00" + b"mif1" + b"heic")
    hdlr = fullbox(b"hdlr", b"\x00\x00\x00\x00pict" + b"\x00" * 12)
    pitm = fullbox(b"pitm", (1).to_bytes(2, "big"))
    iinf = fullbox(
        b"iinf",
        (1).to_bytes(2, "big")
        + fullbox(b"infe", (1).to_bytes(2, "big") + b"\x00\x00" + b"hvc1", version=2),
    )
    ispe = fullbox(b"ispe", (512).to_bytes(4, "big") + (128).to_bytes(4, "big"))
    ipco = box(b"ipco", hvcc(vps, sps, pps) + ispe)
    ipma = fullbox(
        b"ipma",
        (1).to_bytes(4, "big") + (1).to_bytes(2, "big") + bytes([2, 0x81, 0x02]),
    )
    iprp = box(b"iprp", ipco + ipma)
    iloc_body = bytes([0x44, 0x40]) + (1).to_bytes(2, "big") + (1).to_bytes(2, "big")
    iloc_body += (0).to_bytes(2, "big")
    iloc_body += b"\x00\x00\x00\x00"
    iloc_body += (1).to_bytes(2, "big") + (0).to_bytes(4, "big") + len(item).to_bytes(4, "big")
    iloc = fullbox(b"iloc", iloc_body)
    meta = fullbox(b"meta", hdlr + pitm + iloc + iinf + iprp)
    file_bytes = bytearray(ftyp + meta + box(b"mdat", item))
    mdat_payload_off = len(ftyp) + len(meta) + 8
    iloc_box_off = len(ftyp) + 12 + len(hdlr) + len(pitm)
    base_off = iloc_box_off + 8 + 4 + 2 + 2 + 2 + 2
    file_bytes[base_off:base_off + 4] = mdat_payload_off.to_bytes(4, "big")
    open(dst, "wb").write(file_bytes)


if __name__ == "__main__":
    main()
