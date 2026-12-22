"""Transform points picked in the panel, saved as a GeoPackage of their own (Fen 261220: "it should still save a
geopackage of them linked to the point cloud"): the layer a person would make by hand, one point per spot with its
name in Type: S1, S2 … on the scan as it is, D1, D2 … where those spots really are.
"""

from __future__ import annotations

import time
from pathlib import Path

from .layout import safe_code

FOLDER = "Transform Points"  # in the project's ground scan folder, on top: a person opens these
LAYER = "transform_points"


def file_for(ground_folder, scan: str) -> Path:
    """Where a scan's picked points go: <ground scans' folder>/Transform Points/Transform Points_<scan>_<YYMMDD>.gpkg,
    with _2, _3 … when it was picked before that day (an earlier set is never written over)."""
    folder = Path(ground_folder) / FOLDER
    stem = f"{FOLDER}_{safe_code(scan)}_{time.strftime('%y%m%d')}"
    path, n = folder / f"{stem}.gpkg", 1
    while path.exists():
        n += 1
        path = folder / f"{stem}_{n}.gpkg"
    return path


def write(path, source: list, destination: list, epsg: int, scan: str = "", on: str = "") -> Path:
    """The points as a layer. source, destination: [(x, y)] in order, as many of one as of the other. epsg: the
    coordinate system the D points are in (the S points are in it too, or in the scan's own local feet when it has no
    place on the map yet, as when a person picks them into one layer). on: the file the S points were picked on."""
    from osgeo import ogr, osr

    if len(source) != len(destination) or not source:
        raise ValueError(f"{len(source)} S points and {len(destination)} D points: each S needs its D.")
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(int(epsg))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    if ds is None:
        raise OSError(f"{path} couldn't be written")
    lyr = ds.CreateLayer(LAYER, srs, ogr.wkbPoint)
    for name, width in (("Type", 8), ("scan", 80), ("picked_on", 120)):
        f = ogr.FieldDefn(name, ogr.OFTString)
        f.SetWidth(width)
        lyr.CreateField(f)
    for kind, points in (("S", source), ("D", destination)):
        for i, (x, y) in enumerate(points, start=1):
            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetField("Type", f"{kind}{i}")
            f.SetField("scan", scan)
            f.SetField("picked_on", Path(on).name if kind == "S" else "the map")
            f.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT ({x!r} {y!r})"))
            lyr.CreateFeature(f)
    ds = None
    return path


class Picks:
    """The points picked so far, and which is next: S1 … Sn on the scan, then D1 … Dn at the same spots on the map."""

    def __init__(self, pairs: int = 2):
        self.pairs, self.s, self.d = max(1, int(pairs)), [], []

    def set_pairs(self, n: int):
        """How many pairs: never fewer than the S points there are already once the D points have begun."""
        self.pairs = max(1, int(n), len(self.s) if self.d else 0)
        if not self.d:
            del self.s[self.pairs :]

    @property
    def next(self) -> str:
        """The name of the point to pick now ("" when every pair is picked)."""
        if len(self.s) < self.pairs:
            return f"S{len(self.s) + 1}"
        return f"D{len(self.d) + 1}" if len(self.d) < self.pairs else ""

    @property
    def on_scan(self) -> bool:
        return self.next.startswith("S")

    def add(self, x: float, y: float) -> str:
        """The next point; returns its name."""
        name = self.next
        if name:
            (self.s if name[0] == "S" else self.d).append((float(x), float(y)))
        return name

    def undo(self) -> str:
        """The last point taken back; returns its name ("" when there is none)."""
        if self.d:
            self.d.pop()
            return f"D{len(self.d) + 1}"
        if self.s:
            self.s.pop()
            return f"S{len(self.s) + 1}"
        return ""

    def apart(self) -> list:
        """[(pair, pair, how far apart on the scan, on the map)] for the pairs picked so far: the same two spots
        should be as far apart on both (a scan's own feet and the map's differ by far less than a click)."""
        import math

        n = len(self.d)
        return [
            (i + 1, j + 1, math.dist(self.s[i], self.s[j]), math.dist(self.d[i], self.d[j]))
            for i in range(n)
            for j in range(i + 1, n)
        ]
