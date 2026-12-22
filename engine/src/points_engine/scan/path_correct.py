#!/usr/bin/env python3
"""Path correction (2026-12-09, Fen: "a system that can bend the path back"): an optional step
between trajectory and georeference that removes slow drift from the lidar path.

Why: KISS-ICP plus the gyro is odometry; small errors add up. Longwalk (32 min, 2.9 km) shows it
three ways: the path's tilt drifts from gravity (1.2 deg median against the accelerometer averaged
over a minute; Courtyard 0.3 deg), its height wanders against the state DEM (7.5 ft p10-p90), and
where the walk returns the two passes disagree (median 1.2 m, max 8 m: doubled walls).

How (a pose graph, 4 degrees of freedom per keyframe: position and heading):
  1. keyframes every KEY_S seconds (plus the moments the ties refer to);
  2. tilt from gravity: each keyframe's tilt is reset to the accelerometer averaged over
     +-TILT_WINDOW_S (walls stay vertical by construction; the solve never changes tilt);
  3. odometry: the path's own body-frame step between neighbouring keyframes, re-expressed with
     the corrected tilt, so a tilt error no longer drives height drift;
  4. returns: where the walk comes back, the measured move between the two passes (revisit_check
     fits, body-frame); a share is held out to judge the result honestly;
  5. GNSS (when present): the used fixes (georeference's selection), loose (1.5 m horizontal,
     4 m vertical);
  6. DEM (optional): the ground under each keyframe from the DEM plus the scanner's height above
     its own ground (from the lidar around it): keeps the height on the bare earth;
  7. solved with robust least squares (scipy, soft-L1), or GTSAM (--solver gtsam) to compare;
  8. ROUNDS: on the corrected path, look for returns again (wider: drift no longer hides them),
     fit them, solve again.
The corrected path is written as <out>/trajectory/poses.tum in a new work folder that links the
source's ingest and masks, so the rest of the pipeline (georeference onward) runs on it unchanged.

Writes <out>/path_correct/: DONE.json (before/after numbers), ties.npz, keyframes.csv,
before_after.png (top view and height against the DEM).
Usage: python -m points_engine.scan.path_correct --work <source work> --out <new work>
           [--raw <scan folder>] [--dem <GeoTIFF>] [--rounds 2] [--solver scipy|gtsam]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation, Slerp

from .colorize import PoseTrack
from .georeference import load_tum
from .revisit_check import find_returns, fit as fit_pair, sub_cloud, FIT_MIN

KEY_S = 1.0
TILT_WINDOW_S = 10.0
SIG_ODO_T = 0.02          # m per keyframe step, plus ODO_T_FRAC of the step length
ODO_T_FRAC = 0.01
SIG_ODO_YAW = np.radians(0.1)
SIG_TIE_T = 0.05
SIG_TIE_YAW = np.radians(0.5)
SIG_GPS_H = 1.5
SIG_GPS_V = 4.0
SIG_DEM = 0.3
MAX_NFEV = 1000
HOLD_OUT_EVERY = 4        # every 4th tie is kept out of the solve, to check the result


# ---------- small rotation helpers (Z-Y-X: R = Rz(yaw) Ry(pitch) Rx(roll)) ----------
def yaw_of(R):
    return np.arctan2(R[..., 1, 0], R[..., 0, 0])


def rz(a):
    c, s = np.cos(a), np.sin(a)
    out = np.zeros(np.shape(a) + (3, 3))
    out[..., 0, 0], out[..., 0, 1], out[..., 1, 0], out[..., 1, 1] = c, -s, s, c
    out[..., 2, 2] = 1
    return out


# ---------- inputs ----------
def frame_F(work: Path):
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    T = np.array(geo["T_utm_map"])
    origin = np.array(geo["local_origin_utm"])
    TF = T.copy()
    TF[:3, 3] -= origin
    return TF, origin, geo


def gravity_tilt_fix(t_pose, R_world, imu, kt, window=TILT_WINDOW_S):
    """Per keyframe, the smallest rotation that turns the path's 'up' (accelerometer, averaged
    over +-window in the world frame) onto +z."""
    sl = Slerp(t_pose, Rotation.from_matrix(R_world))
    m = (imu[:, 0] >= t_pose[0]) & (imu[:, 0] <= t_pose[-1])
    ti, acc = imu[m, 0], imu[m, 4:7]
    acc_w = sl(ti).apply(acc)
    cs = np.vstack([np.zeros(3), np.cumsum(acc_w, axis=0)])
    a = np.searchsorted(ti, kt - window)
    b = np.searchsorted(ti, kt + window)
    up = (cs[b] - cs[a]) / np.maximum(b - a, 1)[:, None]
    up /= np.linalg.norm(up, axis=1, keepdims=True)
    fixes, deg = [], []
    for u in up:
        r, _ = Rotation.align_vectors([[0, 0, 1]], [u])
        fixes.append(r.as_matrix())
        deg.append(np.degrees(np.arccos(np.clip(u[2], -1, 1))))
    return np.array(fixes), np.array(deg)


def gnss_fixes(work: Path, origin, t0, t1):
    """GNSS fixes georeference used, in frame F (UTM minus the local origin)."""
    from pyproj import Transformer
    g = np.genfromtxt(work / "ingest" / "gnss.csv", delimiter=",", names=True, ndmin=1)
    res = np.loadtxt(work / "georeference" / "residuals.csv", delimiter=",", skiprows=1, ndmin=2)
    if g.size == 0 or res.size == 0:
        return np.zeros(0), np.zeros((0, 3))
    geo = json.loads((work / "georeference" / "transform.json").read_text())
    to_utm = Transformer.from_crs("EPSG:4326", f"EPSG:{geo['utm_epsg']}", always_xy=True)
    e, n = to_utm.transform(g["lon"], g["lat"])
    used = res[:, 2] > 0.5
    keep = used & (g["t"] >= t0) & (g["t"] <= t1)
    return g["t"][keep], np.c_[e, n, g["h_ell"]][keep] - origin


class Dem:
    def __init__(self, path: Path, utm_epsg: int, origin, N: float):
        from pyproj import Transformer
        from .dem_height import read_dem
        self.A, self.gt, crs, self.vm, nodata, _u = read_dem(path)
        self.nodata = nodata
        self.tr = Transformer.from_crs(f"EPSG:{utm_epsg}", crs, always_xy=True)
        self.origin, self.N = np.asarray(origin, float), N

    def ground_F(self, xy_F):
        """DEM ground as ellipsoidal height in frame F (NaN outside or no data)."""
        x, y = self.tr.transform(xy_F[:, 0] + self.origin[0], xy_F[:, 1] + self.origin[1])
        j = ((np.asarray(x) - self.gt[0]) / self.gt[1]).astype(int)
        i = ((np.asarray(y) - self.gt[3]) / self.gt[5]).astype(int)
        z = np.full(len(xy_F), np.nan)
        ok = (i >= 0) & (i < self.A.shape[0]) & (j >= 0) & (j < self.A.shape[1])
        v = self.A[i[ok], j[ok]].astype(float)
        bad = ~np.isfinite(v) | ((self.nodata is not None) & (v == (self.nodata or 0))) | (v < -1e4)
        v[bad] = np.nan
        z[ok] = v * self.vm + self.N - self.origin[2]
        return z


def scanner_height(lidar, starts, stamps, t_pose, R_tilt_k, kt, pose_rot, near=(0.8, 4.0)):
    """Per keyframe: scanner height above its own ground (m), from one second of lidar around
    it, rotated by the corrected tilt only (heading does not matter for height). NaN when too few
    ground returns."""
    sl = Slerp(t_pose, Rotation.from_matrix(pose_rot))
    h = np.full(len(kt), np.nan)
    for n, k in enumerate(kt):
        a = np.searchsorted(stamps, k - 0.5)
        b = np.searchsorted(stamps, k + 0.5)
        if b <= a:
            continue
        lo = starts[a]
        hi = starts[b] if b < len(starts) else len(lidar["t"])
        if hi - lo < 100:
            continue
        xyz = lidar["xyz"][lo:hi:4].astype(float)
        tt = np.clip(lidar["t"][lo:hi:4], t_pose[0], t_pose[-1])
        # body -> world with the path's rotation at each point, then the tilt fix at the keyframe
        w = sl(tt).apply(xyz)
        w = w @ R_tilt_k[n].T
        r = np.hypot(w[:, 0], w[:, 1])
        sel = (r > near[0]) & (r < near[1]) & (w[:, 2] < 0)
        if sel.sum() < 50:
            continue
        h[n] = -np.percentile(w[sel, 2], 5)
    return h


# ---------- the graph ----------
class Graph:
    def __init__(self, n):
        self.n = n
        self.odo, self.ties, self.gps, self.dem = [], [], [], []



def vectorised_residuals(g: Graph):
    """Fast residual function and analytic Jacobian for the 4-dof graph (the plain loop above is
    the readable reference; tests compare the two)."""
    E = g.odo + g.ties
    I = np.array([e[0] for e in E], int)
    J = np.array([e[1] for e in E], int)
    DT = np.array([e[2] for e in E], float).reshape(-1, 3)
    DY = np.array([e[3] for e in E], float)
    ST = np.array([e[4] for e in E], float)
    SY = np.array([e[5] for e in E], float)
    GK = np.array([e[0] for e in g.gps], int)
    GO = np.array([e[1] for e in g.gps], float).reshape(-1, 3)
    GS = np.array([e[2] for e in g.gps], float).reshape(-1, 3)
    DK = np.array([e[0] for e in g.dem], int)
    DZ = np.array([e[1] for e in g.dem], float)
    DS = np.array([e[2] for e in g.dem], float)
    nE, nG, nD = len(E), len(GK), len(DK)

    def fun(x):
        X = x.reshape(-1, 4)
        p, th = X[:, :3], X[:, 3]
        c, s = np.cos(th[I]), np.sin(th[I])
        d = p[J] - p[I]
        loc = np.c_[c * d[:, 0] + s * d[:, 1], -s * d[:, 0] + c * d[:, 1], d[:, 2]]
        r1 = ((loc - DT) / ST[:, None]).ravel()
        e = (th[J] - th[I] - DY + np.pi) % (2 * np.pi) - np.pi
        r2 = e / SY
        r3 = ((p[GK] - GO) / GS).ravel() if nG else np.zeros(0)
        r4 = (p[DK, 2] - DZ) / DS if nD else np.zeros(0)
        return np.concatenate([r1, r2, r3, r4])

    def jac(x):
        from scipy.sparse import coo_matrix
        X = x.reshape(-1, 4)
        p, th = X[:, :3], X[:, 3]
        c, s = np.cos(th[I]), np.sin(th[I])
        d = p[J] - p[I]
        rows, cols, vals = [], [], []

        def add(r, cidx, v):
            rows.append(r)
            cols.append(cidx)
            vals.append(v)
        base = np.arange(nE) * 3
        # loc_x = c dx + s dy ; loc_y = -s dx + c dy ; loc_z = dz
        add(base, 4 * J + 0, c / ST); add(base, 4 * I + 0, -c / ST)
        add(base, 4 * J + 1, s / ST); add(base, 4 * I + 1, -s / ST)
        add(base, 4 * I + 3, (-s * d[:, 0] + c * d[:, 1]) / ST)
        add(base + 1, 4 * J + 0, -s / ST); add(base + 1, 4 * I + 0, s / ST)
        add(base + 1, 4 * J + 1, c / ST); add(base + 1, 4 * I + 1, -c / ST)
        add(base + 1, 4 * I + 3, (-c * d[:, 0] - s * d[:, 1]) / ST)
        add(base + 2, 4 * J + 2, 1 / ST); add(base + 2, 4 * I + 2, -1 / ST)
        r0 = 3 * nE
        add(r0 + np.arange(nE), 4 * J + 3, 1 / SY)
        add(r0 + np.arange(nE), 4 * I + 3, -1 / SY)
        r0 += nE
        for q in range(3):
            if nG:
                add(r0 + 3 * np.arange(nG) + q, 4 * GK + q, 1 / GS[:, q])
        r0 += 3 * nG
        if nD:
            add(r0 + np.arange(nD), 4 * DK + 2, 1 / DS)
        R = np.concatenate(rows)
        C = np.concatenate(cols)
        V = np.concatenate(vals)
        return coo_matrix((V, (R, C)), shape=(r0 + nD, X.size)).tocsr()

    return fun, jac


def solve_scipy(g: Graph, x0):
    fun, jac = vectorised_residuals(g)
    r = least_squares(fun, x0, jac=jac, loss="soft_l1", f_scale=1.0, method="trf",
                      x_scale="jac", max_nfev=MAX_NFEV, verbose=0)
    return r.x, {"cost": float(r.cost), "nfev": int(r.nfev), "status": int(r.status)}


def solve_gtsam(g: Graph, x0):
    """The same graph in GTSAM: Pose3 nodes whose tilt is pinned (prior on roll/pitch only via a
    tight between-factor structure is not available in Python, so the 4-dof residuals are
    written as a CustomFactor per edge). Used to compare with scipy."""
    import gtsam
    X0 = x0.reshape(-1, 4)
    graph = gtsam.NonlinearFactorGraph()
    vals = gtsam.Values()
    huber = gtsam.noiseModel.mEstimator.Huber.Create(1.345)
    for k, (x, y, z, th) in enumerate(X0):
        vals.insert(k, np.array([x, y, z, th]))

    def edge_factory(dt, dyaw):
        def err(this, v, H):
            a = v.atVector(this.keys()[0])
            b = v.atVector(this.keys()[1])
            c, s = np.cos(a[3]), np.sin(a[3])
            d = b[:3] - a[:3]
            loc = np.array([c * d[0] + s * d[1], -s * d[0] + c * d[1], d[2]])
            e = np.r_[loc - dt, (b[3] - a[3] - dyaw + np.pi) % (2 * np.pi) - np.pi]
            if H is not None:
                Ha = np.zeros((4, 4))
                Hb = np.zeros((4, 4))
                Hb[0, :2] = [c, s]
                Hb[1, :2] = [-s, c]
                Hb[2, 2] = 1
                Hb[3, 3] = 1
                Ha[:3, :3] = -Hb[:3, :3]
                Ha[0, 3] = -s * d[0] + c * d[1]
                Ha[1, 3] = -c * d[0] - s * d[1]
                Ha[3, 3] = -1
                H[0] = Ha
                H[1] = Hb
            return e
        return err

    for i, j, dt, dyaw, st, sy in g.odo + g.ties:
        nm = gtsam.noiseModel.Diagonal.Sigmas(np.r_[st, st, st, sy])
        graph.add(gtsam.CustomFactor(gtsam.noiseModel.Robust.Create(huber, nm), [i, j],
                                     edge_factory(np.asarray(dt), dyaw)))

    def prior_factory(obs, mask):
        def err(this, v, H):
            a = v.atVector(this.keys()[0])
            if H is not None:
                Hm = np.zeros((len(mask), 4))
                for r, q in enumerate(mask):
                    Hm[r, q] = 1
                H[0] = Hm
            return a[mask] - obs
        return err

    for k, obs, sig in g.gps:
        nm = gtsam.noiseModel.Diagonal.Sigmas(np.asarray(sig, float))
        graph.add(gtsam.CustomFactor(gtsam.noiseModel.Robust.Create(huber, nm), [k],
                                     prior_factory(np.asarray(obs, float), [0, 1, 2])))
    for k, z, sig in g.dem:
        nm = gtsam.noiseModel.Diagonal.Sigmas(np.array([sig]))
        graph.add(gtsam.CustomFactor(gtsam.noiseModel.Robust.Create(huber, nm), [k],
                                     prior_factory(np.array([z]), [2])))
    if not g.gps and not g.dem:  # anchor the first keyframe
        nm = gtsam.noiseModel.Diagonal.Sigmas(np.full(4, 1e-3))
        graph.add(gtsam.CustomFactor(nm, [0], prior_factory(X0[0].copy(), [0, 1, 2, 3])))
    params = gtsam.LevenbergMarquardtParams()
    params.setMaxIterations(300)
    res = gtsam.LevenbergMarquardtOptimizer(graph, vals, params).optimize()
    x = np.array([res.atVector(k) for k in range(len(X0))]).ravel()
    return x, {"error": float(graph.error(res))}


# ---------- main ----------
def link_work(src: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    for name in ("ingest", "masks", "3dep"):
        s = src / name
        if s.exists() and not (out / name).exists():
            os.symlink(s.resolve(), out / name)
    if (src / "config.json").exists() and not (out / "config.json").exists():
        shutil.copy(src / "config.json", out / "config.json")


def relative_body(Xa, Xb):
    return np.linalg.inv(Xa) @ Xb


def main():
    ap = argparse.ArgumentParser(description="Path correction: a pose graph over the lidar path")
    ap.add_argument("--work", type=Path, required=True, help="source work folder (read only)")
    ap.add_argument("--out", type=Path, required=True, help="new work folder to create")
    ap.add_argument("--raw", type=Path, help="scan folder (gga.txt: geoid separation, DEM)")
    ap.add_argument("--dem", type=Path, help="bare-earth DEM GeoTIFF (optional)")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--hold-out", type=int, default=HOLD_OUT_EVERY,
                    help="keep every Nth return out of the fit, to check it on (0: use every return)")
    ap.add_argument("--solver", choices=["scipy", "gtsam"], default="scipy")
    ap.add_argument("--no-gnss", action="store_true", help="leave GNSS out of the graph")
    ap.add_argument("--no-tilt", action="store_true", help="keep the path's own tilt")
    args = ap.parse_args()
    t_start = time.time()
    src, out = args.work, args.out
    link_work(src, out)
    pc = out / "path_correct"
    pc.mkdir(exist_ok=True)

    t_pose, P = load_tum(src / "trajectory" / "poses.tum")
    TF, origin, geo = frame_F(src)
    X = np.einsum("ij,njk->nik", TF, P)  # path in frame F (levelled, UTM minus origin)
    imu = np.loadtxt(src / "ingest" / "imu.csv", delimiter=",", skiprows=1)
    tie_src = np.load(src / "revisits" / "ties.npz")
    lidar = dict(np.load(src / "ingest" / "lidar.npz"))
    starts, stamps = np.asarray(lidar["sweep_start"]), np.asarray(lidar["sweep_stamp"])
    print(f"path: {len(t_pose)} poses, {t_pose[-1] - t_pose[0]:.0f} s; "
          f"{len(tie_src['t_first'])} ties from revisit_check", flush=True)

    # keyframes: a regular grid plus every tie moment
    kt = np.unique(np.r_[np.arange(t_pose[0], t_pose[-1], KEY_S), t_pose[-1],
                         tie_src["t_first"], tie_src["t_second"]])
    sl = Slerp(t_pose, Rotation.from_matrix(X[:, :3, :3]))
    Rk = sl(kt).as_matrix()
    pk = np.c_[[np.interp(kt, t_pose, X[:, k, 3]) for k in range(3)]].T
    Xk = np.tile(np.eye(4), (len(kt), 1, 1))
    Xk[:, :3, :3], Xk[:, :3, 3] = Rk, pk

    if args.no_tilt:
        fix, tilt_deg = np.tile(np.eye(3), (len(kt), 1, 1)), np.zeros(len(kt))
    else:
        fix, tilt_deg = gravity_tilt_fix(t_pose, X[:, :3, :3], imu, kt)
    Rc = np.einsum("nij,njk->nik", fix, Rk)          # corrected orientation (tilt from gravity)
    yaw0 = yaw_of(Rc)
    Rtilt = np.einsum("nji,njk->nik", rz(yaw0), Rc)  # Rz(yaw)^T Rc

    g = Graph(len(kt))
    # odometry: body-frame step, re-expressed with the corrected tilt
    for k in range(len(kt) - 1):
        Z = relative_body(Xk[k], Xk[k + 1])
        dt = Rtilt[k] @ Z[:3, 3]
        dyaw = (yaw_of(Rc[k + 1]) - yaw0[k] + np.pi) % (2 * np.pi) - np.pi
        st = SIG_ODO_T + ODO_T_FRAC * np.linalg.norm(dt)
        g.odo.append((k, k + 1, dt, dyaw, st, SIG_ODO_YAW))

    def tie_edges(t1, t2, M):
        """Edge from a revisit fit M (moves the second pass onto the first, in frame F)."""
        i = int(np.argmin(np.abs(kt - t1)))   # nearest keyframes; the composition below is
        j = int(np.argmin(np.abs(kt - t2)))   # exact for any keyframe (odometry in between)
        Z = np.linalg.inv(Xk[i]) @ M @ Xk[j]         # body-frame relative pose, as measured
        dt = Rtilt[i] @ Z[:3, 3]
        Rj = Rk[i] @ Z[:3, :3]                        # orientation of j implied by the tie
        Rj_c = fix[j] @ Rj
        dyaw = (yaw_of(Rj_c) - yaw0[i] + np.pi) % (2 * np.pi) - np.pi
        return i, j, dt, dyaw

    ties_all = [(a, b, M) for a, b, M in zip(tie_src["t_first"], tie_src["t_second"],
                                              tie_src["move"])]

    # initial values: integrate the re-tilted odometry from the first keyframe
    x0 = np.zeros((len(kt), 4))
    x0[0, :3], x0[0, 3] = pk[0], yaw0[0]
    for k, (i, j, dt, dyaw, *_r) in enumerate(g.odo):
        c, s = np.cos(x0[i, 3]), np.sin(x0[i, 3])
        x0[j, :3] = x0[i, :3] + np.array([c * dt[0] - s * dt[1], s * dt[0] + c * dt[1], dt[2]])
        x0[j, 3] = x0[i, 3] + dyaw
    # the re-integration moves the path; put it back over the original by a best rigid fit in
    # the plane (heading + shift) and height shift, so GNSS / DEM start from a fair guess
    from .georeference import fit_yaw_t
    R2, t2 = fit_yaw_t(x0[:, :3], pk)
    x0[:, :3] = x0[:, :3] @ R2.T + t2
    x0[:, 3] += yaw_of(R2)

    # GNSS
    gps_info = None
    if not args.no_gnss and geo.get("utm_epsg"):
        gt, gobs = gnss_fixes(src, origin, t_pose[0], t_pose[-1])
        for tq, o in zip(gt, gobs):
            k = int(np.argmin(np.abs(kt - tq)))
            if abs(kt[k] - tq) <= 0.55:
                g.gps.append((k, o, np.array([SIG_GPS_H, SIG_GPS_H, SIG_GPS_V])))
        gps_info = {"fixes": len(g.gps)}

    # DEM
    dem = None
    h_scan = None
    if args.dem:
        from .export_geo import geoid_separation
        N = geoid_separation(args.raw) or 0.0
        dem = Dem(args.dem, geo["utm_epsg"], origin, N)
        R_tilt_world = fix  # tilt fix applied on top of the path's world rotation
        h_scan = scanner_height(lidar, starts, stamps, t_pose, R_tilt_world, kt, X[:, :3, :3])
        print(f"scanner height above its ground: median {np.nanmedian(h_scan):.2f} m, "
              f"{np.isfinite(h_scan).mean() * 100:.0f} % of keyframes measured", flush=True)

    if not g.gps:  # no GNSS: hold the first keyframe's position (the graph has no map anchor)
        g.gps.append((0, x0[0, :3].copy(), np.full(3, 1e-3)))

    def add_dem(xcur):
        g.dem = []
        if dem is None:
            return
        zg = dem.ground_F(xcur[:, :2])
        for k in range(len(kt)):
            if np.isfinite(zg[k]) and np.isfinite(h_scan[k]):
                g.dem.append((k, zg[k] + h_scan[k], SIG_DEM))

    def eval_state(xcur, ties):
        """Numbers to judge a state: tie mismatch, GNSS distance, height against the DEM."""
        Xc = xcur.reshape(-1, 4)
        out_ = {}
        if ties:
            errs = []
            for i, j, dt, dyaw in ties:
                c, s = np.cos(Xc[i, 3]), np.sin(Xc[i, 3])
                d = Xc[j, :3] - Xc[i, :3]
                loc = np.array([c * d[0] + s * d[1], -s * d[0] + c * d[1], d[2]])
                errs.append(np.linalg.norm(loc - dt))
            errs = np.array(errs)
            out_["tie_mismatch_m"] = {"n": len(errs), "median": round(float(np.median(errs)), 3),
                                      "p90": round(float(np.percentile(errs, 90)), 3),
                                      "max": round(float(errs.max()), 3)}
        if g.gps:
            d = np.array([np.hypot(*(Xc[k, :2] - o[:2])) for k, o, _s in g.gps])
            out_["gnss_horizontal_m"] = {"n": len(d), "median": round(float(np.median(d)), 3),
                                         "p90": round(float(np.percentile(d, 90)), 3)}
        if dem is not None:
            zg = dem.ground_F(Xc[:, :2])
            dz = Xc[:, 2] - h_scan - zg
            dz = dz[np.isfinite(dz)]
            if len(dz):
                p10, p50, p90 = np.percentile(dz, [10, 50, 90])
                out_["height_above_dem_m"] = {"n": len(dz), "p10": round(float(p10), 2),
                                              "median": round(float(p50), 2),
                                              "p90": round(float(p90), 2),
                                              "p10_p90_ft": round(float((p90 - p10) / 0.3048), 1)}
        return out_

    # the original path (before anything), judged the same way, on the same keyframes
    x_orig = np.c_[pk, yaw_of(Rk)].ravel()
    used_ties = []
    held_ties = []
    every = max(int(args.hold_out), 0)

    def held(n):
        return every > 0 and n % every == every - 1

    for n, (a, b, M) in enumerate(ties_all):
        e = tie_edges(a, b, M)
        (held_ties if held(n) else used_ties).append(e)
    report = {"keyframes": len(kt), "solver": args.solver, "gnss": gps_info,
              "dem": str(args.dem) if args.dem else None,
              "tilt_fix_deg": {"median": round(float(np.median(tilt_deg)), 2),
                               "p90": round(float(np.percentile(tilt_deg, 90)), 2),
                               "max": round(float(tilt_deg.max()), 2)},
              "rounds": []}
    add_dem(x_orig.reshape(-1, 4))
    report["before"] = {"used": eval_state(x_orig, []), "held_out": {}}
    for name, sel in (("used", lambda n: not held(n)), ("held_out", held)):
        mv = []
        for n, (a, b, M) in enumerate(ties_all):
            if sel(n):
                pj = orig_pose(t_pose, X, b)[:3, 3]
                mv.append(np.linalg.norm(M[:3, :3] @ pj + M[:3, 3] - pj))
        if mv:
            report["before"][name]["tie_mismatch_m"] = {
                "n": len(mv), "median": round(float(np.median(mv)), 3),
                "p90": round(float(np.percentile(mv, 90)), 3), "max": round(float(max(mv)), 3)}
    print("before:", json.dumps(report["before"]), flush=True)

    xcur = x0.ravel()
    T_round = None
    for rnd in range(args.rounds):
        g.ties = [(i, j, dt, dy, SIG_TIE_T, SIG_TIE_YAW) for i, j, dt, dy in used_ties]
        add_dem(xcur.reshape(-1, 4))
        t1 = time.time()
        if args.solver == "gtsam":
            xnew, info = solve_gtsam(g, xcur)
        else:
            xnew, info = solve_scipy(g, xcur)
        # DEM ground under the new positions, once more
        add_dem(xnew.reshape(-1, 4))
        xcur = xnew
        state = {"round": rnd + 1, "ties_used": len(used_ties), "ties_held_out": len(held_ties),
                 "solve_s": round(time.time() - t1, 1), "solver_info": info,
                 "used": eval_state(xcur, used_ties), "held_out": eval_state(xcur, held_ties)}
        print(json.dumps(state), flush=True)
        report["rounds"].append(state)
        if rnd == args.rounds - 1:
            break
        # find returns again on the corrected path: drift no longer hides them
        Xc = xcur.reshape(-1, 4)
        Xnew_k = keyframe_poses(Xc, Rtilt)
        track = PoseTrack(*full_rate(t_pose, X, kt, Xk, Xnew_k)[:3])
        pf = track.at(t_pose)[1]
        pairs = find_returns(t_pose, pf)
        have = {(round(float(a), 1), round(float(b), 1)) for a, b, _M in ties_all}
        new = 0
        I4 = np.eye(4)
        for i, j in pairs:
            key = (round(float(t_pose[i]), 1), round(float(t_pose[j]), 1))
            if key in have:
                continue
            A = sub_cloud(lidar, starts, stamps, track, t_pose[i], I4, np.zeros(3))
            B = sub_cloud(lidar, starts, stamps, track, t_pose[j], I4, np.zeros(3))
            if A is None or B is None or len(A) < 2000 or len(B) < 2000:
                continue
            M, share, _med = fit_pair(A, B)
            if share < FIT_MIN:
                continue
            # M was measured on the corrected path: turn it into a tie on the ORIGINAL path's
            # body frames (the graph's measurements are relative to Xk)
            Ri, pi_ = track.at(np.array([t_pose[i]]))
            Rj, pj_ = track.at(np.array([t_pose[j]]))
            Ci = np.eye(4); Ci[:3, :3] = Ri.as_matrix()[0]; Ci[:3, 3] = pi_[0]
            Cj = np.eye(4); Cj[:3, :3] = Rj.as_matrix()[0]; Cj[:3, 3] = pj_[0]
            Zc = np.linalg.inv(Ci) @ M @ Cj           # body-relative, measured
            # express as an M on the original path, so tie_edges can reuse its code
            Oi = orig_pose(t_pose, X, t_pose[i])
            Oj = orig_pose(t_pose, X, t_pose[j])
            M_orig = Oi @ Zc @ np.linalg.inv(Oj)
            # snap to keyframes: add the tie moments as nearest keyframes
            ties_all.append((t_pose[i], t_pose[j], M_orig))
            e = tie_edges(t_pose[i], t_pose[j], M_orig)
            (held_ties if held(len(ties_all) - 1) else used_ties).append(e)
            new += 1
        print(f"round {rnd + 1}: {len(pairs)} returns on the corrected path, {new} new ties",
              flush=True)
        report["rounds"][-1]["new_ties_found_after"] = new

    # write the corrected path (local frame of the source, so georeference reads it as usual)
    Xc = xcur.reshape(-1, 4)
    Xnew_k = keyframe_poses(Xc, Rtilt)
    t_out, p_out, r_out, Xfull = full_rate(t_pose, X, kt, Xk, Xnew_k)
    TFi = np.linalg.inv(TF)
    L = np.einsum("ij,njk->nik", TFi, Xfull)
    (out / "trajectory").mkdir(exist_ok=True)
    q = Rotation.from_matrix(L[:, :3, :3]).as_quat()
    np.savetxt(out / "trajectory" / "poses.tum", np.c_[t_out, L[:, :3, 3], q], fmt="%.6f",
               header="t x y z qx qy qz qw  (path_correct: corrected)")
    src_done = json.loads((src / "trajectory" / "DONE.json").read_text())
    src_done["path_correct"] = {"source": str(src), "solver": args.solver}
    (out / "trajectory" / "DONE.json").write_text(json.dumps(src_done, indent=1))
    np.savez(pc / "ties.npz", t_first=np.array([a for a, _b, _m in ties_all]),
             t_second=np.array([b for _a, b, _m in ties_all]),
             move=np.array([m for _a, _b, m in ties_all]).reshape(-1, 4, 4))
    np.savetxt(pc / "keyframes.csv", np.c_[kt, Xc, x_orig.reshape(-1, 4), tilt_deg,
                                           h_scan if h_scan is not None else np.full(len(kt), np.nan)],
               delimiter=",", fmt="%.4f",
               header="t,x,y,z,yaw,x0,y0,z0,yaw0,tilt_fix_deg,scanner_height_m", comments="")
    picture(pc / "before_after.png", x_orig.reshape(-1, 4), Xc, kt, dem, h_scan)
    report["seconds"] = round(time.time() - t_start, 1)
    report["note"] = ("tie_mismatch: how far the keyframe pairs of each return disagree with the "
                      "measured move (0 = passes coincide). held_out ties were not in the solve. "
                      "height_above_dem: keyframe height minus scanner height minus DEM ground.")
    (pc / "DONE.json").write_text(json.dumps(report, indent=1, default=float))
    print(json.dumps(report, indent=1, default=float))


def keyframe_poses(Xc, Rtilt):
    """4x4 per keyframe from (x, y, z, yaw) and the fixed tilt."""
    out = np.tile(np.eye(4), (len(Xc), 1, 1))
    out[:, :3, :3] = np.einsum("nij,njk->nik", rz(Xc[:, 3]), Rtilt)
    out[:, :3, 3] = Xc[:, :3]
    return out


def orig_pose(t_pose, X, tq):
    sl = Slerp(t_pose, Rotation.from_matrix(X[:, :3, :3]))
    o = np.eye(4)
    o[:3, :3] = sl([tq]).as_matrix()[0]
    o[:3, 3] = [np.interp(tq, t_pose, X[:, k, 3]) for k in range(3)]
    return o


def full_rate(t_pose, X, kt, Xk_old, Xk_new):
    """Carry the keyframe corrections to every pose: C = X_new X_old^-1 per keyframe (a
    world-frame correction), interpolated (shift linearly, rotation by slerp) and applied."""
    C = np.einsum("nij,njk->nik", Xk_new, np.linalg.inv(Xk_old))
    ts = np.clip(t_pose, kt[0], kt[-1])
    Cr = Slerp(kt, Rotation.from_matrix(C[:, :3, :3]))(ts).as_matrix()
    Ct = np.c_[[np.interp(ts, kt, C[:, k, 3]) for k in range(3)]].T
    Xf = X.copy()
    Xf[:, :3, :3] = np.einsum("nij,njk->nik", Cr, X[:, :3, :3])
    Xf[:, :3, 3] = np.einsum("nij,nj->ni", Cr, X[:, :3, 3]) + Ct
    return t_pose, Xf[:, :3, 3], Rotation.from_matrix(Xf[:, :3, :3]), Xf


def picture(path, X0, X1, kt, dem, h):
    from PIL import Image, ImageDraw
    w, hgt, m = 1600, 1000, 40
    img = Image.new("RGB", (w, hgt), "white")
    d = ImageDraw.Draw(img)
    # left: top view, before grey and after blue
    allp = np.r_[X0[:, :2], X1[:, :2]]
    lo, hi = allp.min(0), allp.max(0)
    sc = min((w / 2 - 2 * m) / max(hi[0] - lo[0], 1), (hgt - 2 * m) / max(hi[1] - lo[1], 1))

    def to(p):
        return [(m + (x - lo[0]) * sc, hgt - m - (y - lo[1]) * sc) for x, y in p]
    d.line(to(X0[:, :2]), fill=(170, 170, 170), width=2)
    d.line(to(X1[:, :2]), fill=(30, 80, 220), width=2)
    d.text((m, 8), "top view: grey before, blue after", fill="black", font_size=20)
    # right: height above the DEM against time
    if dem is not None:
        x0 = w / 2 + m
        tt = (kt - kt[0]) / 60
        series = []
        for X, col in ((X0, (170, 170, 170)), (X1, (30, 80, 220))):
            z = (X[:, 2] - h - dem.ground_F(X[:, :2])) / 0.3048
            series.append((z, col))
        zs = np.concatenate([s[0][np.isfinite(s[0])] for s in series])
        if len(zs):
            zlo, zhi = np.percentile(zs, 1) - 1, np.percentile(zs, 99) + 1
            for z, col in series:
                pts = [(x0 + t / tt[-1] * (w / 2 - 2 * m),
                        hgt - m - (v - zlo) / (zhi - zlo) * (hgt - 2 * m))
                       for t, v in zip(tt, z) if np.isfinite(v)]
                if len(pts) > 1:
                    d.line(pts, fill=col, width=2)
            y0 = hgt - m - (0 - zlo) / (zhi - zlo) * (hgt - 2 * m)
            d.line([(x0, y0), (w - m, y0)], fill=(220, 40, 40), width=1)
            d.text((x0, 8), f"height above the DEM, ft ({zlo:.0f} to {zhi:.0f}), by minute; "
                   "red = on the DEM", fill="black", font_size=20)
    img.save(path)


if __name__ == "__main__":
    main()
