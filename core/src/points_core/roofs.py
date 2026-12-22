"""Buildings from their roofs (Fen 2026-12-06): roofer's roof faces from the airborne scan, kept to
what the scan shows, and walls straight down from the roof's edge.

For each building found (buildings.py):

1. **Roof points**: the airborne scan's last returns above the roof height that lie on a plane with
   their neighbours (a roof is flat locally; a tree's crown isn't; branches over the roof are left
   out of each fit).
2. **Outline**: where those points are, small gaps between them closed and thin bits dropped,
   squared to the way the roof slopes (each wing to its own roof's direction), jogs smaller than
   `join` and edges shorter than `min_edge` removed.
3. **Faces**: roofer (TU Delft) on the roof points inside the outline (roofer.py).
4. **Check and fix**: faces trimmed to the outline and notches filled from their neighbour; a face
   its own points don't support merged into the neighbour that fits them better; small or thin faces
   merged unless the points are on them and on no neighbour; edges between roof levels moved to
   where the points change from one level to the other; steps rebuilt exactly where two faces meet.
5. **Walls**: straight down from the roof's edge to the ground ("roof", the default), their tops
   following the roof's underside; or, experimental, the walls the ground-based scan saw, with the
   roof reaching past them by the overhang ("scan").

Everything is in the CRS's units. Nothing is made up: a building whose roof can't be made keeps its
roof outline, and the report says why.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from . import rasterops as ro
from .pipelines import FT
from .shells import Shell, _angdiff, _offset_ring, _open_ring, _poly, _rings, _signed_area, regularise_ring

WALLS = (("roof", "From the roof's edge (default)"), ("scan", "From the ground-based scan (experimental)"))


@dataclass(frozen=True)
class RoofSettings:
    """Lengths in metres (defaults are round feet); used in the CRS's units."""

    walls: str = "roof"  # "roof": straight down from the roof's edge; "scan": the walls the scan saw (experimental)
    margin_m: float = 25 * FT  # points read this far around a building
    roof_min_m: float = 6 * FT  # roof points are at least this high above the ground
    flat_radius_m: float = 3 * FT  # a roof point's neighbours, for its plane (at least; see flat_radius)
    flat_radius_most_m: float = 5 * FT
    flat_points: float = 20.0  # ... wide enough to hold about this many points of the scan
    piece_gap_m: float = (
        5 * FT
    )  # pieces of one roof this close are one building; further apart, buildings of their own
    flat_tol_m: float = 0.4 * FT  # neighbours within this of the plane count
    on_plane_m: float = 0.3 * FT  # the point itself is this close to it
    min_neighbours: int = 6
    cell_m: float = 1 * FT  # the outline's grid
    close_cells: int = 2  # gaps between points closed up to about twice this many cells
    join_m: float = 3 * FT  # parallel edges this close become one (jogs removed; Fen 2026-12-06)
    min_edge_m: float = 6 * FT  # edges shorter than this are removed
    min_area_m2: float = 100 * FT * FT  # a roof smaller than this isn't a building's
    min_face_m2: float = 50 * FT * FT  # smaller faces merged into their neighbour (unless the points are on them)
    min_face_width_m: float = 2 * FT
    face_fit_m: float = 0.5 * FT  # a face fits its points within this (median)
    straight_m: float = 1.5 * FT  # edges between faces drawn straight where they stray no more than this
    simple_loss: float = 0.02  # ... or further, while no more than this share of the roof points leave their faces
    min_step_m: float = 0.3 * FT  # a step between roof levels at least this high
    overhang_m: float = 1.5 * FT  # "scan" walls: how far the roof reaches past a wall nobody measured

    def as_dict(self) -> dict:
        """For the run's record and cache keys."""
        return asdict(self)


# ---------------------------------------------------------------------------- 1. roof points


def flat_radius(P: dict, units, st: RoofSettings) -> float:
    """How far round a point its plane is judged, in the CRS's units: wider where the scan is sparse. (Fen's round 3:
    Farmhouse's airborne scan has 0.4 points a square foot, Woodland's 2.6; at 3 ft its roofs broke into pieces.)"""
    least, most = units.to_crs(st.flat_radius_m), units.to_crs(st.flat_radius_most_m)
    if not len(P["X"]):
        return least
    cell = units.to_crs(5 * FT)
    cells = np.unique(np.floor(np.c_[P["X"], P["Y"]] / cell).astype(np.int64), axis=0)
    density = len(P["X"]) / (len(cells) * cell**2)
    return float(np.clip(np.sqrt(st.flat_points / (np.pi * density)), least, most))


