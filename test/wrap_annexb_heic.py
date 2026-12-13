#!/usr/bin/env python3
"""Wrap an Annex-B HEVC elementary stream in a single-item HEIC file.

The item layout matches what libheif 1.10.0 reads: parameter-set NALs live in
hvcC and are prepended as 4-byte length prefixes, and the remaining NALs are
the iloc payload, also length-prefixed. libheif then passes each NAL to
libde265 unchanged.
"""
import struct
import sys


def box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def fullbox(typ: bytes, version: int, flags: int, payload: bytes) -> bytes:
    return box(typ, bytes([version]) + flags.to_bytes(3, "big") + payload)


def split_annexb(data: bytes):
    starts = []
    i = 0
    n = len(data)
    while i + 3 <= n:
        if data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 1:
            starts.append(i)
            i += 3
        else:
            i += 1
    nals = []
    for k, sc in enumerate(starts):
        begin = sc + 3
        if k + 1 < len(starts):
            end = starts[k + 1]
            if end > 0 and data[end - 1] == 0:
                end -= 1
        else:
            end = n
        nal = data[begin:end]
        if nal:
            nals.append(nal)
    return nals


def hvcc(param_nals) -> bytes:
    arrays = b""
    for nal in param_nals:
        ntype = (nal[0] >> 1) & 0x3F
        arrays += bytes([0x80 | ntype])
        arrays += struct.pack(">HH", 1, len(nal))
        arrays += nal
    header = bytes([1, 0x01])
    header += struct.pack(">I", 0x60000000)
    header += bytes(6)
    header += bytes([93])
    header += struct.pack(">H", 0xF000)
    header += bytes([0xFC, 0xFD, 0xF8, 0xF8])
    header += struct.pack(">H", 0)
    header += bytes([0x03, len(param_nals)])
    return header + arrays


def wrap(annexb: bytes, width: int, height: int) -> bytes:
    # Keep Annex-B order. Only the parameter sets that precede the first
    # other NAL go into hvcC; libheif prepends those, then the iloc bytes.
    # Later parameter sets stay in the item payload so the decoder sees the
    # same NAL sequence the elementary stream has.
    params = []
    vcl = b""
    seen_other = False
    for nal in split_annexb(annexb):
        ntype = (nal[0] >> 1) & 0x3F
        if not seen_other and ntype in (32, 33, 34):
            params.append(nal)
        else:
            seen_other = True
            vcl += struct.pack(">I", len(nal)) + nal
    if not params:
        raise SystemExit("no leading VPS/SPS/PPS in elementary stream")

    ispe = fullbox(b"ispe", 0, 0, struct.pack(">II", width, height))
    hvcc_box = box(b"hvcC", hvcc(params))
    ipco = box(b"ipco", ispe + hvcc_box)
    ipma_payload = struct.pack(">I", 1) + struct.pack(">H", 1) + bytes([2, 0x81, 0x82])
    ipma = fullbox(b"ipma", 0, 0, ipma_payload)
    iprp = box(b"iprp", ipco + ipma)
    hdlr = fullbox(
        b"hdlr",
        0,
        0,
        struct.pack(">IIIII", 0, 0x70696374, 0, 0, 0) + b"\x00",
    )
    pitm = fullbox(b"pitm", 0, 0, struct.pack(">H", 1))
    infe = fullbox(b"infe", 2, 0, struct.pack(">HH", 1, 0) + b"hvc1" + b"\x00")
    iinf = fullbox(b"iinf", 0, 0, struct.pack(">H", 1) + infe)

    def iloc(offset: int, length: int) -> bytes:
        return fullbox(
            b"iloc",
            0,
            0,
            struct.pack(">HH", 0x4400, 1)
            + struct.pack(">HH", 1, 0)
            + struct.pack(">H", 1)
            + struct.pack(">II", offset, length),
        )

    ftyp = box(b"ftyp", b"heic" + struct.pack(">I", 0) + b"mif1" + b"heic")
    dummy = iloc(0, len(vcl))
    meta = box(b"meta", bytes(4) + hdlr + pitm + dummy + iinf + iprp)
    offset = len(ftyp) + len(meta) + 8
    real = iloc(offset, len(vcl))
    if len(real) != len(dummy):
        raise SystemExit("iloc size changed")
    meta = box(b"meta", bytes(4) + hdlr + pitm + real + iinf + iprp)
    return ftyp + meta + box(b"mdat", vcl)


def main():
    annexb = open(sys.argv[1], "rb").read()
    width = int(sys.argv[2])
    height = int(sys.argv[3])
    open(sys.argv[4], "wb").write(wrap(annexb, width, height))


if __name__ == "__main__":
    main()
