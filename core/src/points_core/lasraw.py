"""Reading points into numpy without laspy (which QGIS doesn't ship).

PDAL writes the points the core needs as an uncompressed LAS 1.4 file in point format 6 with
float64 extra dimensions (`pipelines.points_las`); this reads that file's fixed-size records
straight into arrays. Only that layout is read: anything else is refused with a plain message.
"""

from __future__ import annotations

import struct

import numpy as np

FORMAT6_BYTES = 30  # the core of a point format 6 record


def read(path, extra: tuple = ()) -> dict:
    """{dimension: array} from an uncompressed LAS 1.4 file of point format 6 whose extra bytes are
    the float64 dimensions named in `extra`, in that order. X, Y, Z (scaled), ReturnNumber,
    NumberOfReturns, Classification, GpsTime and ScanAngle (degrees) are always given."""
    with open(path, "rb") as f:
        head = f.read(375)
        if head[:4] != b"LASF":
            raise ValueError(f"{path} isn't a LAS file.")
        major, minor = head[24], head[25]
        offset = struct.unpack_from("<I", head, 96)[0]
        fmt = head[104] & 0x3F
        size = struct.unpack_from("<H", head, 105)[0]
        if (major, minor) != (1, 4) or fmt != 6:
            raise ValueError(f"{path} is LAS {major}.{minor} format {fmt}; expected 1.4 format 6.")
        count = struct.unpack_from("<Q", head, 247)[0]
        scale = struct.unpack_from("<3d", head, 131)
        off = struct.unpack_from("<3d", head, 155)
        if size != FORMAT6_BYTES + 8 * len(extra):
            raise ValueError(f"{path}: records of {size} bytes; expected {FORMAT6_BYTES + 8 * len(extra)}.")
        f.seek(offset)
        raw = np.fromfile(f, dtype=np.uint8, count=count * size)
    if raw.size < count * size:
        raise ValueError(f"{path} ends early: {raw.size // size:,} of {count:,} points.")
    fields = [
        ("X", "<i4"),
        ("Y", "<i4"),
        ("Z", "<i4"),
        ("intensity", "<u2"),
        ("returns", "u1"),
        ("flags", "u1"),
        ("Classification", "u1"),
        ("user", "u1"),
        ("angle", "<i2"),
        ("source", "<u2"),
        ("gps", "<f8"),
    ] + [(name, "<f8") for name in extra]
    rec = raw.view(np.dtype(fields))
    out = {
        "X": rec["X"] * scale[0] + off[0],
        "Y": rec["Y"] * scale[1] + off[1],
        "Z": rec["Z"] * scale[2] + off[2],
        "ReturnNumber": (rec["returns"] & 0x0F).astype(np.float64),
        "NumberOfReturns": (rec["returns"] >> 4).astype(np.float64),
        "Classification": rec["Classification"].astype(np.float64),
        "PointSourceId": rec["source"].astype(np.float64),
        "GpsTime": rec["gps"].astype(np.float64),
        "ScanAngle": rec["angle"] * 0.006,
    }
    for name in extra:
        out[name] = rec[name].astype(np.float64)
    return out


def write(path, x, y, z, classification, wkt: str = ""):
    """A plain LAS 1.4 file, point format 6, with the CRS as WKT: what roofer reads (it needs the
    points' classes: 2 ground, 6 building)."""
    n = len(x)
    xyz = np.c_[x, y, z].astype(np.float64)
    off = np.floor(xyz.min(0)) if n else np.zeros(3)
    scale = (0.001, 0.001, 0.001)
    wkt_bytes = (wkt.encode() + b"\0") if wkt else b""
    vlr = b""
    if wkt_bytes:  # LASF_Projection 2112: OGC WKT
        vlr = struct.pack("<H16sHH32s", 0, b"LASF_Projection", 2112, len(wkt_bytes), b"WKT") + wkt_bytes
    header_size, rec = 375, FORMAT6_BYTES
    offset = header_size + len(vlr)
    mins, maxs = (xyz.min(0), xyz.max(0)) if n else (np.zeros(3), np.zeros(3))
    h = bytearray(header_size)
    h[0:4] = b"LASF"
    struct.pack_into("<H", h, 6, 0x10 if wkt_bytes else 0)  # global encoding: WKT
    h[24], h[25] = 1, 4
    h[26:58] = b"RidgePoints".ljust(32, b"\0")
    h[58:90] = b"RidgePoints".ljust(32, b"\0")
    struct.pack_into("<H", h, 94, header_size)
    struct.pack_into("<I", h, 96, offset)
    struct.pack_into("<I", h, 100, 1 if vlr else 0)
    h[104] = 6
    struct.pack_into("<H", h, 105, rec)
    struct.pack_into("<3d", h, 131, *scale)
    struct.pack_into("<3d", h, 155, *off)
    struct.pack_into("<6d", h, 179, maxs[0], mins[0], maxs[1], mins[1], maxs[2], mins[2])
    struct.pack_into("<Q", h, 247, n)
    dt = np.dtype([("X", "<i4"), ("Y", "<i4"), ("Z", "<i4"), ("intensity", "<u2"), ("returns", "u1"),
                   ("flags", "u1"), ("Classification", "u1"), ("user", "u1"), ("angle", "<i2"),
                   ("source", "<u2"), ("gps", "<f8")])  # fmt: skip
    pts = np.zeros(n, dt)
    q = np.round((xyz - off) / scale).astype(np.int64)
    pts["X"], pts["Y"], pts["Z"] = q[:, 0], q[:, 1], q[:, 2]
    pts["returns"] = 0x11  # return 1 of 1
    pts["Classification"] = np.asarray(classification, dtype=np.uint8)
    with open(path, "wb") as f:
        f.write(bytes(h))
        f.write(vlr)
        f.write(pts.tobytes())
