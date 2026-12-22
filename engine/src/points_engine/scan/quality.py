#!/usr/bin/env python3
"""The quality map (2026-12-12): where the result is strong and where it falls short, area by area.

Three rasters on one grid (cells of one metre, in the cloud's own coordinate system and units),
and a short record:
  quality_density.tif             points per square unit (foot or metre)
  quality_ground_vs_reference.tif the scans' ground minus the reference ground (the airborne
                                  ground, corrected by surveyed points where there are any):
                                  + is the scan standing high. Empty where either has no ground.
  quality_scans_disagree.tif      where two or more scans cover the same ground: how far apart
                                  their grounds are. Only written when there are several scans.
  quality.json                    the shares (ground within 1 ft of the reference, and so on)

It changes nothing: it reads the finished cloud (the as-measured one classification reads, whose
Point Source ID is the scan's number) and the reference ground of one work folder.
Usage: python -m points_engine.scan.quality --cloud <cloud_asmeasured.laz> --work <a scan's work> --out <folder>
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .common import plain
from .shear import scan_ground

CELL_M = 1.0
FT = 0.3048


def grid_median(x, y, z, shape):
    """Median of z in each cell (x, y already cell indices); NaN where empty."""
    key = y.astype(np.int64) * shape[1] + x
    order = np.lexsort((z, key))
    key, z = key[order], z[order]
    first = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    count = np.diff(np.r_[first, len(key)])
    out = np.full(shape[0] * shape[1], np.nan)
    out[key[first]] = z[first + count // 2]
    return out.reshape(shape)


def write_tif(path, values, x0, y1, cell, wkt, what):
    """values[row 0] is the south row: flipped so the file is north-up."""
    from osgeo import gdal, osr

    gdal.UseExceptions()
    h, w = values.shape
    ds = gdal.GetDriverByName("GTiff").Create(str(path), w, h, 1, gdal.GDT_Float32, ["COMPRESS=DEFLATE"])
    ds.SetGeoTransform((x0, cell, 0, y1, 0, -cell))
    if wkt:
        srs = osr.SpatialReference()
        srs.ImportFromWkt(wkt)
        ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(-9999.0)
    band.SetDescription(what)
    band.WriteArray(np.where(np.isfinite(values), values, -9999.0)[::-1].astype(np.float32))
    ds = None
    return str(path)


def measure(xyz_m, source, ref_m=None):
    """The grids, from points in metres: xyz_m (n, 3), each point's scan number, and the reference
    ground's points in the same frame (or None). Returns (dict of grids with row 0 south, x0, y0)."""
    x0, y0 = np.floor(xyz_m[:, 0].min()), np.floor(xyz_m[:, 1].min())
    w = int((xyz_m[:, 0].max() - x0) / CELL_M) + 1
    h = int((xyz_m[:, 1].max() - y0) / CELL_M) + 1
    ix, iy = ((xyz_m[:, 0] - x0) / CELL_M).astype(int), ((xyz_m[:, 1] - y0) / CELL_M).astype(int)
    density = np.bincount(iy * w + ix, minlength=h * w).reshape(h, w).astype(float)
    density[density == 0] = np.nan
    grounds = []
    for s in np.unique(source):
        m = source == s
        if m.sum() < 1000:
            continue
        g, gx, gy = scan_ground(xyz_m[m])
        full = np.full((h, w), np.nan)
        r0, c0 = int(round(gy - y0)), int(round(gx - x0))
        part = g[: h - r0, : w - c0]
        full[r0 : r0 + part.shape[0], c0 : c0 + part.shape[1]] = part
        grounds.append(full)
    out = {"density": density}
    if not grounds:
        return out, x0, y0
    stack = np.array(grounds)
    have = np.isfinite(stack)
    n = have.sum(0)
    ground = np.full((h, w), np.nan)
    ground[n > 0] = np.nanmedian(stack[:, n > 0], axis=0)
    out["ground"] = ground
    if len(grounds) > 1:
        gap = np.where(have, stack, -np.inf).max(0) - np.where(have, stack, np.inf).min(0)
        out["disagree"] = np.where(n >= 2, gap, np.nan)
    if ref_m is not None and len(ref_m):
        rx, ry = ((ref_m[:, 0] - x0) / CELL_M).astype(int), ((ref_m[:, 1] - y0) / CELL_M).astype(int)
        ok = (ref_m[:, 0] >= x0) & (ref_m[:, 1] >= y0) & (rx < w) & (ry < h)
        ref = grid_median(rx[ok], ry[ok], ref_m[ok, 2], (h, w))
        out["vs_reference"] = ground - ref
    return out, x0, y0


