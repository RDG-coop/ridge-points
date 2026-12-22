#!/usr/bin/env python3
"""Stage 3c, place the scan by fitting it to public airborne lidar (USGS 3DEP), no GNSS needed.

The scan's shape is already right (lidar trajectory) and its tilt is exact (gravity); only east,
north, height and heading are uncertain. They are found in two separate steps, because airborne
and street-level lidar see different things:
  - east, north, heading: airborne lidar sees ROOFS, the scanner sees WALLS. The 3DEP building
    points (class 6) are turned into building outlines (top view), and our wall points (vertical
    normals) are moved until they lie on those outlines. Exhaustive search over +-10 m and
    +-3 deg, then a fine search; no iterative fit that can stall (the first version, a 3D
    point-to-plane ICP, matched walls to roofs and moved barely 2 m of a 5 m error,
    2026-12-02). Roof eaves overhang walls by a few decimetres; on a street with buildings on
    both sides that pull cancels, on a one-sided scan it does not (stated in the report).
  - height: our upward-facing ground points against 3DEP ground (class 2) directly below them,
    after the horizontal move. The most common height difference (the ground, not roofs or car
    tops) is used.
The result is judged, not trusted. It is ACCEPTED only if
  - the walls lie clearly closer to the outlines than at the GNSS placement (mean distance
    reduced by 30 % or more),
  - the answer is unambiguous: the next separate candidate position (more than 1.5 m away) is
    at least 30 % worse, and
  - enough ground was compared (1,000 points or more).
When the horizontal fit fails those checks, the HEIGHT alone is still judged (2026-12-08): the
scanner's GNSS heights are wrong by metres (against 3DEP ground: Courtyard 6.2 m low, Garden
1.1 m low), 3DEP ground is good to about 10 cm, and comparing ground with ground does not depend
on walls or outlines.
At the GNSS horizontal placement our ground is compared with 3DEP ground as above; the height
correction alone is ACCEPTED if 1,000 or more ground points were compared and the middle half of
their differences spans 0.5 m or less (sloping ground under a GNSS position that is off by a
metre or two widens it). Later stages then use GNSS east/north/heading with the 3DEP height.

Heights: 3DEP is orthometric (NAVD88, GEOID18); the scan uses ellipsoidal heights. The geoid
separation is read from the scanner's own GGA sentences (--raw), or given (--geoid-sep).
Datum: 3DEP is NAD83(2011); its coordinates are used as-is in the scan's UTM frame, as the GNSS
positions are (pyproj's transformation between the two is a null one here).

Writes <work>/align3dep/: DONE.json (the report), transform.json (same form as georeference's,
NOT used by later stages yet), overlay.png (blue: 3DEP outlines; pink: our walls at the GNSS
placement; black: after; green: outline stretches a fitted wall lies on), and the cleaned cloud
twice in the output CRS, cloud_3dep.laz (new placement) and cloud_gnss.laz (GNSS placement), to
switch between over aerial photos in QGIS.
Usage: python -m points_engine.scan.align_3dep --work <work> (--raw <scan folder> | --geoid-sep M)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from pyproj import CRS, Transformer
from scipy import ndimage
from scipy.spatial import cKDTree

from .colorize import read_ply, write_las
from .common import Stage, plain

PX = 0.1  # outline raster cell, m
CAP = 1.5  # wall-to-outline distances are capped here (walls of buildings 3DEP lacks)


def geoid_sep_from_gga(raw: Path) -> float:
    """Median geoid separation (GGA field 11) from the scanner's gga.txt."""
    vals = []
    for line in (raw / "gga.txt").read_text(errors="replace").splitlines():
        f = line.split(",")
        if f[0].endswith("GGA") and len(f) > 11 and f[11]:
            try:
                vals.append(float(f[11]))
            except ValueError:
                pass
    if not vals:
        raise SystemExit("no geoid separation in gga.txt; give --geoid-sep")
    return float(np.median(vals))