def roof_points(P: dict, units, st: RoofSettings, radius: float | None = None) -> np.ndarray:
    """(n × 4) x, y, z, slope direction (degrees mod 90, NaN where flat) of the roof points among
    P (arrays X, Y, Z, HeightAboveGround, ReturnNumber, NumberOfReturns)."""
    from scipy.spatial import cKDTree

    h = P["HeightAboveGround"]
    m = (h > units.z_to_crs(st.roof_min_m)) & (P["ReturnNumber"] == P["NumberOfReturns"])
    xyz = np.c_[P["X"][m], P["Y"][m], P["Z"][m]]
    if len(xyz) < st.min_neighbours:
        return np.zeros((0, 4))
    tol, on = units.z_to_crs(st.flat_tol_m), units.z_to_crs(st.on_plane_m)
    reach = units.z_to_crs(3 * FT)
    tree = cKDTree(xyz[:, :2])
    flat = np.zeros(len(xyz), bool)
    az = np.full(len(xyz), np.nan)
    for i, nb in enumerate(tree.query_ball_point(xyz[:, :2], radius or flat_radius(P, units, st))):
        if len(nb) < st.min_neighbours:
            continue
        Q = xyz[nb]
        keep = np.abs(Q[:, 2] - xyz[i, 2]) < reach  # branches over the roof are left out of the fit
        n = c = None
        for _ in range(3):
            if keep.sum() < st.min_neighbours:
                break
            c = Q[keep].mean(0)
            _, _, vt = np.linalg.svd(Q[keep] - c, full_matrices=False)
            n = vt[2]
            keep = np.abs((Q - c) @ n) < tol
        if n is None or keep.sum() < st.min_neighbours or abs(n[2]) < 0.35 or abs((xyz[i] - c) @ n) >= on:
            continue
        flat[i] = True
        if np.hypot(n[0], n[1]) > 0.09:  # sloping: the way it slopes gives the building's direction
            az[i] = np.degrees(np.arctan2(n[1], n[0])) % 90
    return np.c_[xyz[flat], az[flat]]


# ---------------------------------------------------------------------------- 2. outline


def _main_direction(ring) -> float:
    """The direction of the smallest rectangle around a ring."""
    hull = _poly(ring).ConvexHull()
    pts = np.array(hull.GetGeometryRef(0).GetPoints())[:, :2]
    best = None
    for a in np.arange(0, 90, 0.25):
        t = np.radians(a)
        q = pts @ np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])
        area = np.ptp(q[:, 0]) * np.ptp(q[:, 1])
        if best is None or area < best[0]:
            best = (area, a)
    return float(best[1])


def roof_directions(R: np.ndarray, ring, reach: float) -> tuple:
    """(directions, dirs_at) from the way the roof slopes: the main one, and a second where enough
    of the roof slopes another way (a wing turned on its own); dirs_at(point) says which applies
    there (the one most of the roof within `reach` follows). A flat roof: the tightest rectangle."""
    a = R[:, 3]
    ok = np.isfinite(a)
    if ok.sum() < max(30, 0.3 * len(R)):  # a flat roof (its few tilted points are noise): the tightest rectangle
        return [_main_direction(ring)], None
    bins = np.arange(0, 90, 0.5)

    def peak(sel):
        counts = np.array([(_angdiff(a[sel], b, 90) < 3).sum() for b in bins])
        b = bins[int(np.argmax(counts))]
        m = sel & (_angdiff(a, b, 90) < 3)
        return float((b + (((a[m] - b + 45) % 90) - 45).mean()) % 90), int(m.sum())

    d1, _ = peak(ok)
    dirs = [d1]
    rest = ok & (_angdiff(a, d1, 90) >= 5)
    if rest.sum() >= 30:
        d2, n2 = peak(rest)
        if n2 >= 0.1 * ok.sum():
            dirs.append(d2)
    if len(dirs) == 1:
        return dirs, None
    from scipy.spatial import cKDTree

    tree, A = cKDTree(R[ok, :2]), a[ok]

    def at(mid):
        nb = tree.query_ball_point(mid, reach)
        if not nb:
            return [dirs[0]]
        return [dirs[int(np.argmax([(_angdiff(A[nb], d, 90) < 3).sum() for d in dirs]))]]

    return dirs, at


