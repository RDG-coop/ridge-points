#!/usr/bin/env python3
"""The reference ground: what a scan's height is held to (docs/ARCHITECTURE.md §2.2 and §5.2).

RDG's claims to reality, best first: a professional survey; Emlid GPS with RTK and a FIX; the
state's airborne lidar; RDG's own ground-based scans. Where two disagree, the higher wins. So
the reference ground is **the airborne scan's ground, corrected by surveyed points where there
are any**: at every surveyed point it is exactly the surveyed elevation; between them the
correction is carried linearly (a triangulation of the differences, as RDG's QGIS model "Z
Correction Raster from Points" does); beyond the surveyed area it fades back into the airborne
ground over TAPER_M, so there is no step at the edge.

Surveyed points are a point layer (shapefile, GeoPackage or GeoJSON) in <work>/reference/, with
the elevation as the geometry's Z or a field named Elevation, in the layer's own CRS and units.
Points whose solution is not a FIX are left out and counted.

Every height step asks `ground(work, lo, hi, utm_epsg)` for the reference, so the one offset,
the path's height, the loose shear and the tight shear all hold to the same thing.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from pyproj import CRS, Transformer
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import Delaunay, cKDTree

from .align_3dep import load_3dep

TAPER_M = 10.0  # beyond the surveyed points the correction fades out over this distance
FOLDER = "reference"


def read_survey(path: Path, utm_epsg: int):
    """Surveyed points as (n, 3) UTM metres with elevations in metres, and what was left out.
    Elevation: a field named Elevation (or elevation, Z), else the geometry's Z. Height unit:
    the layer's vertical unit when it declares one, else its horizontal unit."""
    with tempfile.TemporaryDirectory() as d:
        gj = Path(d) / "p.geojson"
        subprocess.run(["ogr2ogr", "-f", "GeoJSON", str(gj), str(path)], check=True, capture_output=True)
        fc = json.loads(gj.read_text())
        wkt = subprocess.run(["gdalsrsinfo", "-o", "wkt", str(path)], capture_output=True, text=True).stdout.strip()
    if not wkt:
        raise SystemExit(f"{path.name} doesn't say which coordinate system it is in")
    crs = CRS.from_wkt(wkt)
    h_crs = crs.sub_crs_list[0] if crs.is_compound else crs
    v_unit = (crs.sub_crs_list[1] if crs.is_compound else h_crs).axis_info[-1].unit_conversion_factor
    tr = Transformer.from_crs(h_crs, CRS.from_epsg(utm_epsg), always_xy=True)
    pts, not_fix, no_height = [], 0, 0
    for f in fc["features"]:
        g, pr = f.get("geometry"), f.get("properties") or {}
        if not g or g.get("type") != "Point":
            continue
        sol = str(pr.get("Solution") or pr.get("solution") or "FIX").strip().upper()
        if sol not in ("FIX", "FIXED", ""):
            not_fix += 1
            continue
        z = None
        for k in ("Elevation", "elevation", "ELEVATION", "Z", "z"):
            if pr.get(k) not in (None, ""):
                try:
                    z = float(pr[k])
                    break
                except (TypeError, ValueError):
                    pass
        c = g["coordinates"]
        if z is None and len(c) > 2:
            z = float(c[2])
        if z is None:
            no_height += 1
            continue
        x, y = tr.transform(c[0], c[1])
        pts.append((x, y, z * v_unit))
    return np.array(pts, float).reshape(-1, 3), {"not_fix": not_fix, "no_height": no_height}


def survey_files(work: Path) -> list:
    folder = Path(work) / FOLDER
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in (".shp", ".gpkg", ".geojson"))