def load_3dep(folder: Path, lo, hi, utm_epsg):
    """3DEP ground (2) and building (6) points in the box, in the scan's UTM frame, heights as
    stored (orthometric)."""
    import laspy
    files = sorted(folder.glob("*.laz")) + sorted(folder.glob("*.las"))
    if not files:
        raise SystemExit(f"no .laz/.las files in {folder}: run fetch_3dep first")
    pts, cls = [], []
    for f in files:
        las = read_box(f, lo, hi, utm_epsg)
        crs = las.header.parse_crs()
        if crs is None:
            raise SystemExit(f"{f.name}: no coordinate system in the file")
        h_crs = crs.sub_crs_list[0] if crs.is_compound else crs
        v_crs = crs.sub_crs_list[1] if crs.is_compound else crs
        # (positions in degrees with no height system named: the heights are metres, not degrees)
        v_unit = 1.0 if v_crs.is_geographic else v_crs.axis_info[-1].unit_conversion_factor
        x, y = Transformer.from_crs(h_crs, CRS.from_epsg(utm_epsg), always_xy=True).transform(
            np.asarray(las.x), np.asarray(las.y))
        c = np.asarray(las.classification).copy()
        z = np.asarray(las.z) * v_unit
        box = (x >= lo[0]) & (x <= hi[0]) & (y >= lo[1]) & (y <= hi[1])
        if (box & (c == 6)).sum() < MIN_BUILDING_POINTS and (box & (c == 2)).sum() >= 1000:
            # a tile with no building class (many state tiles): its roofs are found from their shape
            try:
                single = np.asarray(las.number_of_returns) == 1
            except AttributeError:
                single = np.ones(len(c), bool)
            idx = np.flatnonzero(box)
            roofs = find_roofs(x[idx], y[idx], z[idx], c[idx], single[idx])
            c[idx[roofs]] = 6
            load_3dep.roofs_found += int(roofs.sum())
            print(f"{f.name}: no building class; {int(roofs.sum())} roof points found from their shape", flush=True)
        m = box & np.isin(c, [2, 6])
        pts.append(np.c_[x[m], y[m], z[m]])
        cls.append(c[m])
    return np.vstack(pts), np.concatenate(cls)


load_3dep.roofs_found = 0  # how many building points of the last loads were found by shape, not read
MIN_BUILDING_POINTS = 200
ROOF_CELL_M = 1.0
ROOF_MIN_HEIGHT_M = 2.5
ROOF_FLAT_M = 0.07  # a roof's points lie this close (RMS) to the plane through their neighbours
ROOF_NEIGHBOURS = 10
ROOF_REACH_M = 2.5  # ... which are all within this distance
ROOF_FLAT_SHARE = 0.6  # of a patch's raised single returns, this share is flat
ROOF_MIN_AREA_M2 = 25.0


def find_roofs(x, y, z, cls, single):
    """Which airborne points are roofs, from shape alone: raised above the ground, seen as single
    returns (a canopy gives several), and flat (each point lies on the plane through its ten
    nearest such points), in patches of 25 m2 or more. Returns a mask over the points.

    Point by point, not cell by cell: a narrow gable is only a few points wide on each side of
    its ridge, and a grid of one-metre cells does not see it as flat (Coastal, 2026-12-12).
    Trees with a dense flat top can pass; the fit to outlines is judged afterwards and refuses
    when the walls do not land clearly on the outlines."""
    none = np.zeros(len(x), bool)
    x0, y0 = x.min(), y.min()
    ix, iy = ((x - x0) / ROOF_CELL_M).astype(int), ((y - y0) / ROOF_CELL_M).astype(int)
    w, h = ix.max() + 1, iy.max() + 1
    key = iy * w + ix
    g = cls == 2
    ground = np.full(h * w, np.inf)
    np.minimum.at(ground, key[g], z[g])
    ground = ground.reshape(h, w)
    if not np.isfinite(ground).any():
        return none
    near = ndimage.distance_transform_edt(~np.isfinite(ground), return_distances=False, return_indices=True)
    ground = ground[near[0], near[1]]
    hag = z - ground.ravel()[key]
    cand = np.flatnonzero((~g) & single & (hag > ROOF_MIN_HEIGHT_M) & ~np.isin(cls, [7, 18]))
    if len(cand) < ROOF_NEIGHBOURS + 1:
        return none
    P = np.c_[x[cand], y[cand], z[cand]]
    d, j = cKDTree(P).query(P, k=ROOF_NEIGHBOURS + 1, distance_upper_bound=ROOF_REACH_M, workers=-1)
    have = np.isfinite(d).all(1)
    Q = P[np.where(have[:, None], j, 0)] - P[:, None, :]
    Q -= Q.mean(1, keepdims=True)
    lam = np.linalg.eigvalsh(np.einsum("nki,nkj->nij", Q, Q) / Q.shape[1])
    flat = have & (np.sqrt(np.maximum(lam[:, 0], 0)) <= ROOF_FLAT_M)
    # patches: the flat points' cells, joined across a ridge or a gap of one cell
    cells = np.zeros(h * w, bool)
    cells[key[cand[flat]]] = True
    cells = ndimage.binary_closing(cells.reshape(h, w), iterations=1)
    lab, n = ndimage.label(cells, structure=np.ones((3, 3)))
    if n == 0:
        return none
    area = ndimage.sum(cells, lab, np.arange(1, n + 1)) * ROOF_CELL_M**2
    roof = np.isin(lab, np.flatnonzero(area >= ROOF_MIN_AREA_M2) + 1)
    # how much of each patch is flat points: a tree's top has a few flat spots among many rough ones
    n_cand = ndimage.sum(np.bincount(key[cand], minlength=h * w).reshape(h, w), lab, np.arange(1, n + 1))
    n_flat = ndimage.sum(np.bincount(key[cand[flat]], minlength=h * w).reshape(h, w), lab, np.arange(1, n + 1))
    with np.errstate(invalid="ignore", divide="ignore"):
        mostly = np.flatnonzero(n_flat / np.maximum(n_cand, 1) >= ROOF_FLAT_SHARE) + 1
    roof &= np.isin(lab, mostly)
    out = none.copy()
    out[cand] = roof.ravel()[key[cand]]
    return out


