#!/usr/bin/env python3
"""GIS files for a merged site: the combined cloud, each scan on its own, and the walking paths
(Fen, 2026-12-09: "GIS files for each, with the consolidated scan, as well as each individual
scan, so I can analyse").

Reads a merge_scans output folder (its DONE.json names the anchor and the scans, and holds
transform_<scan>.npy) and each scan's work folder. Writes <merge>/gis/:
  merged_asmeasured.laz  every placed scan as measured (strays removed, nothing moved or
                    smoothed), point_source_id = scan number: the cloud Ridge Points classifies
  merged.laz        every point of the combined cloud (smoothed); point_source_id = scan number (the
                    legend is in README.txt and gis.json), so QGIS can filter or colour by scan
  scan_<n>_<name>.laz  each placed scan on its own, ALL its cleaned points (not only those the
                    merge kept), in the same position as in merged.laz, so they overlay
  paths.gpkg        the walking paths, one line per scan and minute, same coordinates as the
                    clouds
  unplaced_<name>_local_ft.laz  a scan the merge could not place, in its own local feet
  README.txt, gis.json
Coordinates: when the anchor scan is placed (GNSS, or 3DEP), the anchor's map placement and its
output CRS (state plane, US survey feet); every scan shares the anchor's placement error, while
the scans agree with each other far better (the merge report). When the anchor has no GNSS:
local feet (international foot, 0.3048 m), no CRS, Z up, origin at the anchor's middle; the
paths then are in the same local feet (load them in QGIS without a CRS).
Usage: python -m points_engine.scan.gis_export --merge <merge folder> --works <work folders...>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from pyproj import CRS, Transformer

from . import gis_paths
from .colorize import point_times, read_ply

FT = 1 / 0.3048


def las_write(path, xyz, rgb, source=None, crs=None, seen=None):
    """seen: when each point was seen, in seconds since its scan's walk began, written as its GpsTime."""
    import laspy
    hdr = laspy.LasHeader(point_format=7, version="1.4")  # WKT CRS (see colorize.write_las)
    hdr.offsets = np.floor(xyz.min(0))
    hdr.scales = [0.001, 0.001, 0.001]
    if crs is not None:
        hdr.add_crs(crs)
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    las.red, las.green, las.blue = (rgb.astype(np.uint16) * 257).T
    if source is not None:
        las.point_source_id = source.astype(np.uint16)
    if seen is not None:
        las.gps_time = seen.astype(np.float64)
    las.write(path)


class Frame:
    """merged local metres -> output coordinates (map CRS or local feet)."""

    def __init__(self, anchor: Path, raw=None):
        geo = json.loads((anchor / "georeference" / "transform.json").read_text())
        self.placed = bool(geo.get("utm_epsg")) or (anchor / "ties" / "placement.json").exists()
        if self.placed:
            from .common import placement
            self.place = placement(anchor)
            self.crs = CRS.from_epsg(self.place["out_epsg"])
            self.to_out = Transformer.from_crs(f"EPSG:{self.place['utm_epsg']}", self.crs,
                                               always_xy=True)
            self.to_wgs = Transformer.from_crs(f"EPSG:{self.place['utm_epsg']}", "EPSG:4326",
                                               always_xy=True)
            self.unit = self.crs.axis_info[0].unit_conversion_factor
            from .export_geo import geoid_separation
            self.N = geoid_separation(raw)
            pj = anchor / "export" / "placement.json"
            if self.N is None and pj.exists():  # what the export used (D34)
                self.N = json.loads(pj.read_text()).get("geoid_separation_m")
        else:
            self.crs = None

    def out(self, P):
        if not self.placed:
            return P * FT
        from .common import local_to_utm
        U = local_to_utm(P, self.place)
        x, y = self.to_out.transform(U[:, 0], U[:, 1])
        z = U[:, 2] - (self.N or 0.0)  # elevation (D34) when the separation is known
        return np.c_[x, y, z / self.unit]

    def to_local(self, X):
        """The inverse of out(): file coordinates (feet) -> merged local metres."""
        X = np.asarray(X, float)
        if not self.placed:
            return X / FT
        x, y = self.to_out.transform(X[:, 0], X[:, 1], direction="INVERSE")
        U = np.c_[x, y, X[:, 2] * self.unit + (self.N or 0.0)]
        D = np.array(self.place["correction_utm"])
        return (U - D[:3, 3]) @ np.linalg.inv(D[:3, :3]).T - np.array(
            self.place["local_origin_utm"])

    def lonlat(self, P):
        from .common import local_to_utm
        U = local_to_utm(P, self.place)
        lon, lat = self.to_wgs.transform(U[:, 0], U[:, 1])
        return np.c_[lon, lat, U[:, 2]]


