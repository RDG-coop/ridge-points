"""LAS/LAZ/COPC header facts and a fingerprint, without reading any points.

From Ridge (ridge_core/pointclouds.py: read_header, fingerprint), in plain Python so it works in
any QGIS. The CRS is returned as WKT, from whichever of the three places the file keeps it (WKT in the
header, WKT in a record at the end of the file, or the older GeoTIFF keys: `geokeys`);
`points_core.units` reads its units.
"""

from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LasHeader:
    """What a LAS/LAZ/COPC file says about itself."""

    path: str
    version: str
    point_format: int
    point_count: int
    mins: tuple
    maxs: tuple
    wkt: str | None
    copc: bool
    size_bytes: int
    scales: tuple = (0.01, 0.01, 0.01)

    @property
    def name(self) -> str:
        """The file's name, for messages."""
        return Path(self.path).name

    @property
    def area(self) -> float:
        """Area of the bounding box (CRS units squared)."""
        return max(self.maxs[0] - self.mins[0], 0.0) * max(self.maxs[1] - self.mins[1], 0.0)


def read_header(path) -> LasHeader:
    """Read a LAS/LAZ/COPC header (no points are decompressed). Raises ValueError for other files."""
    path = str(path)
    with open(path, "rb") as f:
        h = f.read(375)
        if h[:4] != b"LASF":
            raise ValueError(f"{Path(path).name} is not a LAS/LAZ point cloud file")
        major, minor = h[24], h[25]
        header_size, _offset_points, n_vlrs = struct.unpack_from("<HIi", h, 94)
        fmt = h[104] & 0x3F
        legacy_count = struct.unpack_from("<I", h, 107)[0]
        scales = struct.unpack_from("<3d", h, 131)
        maxx, minx, maxy, miny, maxz, minz = struct.unpack_from("<6d", h, 179)
        count = legacy_count
        if (major, minor) >= (1, 4):
            count = struct.unpack_from("<Q", h, 247)[0] or legacy_count
        f.seek(header_size)
        wkt, copc, keys = None, False, {}
        for _ in range(max(n_vlrs, 0)):
            vh = f.read(54)
            if len(vh) < 54:
                break
            user = vh[2:18].split(b"\0")[0].decode("ascii", "ignore")
            rec_id, length = struct.unpack_from("<HH", vh, 18)
            data = f.read(length)
            if user == "copc" and rec_id == 1:
                copc = True
            if user == "LASF_Projection" and rec_id == 2112:
                wkt = data.split(b"\0")[0].decode("utf-8", "ignore").strip() or None
            if user == "LASF_Projection" and rec_id in (34735, 34736, 34737):
                keys[rec_id] = data
        if wkt is None and (major, minor) >= (1, 4):  # at the end of the file (USGS's Massachusetts tiles)
            start, n_evlrs = struct.unpack_from("<QI", h, 235)
            f.seek(start)
            for _ in range(n_evlrs if start else 0):
                vh = f.read(60)
                if len(vh) < 60:
                    break
                user = vh[2:18].split(b"\0")[0].decode("ascii", "ignore")
                rec_id, length = struct.unpack_from("<HQ", vh, 18)
                if user == "LASF_Projection" and rec_id == 2112:
                    wkt = f.read(length).split(b"\0")[0].decode("utf-8", "ignore").strip() or None
                    break
                f.seek(length, 1)
    if wkt is None and 34735 in keys:
        from .geokeys import to_wkt

        wkt = to_wkt(keys[34735], keys.get(34736, b""), keys.get(34737, b""))
    return LasHeader(
        path=path,
        version=f"{major}.{minor}",
        point_format=fmt,
        point_count=int(count),
        mins=(minx, miny, minz),
        maxs=(maxx, maxy, maxz),
        wkt=wkt,
        copc=copc,
        size_bytes=os.path.getsize(path),
        scales=scales,
    )


def fingerprint(path) -> str:
    """Fast fingerprint for very large files: size plus 33 evenly spaced 128 KB samples (about
    4 MB read, whatever the file size). Detects a replaced or rewritten file."""
    size = os.path.getsize(path)
    h = hashlib.sha256(str(size).encode())
    block = 1 << 17
    with open(path, "rb") as f:
        for k in range(33):
            f.seek(min(int(size * k / 32), max(0, size - block)))
            h.update(f.read(block))
    return h.hexdigest()


def copc_times(path) -> tuple | None:
    """(first, last) of the points' GpsTime, from a COPC file's own info record (the copc 1.0 specification: always
    the first record after the header), without reading a point. None for any other file."""
    try:
        with open(path, "rb") as f:
            head = f.read(589)
    except OSError:
        return None
    if len(head) < 589 or head[:4] != b"LASF" or head[377:381] != b"copc":
        return None
    return struct.unpack_from("<2d", head, 429 + 56)