def correction(E, G, taper_m=TAPER_M):
    """How the airborne ground G (n, 3) is moved to agree with surveyed points E (m, 3): returns
    (dz for every point of G, the difference surveyed minus airborne at each surveyed point).
    Exactly the difference at a surveyed point, linear between them, fading to nothing over
    taper_m beyond them."""
    d, j = cKDTree(G[:, :2]).query(E[:, :2], k=4, distance_upper_bound=3.0)
    ok = np.isfinite(d).all(1)
    diff = np.full(len(E), np.nan)
    diff[ok] = E[ok, 2] - np.median(G[np.where(ok[:, None], j, 0), 2], axis=1)[ok]
    P, v = E[ok, :2], diff[ok]
    dz = np.zeros(len(G))
    if len(P) == 0:
        return dz, diff
    near_d, near_i = cKDTree(P).query(G[:, :2])
    fade = np.clip(1.0 - near_d / taper_m, 0.0, 1.0)
    fade = fade * fade * (3 - 2 * fade)
    dz = v[near_i] * fade  # beyond the points: the nearest point's difference, fading out
    if len(P) >= 3:
        try:
            inside = Delaunay(P).find_simplex(G[:, :2]) >= 0
            dz[inside] = LinearNDInterpolator(P, v)(G[inside, :2])
        except Exception as e:  # noqa: BLE001 (points in a line can't be triangulated: said, then nearest)
            print(f"the surveyed points could not be triangulated ({e}); the nearest point's value is used")
    return np.nan_to_num(dz), diff


def ground(work: Path, lo, hi, utm_epsg: int):
    """The reference ground in the box: (points (n, 3) in UTM metres, a record of what it is made
    of). The airborne scan's ground (class 2), corrected by the surveyed points in <work>/reference/."""
    G, cls = load_3dep(Path(work) / "3dep", lo, hi, utm_epsg)
    G = G[cls == 2]
    info = {"source": "the airborne scan's ground", "airborne_ground_points": int(len(G)), "survey_points": 0}
    files = survey_files(work)
    if not files or len(G) == 0:
        return G, info
    E, left = [], {"not_fix": 0, "no_height": 0}
    for f in files:
        e, l = read_survey(f, utm_epsg)
        E.append(e)
        left = {k: left[k] + l[k] for k in left}
    E = np.vstack(E)
    box = (E[:, 0] >= lo[0] - 20) & (E[:, 0] <= hi[0] + 20) & (E[:, 1] >= lo[1] - 20) & (E[:, 1] <= hi[1] + 20)
    E = E[box]
    if len(E) == 0:
        info["note"] = "the surveyed points are not under this scan"
        return G, info
    dz, diff = correction(E, G)
    G = G.copy()
    G[:, 2] += dz
    d = diff[np.isfinite(diff)]
    info.update(
        source="surveyed points (they win), the airborne scan's ground elsewhere",
        survey_points=int(len(E)),
        survey_files=[f.name for f in files],
        left_out=left,
        airborne_moved_ft_min_max=[round(float(dz.min()) / 0.3048, 2), round(float(dz.max()) / 0.3048, 2)],
        airborne_was_off_ft_typical=round(float(np.median(np.abs(d))) / 0.3048, 2) if len(d) else None,
        airborne_was_off_ft_worst=round(float(np.abs(d).max()) / 0.3048, 2) if len(d) else None,
    )
    return G, info


def survey_misfit(work: Path, P, place: dict, clear_m: float = 0.6):
    """The scan against the surveyed points under it: (scan's ground minus surveyed elevation at
    each usable point, metres; how many were on clear ground), or (None, 0) when fewer than 4 can
    be used. P: the scan's points in its local frame. Points with plants or objects standing over
    them are left out when 4 or more are clear (the pole reaches the soil; the lidar may only
    reach the grass)."""
    from .shear import ground_at_points

    files = survey_files(work)
    if not files or not place.get("utm_epsg"):
        return None, 0
    E = np.vstack([read_survey(f, place["utm_epsg"])[0] for f in files])
    if len(E) == 0:
        return None, 0
    D = np.array(place["correction_utm"])
    L = (E - D[:3, 3]) @ np.linalg.inv(D[:3, :3]).T - np.array(place["local_origin_utm"])
    zs, above = ground_at_points(np.asarray(P, float), L[:, :2])
    have = np.isfinite(zs)
    clear = have & (above < clear_m)
    use = clear if clear.sum() >= 4 else have
    if use.sum() < 4:
        return None, int(clear.sum())
    return (zs - L[:, 2])[use], int(clear.sum())
