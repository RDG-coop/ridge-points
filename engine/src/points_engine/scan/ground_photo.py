#!/usr/bin/env python3
"""The ground photo: the ground seen from straight above, made from the scanner's own photos (Fen, 2026-12-23: "a
geolocated photo of the ground, similar to an ortho image from satellite").

Every camera's place, direction and lens are known from the scan, and so is the ground (the last run's, given in
--plan), so each pixel of the map is looked up in the photos that saw that spot. Nothing is matched or guessed.
  1. A photo may colour a spot only within REACH_M and not too edge-on, inside the lens's good part and the mask
     (the operator), and only where no measured point stands in between (a depth picture of the scan's own points).
  2. Exposure: the camera sets its own, photo by photo. One factor per photo and colour is found, so that all photos
     agree on the spots they share.
  3. Two parts are blended apart: the fine detail from the best photo of each spot (the nearest, most head-on and
     steadiest), so paving stays sharp; the broad colour from all of them, so no seams show between photos.
  4. Left empty: what no photo saw well, buildings (--plan's `use`), and where something stands (points between
     STANDS_M above the ground: walls, cars, trunks, hedges), since their sides would smear over the ground, and
     small pieces shut in by those (the middle of a car).
  5. One tone curve for the whole picture lifts photos taken in shade.
Plants lower than that are drawn as if they lay on the ground.

Reads the finished site (site.json, merged/, each merged scan's ingest/, masks/, trajectory/, refine/, asmeasured/) and
--plan, an .npz the plugin writes: x, y, z (rows x columns: where the centre of each ground cell is in the merged
clouds' coordinates, before any adjustment made since), use (the cells to draw), per_cell (pixels along a cell),
tile (cells along a tile). Writes <out>/tile_<row>_<column>.npy (uint8 rows x columns x 4, the last 255 where there is
a photo) and DONE.json. The plugin makes the GeoTIFF from them (GDAL is in QGIS, not here). CPU only.
Usage: python -m points_engine.scan.ground_photo --site <working> --plan plan.npz --out <folder>
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial.transform import Rotation

from .colorize import PoseTrack, frames_to_use, load_poses, project_kb, read_ply
from .cut_drift import read_ranges
from .sky import is_sky

REACH_M = 7.5       # farther, a pixel of a photo held at 5 ft covers more than 3 cm of ground
EDGE_ON = 0.16      # least cosine between the ground's "up" and the way to the camera (about 81 degrees)
LENS_DEG = 82.0     # past this the fisheye is soft and has a coloured rim
PATCH = 16          # the depth picture's patches, full-resolution pixels
STANDS_M = (0.9, 2.0)  # points this high above the ground: something stands there
SHUT_IN_M2 = 25.0  # ground shut in by what stands round it, and not walked on, is left out when smaller than this
MARGIN_M = 1.0      # drawn round each tile and cut off, so tiles meet without a seam
BROAD_M = 0.30      # what is wider than this is broad colour, what is finer is detail
FINE = 4            # the photos' geometry is worked out this many times along a ground cell, straight between
BEST = 4            # photos used at one spot
STEP_M, TURN_DEG = 0.35, 15.0  # photos closer together than this show the same thing: the steadiest is used
SHARP = 10          # how strongly the best photo wins for detail
GAIN_CELL_M = 0.4   # spots the photos' exposures are compared on
MIDDLE = 0.44       # the picture's middle brightness after the tone curve


def say(pct, text):
    print(f"PROGRESS {pct:.0f} {text}", flush=True)


class Scan:
    """One merged scan: its photos, and the ground in its own map frame."""

    def __init__(self, name, work: Path, merged_T):
        self.name, self.work = name, work
        geo = json.loads((work / "georeference" / "transform.json").read_text())
        T = np.array(geo["T_utm_map"])
        self.Ti, self.org = np.linalg.inv(T), np.array(geo["local_origin_utm"])
        self.Mi = np.linalg.inv(merged_T)
        self.up = self.Ti[:3, :3] @ self.Mi[:3, :3] @ np.array([0, 0, 1.0])
        self.up /= np.linalg.norm(self.up)
        rp = work / "refine" / "refine.json"
        ref = json.loads(rp.read_text()) if rp.exists() else {}
        self.late = ref.get("time_offset_s", 0.0)
        self.track = PoseTrack(*load_poses(work / "trajectory" / "poses.tum"))
        turn = ref.get("cam_rotvec") or {}
        self.cams, self.masks = {}, {}
        for c, cal in json.loads((work / "ingest" / "calibration.json").read_text())["cameras"].items():
            A = np.array(cal["T_cam_lidar"])
            if c in turn:
                d = np.eye(4)
                d[:3, :3] = Rotation.from_rotvec(turn[c]).as_matrix()
                A = d @ A
            self.cams[c] = (np.array(cal["K"]), np.array(cal["dist"]), np.linalg.inv(A), cal["width"], cal["height"])
            m = np.asarray(Image.open(work / "masks" / f"{c}.png")) > 0
            self.masks[c] = ndimage.binary_erosion(m[::4, ::4], iterations=6)  # (25 px in: a sleeve moves)
        cut = read_ranges(work)
        self.frames = [f for f in frames_to_use(work / "ingest", 1)
                       if not any(a <= float(f["stamp"]) <= b for a, b in cut)]
        t = np.array([float(f["stamp"]) for f in self.frames]) + self.late
        R, p = self.track.at(t)
        R1, p1 = self.track.at(t - 0.05)
        R2, p2 = self.track.at(t + 0.05)
        self.turning = np.linalg.norm((R1.inv() * R2).as_rotvec(), axis=1) / 0.1  # rad/s: a turning camera blurs
        self.pose = []
        for k, f in enumerate(self.frames):
            A = np.eye(4)
            A[:3, :3], A[:3, 3] = R[k].as_matrix(), p[k]
            self.pose.append(A @ self.cams[f["camera"]][2])
        self.at = np.array([A[:3, 3] for A in self.pose]).reshape(-1, 3)
        self.taken = len(self.frames)
        keep = self._steadiest()
        self.frames, self.pose = [self.frames[k] for k in keep], [self.pose[k] for k in keep]
        self.at, self.turning = self.at[keep], self.turning[keep]

    def _steadiest(self):
        """Of each camera's photos taken within STEP_M and TURN_DEG of each other, the steadiest: the rest show the
        same ground from the same place."""
        keep = []
        for c in self.cams:
            group = []
            for k in [k for k, f in enumerate(self.frames) if f["camera"] == c]:
                if group:
                    A, B = self.pose[group[0]], self.pose[k]
                    turned = np.degrees(np.arccos(np.clip(A[:3, 2] @ B[:3, 2], -1, 1)))
                    if np.linalg.norm(A[:3, 3] - B[:3, 3]) > STEP_M or turned > TURN_DEG:
                        keep.append(min(group, key=lambda j: self.turning[j]))
                        group = []
                group.append(k)
            if group:
                keep.append(min(group, key=lambda j: self.turning[j]))
        return np.array(sorted(keep), int)

    def from_merged(self, L):
        """Merged local metres -> this scan's map frame."""
        S = L @ self.Mi[:3, :3].T + self.Mi[:3, 3]
        return (S + self.org) @ self.Ti[:3, :3].T + self.Ti[:3, 3]

    def points(self):
        """Its cloud as measured, in its map frame, one point per 5 cm."""
        for sub in ("asmeasured/cloud_asmeasured_local.ply", "clean/cloud_clean_local.ply"):
            if (self.work / sub).exists():
                q = read_ply(self.work / sub)
                break
        else:
            raise SystemExit(f"{self.name}'s built points aren't there any more: Run builds them again.")
        P = np.c_[q["x"], q["y"], q["z"]].astype(np.float64)
        _, k = np.unique(np.floor(P / 0.05).astype(np.int64), axis=0, return_index=True)
        return (P[k] + self.org) @ self.Ti[:3, :3].T + self.Ti[:3, 3], P[k]

    def look(self, k, G, near):
        """Where photo k sees the ground spots G (map frame): (which of G, u, v, weight). near: the scan's points
        round there, for what stands in between."""
        A, f = self.pose[k], self.frames[k]
        K, kd, _, w, h = self.cams[f["camera"]]
        B, cam = np.linalg.inv(A), A[:3, 3]
        way = cam - G
        d2 = np.einsum("ij,ij->i", way, way)
        i = np.flatnonzero(d2 < REACH_M ** 2)
        if not i.size:
            return i, None, None, None
        d = np.sqrt(d2[i])
        cs = (way[i] @ self.up) / d
        u, v, th = project_kb(G[i] @ B[:3, :3].T + B[:3, 3], K, kd)
        ok = (cs > EDGE_ON) & (th < np.radians(LENS_DEG)) & (u >= 1) & (u < w - 2) & (v >= 1) & (v < h - 2)
        i, d, cs, u, v, th = (a[ok] for a in (i, d, cs, u, v, th))
        ok = self.masks[f["camera"]][(v / 4).astype(int), (u / 4).astype(int)]
        i, d, cs, u, v, th = (a[ok] for a in (i, d, cs, u, v, th))
        if not i.size:
            return i, None, None, None
        q = near[((near - cam) ** 2).sum(1) < REACH_M ** 2]
        a, b, tq = project_kb(q @ B[:3, :3].T + B[:3, 3], K, kd)
        k_ = (tq < np.radians(95)) & (a >= 0) & (a < w) & (b >= 0) & (b < h)
        depth = np.full((h // PATCH + 1, w // PATCH + 1), np.inf)
        np.minimum.at(depth, ((b[k_] // PATCH).astype(int), (a[k_] // PATCH).astype(int)),
                      np.linalg.norm(q[k_] - cam, axis=1))
        ok = d <= depth[(v // PATCH).astype(int), (u // PATCH).astype(int)] * 1.10 + 0.10
        i, d, cs, u, v, th = (a[ok] for a in (i, d, cs, u, v, th))
        rim = np.clip((LENS_DEG - np.degrees(th)) / 12.0, 0.05, 1.0)
        weight = cs / d * rim / (1.0 + (self.turning[k] / 0.6) ** 2)
        return i, u, v, weight


class Work:
    """What every process needs: the scans, the plan, and the ground in each scan's frame."""

    def __init__(self, site: Path, plan: Path, names: dict):
        from .gis_export import Frame

        z = np.load(plan)
        self.use, self.per, self.tile = z["use"], int(z["per_cell"]), int(z["tile"])
        shape = z["x"].shape
        merged = site / "merged"
        rep = json.loads((merged / "DONE.json").read_text())
        works = {Path(w).name: Path(w) for w in names.values()}
        # (the geoid separation comes from the anchor's own export: the recording may be elsewhere)
        frame = Frame(works[rep["anchor"]], None)
        L = frame.to_local(np.c_[z["x"].ravel(), z["y"].ravel(), z["z"].ravel()])
        self.cell_m = float(np.median(np.linalg.norm(np.diff(L.reshape(*shape, 3)[:, :, :2], axis=1), axis=2)))
        self.scans, self.ground, self.near = [], [], []
        self.stands = np.zeros((shape[0] * 4, shape[1] * 4), bool)  # quarter cells where something stands
        o = L[0, :2]
        G = L.reshape(*shape, 3)
        ex, ey = (G[0, -1, :2] - o) / (shape[1] - 1), (G[-1, 0, :2] - o) / (shape[0] - 1)
        inv = np.linalg.inv(np.c_[ex, ey])
        count = np.zeros(self.stands.shape, np.int32)
        for n in rep["merge"]["scans_in_order"]:
            if not (works[n] / "ingest" / "frames.csv").exists():
                continue  # a plain cloud: it has no photos
            s = Scan(n, works[n], np.load(merged / f"transform_{n}.npy"))
            self.scans.append(s)
            self.ground.append(s.from_merged(L).reshape(*shape, 3))
            M, P = s.points()
            self.near.append(M)
            Q = P @ np.linalg.inv(s.Mi)[:3, :3].T + np.linalg.inv(s.Mi)[:3, 3]
            c, r = inv @ (Q[:, :2] - o).T
            up = Q[:, 2] - ndimage.map_coordinates(G[:, :, 2], [r, c], order=1, mode="nearest")
            k = (up > STANDS_M[0]) & (up < STANDS_M[1])
            r, c = np.floor((r[k] + 0.5) * 4).astype(int), np.floor((c[k] + 0.5) * 4).astype(int)
            k = (r >= 0) & (c >= 0) & (r < count.shape[0]) & (c < count.shape[1])
            np.add.at(count, (r[k], c[k]), 1)
        self.stands = self._tidy(count >= 4, G, inv, o)
        self.gains = None
        self.photos = OrderedDict()

    def _tidy(self, stands, G, inv, o):
        """Where not to draw, in quarter cells: where something stands, without specks, and the pieces of ground shut
        in by it that nobody walked on and are smaller than SHUT_IN_M2 (the middle of a car, a room behind walls)."""
        lab, _n = ndimage.label(stands, np.ones((3, 3)))
        size = np.bincount(lab.ravel())
        size[0] = 0
        stands = (size >= 4)[lab]
        use = np.kron(self.use, np.ones((4, 4), bool))
        open_ = use & ~ndimage.binary_dilation(stands, np.ones((3, 3)))
        lab, n = ndimage.label(open_)
        big = np.bincount(lab.ravel(), minlength=n + 1) * (self.cell_m / 4) ** 2 >= SHUT_IN_M2
        for s in self.scans:
            M = (s.at @ np.linalg.inv(s.Ti[:3, :3]).T - s.Ti[:3, 3] @ np.linalg.inv(s.Ti[:3, :3]).T) - s.org
            back = np.linalg.inv(s.Mi)
            Q = M @ back[:3, :3].T + back[:3, 3]
            c, r = inv @ (Q[:, :2] - o).T
            r, c = np.floor((r + 0.5) * 4).astype(int), np.floor((c + 0.5) * 4).astype(int)
            k = (r >= 0) & (c >= 0) & (r < lab.shape[0]) & (c < lab.shape[1])
            big[np.unique(lab[r[k], c[k]])] = True
        big[0] = False
        good = big[lab]
        # each piece grows back over the rim the dilation took, never into what stands
        near = ndimage.binary_dilation(good, np.ones((3, 3)), iterations=2)
        return stands | (use & ~stands & ~near)

    def spots(self, s, r0, r1, c0, c1, step):
        """The map-frame places of pixels from cell (r0, c0) to (r1, c1), `step` pixels a cell."""
        n, m = int(round((r1 - r0) * step)), int(round((c1 - c0) * step))
        rr = r0 - 0.5 + (np.arange(n) + 0.5) / step
        cc = c0 - 0.5 + (np.arange(m) + 0.5) / step
        at = np.meshgrid(rr, cc, indexing="ij")
        G = self.ground[s]
        a = max(0, int(r0) - 2), max(0, int(c0) - 2)
        G = G[a[0]:int(np.ceil(r1)) + 3, a[1]:int(np.ceil(c1)) + 3]
        P = [ndimage.map_coordinates(G[:, :, k], [at[0] - a[0], at[1] - a[1]], order=1, mode="nearest").ravel()
             for k in range(3)]
        return np.stack(P, axis=1), (n, m)

    def around(self, s, P):
        lo, hi = P.min(0) - 0.5, P.max(0) + 0.5
        q = self.near[s]
        near = q[(q[:, 0] > lo[0] - REACH_M) & (q[:, 0] < hi[0] + REACH_M)
                 & (q[:, 1] > lo[1] - REACH_M) & (q[:, 1] < hi[1] + REACH_M)]
        at = self.scans[s].at
        away = np.maximum(np.maximum(lo - at, at - hi), 0)
        return near, np.flatnonzero((away ** 2).sum(1) < REACH_M ** 2)

    def photo(self, s, k):
        key = (s, k)
        if key in self.photos:
            self.photos.move_to_end(key)
            return self.photos[key]
        sc = self.scans[s]
        im = np.asarray(Image.open(sc.work / "ingest" / sc.frames[k]["file"]).convert("RGB"))
        self.photos[key] = im
        if len(self.photos) > 24:
            self.photos.popitem(last=False)
        return im

    # ------------------------------------------------------------- exposure

    def exposure(self, s, k):
        """(spots, mean log colour) of one photo on the exposure cells, read at an eighth of its size."""
        sc = self.scans[s]
        G = self.coarse[s]
        at = np.flatnonzero(((G - sc.at[k]) ** 2).sum(1) < REACH_M ** 2)
        if not at.size:
            return at, np.zeros((0, 3))
        near, _ = self.around(s, sc.at[k][None])
        i, u, v, _w = sc.look(k, G[at], near)
        if not i.size:
            return i, np.zeros((0, 3))
        im = Image.open(sc.work / "ingest" / sc.frames[k]["file"])
        W, H = im.size
        im.draft("RGB", (W // 8, H // 8))
        a = np.asarray(im.convert("RGB"))
        f = a.shape[1] / W
        rgb = a[(v * f).astype(int).clip(0, a.shape[0] - 1), (u * f).astype(int).clip(0, a.shape[1] - 1)]
        ok = ~is_sky(rgb) & (rgb.max(1) < 245) & (rgb.min(1) > 3)
        return at[i[ok]], np.log(rgb[ok].astype(np.float64))

    # ------------------------------------------------------------- one tile

    def draw(self, r, c):
        """One tile: rows x columns x 4."""
        per = self.per
        px = self.cell_m / per
        m = int(np.ceil(MARGIN_M / self.cell_m))
        r1, c1 = min(r + self.tile, self.use.shape[0]), min(c + self.tile, self.use.shape[1])
        n, w = (r1 - r + 2 * m) * per, (c1 - c + 2 * m) * per
        detail, best = np.zeros((n * w, 3), np.float32), np.zeros(n * w, np.float32)
        broad, total = np.zeros((n * w, 3), np.float32), np.zeros(n * w, np.float32)
        sig = BROAD_M / px / 2
        looks, shape = [], None  # where each photo sees the ground here, every few inches
        for s in range(len(self.scans)):
            P, shape = self.spots(s, r - m, r1 + m, c - m, c1 + m, FINE)
            near, ks = self.around(s, P)
            for k in ks:
                i, u, v, wt = self.scans[s].look(k, P, near)
                if i.size:
                    looks.append((s, k, i, u, v, wt))
        top = np.zeros((BEST + 1, shape[0] * shape[1]), np.float32)  # the best weights at each spot
        for *_, i, _u, _v, wt in looks:
            low = np.argmin(top[:, i], axis=0)
            top[low, i] = np.maximum(top[low, i], wt)
        top.sort(axis=0)
        first, last = top[-1], top[0]  # a photo's say falls to nothing at the first photo not used: no steps
        for s, k, i, u, v, wt in looks:
            say_ = (wt - last[i]) / np.maximum(first[i] - last[i], 1e-9)
            if (say_ > 0.02).sum() < 6:
                continue
            grids = np.zeros((4, shape[0] * shape[1]), np.float32)
            grids[0, i], grids[1, i], grids[2, i], grids[3, i] = 1.0, u, v, np.maximum(say_, 0)
            grids = grids.reshape(4, *shape)
            rows, cols = np.nonzero(grids[3] > 0.02)
            a0, a1 = int(rows.min() * per / FINE), int(np.ceil((rows.max() + 1) * per / FINE))
            b0, b1 = int(cols.min() * per / FINE), int(np.ceil((cols.max() + 1) * per / FINE))
            a1, b1 = min(a1, n), min(b1, w)
            all_, u, v, say_ = _finer(grids, np.arange(a0, a1), np.arange(b0, b1), FINE / per)
            box = all_.shape
            q = np.flatnonzero((all_ > 0.999) & (say_ > 0))
            if not q.size:
                continue
            u, v, wt = u.ravel()[q], v.ravel()[q], say_.ravel()[q]
            im = self.photo(s, k)
            a, b = u.astype(int), v.astype(int)
            fu, fv = (u - a)[:, None], (v - b)[:, None]
            raw = im[b, a]
            rgb = (raw * (1 - fu) + im[b, a + 1] * fu) * (1 - fv) + (im[b + 1, a] * (1 - fu) + im[b + 1, a + 1] * fu) * fv
            ok = ~is_sky(raw)
            q, wt = q[ok], wt[ok]
            if not q.size:
                continue
            rgb = (rgb[ok] * np.exp(-self.gains[s][k])).astype(np.float32)
            have = np.zeros(box[0] * box[1], np.float32)
            have[q] = 1
            soft = np.maximum(_blur(have.reshape(box), sig).ravel()[q], 1e-3)
            low = np.empty_like(rgb)
            for ch in range(3):
                have[q] = rgb[:, ch]
                low[:, ch] = _blur(have.reshape(box), sig).ravel()[q] / soft
            g = wt * np.minimum(soft * 1.6 - 0.6, 1).clip(0.02)  # (fades at the edge of what it saw)
            i = (q // box[1] + a0) * w + q % box[1] + b0
            broad[i] += low * g[:, None]
            total[i] += g
            g = g ** SHARP
            detail[i] += (rgb - low) * g[:, None]
            best[i] += g
        seen = total > 0
        out = np.zeros((n * w, 3), np.float32)
        out[seen] = broad[seen] / total[seen, None] + detail[seen] / np.maximum(best[seen, None], 1e-30)
        out, seen = out.reshape(n, w, 3), seen.reshape(n, w)
        # pinholes: a gap under about 4 in, all round it seen, takes its nearest pixel
        k = max(1, int(round(0.05 / px)))
        full = ndimage.binary_closing(np.pad(seen, k), iterations=k)[k:-k, k:-k] | seen
        if (full & ~seen).any():
            at = ndimage.distance_transform_edt(~seen, return_distances=False, return_indices=True)
            out, seen = np.where((full & ~seen)[..., None], out[tuple(at)], out), full
        rr = np.clip((r - m) + np.arange(n) // per, 0, self.use.shape[0] - 1)
        cc = np.clip((c - m) + np.arange(w) // per, 0, self.use.shape[1] - 1)
        seen &= self.use[np.ix_(rr, cc)]
        rr = np.clip(((r - m) * 4 + (np.arange(n) * 4) // per), 0, self.stands.shape[0] - 1)
        cc = np.clip(((c - m) * 4 + (np.arange(w) * 4) // per), 0, self.stands.shape[1] - 1)
        seen &= ~self.stands[np.ix_(rr, cc)]
        # scraps under 3 sq ft between things that stand are no picture of the ground
        lab, cnt = ndimage.label(seen)
        if cnt:
            size = np.bincount(lab.ravel())
            size[0] = 0
            seen = (size * px * px > 0.25)[lab]
        e = m * per
        return out[e:n - e, e:w - e], seen[e:n - e, e:w - e]


def _finer(grids, rows, cols, f):
    """Several grids read at pixels (rows, cols), f grid cells to a pixel: straight lines between the cells."""
    n, m = grids.shape[1:]
    r, c = np.clip((rows + 0.5) * f - 0.5, 0, n - 1), np.clip((cols + 0.5) * f - 0.5, 0, m - 1)
    r0, c0 = np.minimum(r.astype(int), n - 2), np.minimum(c.astype(int), m - 2)
    fr, fc = (r - r0).astype(np.float32)[:, None], (c - c0).astype(np.float32)[None, :]
    out = []
    for g in grids:
        line = g[r0] * (1 - fr) + g[r0 + 1] * fr
        out.append(line[:, c0] * (1 - fc) + line[:, c0 + 1] * fc)
    return out


def _blur(a, sigma):
    """A soft average (three box averages: fast at any width)."""
    size = max(3, int(sigma * 1.9) | 1)
    for _ in range(3):
        a = ndimage.uniform_filter(a, size, mode="constant")
    return a


def solve(seen, spots, rounds=30):
    """One log factor per photo and colour, so that the photos agree on the spots they share: seen = [(spots,
    log colours)]. Each is held lightly to 0 (a photo that shares little stays near as it was taken). Returns
    (factors, the spots' log colours, how many photos saw each)."""
    who = np.concatenate([np.full(len(i), k) for k, (i, _) in enumerate(seen)]).astype(int)
    spot = np.concatenate([i for i, _ in seen]).astype(int)
    col = np.concatenate([c for _, c in seen])
    g, s = np.zeros((len(seen), 3)), np.zeros((spots, 3))
    n = np.bincount(spot, minlength=spots)
    w = np.ones(len(who))
    for _ in range(rounds):
        ws = np.maximum(np.bincount(spot, w, spots), 1e-9)
        wg = np.bincount(who, w, len(seen)) + 25.0
        for ch in range(3):
            s[:, ch] = np.bincount(spot, w * (col[:, ch] - g[who, ch]), spots) / ws
            g[:, ch] = np.bincount(who, w * (col[:, ch] - s[spot, ch]), len(seen)) / wg
        off = np.abs(col - g[who] - s[spot]).mean(1)
        w = 1.0 / (1.0 + (off / 0.25) ** 2)  # a flare, or a shadow that moved, counts less
    return g, s, n


def tone(s, n):
    """(white, gamma) of the one tone curve, from the spots' colours."""
    y = np.exp(s[n > 0]) @ [0.299, 0.587, 0.114]
    if not y.size:
        return 255.0, 1.0
    white = float(np.clip(np.percentile(y, 99) * 1.1, 100, 255))
    mid = float(np.clip(np.median(y) / white, 0.01, 0.99))
    return white, float(np.clip(np.log(MIDDLE) / np.log(mid), 0.5, 1.0))


_W: Work | None = None


def _start(site, plan, names, gains=None):
    global _W
    _W = Work(site, plan, names)
    _W.gains = gains
    if gains is None:
        coarse(_W)


def coarse(w):
    """The exposure cells: every so many ground cells, where the ground is drawn."""
    step = max(1, int(round(GAIN_CELL_M / w.cell_m)))
    keep = np.zeros(w.use.shape, bool)
    keep[::step, ::step] = True
    keep &= w.use
    w.coarse = [g[keep] for g in w.ground]
    return keep


def _expose(job):
    return job, [_W.exposure(s, k) for s, k in job]


def _draw(job):
    r, c, white, gamma, out = job
    rgb, seen = _W.draw(r, c)
    if not seen.any():
        return r, c, 0
    v = np.clip(rgb / white, 0, None)
    y = np.maximum(v @ np.array([0.299, 0.587, 0.114], np.float32), 1e-3)
    v = v * (y ** (gamma - 1.0))[..., None]  # (the brightness is lifted, the colour kept)
    a = np.zeros((*seen.shape, 4), np.uint8)
    a[..., :3] = np.clip(v * 255, 1, 255)
    a[..., 3] = 255
    a[~seen] = 0
    np.save(Path(out) / f"tile_{r}_{c}.npy", a)
    return r, c, int(seen.sum())


def _each(pool, what, jobs):
    """Each job's result as it comes. One that fails stops the rest at once, and is said."""
    try:
        for f in as_completed([pool.submit(what, j) for j in jobs]):
            yield f.result()
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)
        raise


def photos_back(work: Path, raw):
    """The photos taken out of the recording again when they were cleared after a run."""
    from ..jobs import PHOTOS_GONE
    from .ingest import ingest_images

    ingest = (work / "ingest").resolve()
    mark = ingest / PHOTOS_GONE
    with open(ingest / "frames.csv") as f:
        first = next(csv.DictReader(f), None)
    if not mark.exists() and (first is None or (ingest / first["file"]).exists()):
        return False
    bag = next(Path(raw).glob("IMAGE_*.bag"), None) if raw else None
    if bag is None:
        raise SystemExit(f"The photos of {work.name} aren't in the working files any more, and its recording ({raw}) "
                         "isn't there to take them from again. Connect the drive it is on, and try again.")
    ingest_images(bag, ingest, max(1, (os.cpu_count() or 2) // 2))
    mark.unlink(missing_ok=True)
    return True


def workers() -> int:
    """How many processes: half the processors, at most 8, and 2 GB of memory for each."""
    n = min(8, max(1, (os.cpu_count() or 2) // 2))
    try:
        gb = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1e9
        n = min(n, max(1, int(gb // 3)))
    except (AttributeError, ValueError, OSError):  # (Windows doesn't say)
        n = min(n, 4)
    return n


def main():
    ap = argparse.ArgumentParser(description="The ground from above, from the scanner's photos")
    ap.add_argument("--site", type=Path, required=True)
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--jobs", type=int, default=0)
    args = ap.parse_args()
    t0 = time.time()
    rec = json.loads((args.site / "site.json").read_text())
    if not (args.site / "merged" / "DONE.json").exists():
        raise SystemExit("The scans aren't merged yet: Run first.")
    order = json.loads((args.site / "merged" / "DONE.json").read_text())["merge"]["scans_in_order"]
    names, no_photos = {}, []
    for n, s in rec["scans"].items():
        # (the merge names a corrected scan's own folder: <scan>_height and so on)
        merged = next((m for m in order if m == n or m.startswith(n + "_")), n)
        w = Path(s.get("work_final") or args.site / merged)
        if not w.is_dir():
            w = args.site / w.name  # (the project folder was moved)
        if w.name not in order:
            continue
        names[n] = str(w)
        if not (w / "ingest" / "frames.csv").exists():
            no_photos.append(n)
            continue
        say(1, f"Getting {n}'s photos ready")
        photos_back(w, (s.get("source") or {}).get("path"))
    if len(no_photos) == len(names):
        raise SystemExit("None of the merged scans has photos (they are plain point clouds), so there is no picture "
                         "of the ground to make.")
    args.out.mkdir(parents=True, exist_ok=True)
    for old in args.out.glob("tile_*.npy"):
        old.unlink()
    for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[v] = "1"  # (each process does its own share)
    jobs = args.jobs or workers()
    say(4, "Placing the photos over the ground")
    w = Work(args.site, args.plan, names)
    keep = coarse(w)
    taken = sum(sc.taken for sc in w.scans)
    todo = [(s, k) for s, sc in enumerate(w.scans) for k in range(len(sc.frames))]
    parts = [todo[i:i + 24] for i in range(0, len(todo), 24)]
    got = {}
    with ProcessPoolExecutor(jobs, initializer=_start, initargs=(args.site, args.plan, names)) as pool:
        for i, (job, res) in enumerate(_each(pool, _expose, parts)):
            got.update(zip(job, res))
            say(8 + 27 * (i + 1) / len(parts), f"Evening out the light between {len(todo):,} photos")
    g, spots, n = solve([got[j] for j in todo], int(keep.sum()))
    white, gamma = tone(spots, n)
    gains, at = [], 0
    for sc in w.scans:
        gains.append(g[at:at + len(sc.frames)])
        at += len(sc.frames)
    # only tiles some photo is near
    seen = np.zeros(w.use.shape, bool)
    seen[tuple(np.argwhere(keep)[n > 0].T)] = True
    tiles = [(r, c, white, gamma, str(args.out)) for r in range(0, seen.shape[0], w.tile)
             for c in range(0, seen.shape[1], w.tile) if seen[r:r + w.tile, c:c + w.tile].any()]
    if not tiles:
        raise SystemExit("No photo sees the ground that was found, so there is no picture of it to make.")
    shape, px = w.use.shape, w.cell_m / w.per
    per, tile = w.per, w.tile
    del w
    drawn, files = 0, 0
    with ProcessPoolExecutor(jobs, initializer=_start, initargs=(args.site, args.plan, names, gains)) as pool:
        for i, (_r, _c, k) in enumerate(_each(pool, _draw, tiles)):
            drawn, files = drawn + k, files + bool(k)
            say(35 + 60 * (i + 1) / len(tiles), f"Drawing the ground: piece {i + 1} of {len(tiles)}")
    rep = {"tiles": files, "photos": len(todo), "photos_taken": taken, "scans": [n for n in names if n not in no_photos],
           "without_photos": no_photos, "pixel_m": round(px, 5), "ground_m2": round(drawn * px * px, 1),
           "rows": shape[0] * per, "columns": shape[1] * per, "per_cell": per, "tile": tile,
           "exposure_spread_pct": round(100 * float(np.exp(g.mean(1).std()) - 1), 1),
           "white": round(white, 1), "gamma": round(gamma, 3), "seconds": round(time.time() - t0, 1)}
    (args.out / "DONE.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep), flush=True)


if __name__ == "__main__":
    main()