def _mask_pieces(R: np.ndarray, cell: float, close: int):
    """The roof points rasterised, gaps closed and thin bits dropped, as polygons (one per piece)."""
    from osgeo import ogr

    from .grids import GridSpec

    x0, y0 = np.floor(R[:, 0].min()) - 5 * cell, np.floor(R[:, 1].min()) - 5 * cell
    w = int((R[:, 0].max() - x0) / cell) + 6
    h = int((R[:, 1].max() - y0) / cell) + 6
    spec = GridSpec(float(x0), float(y0), cell, w, h)
    m = np.zeros((h, w), bool)
    r, c = spec.index(R[:, 0], R[:, 1])
    ok = r >= 0
    m[r[ok], c[ok]] = True
    m = ro.erode(ro.dilate(m, close), close)  # close the gaps between points
    m = ro.dilate(ro.erode(m, close), close)  # drop thin bits
    lab, n = ro.label(m)
    return [ogr.CreateGeometryFromWkb(w_) for w_ in ro.polygons(lab, spec).values()]


def outlines(R: np.ndarray, seed, units, st: RoofSettings) -> list:
    """[(polygon, directions, dirs_at)] of the roofs where the scan has roof points, on the building's seed outline,
    largest first; empty when there's no roof there. Pieces close together are one building, others buildings of their
    own. (Fen's round 3: only the largest piece was kept, so whole wings and houses were lost.)"""
    cell = units.to_crs(st.cell_m)
    pieces = [g for g in _mask_pieces(R, cell, st.close_cells) if g.Intersects(seed)]
    pieces = [g for g in pieces if g.GetArea() >= units.to_crs(1.0) ** 2 * st.min_area_m2]
    if not pieces:
        return []
    g = pieces[0]
    for p in pieces[1:]:
        g = g.Union(p)
    half = units.to_crs(st.piece_gap_m) / 2
    g = g.Buffer(half + cell / 10).Buffer(-half - cell / 10)
    out = []
    for piece in sorted(_parts(g), key=lambda q: -q.GetArea()):
        ring = max(_rings(piece.Buffer(0)), key=lambda r: abs(_signed_area(r)))
        on = _points_in(R, piece.Buffer(cell))
        dirs, dirs_at = roof_directions(on if len(on) >= 30 else R, ring, units.to_crs(10 * FT))
        rr, _ = regularise_ring(
            ring,
            dirs,
            [],
            cell,
            0,
            join=units.to_crs(st.join_m),
            min_edge=units.to_crs(st.min_edge_m),
            dirs_at=dirs_at,
        )
        out.append((_poly(_open_ring(rr)), dirs, dirs_at))
    return out


# ---------------------------------------------------------------------------- 4. check and fix


def plane_of(ring) -> tuple:
    """(centre, upward normal) of a roof face's ring."""
    r = np.asarray(ring, dtype=float)
    c = r.mean(0)
    _, _, vt = np.linalg.svd(r - c)
    n = vt[2]
    return c, (n if n[2] >= 0 else -n)


def z_on(c, n, x, y):
    """The plane's height at x, y."""
    return c[2] - (n[0] * (np.asarray(x) - c[0]) + n[1] * (np.asarray(y) - c[1])) / n[2]


def _parts(g) -> list:
    if g is None or g.IsEmpty():
        return []
    name = g.GetGeometryName()
    if name in ("POLYGON", "LINESTRING"):
        return [g]
    return [g.GetGeometryRef(i).Clone() for i in range(g.GetGeometryCount())]


