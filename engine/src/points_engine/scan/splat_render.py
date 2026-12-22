"""Draw a Gaussian splat file (.ply, the usual 3DGS layout) from a COLMAP pinhole camera, on the
processor alone (numpy; no graphics card needed, D2).

Why: to score splats from any trainer (Brush, RayStudio, later gsplat) with the SAME renderer on
the same held-out photos. Brush only draws during training, and the usual libraries need CUDA.

Method (the standard one, as in the 3DGS paper and gsplat): each splat is projected to a 2D
ellipse (EWA, plus gsplat's 0.3 px blur); colour from its spherical harmonics for the viewing
direction; splats sorted by depth and blended front to back per 16x16-pixel tile, skipping
alpha < 1/255, alpha capped at 0.99, stopping once a pixel is 99.99 % covered. Pixel centres at
i + 0.5 (gsplat/Brush convention).

Slow but exact enough: checked against Brush's own renders (see `compare_splats`).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

C0 = 0.28209479177387814
C1 = 0.4886025119029199
C2 = (1.0925484305920792, -1.0925484305920792, 0.31539156525252005, -1.0925484305920792,
      0.5462742152960396)
C3 = (-0.5900435899266435, 2.890611442640554, -0.4570457994644658, 0.3731763325901154,
      -0.4570457994644658, 1.445305721320277, -0.5900435899266435)
TILE = 16


class Splats:
    """Splat attributes ready for drawing: means (N,3), cov (N,3,3), opacity (N,),
    sh (N, K, 3) with K = 1, 4, 9 or 16."""

    def __init__(self, means, cov, opacity, sh):
        self.means = means.astype(np.float64)
        self.cov = cov.astype(np.float64)
        self.opacity = opacity.astype(np.float64)
        self.sh = sh.astype(np.float32)

    def __len__(self):
        return len(self.means)

    def subset(self, keep):
        return Splats(self.means[keep], self.cov[keep], self.opacity[keep], self.sh[keep])


def quat_to_rot(q):
    """(N,4) quaternions w,x,y,z (any length) -> (N,3,3)."""
    q = q / np.linalg.norm(q, axis=1, keepdims=True)
    w, x, y, z = q.T
    return np.stack([
        np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)], -1),
        np.stack([2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)], -1),
        np.stack([2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)], -1)], 1)


def read_ply_raw(path: Path) -> np.ndarray:
    """Binary little-endian float PLY -> structured array (only float properties supported)."""
    with open(path, "rb") as fh:
        names, n = [], 0
        while True:
            line = fh.readline().decode().strip()
            if line.startswith("format") and "binary_little_endian" not in line:
                raise ValueError(f"{path}: only binary_little_endian PLY is supported")
            if line.startswith("element vertex"):
                n = int(line.split()[-1])
            elif line.startswith("property"):
                if line.split()[1] not in ("float", "float32"):
                    raise ValueError(f"{path}: non-float property {line}")
                names.append(line.split()[-1])
            elif line == "end_header":
                break
        return np.fromfile(fh, dtype=[(k, "<f4") for k in names], count=n)


def load_splats(path: Path) -> Splats:
    a = read_ply_raw(path)
    means = np.c_[a["x"], a["y"], a["z"]]
    scale = np.exp(np.c_[a["scale_0"], a["scale_1"], a["scale_2"]].astype(np.float64))
    R = quat_to_rot(np.c_[a["rot_0"], a["rot_1"], a["rot_2"], a["rot_3"]].astype(np.float64))
    M = R * scale[:, None, :]
    cov = M @ M.transpose(0, 2, 1)
    opacity = 1 / (1 + np.exp(-a["opacity"].astype(np.float64)))
    n_rest = sum(1 for k in a.dtype.names if k.startswith("f_rest_"))
    K = 1 + n_rest // 3
    sh = np.zeros((len(a), K, 3), np.float32)
    for c in range(3):
        sh[:, 0, c] = a[f"f_dc_{c}"]
        for j in range(K - 1):  # f_rest is channel-major: all R, then all G, then all B
            sh[:, 1 + j, c] = a[f"f_rest_{c * (K - 1) + j}"]
    return Splats(means, cov, opacity, sh)


def sh_colour(sh, d):
    """sh (N,K,3), unit directions d (N,3) -> RGB (N,3) in 0..1 (clamped below at 0)."""
    K = sh.shape[1]
    x, y, z = d[:, 0:1], d[:, 1:2], d[:, 2:3]
    c = C0 * sh[:, 0]
    if K >= 4:
        c = c - C1 * y * sh[:, 1] + C1 * z * sh[:, 2] - C1 * x * sh[:, 3]
    if K >= 9:
        xx, yy, zz, xy, yz, xz = x * x, y * y, z * z, x * y, y * z, x * z
        c = (c + C2[0] * xy * sh[:, 4] + C2[1] * yz * sh[:, 5] + C2[2] * (2 * zz - xx - yy) *
             sh[:, 6] + C2[3] * xz * sh[:, 7] + C2[4] * (xx - yy) * sh[:, 8])
    if K >= 16:
        c = (c + C3[0] * y * (3 * xx - yy) * sh[:, 9] + C3[1] * xy * z * sh[:, 10] +
             C3[2] * y * (4 * zz - xx - yy) * sh[:, 11] +
             C3[3] * z * (2 * zz - 3 * xx - 3 * yy) * sh[:, 12] +
             C3[4] * x * (4 * zz - xx - yy) * sh[:, 13] + C3[5] * z * (xx - yy) * sh[:, 14] +
             C3[6] * x * (xx - 3 * yy) * sh[:, 15])
    return np.maximum(c + 0.5, 0.0)


def render(s: Splats, R, t, fx, fy, cx, cy, W, H, background=(0.0, 0.0, 0.0),
           near=0.05, scale=1.0):
    """World-to-camera R (3,3), t (3,) as in COLMAP's images.txt. Returns (H,W,3) float 0..1
    and the (H,W) leftover transmittance. `scale` < 1 draws a smaller image of the same view."""
    if scale != 1.0:
        fx, fy, cx, cy = fx * scale, fy * scale, cx * scale, cy * scale
        W, H = int(round(W * scale)), int(round(H * scale))
    pc = s.means @ R.T + t
    z = pc[:, 2]
    vis = z > near
    # rough frustum cut before the expensive part (generous: big splats reach in from outside)
    lim_x, lim_y = 1.3 * (W / 2) / fx, 1.3 * (H / 2) / fy
    vis &= (np.abs(pc[:, 0]) < (lim_x + 1.0) * z + 3.0) & (np.abs(pc[:, 1]) < (lim_y + 1.0) * z + 3.0)
    idx = np.nonzero(vis)[0]
    pc, z = pc[idx], z[idx]
    # EWA projection; x/z clamped as in 3DGS so splats far off-screen do not explode
    tx = np.clip(pc[:, 0] / z, -lim_x, lim_x) * z
    ty = np.clip(pc[:, 1] / z, -lim_y, lim_y) * z
    J = np.zeros((len(idx), 2, 3))
    J[:, 0, 0] = fx / z
    J[:, 0, 2] = -fx * tx / (z * z)
    J[:, 1, 1] = fy / z
    J[:, 1, 2] = -fy * ty / (z * z)
    JW = J @ R
    cov2 = JW @ s.cov[idx] @ JW.transpose(0, 2, 1)
    a = cov2[:, 0, 0] + 0.3
    b = cov2[:, 0, 1]
    c = cov2[:, 1, 1] + 0.3
    det = a * c - b * b
    ok = det > 0
    u = fx * pc[:, 0] / z + cx
    v = fy * pc[:, 1] / z + cy
    op = s.opacity[idx]
    # radius where alpha falls below 1/255 (smaller than 3 sigma for faint splats)
    mid = 0.5 * (a + c)
    lam = mid + np.sqrt(np.maximum(mid * mid - det, 0.1))
    k2 = 2 * np.log(np.maximum(255 * op, 1.0))
    ok &= k2 > 0
    rad = np.ceil(np.sqrt(k2 * lam))
    ok &= (u + rad > 0) & (u - rad < W) & (v + rad > 0) & (v - rad < H)
    sel = np.nonzero(ok)[0]
    if len(sel) == 0:
        img = np.broadcast_to(np.asarray(background, np.float32), (H, W, 3)).copy()
        return img, np.ones((H, W), np.float32)
    gi = idx[sel]
    u, v, z, op, rad = u[sel], v[sel], z[sel], op[sel], rad[sel]
    inv = 1.0 / det[sel]
    ca, cb, cc = c[sel] * inv, -b[sel] * inv, a[sel] * inv  # conic (inverse covariance)
    campos = -R.T @ t
    d = s.means[gi] - campos
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    col = sh_colour(s.sh[gi], d.astype(np.float32)).astype(np.float32)

    # splat -> tile pairs, in depth order within each tile
    nTx, nTy = (W + TILE - 1) // TILE, (H + TILE - 1) // TILE
    tx0 = np.clip(((u - rad) // TILE).astype(np.int64), 0, nTx - 1)
    tx1 = np.clip(((u + rad) // TILE).astype(np.int64), 0, nTx - 1)
    ty0 = np.clip(((v - rad) // TILE).astype(np.int64), 0, nTy - 1)
    ty1 = np.clip(((v + rad) // TILE).astype(np.int64), 0, nTy - 1)
    order = np.argsort(z, kind="stable")
    nx, ny = (tx1 - tx0 + 1)[order], (ty1 - ty0 + 1)[order]
    cnt = nx * ny
    g = np.repeat(order, cnt)
    k = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    rnx = np.repeat(nx, cnt)
    tile = (ty0[g] + k // rnx) * nTx + (tx0[g] + k % rnx)
    srt = np.argsort(tile, kind="stable")
    g, tile = g[srt], tile[srt]
    bounds = np.searchsorted(tile, np.arange(nTx * nTy + 1))

    img = np.empty((H, W, 3), np.float32)
    Tleft = np.empty((H, W), np.float32)
    bg = np.asarray(background, np.float32)
    oy, ox = np.mgrid[0:TILE, 0:TILE]
    oy, ox = oy.ravel() + 0.5, ox.ravel() + 0.5
    for ti in range(nTx * nTy):
        r0, r1 = bounds[ti], bounds[ti + 1]
        py, px = divmod(ti, nTx)
        y0, x0 = py * TILE, px * TILE
        hh, ww = min(TILE, H - y0), min(TILE, W - x0)
        if r1 == r0:
            img[y0:y0 + hh, x0:x0 + ww] = bg
            Tleft[y0:y0 + hh, x0:x0 + ww] = 1
            continue
        G = g[r0:r1]
        dx = (x0 + ox)[None, :] - u[G][:, None]
        dy = (y0 + oy)[None, :] - v[G][:, None]
        power = -0.5 * (ca[G][:, None] * dx * dx + cc[G][:, None] * dy * dy) - cb[G][:, None] * dx * dy
        alpha = np.minimum(0.99, op[G][:, None] * np.exp(np.minimum(power, 0.0)))
        alpha[(alpha < 1 / 255) | (power > 0)] = 0
        alpha = alpha.astype(np.float32)
        T = np.cumprod(1 - alpha, axis=0)
        Tb = np.vstack([np.ones((1, alpha.shape[1]), np.float32), T[:-1]])
        w = Tb * alpha
        w[np.vstack([np.zeros((1, alpha.shape[1]), bool), T[:-1] < 1e-4])] = 0  # stop when full
        T_end = np.where(T[-1] < 1e-4, 0.0, T[-1]).astype(np.float32)
        rgb = w.T @ col[G] + T_end[:, None] * bg
        img[y0:y0 + hh, x0:x0 + ww] = rgb.reshape(TILE, TILE, 3)[:hh, :ww]
        Tleft[y0:y0 + hh, x0:x0 + ww] = T_end.reshape(TILE, TILE)[:hh, :ww]
    return img, Tleft
