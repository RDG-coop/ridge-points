#!/usr/bin/env python3
"""One built scan tried where a person's transform points put it, without changing anything (Fen 261220: "select
transform points, maybe even preview the transform to confirm, and when they're all set select remerge").

The points are applied to the scan as it was last built (its corrected folder), so a preview shows what the merge
will use. The result stays in <site>/locate/<scan>/ (ties/, tiesheight/, preview.laz, report.json) until
`points_engine site --remerge` takes it up; the scan's own folder is put back as it was.

Usage: python -m points_engine.scan.locate --site <working> --scan NAME --raw <recording> --points <file>
       [--s-frame raystudio|local] --epsg N [--floor ELEVATION, in the project's units]
Prints the report as one line of JSON, last.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

PREVIEW_POINTS = 1_500_000
WALL, OTHER = (225, 0, 125), (250, 165, 215)  # a colour no scan has, the walls darker
PARTS = ("ties", "tiesheight")


def tool(module: str, *args) -> tuple:
    """(return code, the last line it printed)."""
    r = subprocess.run([sys.executable, "-m", f"points_engine.scan.{module}", *map(str, args)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(r.stdout, flush=True)
    lines = [x.strip() for x in r.stdout.splitlines() if x.strip()]
    return r.returncode, lines[-1] if lines else ""


def take_out(folder: Path) -> None:
    """Remove a stage's folder; only the link, when a corrected scan links to the stage of the scan it came from."""
    if folder.is_symlink():
        folder.unlink()
    elif folder.exists():
        shutil.rmtree(folder)


def put_back(work: Path) -> None:
    """The scan's own placement as it was before a try (also after one that was cut short)."""
    for part in PARTS:
        kept = work / f"{part}_before_locate"
        if kept.exists():
            take_out(work / part)
            if kept.is_symlink() or any(kept.iterdir()):
                kept.rename(work / part)
            else:
                kept.rmdir()


def set_aside(work: Path) -> None:
    put_back(work)
    for part in PARTS:
        kept = work / f"{part}_before_locate"
        if (work / part).exists():
            (work / part).rename(kept)
        else:
            kept.mkdir()


def take_up(site: Path, scan: str, work: Path) -> None:
    """A tried placement made the scan's own."""
    for part in PARTS:
        take_out(work / part)
        if (site / "locate" / scan / part).exists():
            shutil.copytree(site / "locate" / scan / part, work / part)


def to_map(P, place: dict, epsg: int):
    """Scan metres -> the project's coordinates and height unit; and the CRS."""
    from pyproj import CRS, Transformer

    from .common import local_to_utm
    U = local_to_utm(P, place)
    crs = CRS.from_epsg(epsg)
    x, y = Transformer.from_crs(f"EPSG:{place['utm_epsg']}", crs, always_xy=True).transform(U[:, 0], U[:, 1])
    return np.c_[x, y, U[:, 2] / crs.axis_info[0].unit_conversion_factor], crs


def walls_apart(site: Path, rec: dict, scan: str, place: dict, P, N):
    """How far this scan's walls are from the OTHER merged scans' where both saw one: (cm in the middle, places), or
    None when they share none or the heights aren't known. (Never from the merged cloud, which may hold this very
    scan: Woodland's House, 261220, read 14 cm against itself and 25 against Barn.) P, N: levelled by its walls."""
    from .common import placement
    from .merge_scans import apply, by_own_points, geoid_of, load, tile_check
    works = {k: Path(v.get("work_final") or "") for k, v in rec["scans"].items()}
    anchor = works.get((rec.get("anchor") or {}).get("scan"))
    if anchor is None:
        return None
    T = by_own_points(place, placement(anchor), geoid_of(anchor))
    if T is None:
        return None
    Q, QN = apply(T, P), N @ T[:3, :3].T.astype(np.float32)
    lo, hi = Q[:, :2].min(0) - 1, Q[:, :2].max(0) + 1
    clouds, normals = [], []
    for name, w in works.items():
        moved = site / "merged" / f"transform_{w.name}.npy"
        if name == scan or name not in (rec.get("merge") or {}).get("placed", []) or not moved.exists():
            continue
        M = np.load(moved)
        p, _rgb, n = load(w)
        p = apply(M, p)
        near = ((p[:, :2] > lo) & (p[:, :2] < hi)).all(1)
        clouds.append(p[near])
        normals.append(n[near] @ M[:3, :3].T.astype(np.float32))
    if not clouds:
        return None
    tiles = tile_check(Q, QN, np.vstack(clouds), np.vstack(normals))
    return (round(float(np.median([t["median_cm"] for t in tiles])), 1), len(tiles)) if tiles else None


