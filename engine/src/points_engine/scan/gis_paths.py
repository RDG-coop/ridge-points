"""The scanner's walking path as a GIS layer: a GeoPackage next to the cloud (Fen, 2026-12-09:
"export a shapefile of the path the scan took as a geopackage next to the scan").

One line per minute of the walk, so QGIS can colour or label by time; attributes: scan, minute,
start and end time (UTC). Written with GDAL's ogr2ogr (installed on the machine) from a GeoJSON,
in the same coordinate system as the cloud next to it. Without ogr2ogr only the GeoJSON is
written (QGIS reads that too).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np


def minute_lines(t, XY, scan, every=10):
    """GeoJSON features: one LineString per minute of the walk. XY are output coordinates."""
    feats = []
    t, XY = t[::every], XY[::every]
    for m in range(int((t[-1] - t[0]) // 60) + 1):
        k = (t >= t[0] + m * 60) & (t <= t[0] + (m + 1) * 60 + every * 0.1)
        if k.sum() < 2:
            continue
        iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(s)))
        feats.append({"type": "Feature",
                      "properties": {"scan": scan, "minute": m, "start_utc": iso(t[k][0]),
                                     "end_utc": iso(t[k][-1])},
                      "geometry": {"type": "LineString",
                                   "coordinates": np.round(XY[k], 3).tolist()}})
    return feats


def write_layer(feats, out_gpkg: Path, epsg=None, layer="path"):
    """Write features (coordinates already in EPSG `epsg`, or local with epsg None) as a
    GeoPackage; returns the files written."""
    gj = out_gpkg.with_suffix(".geojson")
    fc = {"type": "FeatureCollection", "features": feats}
    gj.write_text(json.dumps(fc))
    if shutil.which("ogr2ogr") is None:
        return [gj]
    if out_gpkg.exists():
        out_gpkg.unlink()
    cmd = ["ogr2ogr", "-f", "GPKG", str(out_gpkg), str(gj), "-nln", layer]
    if epsg:
        cmd += ["-a_srs", f"EPSG:{epsg}"]
    subprocess.run(cmd, check=True, capture_output=True)
    gj.unlink()  # GeoJSON without a CRS member would be read as WGS84: keep only the GeoPackage
    return [out_gpkg]


def scan_path_local(work: Path):
    """(times, path) in this scan's own local metres (as its cloud)."""
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    T = np.array(geo["T_utm_map"])
    d = np.loadtxt(work / "trajectory" / "poses.tum", comments="#")
    return d[:, 0], d[:, 1:4] @ T[:3, :3].T + T[:3, 3] - np.array(geo["local_origin_utm"])