def scan_path_local(work: Path):
    """The scanner's path in this scan's own local metres (as its cloud)."""
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    T = np.array(geo["T_utm_map"])
    d = np.loadtxt(work / "trajectory" / "poses.tum", comments="#")
    return d[:, 1:4] @ T[:3, :3].T + T[:3, 3] - np.array(geo["local_origin_utm"])


def write_alone(work: Path, dst: Path):
    """A scan by itself in its own local feet, no CRS: what S points are picked on."""
    s = read_ply(work / "clean" / "cloud_clean_local.ply")
    S = np.c_[s["x"], s["y"], s["z"]].astype(np.float64)
    dst.parent.mkdir(parents=True, exist_ok=True)
    las_write(dst, S * FT, np.c_[s["red"], s["green"], s["blue"]])
    print(f"{dst.name}: {len(S):,} points (own local feet, no CRS)", flush=True)


def times(work: Path, stage: str, n: int):
    """point_times, or zeros where it isn't known or doesn't match the cloud (never a made-up time)."""
    t = point_times(work, stage)
    return t if t is not None and len(t) == n else np.zeros(n)


def main():
    ap = argparse.ArgumentParser(description="GIS files for a merged site")
    ap.add_argument("--alone", type=Path, help="only this work folder's cleaned scan, in its own local "
                    "feet, written to --out (a site of one scan with no place on the map yet)")
    ap.add_argument("--out", type=Path, help="with --alone: the file to write")
    ap.add_argument("--merge", type=Path)
    ap.add_argument("--works", type=Path, nargs="+",
                    help="work folders of the scans (anchor included)")
    ap.add_argument("--anchor-raw", type=Path, help="the anchor's scan folder (gga.txt: geoid "
                    "separation, so heights are elevations)")
    args = ap.parse_args()
    if args.alone:
        write_alone(args.alone, args.out)
        return
    if not args.merge or not args.works:
        ap.error("--merge and --works are needed (or --alone)")
    rep = json.loads((args.merge / "DONE.json").read_text())
    works = {w.name: w for w in args.works}
    order = rep["merge"]["scans_in_order"]
    frame = Frame(works[rep["anchor"]], args.anchor_raw)
    out = args.merge / "gis"
    out.mkdir(exist_ok=True)
    for old in [*out.glob("scan_*.laz"), *out.glob("unplaced_*.laz")]:  # an earlier merge's, under other numbers
        try:
            old.unlink()
        except OSError as e:  # (open in another program, on Windows)
            print(f"{old.name} is from an earlier merge and couldn't be removed ({e})", flush=True)
    legend, feats = {}, []
    r = read_ply(args.merge / "cloud_merged_local.ply")
    P = np.c_[r["x"], r["y"], r["z"]].astype(np.float64)
    rgb = np.c_[r["red"], r["green"], r["blue"]]
    # the merged file does not store the scan of each point: find it from the per-scan clouds
    from scipy.spatial import cKDTree
    source = np.zeros(len(P), np.uint16)
    best = np.full(len(P), np.inf)
    seen, no_times = np.zeros(len(P)), []
    as_measured, missing = [], []
    for i, n in enumerate(order, start=1):
        s = read_ply(works[n] / "clean" / "cloud_clean_local.ply")
        S = np.c_[s["x"], s["y"], s["z"]].astype(np.float64)
        T = np.load(args.merge / f"transform_{n}.npy")
        S = S @ T[:3, :3].T + T[:3, 3]
        am = works[n] / "asmeasured" / "cloud_asmeasured_local.ply"
        if am.exists():  # the same scan as measured (strays out, nothing moved), same placement
            q = read_ply(am)
            A = np.c_[q["x"], q["y"], q["z"]].astype(np.float64) @ T[:3, :3].T + T[:3, 3]
            as_measured.append((frame.out(A), np.c_[q["red"], q["green"], q["blue"]],
                                np.full(len(A), i), times(works[n], "asmeasured", len(A))))
        else:
            missing.append(n)
        when = times(works[n], "clean", len(S))
        if not when.any():
            no_times.append(n)
        d, near = cKDTree(S).query(P, distance_upper_bound=0.002, workers=-1)
        take = d < best
        source[take], best[take], seen[take] = i, d[take], when[near[take]]
        name = f"scan_{i}_{n}.laz"
        las_write(out / name, frame.out(S), np.c_[s["red"], s["green"], s["blue"]],
                  np.full(len(S), i), frame.crs, when)
        legend[i] = {"scan": n, "file": name, "points": int(len(S))}
        tp, path = gis_paths.scan_path_local(works[n])
        path = path @ T[:3, :3].T + T[:3, 3]
        for f in gis_paths.minute_lines(tp, frame.out(path)[:, :2], n):
            f["properties"]["id"] = i
            feats.append(f)
        print(f"{name}: {len(S):,} points", flush=True)
    for n in rep["merge"]["not_placed"]:  # its own local feet, not on the map
        if n in works:
            write_alone(works[n], out / f"unplaced_{n}_local_ft.laz")
    las_write(out / "merged.laz", frame.out(P), rgb, source, frame.crs, seen)
    if no_times:
        print(f"when each point was seen isn't known for {', '.join(no_times)} (a plain cloud, or built before "
              "0.8.9.6): its points have time 0", flush=True)
    am_note = ("merged_asmeasured.laz: not written (no as-measured cloud for "
               f"{', '.join(missing)}: run the asmeasured stage on each scan first).")
    if as_measured and not missing:
        las_write(out / "merged_asmeasured.laz", np.vstack([a[0] for a in as_measured]),
                  np.vstack([a[1] for a in as_measured]),
                  np.concatenate([a[2] for a in as_measured]), frame.crs,
                  np.concatenate([a[3] for a in as_measured]))
        n_am = sum(len(a[0]) for a in as_measured)
        am_note = (f"merged_asmeasured.laz: every placed scan as measured ({n_am:,} points; stray "
                   "points removed, nothing smoothed, thinned or moved), point_source_id = scan "
                   "number. This is the cloud for Ridge Points to classify.")
    print(am_note, flush=True)
    old = out / "paths.geojson"
    if old.exists():
        old.unlink()  # replaced by paths.gpkg (2026-12-09)
    gis_paths.write_layer(feats, out / "paths.gpkg",
                          frame.place["out_epsg"] if frame.placed else None, layer="paths")
    crs_txt = (f"{frame.crs.name} (EPSG:{frame.place['out_epsg']}), placed by the anchor scan "
               f"'{rep['anchor']}' ({frame.place['source']}); heights "
               + (f"are elevations in US survey feet (ellipsoidal minus the scanner's geoid "
                  f"separation {frame.N} m: about NAVD88)" if frame.N is not None else
                  "are ELLIPSOIDAL, not elevations") if frame.placed else
               "LOCAL feet (international foot), no CRS: the anchor scan has no GNSS")
    lines = ["GIS files for this site, written by points_engine.scan.gis_export", "",
             f"Coordinates: {crs_txt}.",
             "merged.laz: the combined cloud (smoothed); point_source_id = scan number below.",
             am_note,
             "scan_<n>_<name>.laz: each scan on its own (all its points), same position.",
             "paths.gpkg: the scanners' walking paths, one line per scan and minute "
             "(attributes scan, id, minute, start_utc, end_utc), same coordinates.", "",
             "Scans (point_source_id):"]
    for i, v in legend.items():
        s = rep["scans"].get(v["scan"], {})
        extra = ("anchor" if v["scan"] == rep["anchor"] else
                 f"placed in round {s.get('round')}, overlap {s.get('overlap_within_10cm')}, "
                 f"walls vs others {s.get('wall_tile_median_cm_all')} cm median")
        lines.append(f"  {i}: {v['scan']}  ({v['points']:,} points; {extra})")
    if rep["merge"]["not_placed"]:
        lines.append("Not placed (failed the merge checks; each written on its own as "
                     "unplaced_<name>_local_ft.laz, its own local feet, no CRS, NOT aligned "
                     f"with the rest): {', '.join(rep['merge']['not_placed'])}")
    (out / "README.txt").write_text("\n".join(lines) + "\n")
    (out / "gis.json").write_text(json.dumps({"crs": crs_txt, "legend": legend,
                                              "merged_points": int(len(P))}, indent=1))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
