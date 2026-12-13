#!/usr/bin/env python3
"""Wrap a HEIC that already has an alpha auxiliary image in an 'iovl' item.

The primary item becomes an overlay whose single child is the original coded
image. The child keeps its alpha plane. The overlay canvas is smaller than
that child, and the horizontal offset is negative while part of the child
still overlaps the canvas.

This is input for the decoder. It does not decode anything itself.
"""

import struct
import sys


def children(buf, start, end):
    boxes = []
    index = start
    while index + 8 <= end:
        size = struct.unpack_from(">I", buf, index)[0]
        typ = bytes(buf[index + 4 : index + 8])
        if size < 8 or index + size > end:
            raise SystemExit(f"bad box {typ!r} at {index} size {size}")
        boxes.append((typ, bytes(buf[index : index + size])))
        index += size
    if index != end:
        raise SystemExit(f"trailing {end - index} bytes at {index}")
    return boxes


def build(src: bytes) -> bytes:
    top = dict(children(src, 0, len(src)))
    ftyp = top[b"ftyp"]
    meta = top[b"meta"]
    mdat = top[b"mdat"]
    meta_boxes = dict(children(meta, 12, len(meta)))

    pitm = bytearray(meta_boxes[b"pitm"])
    struct.pack_into(">H", pitm, len(pitm) - 2, 3)

    iinf = bytearray(meta_boxes[b"iinf"])
    count = struct.unpack_from(">H", iinf, 12)[0]
    struct.pack_into(">H", iinf, 12, count + 1)
    # version 2 infe, item id 3, type 'iovl', empty name, not hidden
    infe = (
        struct.pack(">I4s", 21, b"infe")
        + bytes([2, 0, 0, 0])
        + struct.pack(">HH", 3, 0)
        + b"iovl"
        + b"\x00"
    )
    if len(infe) != 21:
        raise SystemExit("unexpected infe size")
    iinf += infe
    struct.pack_into(">I", iinf, 0, len(iinf))

    # Canvas is 64x64. The coded child is 128x64, so a horizontal offset of
    # -32 still overlaps the canvas and extends past its right edge.
    canvas_w = 64
    canvas_h = 64
    offset_x = -32
    offset_y = 0
    ispe = (
        struct.pack(">I4s", 20, b"ispe")
        + bytes([0, 0, 0, 0])
        + struct.pack(">II", canvas_w, canvas_h)
    )

    iprp = meta_boxes[b"iprp"]
    iprp_kids = dict(children(iprp, 8, len(iprp)))
    ipco = bytearray(iprp_kids[b"ipco"])
    ipma = bytearray(iprp_kids[b"ipma"])
    property_count = len(children(ipco, 8, len(ipco)))
    ipco += ispe
    struct.pack_into(">I", ipco, 0, len(ipco))
    entries = struct.unpack_from(">I", ipma, 12)[0]
    struct.pack_into(">I", ipma, 12, entries + 1)
    # One essential association: the new ispe, 1-based index.
    ipma += struct.pack(">HBB", 3, 1, 0x80 | (property_count + 1))
    struct.pack_into(">I", ipma, 0, len(ipma))
    iprp_body = bytes(ipco) + bytes(ipma)
    iprp_out = struct.pack(">I4s", 8 + len(iprp_body), b"iprp") + iprp_body

    iref = bytearray(meta_boxes[b"iref"])
    # dimg from the overlay (item 3) to the coded image (item 1)
    iref += struct.pack(">I4sHHH", 14, b"dimg", 3, 1, 1)
    struct.pack_into(">I", iref, 0, len(iref))

    mdat_payload = mdat[8:]
    # OverlayImageHeader, version 0, 16-bit fields: background RGBA, canvas
    # size, then one signed horizontal and vertical offset.
    overlay = bytes([0, 0]) + struct.pack(">HHHH", 0, 0, 0, 0)
    overlay += struct.pack(">HH", canvas_w, canvas_h)
    overlay += struct.pack(">hh", offset_x, offset_y)

    def make_iloc(meta_size: int) -> bytes:
        base = len(ftyp) + meta_size + 8
        items = [
            (2, base + 0x15, 0x22),
            (1, base, 0x15),
            (3, base + len(mdat_payload), len(overlay)),
        ]
        body = bytes([0, 0, 0, 0, 0x44, 0x40]) + struct.pack(">H", len(items))
        for item_id, offset, length in items:
            body += struct.pack(">HH", item_id, 0)
            body += struct.pack(">I", 0)
            body += struct.pack(">H", 1)
            body += struct.pack(">II", offset, length)
        return struct.pack(">I4s", 8 + len(body), b"iloc") + body

    hdlr = meta_boxes[b"hdlr"]
    iloc_len = len(make_iloc(0))
    meta_size = 12 + len(hdlr) + len(pitm) + iloc_len + len(iinf) + len(iprp_out) + len(iref)
    iloc = make_iloc(meta_size)
    if len(iloc) != iloc_len:
        raise SystemExit("iloc size changed when offsets were filled in")
    meta_body = hdlr + bytes(pitm) + iloc + bytes(iinf) + iprp_out + bytes(iref)
    meta_out = struct.pack(">I4s", 12 + len(meta_body), b"meta") + bytes(4) + meta_body
    mdat_out = struct.pack(">I4s", 8 + len(mdat_payload) + len(overlay), b"mdat")
    mdat_out += mdat_payload + overlay
    return ftyp + meta_out + mdat_out


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(f"usage: {sys.argv[0]} <benign.heic> <overlay.heic>")
    src = open(sys.argv[1], "rb").read()
    out = build(src)
    open(sys.argv[2], "wb").write(out)


if __name__ == "__main__":
    main()