def straighten(faces: list, rp) -> tuple:
    """Faces (rings with z) trimmed to the outline rp, the notches between them and it filled from
    the face that borders each most. Returns (faces as [polygon, centre, normal], notches filled)."""
    out = []
    for r in faces:
        c, n = plane_of(r)
        if abs(n[2]) < 1e-3:  # a vertical face: a step, rebuilt later
            continue
        out.append([_poly(np.asarray(r)[:, :2]).Buffer(0), c, n])
    if not out:
        return out, 0
    U = out[0][0]
    for f in out[1:]:
        U = U.Union(f[0])
    filled = 0
    for g in _parts(rp.Buffer(0).Difference(U)):
        if g.GetArea() < 1e-4:
            continue
        best, bl = None, 0.0
        for f in out:
            if g.Buffer(0.05).Intersects(f[0]):
                ln = g.Buffer(0.05).Intersection(f[0].Boundary()).Length()
                if ln > bl:
                    best, bl = f, ln
        if best is not None:
            best[0] = best[0].Union(g).Buffer(0)
            filled += 1
    for f in out:
        f[0] = f[0].Intersection(rp).Buffer(-0.1).Buffer(0.1)
    return [f for f in out if f[0] is not None and not f[0].IsEmpty() and f[0].GetArea() > 0.5], filled


def _points_in(R, g):
    from osgeo import ogr

    if len(R) == 0:
        return R
    e = g.GetEnvelope()
    cand = np.flatnonzero((R[:, 0] > e[0]) & (R[:, 0] < e[1]) & (R[:, 1] > e[2]) & (R[:, 1] < e[3]))
    pt = ogr.Geometry(ogr.wkbPoint)
    keep = []
    for k in cand:
        pt.Empty()
        pt.AddPoint_2D(float(R[k, 0]), float(R[k, 1]))
        if g.Contains(pt):
            keep.append(k)
    return R[keep]


def tidy(faces: list, R: np.ndarray, units, st: RoofSettings, ring=None) -> tuple:
    """Check and fix the faces ([polygon, centre, normal]) against the roof points R. Returns
    (faces, steps (vertical quads), notes)."""
    fit_tol, min_step = units.z_to_crs(st.face_fit_m), units.z_to_crs(st.min_step_m)
    a2 = units.to_crs(1.0) ** 2
    min_area, min_width = st.min_face_m2 * a2, units.to_crs(st.min_face_width_m)
    F = [dict(g=g, c=c, n=n) for g, c, n in faces]

    def fit(f, q):
        return float(np.median(np.abs(q[:, 2] - z_on(f["c"], f["n"], q[:, 0], q[:, 1])))) if len(q) else np.inf

    def neighbours(f):
        return [o for o in F if o is not f and f["g"].Buffer(0.1).Intersects(o["g"])]

    merged = 0
    changed = True
    while changed:  # a face its own points don't fit, where a neighbour's plane fits them better
        changed = False
        for f in sorted(F, key=lambda f: f["g"].GetArea()):
            q = _points_in(R, f["g"])
            if len(q) < 5:
                continue
            own = fit(f, q)
            if own < fit_tol:
                continue
            best = min(neighbours(f), key=lambda o: fit(o, q), default=None)
            if best is not None and fit(best, q) < 0.7 * own:
                best["g"] = best["g"].Union(f["g"]).Buffer(0)
                F.remove(f)
                merged += 1
                changed = True
                break
    changed = True
    while changed:  # small or thin faces, unless the points are on them and on no neighbour
        changed = False
        for f in sorted(F, key=lambda f: f["g"].GetArea()):
            thin = f["g"].Buffer(-min_width / 2)
            if (
                f["g"].GetArea() >= min_area
                and thin is not None
                and not thin.IsEmpty()
                and thin.GetArea() > 0.3 * f["g"].GetArea()
            ):
                continue
            q = _points_in(R, f["g"])
            nbs = neighbours(f)
            if len(q) >= 8 and fit(f, q) < fit_tol and min((fit(o, q) for o in nbs), default=np.inf) > 2 * fit_tol:
                continue  # small, but real: the scan's points are on it
            best, bl = None, 0.0
            for o in nbs:
                a = f["g"].Buffer(0.05).Intersection(o["g"]).GetArea()
                if a > bl:
                    best, bl = o, a
            if best is None:
                continue
            best["g"] = best["g"].Union(f["g"]).Buffer(0)
            F.remove(f)
            merged += 1
            changed = True
            break
    moved = _move_step_edges(F, R, units, min_step)
    F = [f for f in F if not f["g"].IsEmpty() and f["g"].GetArea() > 0.5]
    drawn = simplest([[f["g"], f["c"], f["n"]] for f in F], R, units, st, ring)
    F = [dict(g=g, c=c, n=n) for g, c, n in drawn]
    steps = _steps(F, min_step)
    notes = []
    if merged:
        notes.append(f"{merged} roof face(s) the points didn't support merged into their neighbour")
    if moved:
        notes.append(f"{moved} edge(s) between roof levels moved to where the points change level")
    return [[f["g"], f["c"], f["n"]] for f in F], steps, notes


