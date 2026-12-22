#!/usr/bin/env python3
"""Stage 3d, DEM height: the scan's height from a bare-earth DEM (GeoTIFF), 2026-12-09.

Like align3dep's height-only check (D30), but from a DEM file such as the state lidar DEM Fen
supplied for Longwalk (MassGIS 2024, 0.5 m cells, NAD83(2011) / Massachusetts ftUS, NAVD88 feet):
Longwalk's GNSS placement sat 14 ft (median) below it. At the current horizontal placement
(GNSS, or 3DEP when accepted), our ground (per 1 m cell the lowest upward-facing point, so grass
tops, car roofs and roofs count less) is compared with the DEM under it; the most common
difference, refined by the median near it, is the height correction. ACCEPTED with 1,000 or
more cells compared, the middle half of the differences within 0.5 m (sloping ground under a
horizontal error widens it), and 80 % of all differences within 2 m (else the height drifts
along the path, and one correction would be wrong in most places: the path needs fixing). The exports then use it (common.placement: source
"<horizontal>_dem_height").

Heights: the DEM is taken as orthometric (NAVD88) in its own vertical unit (GDAL's "Unit Type",
else the horizontal CRS's unit); our heights are ellipsoidal, so the scanner's geoid separation
(--raw gga.txt, as the export uses, D34) is applied.

Writes <work>/dem/: DONE.json (the report), correction.json (height-only, UTM).
Usage: python -m points_engine.scan.dem_height --work <work> --dem <GeoTIFF> [--raw <scan folder>]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from pyproj import CRS, Transformer

from .colorize import read_ply
from .common import Stage, local_to_utm, placement


def read_dem(path: Path):
    """(array, geotransform, CRS, vertical metres per unit, nodata) via GDAL's command tools."""
    info = json.loads(subprocess.run(["gdalinfo", "-json", str(path)], capture_output=True,
                                     text=True, check=True).stdout)
    gt = info["geoTransform"]
    crs = CRS.from_wkt(info["coordinateSystem"]["wkt"])
    band = info["bands"][0]
    nodata = band.get("noDataValue")
    unit = (band.get("unit") or "").lower()
    if "foot" in unit or "feet" in unit or unit in ("ft", "us-ft"):
        vm = 0.304800609601219 if "survey" in unit or "us" in unit else 0.3048
    elif unit in ("m", "metre", "meter", "metres", "meters"):
        vm = 1.0
    else:
        vm = crs.axis_info[0].unit_conversion_factor
    nx, ny = info["size"]
    with tempfile.TemporaryDirectory() as d:
        raw = Path(d) / "dem.bil"
        subprocess.run(["gdal_translate", "-q", "-of", "ENVI", "-ot", "Float32", str(path),
                        str(raw)], check=True)
        A = np.fromfile(raw, dtype="<f4").reshape(ny, nx)
    return A, gt, crs, vm, nodata, unit or None


def main():
    ap = argparse.ArgumentParser(description="Stage 3d: height from a DEM")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--dem", type=Path, required=True)
    ap.add_argument("--raw", type=Path, help="scan folder (gga.txt: geoid separation)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "dem")
    if stage.done() and not args.force:
        print(f"dem already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    for old in ("correction.json",):
        (out / old).unlink(missing_ok=True)
    from .export_geo import geoid_separation
    N = geoid_separation(args.raw) or 0.0
    place = placement(args.work, use_dem=False)
    if not place.get("utm_epsg"):
        raise SystemExit("this scan has no map position (no GNSS): a DEM cannot set its height")
    A, gt, crs, vm, nodata, unit = read_dem(args.dem)
    r = read_ply(args.work / "clean" / "cloud_clean_local.ply")
    up = np.abs(r["nz"]) > 0.9
    P = np.c_[r["x"], r["y"], r["z"]][up].astype(np.float64)
    U = local_to_utm(P, place)
    x, y = Transformer.from_crs(f"EPSG:{place['utm_epsg']}", crs, always_xy=True).transform(
        U[:, 0], U[:, 1])
    z = U[:, 2] - N  # our elevation, metres
    # the lowest upward-facing point per 1 m cell
    key = np.floor(np.c_[U[:, 0], U[:, 1]]).astype(np.int64)
    k = key[:, 0] * 10_000_000 + key[:, 1]
    o = np.lexsort((z, k))
    first = np.r_[True, k[o][1:] != k[o][:-1]]
    sel = o[first]
    j = ((x[sel] - gt[0]) / gt[1]).astype(int)
    i = ((y[sel] - gt[3]) / gt[5]).astype(int)
    ok = (i >= 0) & (i < A.shape[0]) & (j >= 0) & (j < A.shape[1])
    dem = A[i[ok], j[ok]].astype(np.float64)
    good = np.isfinite(dem) & ((nodata is None) | (dem != (nodata if nodata is not None else 0)))
    d = z[sel][ok][good] - dem[good] * vm
    report = {"dem": str(args.dem), "dem_crs": crs.name, "dem_vertical_unit": unit,
              "geoid_separation_m": N, "horizontal_from": place["source"],
              "cells_compared": int(len(d))}
    if len(d) < 1000:
        report.update({"accepted": False, "why": "fewer than 1,000 ground cells over the DEM"})
        print(json.dumps(stage.finish(report), indent=1))
        return
    hist, edges = np.histogram(d, bins=np.arange(d.min(), d.max() + 0.05, 0.05))
    mode = edges[hist.argmax()] + 0.025
    near = d[np.abs(d - mode) < 0.5]
    iqr = np.percentile(near, [25, 75])
    dz = float(np.median(near))
    p10, p90 = np.percentile(d, [10, 90])
    checks = {"middle_half_within_0.5m": bool(iqr[1] - iqr[0] <= 0.5),
              # one correction fits the whole scan only if the differences agree overall: a wide
              # spread is height drift along the path (old Longwalk: 3-30 ft), not a placement
              # error, and one shift would be wrong almost everywhere
              "consistent_over_scan_p10_p90_within_2m": bool(p90 - p10 <= 2.0)}
    accepted = all(checks.values())
    H = np.eye(4)
    H[2, 3] = -dz
    (out / "correction.json").write_text(json.dumps(
        {"correction_utm_height": H.tolist(), "accepted": accepted}, indent=1))
    report.update({"accepted": accepted, "checks": checks, "up_m": round(-dz, 3), "up_ft": round(-dz / 0.3048, 2),
                   "difference_iqr_m": np.round(iqr, 3).tolist(),
                   "all_differences_p10_p90_m": np.round(np.percentile(d, [10, 90]), 2).tolist(),
                   "note": "a wide p10-p90 with a narrow middle half means the height drifts "
                           "along the walk (the path), not a placement error"})
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
