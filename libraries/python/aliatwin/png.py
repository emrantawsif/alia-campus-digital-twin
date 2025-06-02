"""Minimal PNG writer (RGBA / RGB, 8 bit), standard library only."""

import struct
import zlib


def write_png(path, width, height, pixels, alpha=True):
    """``pixels``: flat bytes/bytearray, row-major, 4 (RGBA) or 3 (RGB) bytes per pixel."""
    bpp = 4 if alpha else 3
    raw = bytearray()
    stride = width * bpp
    for y in range(height):
        raw.append(0)  # filter type 0
        raw += pixels[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack('>I', len(data)) + tag + data
        return c + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)

    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6 if alpha else 2, 0, 0, 0)
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(bytes(raw), 9)) + chunk(b'IEND', b'')
    with open(path, 'wb') as fh:
        fh.write(png)