def _edge_segments(a, b) -> list:
    edge = a["g"].Boundary().Intersection(b["g"].Buffer(0.1))
    segs = []
    for ln in _parts(edge):
        if ln.GetGeometryName() != "LINESTRING":
            continue
        pts = np.array(ln.GetPoints())[:, :2]
        segs += [(pts[k], pts[k + 1]) for k in range(len(pts) - 1)]
    return segs


def _move_step_edges(F, R, units, min_step) -> int:
    """Where two faces meet at different heights, the edge between them moved (up to 3 ft) to where
    the roof points change from one face's plane to the other's."""
    from osgeo import ogr

    if len(R) == 0:
        return 0
    reach, near_m = units.to_crs(3 * FT), units.to_crs(4 * FT)
    cands = np.arange(-reach, reach + 1e-9, units.to_crs(0.25 * FT))
    zero = int(np.argmin(np.abs(cands)))
    moved = 0
    for i in range(len(F)):
        for j in range(len(F)):
            a, b = F[i], F[j]
            if i == j or a["g"].IsEmpty() or b["g"].IsEmpty() or not a["g"].Buffer(0.1).Intersects(b["g"]):
                continue
            for p, q in _edge_segments(a, b):
                L = float(np.linalg.norm(q - p))
                if L < units.to_crs(3 * FT):
                    continue
                d = (q - p) / L
                nrm = np.array([-d[1], d[0]])
                mid = (p + q) / 2
                probe = ogr.Geometry(ogr.wkbPoint)
                probe.AddPoint_2D(*(mid + nrm * units.to_crs(0.3 * FT)))
                if not b["g"].Contains(probe):
                    nrm = -nrm
                if abs(z_on(a["c"], a["n"], *mid) - z_on(b["c"], b["n"], *mid)) < min_step:
                    continue  # a ridge or a valley: the planes meet there already
                t_ = (R[:, :2] - p) @ d
                s_ = (R[:, :2] - p) @ nrm
                near = (t_ > 0.05 * L) & (t_ < 0.95 * L) & (np.abs(s_) < near_m)
                if near.sum() < 6:
                    continue
                Q, s_ = R[near], s_[near]
                ra = np.abs(Q[:, 2] - z_on(a["c"], a["n"], Q[:, 0], Q[:, 1]))
                rb = np.abs(Q[:, 2] - z_on(b["c"], b["n"], Q[:, 0], Q[:, 1]))
                ok = np.minimum(ra, rb) < units.z_to_crs(0.7 * FT)
                if ok.sum() < 6:
                    continue
                on_a = ra < rb
                err = np.array([((s_[ok] < t) != on_a[ok]).sum() for t in cands])
                k = int(np.argmin(err))
                t = float(cands[k])
                if abs(t) < units.to_crs(0.5 * FT) or err[k] >= err[zero]:
                    continue
                pad = d * units.to_crs(0.2 * FT)
                strip = _poly(np.array([p - pad, q + pad, q + pad + nrm * t, p - pad + nrm * t])).Buffer(0)
                take, give = (b, a) if t > 0 else (a, b)
                piece = take["g"].Intersection(strip)
                if piece is None or piece.IsEmpty() or piece.GetArea() < 0.5:
                    continue
                give["g"] = give["g"].Union(piece).Buffer(0)
                take["g"] = take["g"].Difference(piece).Buffer(0)
                moved += 1
    return moved


