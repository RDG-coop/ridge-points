#!/usr/bin/env python3
"""Final stage of the point work: the georeferenced deliverables, at the chosen placement.

The placement is the USGS 3DEP fit when it ran and passed its checks, else the GNSS placement
(common.placement; decided 2026-12-03, scan/PIPELINE.md). Everything else in the pipeline
stays in local metres, so changing the placement needs only this stage re-run.

Heights (D34, 2026-12-09): elevations, ellipsoidal height minus the geoid separation the
scanner's own GGA sentences report (`--raw`; NAVD88 to within that geoid model's difference from
GEOID18, a few tenths of a foot; exact for a 3DEP placement, whose ground came from NAVD88 with
the same separation added). Before D34 the files held ellipsoidal heights (about 89 ft too low
in Maine, 95 ft in Massachusetts). Without --raw (no gga.txt): ellipsoidal, said in the report.

Writes <work>/export/:
  cloud.laz        the coloured cloud (cloud/), with lidar intensity, in the output CRS
  cloud_asmeasured.laz  strays removed, nothing moved (asmeasured/): what classification reads
  cloud_clean.laz  the cleaned and smoothed cloud (clean/), in the output CRS
  path.gpkg        the scanner's walking path, one line per minute, same CRS (gis_paths)
  placement.json   which placement was used and why, the correction, the local origin, and
                   how to turn local metres (mesh, texture, splats, Blender) into UTM
Usage: python -m points_engine.scan.export_geo --work <work>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .colorize import read_ply, write_las
from .common import Stage, local_to_utm, placement


def geoid_separation(raw):
    """Median geoid separation N (m) from the scanner's gga.txt, or None."""
    if raw is None or not (Path(raw) / "gga.txt").exists():
        return None
    from .align_3dep import geoid_sep_from_gga
    try:
        return round(geoid_sep_from_gga(Path(raw)), 4)
    except SystemExit:
        return None


def heights_note(N):
    return ("elevation: ellipsoidal minus the scanner's geoid separation "
            f"({N} m), about NAVD88" if N is not None else
            "ELLIPSOIDAL (no geoid separation found): not elevations")


def main():
    ap = argparse.ArgumentParser(description="Georeferenced exports at the chosen placement")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--raw", type=Path, help="scan folder (gga.txt: geoid separation)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "export")
    if stage.done() and not args.force:
        print(f"export already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    place = placement(args.work)
    if place["out_epsg"] is None or place["utm_epsg"] is None:
        raise SystemExit("no coordinate system known for this project (georeference/)")
    N = geoid_separation(args.raw)
    files = {}
    for name, src in (("cloud.laz", "cloud/cloud_local.ply"),
                      ("cloud_asmeasured.laz", "asmeasured/cloud_asmeasured_local.ply"),
                      ("cloud_clean.laz", "clean/cloud_clean_local.ply")):
        p = args.work / src
        if not p.exists():
            continue
        rec = read_ply(p)
        P = np.c_[rec["x"], rec["y"], rec["z"]]
        inten = np.zeros(len(P))
        las_in = args.work / "cloud" / "cloud.las"
        if name == "cloud.laz" and las_in.exists():  # same points, same order as cloud.las
            import laspy
            i = np.asarray(laspy.read(las_in).intensity)
            if len(i) == len(P):
                inten = i
        rgb = np.c_[rec["red"], rec["green"], rec["blue"]]
        U = local_to_utm(P, place)
        if N is not None:
            U[:, 2] -= N  # ellipsoidal -> orthometric (elevation)
        write_las(out / name, U, rgb, inten, place["utm_epsg"], place["out_epsg"])
        files[name] = len(P)
    from pyproj import CRS, Transformer
    from .gis_paths import minute_lines, scan_path_local, write_layer
    t, Pl = scan_path_local(args.work)
    U = local_to_utm(Pl, place)
    crs = CRS.from_epsg(place["out_epsg"])
    x, y = Transformer.from_crs(f"EPSG:{place['utm_epsg']}", crs, always_xy=True).transform(
        U[:, 0], U[:, 1])
    files["path"] = [p.name for p in write_layer(minute_lines(t, np.c_[x, y], args.work.name),
                                                 out / "path.gpkg", place["out_epsg"])]
    if place.get("heights_are_elevations"):
        note = place["heights"]
    elif place["source"] == "ties":
        note = ("RELATIVE to the walk's start, not elevations (transform points carry no height; "
                "give the airborne scan so the height can be taken from its ground)")
    else:
        note = heights_note(N)
    (out / "placement.json").write_text(json.dumps(
        {**place, "local_to_utm": "utm = correction_utm @ (local + local_origin_utm)",
         "heights": note, "geoid_separation_m": N},
        indent=1))
    print(json.dumps(stage.finish({"placement": place["source"], "why": place["why"],
                                   "points": files, "crs": place["out_epsg"],
                                   "heights": note}), indent=1))


if __name__ == "__main__":
    main()