class _Box:
    """The points of a COPC file inside a box, with the file's header (what load_3dep reads)."""

    def __init__(self, header, points):
        self.header = header
        self.x, self.y, self.z = points.x, points.y, points.z
        self.classification = points.classification
        self.number_of_returns = points.number_of_returns


def read_box(path: Path, lo, hi, utm_epsg, margin=5.0):
    """The file's points, read only around the box when the file is COPC (it is indexed by
    area: a whole state tile of 80 million points is not read to place a scan 200 m across).
    Any other file, or a COPC read that fails, is read whole."""
    import laspy
    try:
        from laspy.copc import Bounds
        with laspy.CopcReader.open(str(path)) as r:
            crs = r.header.parse_crs()
            h_crs = crs.sub_crs_list[0] if crs.is_compound else crs
            tr = Transformer.from_crs(CRS.from_epsg(utm_epsg), h_crs, always_xy=True)
            cx = [lo[0] - margin, hi[0] + margin, lo[0] - margin, hi[0] + margin]
            cy = [lo[1] - margin, lo[1] - margin, hi[1] + margin, hi[1] + margin]
            fx, fy = tr.transform(cx, cy)
            pts = r.query(Bounds(mins=np.array([min(fx), min(fy)]), maxs=np.array([max(fx), max(fy)])))
            return _Box(r.header, pts)
    except Exception as e:  # noqa: BLE001 (not COPC, or an older laspy: said, then read whole)
        print(f"{Path(path).name}: read whole ({type(e).__name__}: {str(e)[:80]})", flush=True)
        return laspy.read(path)


def outline_distance(B2, lo, shape):
    """Distance (m, capped) from every raster cell to the nearest building outline."""
    foot = np.zeros(shape, bool)
    ij = ((B2 - lo) / PX).astype(int)
    foot[ij[:, 1], ij[:, 0]] = True
    foot = ndimage.binary_fill_holes(ndimage.binary_closing(foot, iterations=8))
    edge = foot ^ ndimage.binary_erosion(foot)
    return np.minimum(ndimage.distance_transform_edt(~edge) * PX, CAP), edge


def move2d(P, c, dx, dy, yaw):
    ca, sa = np.cos(yaw), np.sin(yaw)
    return (P - c) @ np.array([[ca, -sa], [sa, ca]]).T + c + (dx, dy)


def search(Wp, dist, lo, shape, span=10.0, max_yaw=3.0):
    c = Wp.mean(0)

    def cost(dx, dy, yaw):
        q = ((move2d(Wp, c, dx, dy, yaw) - lo) / PX).astype(int)
        q[:, 0] = q[:, 0].clip(0, shape[1] - 1)
        q[:, 1] = q[:, 1].clip(0, shape[0] - 1)
        return float(dist[q[:, 1], q[:, 0]].mean())

    yaws = np.radians(np.arange(-max_yaw, max_yaw + 1e-9, 0.5))
    xs = np.arange(-span, span + 1e-9, 0.25)
    grid = np.array([[[cost(x, y, a) for y in xs] for x in xs] for a in yaws])
    k = np.unravel_index(grid.argmin(), grid.shape)
    # the next separate candidate (a local minimum more than 1.5 m from the best), any heading
    X, Y = np.meshgrid(xs, xs, indexing="ij")
    far = np.hypot(X - xs[k[1]], Y - xs[k[2]]) > 1.5
    g2 = grid.min(0)
    loc = (g2 == ndimage.minimum_filter(g2, size=5)) & far
    runner_up = float(g2[loc].min()) if loc.any() else float("inf")
    best = (grid[k], xs[k[1]], xs[k[2]], yaws[k[0]])
    for a in yaws[k[0]] + np.radians(np.arange(-0.5, 0.51, 0.05)):
        for x in xs[k[1]] + np.arange(-0.3, 0.31, 0.05):
            for y in xs[k[2]] + np.arange(-0.3, 0.31, 0.05):
                v = cost(x, y, a)
                if v < best[0]:
                    best = (v, x, y, a)
    at_edge = abs(best[1]) > span - 0.5 or abs(best[2]) > span - 0.5
    return {"cost": best[0], "dx": best[1], "dy": best[2], "yaw": best[3], "centre": c,
            "cost_gnss": cost(0, 0, 0), "runner_up_cost": runner_up, "at_search_edge": at_edge,
            "cost_fn": cost}