def _arcs(net, keep=None, near: float = 0.0) -> list:
    """The runs of edge (n × 2) between corners where three or more edges meet, or an edge ends, in noded lines; also
    cut at the corners in keep (n × 2): the point of the lines nearest each, within near, is put on it."""
    links: dict = {}
    for ln in _parts(net):
        pts = [tuple(np.round(q[:2], 6)) for q in ln.GetPoints()]
        for a, b in zip(pts, pts[1:]):
            if a != b:
                links.setdefault(a, set()).add(b)
                links.setdefault(b, set()).add(a)
    done, arcs = set(), []
    stops = {p for p, to in links.items() if len(to) != 2}
    exact = {}
    if keep is not None and len(keep) and links:
        at = np.array(list(links))
        for q in np.asarray(keep, float):
            d = np.hypot(*(at - q).T)
            if d.min() <= near:
                stops.add(tuple(at[int(np.argmin(d))]))
                exact[tuple(at[int(np.argmin(d))])] = tuple(q)

    def walk(a, b):
        run = [a, b]
        done.add(frozenset((a, b)))
        while run[-1] not in stops and run[-1] != run[0]:
            nxt = next(q for q in links[run[-1]] if q != run[-2])
            done.add(frozenset((run[-1], nxt)))
            run.append(nxt)
        arcs.append(np.array([exact.get(q, q) for q in run]))

    for corners_only in (True, False):  # (then closed runs that meet nothing)
        for a in links:
            if corners_only and a not in stops:
                continue
            for b in links[a]:
                if frozenset((a, b)) not in done:
                    walk(a, b)
    return arcs


def _straightened(run: np.ndarray, tol: float) -> np.ndarray:
    """A run of edge with no point further than tol from it left out (Douglas and Peucker); its ends stay."""
    if len(run) < 3:
        return run
    a, d = run[0], run[-1] - run[0]
    L = float(np.hypot(*d))
    off = np.hypot(*(run - a).T) if L < 1e-9 else np.abs((run[:, 0] - a[0]) * d[1] - (run[:, 1] - a[1]) * d[0]) / L
    k = int(np.argmax(off))
    if off[k] <= tol:
        return run[[0, -1]]
    return np.vstack([_straightened(run[: k + 1], tol)[:-1], _straightened(run[k:], tol)])


def straight_edges(F: list, tol: float, grid: float, keep=None) -> list:
    """The faces ([polygon, centre, normal]) with the edges they share, and their outer edge, drawn straight: each run
    of edge between two corners where faces meet is simplified by up to tol, once, so neighbours still meet exactly.
    (Fen's rounds 2 and 3: "the roofs and walls have some odd jags". Cutting and joining faces had left about 150
    corners on each.) keep: corners that stay (the building's outline: its walls stand there). The faces come back as
    they were when the result isn't as whole as they are."""
    from osgeo import ogr

    if not F or not hasattr(ogr.Geometry, "SetPrecision"):  # (GDAL 3.9 on)
        return F

    def noded(lines, snap=True):
        out = ogr.Geometry(ogr.wkbMultiLineString)
        for pts in lines:
            ln = ogr.Geometry(ogr.wkbLineString)
            for x, y in pts:
                ln.AddPoint_2D(float(x), float(y))
            out.AddGeometry(ln)
        return (out.SetPrecision(grid) if snap else out).UnaryUnion()

    def given(net):
        """Each cell of the net to the face it lies on most; the faces put together again."""
        out = [None] * len(F)
        for g in _parts(net.Polygonize()):
            over = [g.Intersection(f[0]).GetArea() for f in F]
            if max(over) < grid**2 and g.GetArea() < (20 * grid) ** 2:  # a speck left open where corners were rounded
                g_ = g.Buffer(2 * grid)
                over = [1e6 * g_.Intersection(f[0]).GetArea() for f in F]
            k = int(np.argmax(over))
            if over[k] > 0.3 * g.GetArea():
                out[k] = g.Clone() if out[k] is None else out[k].Union(g)
        return out

    def edges(polys):
        whole = [g for p in polys for g in _parts(p) if g.GetGeometryName() == "POLYGON" and g.GetArea() > grid**2]
        return [np.vstack([r, r[:1]]) for g in whole for r in _rings(g)]

    at = np.array(F[0][0].GetEnvelope())[[0, 2]].round()  # (near 0, 0, where rounding to the grid is exact enough)
    here = F
    keep = None if keep is None else np.asarray(keep, float)[:, :2] - at
    F = [[_moved(f[0], -at), f[1], f[2]] for f in F]
    try:
        whole = given(noded(edges([f[0] for f in F])))  # (slivers between faces go to one of them)
        if any(g is None for g in whole):
            return here
        new = given(noded([_straightened(a, tol) for a in _arcs(noded(edges(whole)), keep, 10 * grid)], False))
    except RuntimeError:
        return here
    area, after = sum(f[0].GetArea() for f in F), sum(g.GetArea() for g in new if g is not None)
    if any(g is None or g.IsEmpty() for g in new) or abs(after - area) > 0.05 * area:
        return here
    return [[_moved(g.Buffer(0), at), f[1], f[2]] for g, f in zip(new, F)]