def shares(grids):
    """The record: plain numbers a person can read."""
    rec = {"cell_m": CELL_M, "cells_with_points": int(np.isfinite(grids["density"]).sum())}
    if "vs_reference" in grids:
        d = grids["vs_reference"][np.isfinite(grids["vs_reference"])]
        if len(d):
            rec["ground_vs_reference"] = {
                "cells": int(len(d)),
                "median_ft": round(float(np.median(d)) / FT, 2),
                "within_half_ft_pct": round(100 * float(np.mean(np.abs(d) <= 0.5 * FT)), 1),
                "within_1_ft_pct": round(100 * float(np.mean(np.abs(d) <= FT)), 1),
                "more_than_2_ft_pct": round(100 * float(np.mean(np.abs(d) > 2 * FT)), 1),
            }
    if "disagree" in grids:
        d = grids["disagree"][np.isfinite(grids["disagree"])]
        if len(d):
            rec["scans_disagree"] = {
                "cells_covered_by_several": int(len(d)),
                "median_ft": round(float(np.median(d)) / FT, 2),
                "within_half_ft_pct": round(100 * float(np.mean(d <= 0.5 * FT)), 1),
                "more_than_1_ft_pct": round(100 * float(np.mean(d > FT)), 1),
            }
    return rec


def main():
    import laspy
    from pyproj import CRS, Transformer

    ap = argparse.ArgumentParser(description="The quality map of a finished site")
    ap.add_argument("--cloud", type=Path, required=True, help="the as-measured cloud (Point Source ID = scan)")
    ap.add_argument("--work", type=Path, help="a scan's work folder: its airborne scan and surveyed points")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    las = laspy.read(args.cloud)
    crs = las.header.parse_crs()
    if crs is None:
        raise SystemExit(f"{args.cloud.name} has no coordinate system, so no map can be made of it")
    h_crs = crs.sub_crs_list[0] if crs.is_compound else crs
    hu = h_crs.axis_info[0].unit_conversion_factor
    vu = (crs.sub_crs_list[1] if crs.is_compound else crs).axis_info[-1].unit_conversion_factor
    X, Y, Z = np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)
    ox, oy = np.floor(X.min()), np.floor(Y.min())
    xyz_m = np.c_[(X - ox) * hu, (Y - oy) * hu, Z * vu]
    source = np.asarray(las.point_source_id)
    ref_m, ref_info = None, None
    if args.work and (args.work / "3dep").exists():
        from .common import placement
        from .reference import ground as reference_ground

        utm = placement(args.work)["utm_epsg"]
        to_utm = Transformer.from_crs(h_crs, CRS.from_epsg(utm), always_xy=True)
        cx, cy = to_utm.transform([X.min(), X.max(), X.min(), X.max()], [Y.min(), Y.min(), Y.max(), Y.max()])
        G, ref_info = reference_ground(
            args.work, np.array([min(cx), min(cy)]) - 5, np.array([max(cx), max(cy)]) + 5, utm
        )
        if len(G):
            gx, gy = Transformer.from_crs(CRS.from_epsg(utm), h_crs, always_xy=True).transform(G[:, 0], G[:, 1])
            ref_m = np.c_[(np.asarray(gx) - ox) * hu, (np.asarray(gy) - oy) * hu, G[:, 2]]
    grids, x0, y0 = measure(xyz_m, source, ref_m)
    cell = CELL_M / hu
    left, top = ox + x0 / hu, oy + y0 / hu + grids["density"].shape[0] * cell
    wkt = h_crs.to_wkt()
    unit = "ft" if abs(vu - 1) > 0.01 else "m"
    files = {
        "density": write_tif(
            args.out / "quality_density.tif",
            grids["density"] / (cell * cell),
            left,
            top,
            cell,
            wkt,
            f"points per square {unit}",
        )
    }
    if "vs_reference" in grids:
        files["ground_vs_reference"] = write_tif(
            args.out / "quality_ground_vs_reference.tif",
            grids["vs_reference"] / vu,
            left,
            top,
            cell,
            wkt,
            f"scan ground minus reference ground ({unit}); + is the scan high",
        )
    if "disagree" in grids:
        files["scans_disagree"] = write_tif(
            args.out / "quality_scans_disagree.tif",
            grids["disagree"] / vu,
            left,
            top,
            cell,
            wkt,
            f"how far apart the scans' grounds are ({unit})",
        )
    rec = shares(grids)
    rec.update(
        files=files,
        scans=[int(s) for s in np.unique(source)],
        reference=ref_info,
        note=None if ref_m is not None else "no airborne scan was given, so the ground is not compared",
    )
    (args.out / "quality.json").write_text(json.dumps(rec, indent=1, default=plain))
    print(json.dumps(rec, indent=1, default=plain))


if __name__ == "__main__":
    main()