def locate(site: Path, scan: str, raw, points, s_frame: str, epsg: int, floor=None) -> dict:
    """The report: {"ok": it can be merged here, "problem", "pairs": [{"name", "off"}], "height": how it was found,
    "floor": its floor's elevation, "walls_apart_cm", "walls_places", "preview"}. Distances in the project's units."""
    from pyproj import CRS

    from .common import placement
    from .gis_export import las_write
    from .merge_scans import apply, level_by_walls, load
    from .ties_height import floor_z
    rec = json.loads((site / "site.json").read_text())
    work = Path((rec["scans"].get(scan) or {}).get("work_final") or "")
    if str(work) == "." or not (work / "clean" / "cloud_clean_local.ply").exists():
        return {"ok": False, "problem": f"{scan}'s working files aren't there any more (they were cleared), so it can't "
                                        "be moved on its own. Run New builds it again, with its transform points."}
    out = site / "locate" / scan
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    unit = CRS.from_epsg(epsg).axis_info[0].unit_conversion_factor
    set_aside(work)
    try:
        rc, said = tool("place_ties", "--work", work, "--raw", raw, "--points", points, "--s-frame", s_frame,
                        "--out-epsg", epsg)
        if rc:
            return {"ok": False, "problem": said or "the transform points couldn't be used"}
        mark = work / "ties" / "placement.json"
        mark.write_text(json.dumps({**json.loads(mark.read_text()), "located": True}, indent=1))
        rc, said = tool("ties_height", "--work", work, "--force",
                        *(["--floor-m", float(floor) * unit] if floor is not None else []))
        ties = json.loads((work / "ties" / "DONE.json").read_text())
        marker = work / "tiesheight" / "DONE.json"
        height = json.loads(marker.read_text()) if rc == 0 and marker.exists() else {}
        place = placement(work)
        P, _rgb, N = load(work)
        base = floor_z(work, P, N)
        level, _tilt, used = level_by_walls(P, N)  # as the merge does first, so the preview is what it will write
        if used:
            P, N = apply(level, P), (N @ level[:3, :3].T).astype(np.float32)
        X, crs = to_map(P, place, epsg)
        known = bool(height.get("accepted"))
        report = {
            "scan": scan, "ok": known, "epsg": epsg, "unit": "m" if unit == 1 else "ft",
            "pairs": [{"name": k, "off": round(r / unit, 2)} for k, r in zip(ties["pairs"], ties["pair_residual_m"],
                                                                            strict=True)],
            "distances": [[round(v / unit, 2) for v in d] for d in ties["distance_check_S_vs_D_m"]],
            "height": ("typed" if floor is not None else "airborne") if known else None,
            "problem": "" if known else (
                "it is a scan of rooms, so the ground outside can't give its height: type its floor's elevation"
                if (height.get("checks") or {}).get("sees_the_ground") is False else
                "its ground couldn't be matched to an airborne scan's, so its height isn't known: type its floor's "
                "elevation"),
        }
        if known and base is not None:
            k = np.array([[*np.median(P[:, :2], axis=0), base]])
            report["floor"] = round(float(to_map(k, place, epsg)[0][0, 2]), 2)
        near = walls_apart(site, rec, scan, place, P, N) if known else None
        report["walls_apart_cm"], report["walls_places"] = near or (None, 0)
        take = np.linspace(0, len(X) - 1, min(len(X), PREVIEW_POINTS)).astype(int)
        rgb = np.where((np.abs(N[take, 2]) < 0.3)[:, None], WALL, OTHER).astype(np.uint8)
        # a new name each time: QGIS may still hold the last preview's file open
        import time
        report["preview"] = str(out / f"preview_{time.strftime('%H%M%S')}.laz")
        las_write(report["preview"], X[take], rgb, None, crs)
        for part in PARTS:
            if (work / part).exists():
                shutil.copytree(work / part, out / part)
        (out / "report.json").write_text(json.dumps(report, indent=1))
        return report
    finally:
        put_back(work)


def main():
    ap = argparse.ArgumentParser(description="Try one scan where its transform points put it")
    ap.add_argument("--site", type=Path, required=True)
    ap.add_argument("--scan", required=True)
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--points", type=Path, required=True)
    ap.add_argument("--s-frame", choices=["raystudio", "raystudio-cloud", "local"], default="raystudio")
    ap.add_argument("--epsg", type=int, required=True)
    ap.add_argument("--floor", type=float, help="the elevation of its floor, in the project's units")
    a = ap.parse_args()
    print(json.dumps(locate(a.site, a.scan, a.raw, a.points, a.s_frame, a.epsg, a.floor)))


if __name__ == "__main__":
    main()