def simplest(F: list, R: np.ndarray, units, st: RoofSettings, ring=None) -> list:
    """The faces with edges as straight as the points allow: the most that can be straightened with no more than
    simple_loss of the roof points leaving their faces (Fen's round 4: "the roof is just a bit jumbled and jagged,
    can be simplified to be more correct"); st.straight_m where nothing more does."""
    grid, near = units.to_crs(0.05 * FT), units.z_to_crs(1 * FT)

    def on(faces) -> float:
        z = roof_z(faces, R[:, :2])
        return float((np.isfinite(z) & (np.abs(R[:, 2] - z) < near)).mean())

    if len(R):
        least = on(F) - st.simple_loss
        for ft in (8, 6, 5, 4, 3, 2):
            G = straight_edges(F, units.to_crs(ft * FT), grid, ring)
            if G is not F and on(G) >= least:
                return G
    return straight_edges(F, units.to_crs(st.straight_m), grid, ring)


def _moved(g, by):
    """A polygon (holes and parts too) moved by (dx, dy)."""
    g = g.Clone()
    for part in range(g.GetGeometryCount()) if g.GetGeometryName() != "POLYGON" else [None]:
        poly = g if part is None else g.GetGeometryRef(part)
        for k in range(poly.GetGeometryCount()):
            ring = poly.GetGeometryRef(k)
            for q in range(ring.GetPointCount()):
                ring.SetPoint_2D(q, ring.GetX(q) + float(by[0]), ring.GetY(q) + float(by[1]))
    return g


def _steps(F, min_step) -> list:
    """Vertical quads where two faces share an edge and their planes are apart by min_step or more."""
    steps = []
    for i in range(len(F)):
        for j in range(i + 1, len(F)):
            a, b = F[i], F[j]
            shared = a["g"].Buffer(0.05).Intersection(b["g"].Buffer(0.05))
            if shared is None or shared.IsEmpty() or shared.GetArea() < 0.05:
                continue
            for p, q in _edge_segments(a, b):
                if np.linalg.norm(q - p) < 0.5:
                    continue
                za = [z_on(a["c"], a["n"], *p), z_on(a["c"], a["n"], *q)]
                zb = [z_on(b["c"], b["n"], *p), z_on(b["c"], b["n"], *q)]
                if max(abs(za[0] - zb[0]), abs(za[1] - zb[1])) < min_step:
                    continue
                lo = [min(za[0], zb[0]), min(za[1], zb[1])]
                hi = [max(za[0], zb[0]), max(za[1], zb[1])]
                steps.append([[*p, lo[0]], [*q, lo[1]], [*q, hi[1]], [*p, hi[0]]])
    return steps


# ---------------------------------------------------------------------------- 5. walls


def roof_z(F, xy) -> np.ndarray:
    """Height of the highest face over each point (NaN where there's none)."""
    from osgeo import ogr

    z = np.full(len(xy), np.nan)
    pt = ogr.Geometry(ogr.wkbPoint)
    for g, c, n in F:
        poly = g.Buffer(0.02)
        e = poly.GetEnvelope()
        for k, (x, y) in enumerate(xy):
            if not (e[0] <= x <= e[1] and e[2] <= y <= e[3]):
                continue
            pt.Empty()
            pt.AddPoint_2D(float(x), float(y))
            if poly.Contains(pt):
                zz = float(z_on(c, n, x, y))
                z[k] = zz if np.isnan(z[k]) else max(z[k], zz)
    return z


