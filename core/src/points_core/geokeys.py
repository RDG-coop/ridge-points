"""A coordinate system kept as GeoTIFF keys (LAS 1.0 to 1.3 files: older state and USGS tiles, many programs'
exports), as WKT. GDAL already reads those keys, in GeoTIFFs: the file's own three records are put in a
one-pixel TIFF in memory and GDAL is asked what it says, so every case GDAL knows (codes, systems spelled out
key by key, vertical systems) is read the same way.
"""

from __future__ import annotations

import struct


def _tiff(directory: bytes, doubles: bytes, text: bytes) -> bytes:
    """A one-pixel TIFF carrying the three GeoTIFF records."""
    tags = [(256, 3, 1), (257, 3, 1), (258, 3, 8), (259, 3, 1), (262, 3, 1), (273, 4, 8), (277, 3, 1), (278, 3, 1)]
    tags = [(t, kind, 1, struct.pack("<I", v)) for t, kind, v in tags]  # (little-endian: a short comes first)
    tags.append((279, 4, 1, struct.pack("<I", 1)))
    for tag, kind, size, data in ((34735, 3, 2, directory), (34736, 12, 8, doubles), (34737, 2, 1, text)):
        if len(data) >= size:
            tags.append((tag, kind, len(data) // size, data[: len(data) // size * size]))
    at = 16 + 2 + 12 * len(tags) + 4
    rows, extra = b"", b""
    for tag, kind, count, data in tags:
        if len(data) > 4:
            rows += struct.pack("<HHII", tag, kind, count, at + len(extra))
            extra += data + b"\0" * (len(data) % 2)
        else:
            rows += struct.pack("<HHI", tag, kind, count) + data.ljust(4, b"\0")
    head = b"II*\0" + struct.pack("<I", 16) + b"\0" * 8
    return head + struct.pack("<H", len(tags)) + rows + b"\0" * 4 + extra


def to_wkt(directory: bytes, doubles: bytes = b"", text: bytes = b"") -> str | None:
    """The keys' coordinate system as WKT, its vertical system with it when they name one; None when they say
    nothing GDAL can read."""
    from osgeo import gdal

    name = "/vsimem/ridge_points_geokeys.tif"
    old = gdal.GetThreadLocalConfigOption("GTIFF_REPORT_COMPD_CS")
    gdal.SetThreadLocalConfigOption("GTIFF_REPORT_COMPD_CS", "YES")
    gdal.FileFromMemBuffer(name, _tiff(directory, doubles, text))
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    try:
        ds = gdal.Open(name)
        wkt = ds.GetProjection() if ds is not None else ""
        ds = None
    except RuntimeError:
        wkt = ""
    finally:
        gdal.PopErrorHandler()
        gdal.Unlink(name)
        gdal.SetThreadLocalConfigOption("GTIFF_REPORT_COMPD_CS", old)
    return wkt if wkt and not wkt.startswith(("LOCAL_CS", "ENGCRS")) else None
