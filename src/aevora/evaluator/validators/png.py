"""Small dependency-free PNG decoder used for deterministic frame checks."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path


def _png_pixels(path: Path) -> tuple[int, int, list[tuple[int, int, int]]]:
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("invalid PNG signature")
    cursor, compressed, palette = 8, bytearray(), None
    width = height = depth = color_type = None
    while cursor + 12 <= len(data):
        size = struct.unpack(">I", data[cursor : cursor + 4])[0]
        kind = data[cursor + 4 : cursor + 8]
        if cursor + 12 + size > len(data):
            raise ValueError("truncated PNG chunk")
        payload = data[cursor + 8 : cursor + 8 + size]
        stored_crc = struct.unpack(">I", data[cursor + 8 + size : cursor + 12 + size])[0]
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != stored_crc:
            raise ValueError("PNG chunk checksum mismatch")
        if kind == b"IHDR":
            width, height, depth, color_type, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            if depth != 8 or interlace != 0 or compression != 0 or filtering != 0:
                raise ValueError("unsupported PNG bit depth or interlace")
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"PLTE":
            palette = payload
        elif kind == b"IEND":
            break
        cursor += size + 12
    if not width or not height or color_type not in {0, 2, 3, 4, 6}:
        raise ValueError("unsupported or malformed PNG")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    raw = zlib.decompress(compressed)
    stride = width * channels
    if len(raw) != height * (stride + 1):
        raise ValueError("PNG pixel data length does not match dimensions")
    rows, previous, offset = [], bytearray(stride), 0
    for _ in range(height):
        filter_type = raw[offset]
        scan = bytearray(raw[offset + 1 : offset + stride + 1])
        offset += stride + 1
        for i in range(stride):
            left = scan[i - channels] if i >= channels else 0
            up = previous[i]
            upper_left = previous[i - channels] if i >= channels else 0
            if filter_type == 1:
                scan[i] = (scan[i] + left) & 255
            elif filter_type == 2:
                scan[i] = (scan[i] + up) & 255
            elif filter_type == 3:
                scan[i] = (scan[i] + (left + up) // 2) & 255
            elif filter_type == 4:
                p = left + up - upper_left
                distances = (abs(p - left), abs(p - up), abs(p - upper_left))
                predictor = (left, up, upper_left)[distances.index(min(distances))]
                scan[i] = (scan[i] + predictor) & 255
            elif filter_type != 0:
                raise ValueError(f"unsupported PNG filter {filter_type}")
        rows.append(scan)
        previous = scan
    pixels = []
    for row in rows:
        for x in range(width):
            at = x * channels
            if color_type == 0:
                rgb = (row[at],) * 3
            elif color_type == 2:
                rgb = tuple(row[at : at + 3])
            elif color_type == 3:
                index = row[at]
                if palette is None or index * 3 + 2 >= len(palette):
                    raise ValueError("invalid indexed PNG palette")
                rgb = tuple(palette[index * 3 : index * 3 + 3])
            elif color_type == 4:
                rgb = (row[at],) * 3
            else:
                rgb = tuple(row[at : at + 3])
            pixels.append(rgb)
    return width, height, pixels


def inspect_frame(
    path: Path,
    expected: tuple[int, int] | None = None,
    luminance_threshold: float = 3.0,
    black_fraction_threshold: float = 0.995,
) -> dict:
    width, height, pixels = _png_pixels(path)
    if expected and (width, height) != expected:
        raise ValueError(f"dimensions are {width}x{height}, expected {expected[0]}x{expected[1]}")
    luminances = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in pixels]
    dark_fraction = sum(value <= luminance_threshold for value in luminances) / len(luminances)
    return {
        "width": width,
        "height": height,
        "mean_luminance": sum(luminances) / len(luminances),
        "dark_pixel_fraction": dark_fraction,
        "nearly_black": dark_fraction >= black_fraction_threshold,
    }