def walls_under(ring, F, ground_at, seen_lines=(), units=None) -> list:
    """One wall per edge of the ring (counter-clockwise): its base the ground just outside, its top
    the roof's underside along it, simplified to straight pieces (a gable end rises to its peak)."""
    from osgeo import ogr

    ring = np.asarray(ring, dtype=float)
    if _signed_area(ring) < 0:
        ring = ring[::-1]
    step = units.to_crs(0.5 * FT) if units else 0.5
    out = []
    for k in range(len(ring)):
        p, q = ring[k], ring[(k + 1) % len(ring)]
        L = float(np.linalg.norm(q - p))
        if L < 1e-6:
            continue
        d = (q - p) / L
        nout = np.array([d[1], -d[0]])
        ts = np.linspace(0, L, max(3, int(L / step) + 1))
        tz = roof_z(F, p + np.outer(ts, d) - nout * 0.1 * step)
        gz = ground_at(p + np.outer(ts, d) + nout * 2 * step)
        ok = np.isfinite(tz)
        prof = np.c_[ts[ok], tz[ok]]
        if len(prof) > 1:
            line = ogr.Geometry(ogr.wkbLineString)
            for t, z in prof:
                line.AddPoint_2D(float(t), float(z))
            prof = np.array(line.SimplifyPreserveTopology(0.1 * step * 2).GetPoints())[:, :2]
        seen = 0.0
        for s_ in seen_lines:
            dd = np.asarray(s_[1]) - np.asarray(s_[0])
            ln = np.linalg.norm(dd)
            if ln > 0 and abs(abs((dd / ln) @ d) - 1) < 0.01 and abs((np.asarray(s_[0]) - p) @ nout) < 2 * step:
                seen = 1.0
        base = float(np.nanmin(gz)) if np.isfinite(gz).any() else None
        out.append(
            dict(
                p=[float(p[0]), float(p[1])],
                q=[float(q[0]), float(q[1])],
                base_z=base,
                top=[[float(t), float(z)] for t, z in prof],
                top_z=float(prof[:, 1].min()) if len(prof) else None,
                peak_z=float(prof[:, 1].max()) if len(prof) else None,
                seen=seen,
                missing=float((~ok).mean()),
            )
        )
    return out


# ---------------------------------------------------------------------------- the faces as a Shell


def _face_record(g, c, n) -> list:
    out = []
    for rg in _rings(g):
        if abs(_signed_area(rg)) < 0.5:
            continue
        z = z_on(c, n, rg[:, 0], rg[:, 1])
        slope = float(np.degrees(np.arccos(min(1.0, abs(n[2])))))
        aspect = float((np.degrees(np.arctan2(n[0], n[1]))) % 360)  # the way it drains, clockwise from north
        out.append(
            dict(
                ring=[[float(x), float(y), float(zz)] for (x, y), zz in zip(rg, z)],
                kind="flat" if slope < 5 else "pitched",
                slope=round(slope, 1),
                aspect=round(aspect, 1) if slope >= 5 else None,
            )
        )
    return out


def make_shell(bid, ring, F, steps, walls, R, units, outline_from, overhang, notes) -> Shell:
    """The building's Shell (shells.Shell, as the GeoPackage writes it) from its tidied faces."""
    roofs = []
    for g, c, n in F:
        roofs += _face_record(g, c, n)
    # how much of the roof the faces explain: share of roof points within 1 ft of the face over them
    explained = None
    if len(R):
        z = roof_z(F, R[:, :2])
        good = np.isfinite(z) & (np.abs(R[:, 2] - z) < units.z_to_crs(1 * FT))
        explained = float(good.mean())
    for r in roofs:
        r["confidence"] = None if explained is None else round(explained, 2)
    tops = [w["top_z"] for w in walls if w["top_z"] is not None]
    peaks = [w["peak_z"] for w in walls if w["peak_z"] is not None]
    for w in walls:
        w.update(thickness=round(units.to_crs(0.5 * FT), 3), measured=0, confidence=explained)
    sh = Shell(
        building_id=int(bid),
        outline=[[float(x), float(y)] for x, y in _open_ring(np.asarray(ring))],
        outline_from=outline_from,
        overhang=overhang,
        walls=walls,
        roofs=roofs,
        roof_outline=[[float(x), float(y)] for x, y in _open_ring(np.asarray(ring))],
        eave_z=float(np.median(tops)) if tops else None,
        roof_z=float(max(peaks)) if peaks else None,
        confidence=0.0 if explained is None else round(explained, 2),
        notes=list(notes),
        steps=[[[float(v) for v in p] for p in s] for s in steps],
    )
    return sh


def offset_inward(poly, by: float):
    """The polygon's outer ring moved inward by `by` (the walls under an overhang)."""
    ring = _rings(poly)[0]
    return _poly(_offset_ring(ring, -by)) if by > 0 else poly