def ground_offset(S, nz, G, min_points=1000):
    """Height of our ground above 3DEP ground: the most common difference, then the median of
    differences near it (roofs and car tops are a minority among upward-facing points)."""
    up = nz > 0.95
    d, j = cKDTree(G[:, :2]).query(S[up, :2], k=8, distance_upper_bound=1.0, workers=-1)
    ok = np.isfinite(d).all(1)
    if ok.sum() < min_points:
        return None, int(ok.sum()), None
    gz = np.median(G[np.where(ok[:, None], j, 0), 2], axis=1)[ok]
    dz = S[up][ok, 2] - gz
    hist, edges = np.histogram(dz, bins=np.arange(dz.min(), dz.max() + 0.05, 0.05))
    mode = edges[hist.argmax()] + 0.025
    near = dz[np.abs(dz - mode) < 0.5]
    spread = np.percentile(near, [25, 75])
    return float(np.median(near)), int(len(near)), [round(float(s), 3) for s in spread]


def main():
    ap = argparse.ArgumentParser(description="Stage 3c: align the scan to USGS 3DEP lidar")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--raw", type=Path, help="scan folder (for the geoid separation in GGA)")
    ap.add_argument("--geoid-sep", type=float, help="geoid separation N, m (h_ell = H + N)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "align3dep")
    if stage.done() and not args.force:
        print(f"align3dep already done: {stage.marker.read_text()}")
        return
    if args.geoid_sep is None and args.raw is None:
        raise SystemExit("give --raw <scan folder> or --geoid-sep")
    out = stage.start()
    N = args.geoid_sep if args.geoid_sep is not None else geoid_sep_from_gga(args.raw)
    geo = json.loads((args.work / "georeference" / "transform.json").read_text())
    origin = np.array(geo["local_origin_utm"])
    rec = read_ply(args.work / "clean" / "cloud_clean_local.ply")
    S = np.c_[rec["x"], rec["y"], rec["z"]].astype(float) + origin
    nz = np.abs(rec["nz"])
    lo, hi = S[:, :2].min(0) - 30, S[:, :2].max(0) + 30
    load_3dep.roofs_found = 0
    T, cls = load_3dep(args.work / "3dep", lo, hi, geo["utm_epsg"])
    roofs_by_shape = load_3dep.roofs_found
    T[:, 2] += N  # orthometric -> ellipsoidal
    G, B = T[cls == 2], T[cls == 6]
    print(f"scan points {len(S)}, 3DEP ground {len(G)}, building {len(B)}", flush=True)

    # 1. east, north, heading from walls vs outlines
    shape = (int((hi[1] - lo[1]) / PX) + 1, int((hi[0] - lo[0]) / PX) + 1)
    dist, edge = outline_distance(B[:, :2], lo, shape)
    walls = nz < 0.2
    rng = np.random.default_rng(0)
    pick = rng.choice(np.flatnonzero(walls), min(40000, int(walls.sum())), replace=False)
    h = search(S[pick, :2], dist, lo, shape)
    c2 = h["centre"]
    S2 = S.copy()
    S2[:, :2] = move2d(S[:, :2], c2, h["dx"], h["dy"], h["yaw"])

    # 2. height from ground vs ground, after the horizontal move
    dz, n_ground, spread = ground_offset(S2, nz, G)
    up = 0.0 if dz is None else -dz
    S2[:, 2] += up

    improvement = 1 - h["cost"] / h["cost_gnss"]
    ambiguity = h["runner_up_cost"] / h["cost"]
    checks = {"walls_much_closer": improvement >= 0.30,
              "unambiguous": ambiguity >= 1.30,
              "inside_search_area": not h["at_search_edge"],
              "enough_ground": dz is not None}
    accepted = all(checks.values())
    # the height on its own, at the GNSS horizontal placement (used when the full fit fails)
    dz0, n0, spread0 = ground_offset(S, nz, G)
    height_checks = {"enough_ground": dz0 is not None,
                     "ground_differences_agree": spread0 is not None
                     and spread0[1] - spread0[0] <= 0.5}
    height_accepted = all(height_checks.values())
    H = np.eye(4)
    H[2, 3] = 0.0 if dz0 is None else -dz0

    def near_share(P2):
        q = ((P2 - lo) / PX).astype(int)
        q[:, 0] = q[:, 0].clip(0, shape[1] - 1)
        q[:, 1] = q[:, 1].clip(0, shape[0] - 1)
        return round(float((dist[q[:, 1], q[:, 0]] < 0.3).mean()), 3)

    # the new placement, in the same form as georeference/transform.json
    ca, sa = np.cos(h["yaw"]), np.sin(h["yaw"])
    R = np.array([[ca, -sa, 0], [sa, ca, 0], [0, 0, 1]])
    c3 = np.r_[c2, 0.0]
    D = np.eye(4)
    D[:3, :3] = R
    D[:3, 3] = c3 + np.r_[h["dx"], h["dy"], up] - R @ c3
    T_new = D @ np.array(geo["T_utm_map"])
    (out / "transform.json").write_text(json.dumps(
        {**geo, "T_utm_map": T_new.tolist(), "correction_utm": D.tolist(),
         "placed_by": "USGS 3DEP lidar fit", "accepted": accepted,
         "correction_utm_height_only": H.tolist(), "height_only_accepted": height_accepted},
        indent=1, default=plain))

    report = {
        "accepted": accepted, "checks": checks,
        "shift_from_gnss_m": {"east": round(float(h["dx"]), 2), "north": round(float(h["dy"]), 2),
                              "up": round(float(up), 2),
                              "heading_deg": round(float(np.degrees(h["yaw"])), 2)},
        "walls_to_outlines_mean_m_gnss_vs_fit": [round(h["cost_gnss"], 3), round(h["cost"], 3)],
        "walls_within_30cm_of_outline_gnss_vs_fit": [
            near_share(S[pick, :2]), near_share(S2[pick, :2])],
        "next_candidate_cost_ratio": round(float(ambiguity), 2),
        "ground_points_compared": n_ground,
        "ground_difference_iqr_m": spread,
        "geoid_separation_m": round(float(N), 3),
        "building_outlines_from": ("roofs found by their shape in the airborne scan (it has no building class): "
                                   f"{roofs_by_shape} points" if roofs_by_shape
                                   else "the airborne scan's building class"),
        "height_only": {"accepted": height_accepted, "checks": height_checks,
                        "up_m": None if dz0 is None else round(-dz0, 2),
                        "ground_points_compared": n0, "ground_difference_iqr_m": spread0,
                        "used": height_accepted and not accepted},
        "notes": ["3DEP accuracy: about 10 cm vertical; horizontal typically a few decimetres.",
                  "Roof eaves overhang walls; on a one-sided street this biases the fit toward "
                  "the street by roughly the overhang.",
                  "Check against aerial photos in QGIS (cloud_3dep.laz) before adopting."]}

    # overlay: outlines (blue), our walls at the GNSS placement (pink) and after (black);
    # outline stretches with a fitted wall within 30 cm turn green (else black would hide them)
    img = np.full(shape + (3,), 255, np.uint8)
    img[edge] = (90, 140, 230)
    hit = np.zeros(shape, bool)
    for P2, col in ((S[pick, :2], (240, 150, 150)), (S2[pick, :2], (0, 0, 0))):
        q = ((P2 - lo) / PX).astype(int)
        q[:, 0] = q[:, 0].clip(0, shape[1] - 1)
        q[:, 1] = q[:, 1].clip(0, shape[0] - 1)
        img[q[:, 1], q[:, 0]] = col
        if col == (0, 0, 0):
            hit[q[:, 1], q[:, 0]] = True
    matched = edge & ndimage.binary_dilation(hit, iterations=3)
    img[ndimage.binary_dilation(matched, iterations=2)] = (30, 170, 60)
    Image.fromarray(img[::-1]).save(out / "overlay.png")

    # both placements of the same cleaned cloud, to switch between over aerial photos
    rgb = np.c_[rec["red"], rec["green"], rec["blue"]]
    for name, P in (("cloud_3dep.laz", S2), ("cloud_gnss.laz", S)):
        write_las(out / name, P, rgb, np.zeros(len(P)), geo["utm_epsg"], geo["out_epsg"])
    print(json.dumps(stage.finish(report), indent=1))


if __name__ == "__main__":
    main()
