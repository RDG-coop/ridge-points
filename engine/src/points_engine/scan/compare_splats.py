"""Score several splats on the same held-out photos, with the same renderer, masks and pixels.

Each entry is NAME=PATH where PATH is either a splat .ply (drawn here by `splat_render`, on the
processor) or a folder of renders already made from the dataset's cameras (e.g. Brush's
`eval_30000`). A .ply in another frame takes NAME=PATH@TRANSFORM.npy: a 4x4 mapping the splat's
frame onto the dataset's frame; the cameras are moved into the splat's frame, so the splat itself
(including its view-dependent colour) is untouched.

Checked on Courtyard run D: this renderer and Brush's own renders agree to 42 dB.

Example (from the repository's engine/src):
  python -m points_engine.scan.compare_splats --dataset ~/data/courtyard/derived/splat_D \
     --frames-from ~/data/courtyard/derived/splats_D/eval_30000 \
     --splat D=~/data/courtyard/derived/splats_D/eval_30000 \
     --splat RS="~/data/courtyard/derived/reference/gaussiansplat second.ply@~/data/courtyard/derived/reference/rs_splat_to_local_20261204.npy" \
     --out ~/data/courtyard/derived/checks/compare-splats-rs-20261204
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from points_engine.scan.splat_render import load_splats, quat_to_rot, render

_SPLATS = {}  # filled before the worker processes fork; read-only in them


def read_colmap(sparse: Path):
    cams = {}
    for line in open(sparse / "cameras.txt"):
        if line.startswith("#") or not line.strip():
            continue
        p = line.split()
        if p[1] != "PINHOLE":
            raise ValueError(f"camera model {p[1]}: only PINHOLE is supported")
        cams[p[0]] = (float(p[4]), float(p[5]), float(p[6]), float(p[7]), int(p[2]), int(p[3]))
    imgs = {}
    lines = [ln for ln in open(sparse / "images.txt") if not ln.startswith("#")]
    for ln in lines[::2]:
        p = ln.split()
        if len(p) < 10:
            continue
        imgs[Path(p[9]).stem] = (quat_to_rot(np.array(p[1:5], float)[None])[0],
                                 np.array(p[5:8], float), cams[p[8]])
    return imgs


def parse_entry(text: str):
    name, rest = text.split("=", 1)
    path, _, tf = rest.partition("@")
    path = Path(path).expanduser()
    T = np.load(Path(tf).expanduser()) if tf else None
    return name, path, T


def _render_one(job):
    name, frame, R, t, cam, T, out_dir = job
    fx, fy, cx, cy, W, H = cam
    if T is not None:  # p_local = Rs p + ts  ->  camera in the splat's frame
        Rs, ts = T[:3, :3], T[:3, 3]
        R, t = R @ Rs, R @ ts + t
    t0 = time.time()
    img, _ = render(_SPLATS[name], R, t, fx, fy, cx, cy, W, H)
    im = np.clip(np.round(img * 255), 0, 255).astype(np.uint8)
    Image.fromarray(im).save(out_dir / f"{frame}.png")
    return name, frame, time.time() - t0


def psnr(a, b, m):
    if m.sum() < 100:
        return np.nan
    return 10 * np.log10(255 ** 2 / max(np.mean((a[m] - b[m]) ** 2), 1e-9))


def colour_match(im, gt, m):
    """Per-channel gain and offset (least squares on the scored pixels) taking a render's colours
    onto the photo's: removes a global tint or exposure difference (e.g. a trainer that processed
    the photos' colours differently) so the score measures detail and placement."""
    out = im.copy()
    for c in range(3):
        x, y = im[..., c][m], gt[..., c][m]
        A = np.c_[x, np.ones_like(x)]
        g, o = np.linalg.lstsq(A, y, rcond=None)[0]
        out[..., c] = np.clip(im[..., c] * g + o, 0, 255)
    return out


def _turn_maps(rotvec_deg, K, W, H):
    """Pixel lookup (rows, cols) that shows the picture as seen after a small camera turn:
    a pure rotation is the homography K R K^-1."""
    from scipy.spatial.transform import Rotation
    Rm = Rotation.from_rotvec(np.radians(rotvec_deg)).as_matrix()
    Hm = K @ Rm @ np.linalg.inv(K)
    v, u = np.mgrid[0:H, 0:W].astype(np.float64)
    p = np.stack([u + 0.5, v + 0.5, np.ones_like(u)], -1) @ Hm.T
    return p[..., 1] / p[..., 2] - 0.5, p[..., 0] / p[..., 2] - 0.5


def align_turn(im, gt, m, K, max_deg=5.0):
    """Best small camera turn (degrees, rotation vector) taking a render onto its photo, fitted
    on grey quarter-size pictures. It forgives camera-angle disagreement (a splat trained on
    other camera poses than these) so the score measures the splat, not the poses."""
    from scipy.ndimage import map_coordinates, zoom
    from scipy.optimize import least_squares
    s = 0.25
    g = lambda a: zoom(a.mean(-1), s, order=1)  # noqa: E731
    a, b = g(im), g(gt)
    mm = zoom(m.astype(float), s, order=0) > 0.5
    Ks = K.copy()
    Ks[:2] *= s
    Hs, Ws = a.shape

    def resid(r):
        rr, cc = _turn_maps(r, Ks, Ws, Hs)
        w = map_coordinates(a, [rr, cc], order=1, mode="constant", cval=np.nan)
        d = (w - b)[mm]
        return np.where(np.isnan(d), 0.0, d) / 255

    sol = least_squares(resid, np.zeros(3), bounds=(-max_deg, max_deg), diff_step=0.02)
    return sol.x


def apply_turn(im, r, K):
    from scipy.ndimage import map_coordinates
    H, W = im.shape[:2]
    rr, cc = _turn_maps(r, K, W, H)
    return np.stack([map_coordinates(im[..., c], [rr, cc], order=1, mode="nearest")
                     for c in range(3)], -1)


def score(dataset: Path, frames, folders: dict, match_colours=False, cams=None):
    from points_engine.scan.sky import is_sky
    names = list(folders)
    rows = []
    turns = {}
    for f in frames:
        gt = np.asarray(Image.open(dataset / "images" / f"{f}.jpg").convert("RGB"), float)
        mpath = dataset / "masks" / f"{f}.png"
        m = np.asarray(Image.open(mpath)) > 0 if mpath.exists() else np.ones(gt.shape[:2], bool)
        if m.ndim == 3:
            m = m[..., 0]
        sky = is_sky(gt.astype(np.uint8))
        r = []
        for n in names:
            im = Image.open(folders[n] / f"{f}.png").convert("RGB")
            if im.size != (gt.shape[1], gt.shape[0]):
                im = im.resize((gt.shape[1], gt.shape[0]))
            im = np.asarray(im, float)
            if match_colours:
                im = colour_match(im, gt, m)
            if cams is not None:
                fx, fy, cx, cy = cams[f][2][:4]
                K = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])
                turn = align_turn(im, gt, m, K)
                im = colour_match(apply_turn(im, turn, K), gt, m)
                turns.setdefault(n, []).append(float(np.linalg.norm(turn)))
            r.append((psnr(gt, im, m), psnr(gt, im, m & ~sky), psnr(gt, im, m & sky)))
        rows.append(r)
    A = np.array(rows)  # frames x splat x (all, non_sky, sky)
    rep = {"frames": len(frames), "colours_matched": match_colours or cams is not None,
           "views_aligned": cams is not None, "median_psnr_db": {}, "pairs": {}}
    if turns:
        rep["alignment_turn_deg_median"] = {n: round(float(np.median(v)), 2)
                                            for n, v in turns.items()}
    for j, n in enumerate(names):
        rep["median_psnr_db"][n] = {lab: round(float(np.nanmedian(A[:, j, i])), 2)
                                    for i, lab in enumerate(("all", "non_sky", "sky"))}
    for j1 in range(len(names)):
        for j2 in range(j1 + 1, len(names)):
            a, b = A[:, j2, 0], A[:, j1, 0]
            ok = ~np.isnan(a) & ~np.isnan(b)
            rep["pairs"][f"{names[j2]}_minus_{names[j1]}"] = {
                "median_db": round(float(np.median(a[ok] - b[ok])), 2),
                f"{names[j2]}_better_in": f"{int((a[ok] > b[ok]).sum())}/{int(ok.sum())}"}
    return rep, A


def side_by_side(dataset, frames, folders, out: Path):
    tiles = []
    for f in frames:
        ims = [("photo (held out)", Image.open(dataset / "images" / f"{f}.jpg").convert("RGB"))]
        ims += [(n, Image.open(d / f"{f}.png").convert("RGB")) for n, d in folders.items()]
        W, H = ims[0][1].size
        s = Image.new("RGB", (W * len(ims), H + 50), "white")
        for i, (label, im) in enumerate(ims):
            s.paste(im.resize((W, H)), (i * W, 50))
            ImageDraw.Draw(s).text((i * W + 10, 15), label, fill="black")
        tiles.append(s.resize((s.width // 2, s.height // 2)))
    c = Image.new("RGB", (tiles[0].width, sum(t.height for t in tiles)), "white")
    y = 0
    for t in tiles:
        c.paste(t, (0, y))
        y += t.height
    c.save(out, quality=88)


def main():
    ap = argparse.ArgumentParser(description="Score splats on the same held-out photos")
    ap.add_argument("--dataset", type=Path, required=True,
                    help="splat dataset folder (images/, masks/, sparse/0/ with PINHOLE cameras)")
    ap.add_argument("--frames-from", type=Path, required=True,
                    help="folder whose .png names are the held-out frames (e.g. Brush's eval_30000)")
    ap.add_argument("--splat", action="append", required=True,
                    help="NAME=splat.ply[@transform.npy] or NAME=folder of renders; repeatable")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--every", type=int, default=1, help="use every nth held-out frame")
    ap.add_argument("--skip-first-s", type=float, default=0.0,
                    help="leave out frames from the first N seconds of the scan (by the time "
                         "stamp in the image name), e.g. where the camera path is known bad")
    ap.add_argument("--workers", type=int, default=6,
                    help="frames drawn at once (each ~1 min and up to ~3 GB of memory)")
    args = ap.parse_args()

    frames = sorted(p.stem for p in args.frames_from.glob("*.png"))[::args.every]
    imgs = read_colmap(args.dataset / "sparse/0")
    frames = [f for f in frames if f in imgs]
    if args.skip_first_s:
        stamp = lambda n: float(n.rsplit("_", 1)[-1])  # noqa: E731
        t0 = min(stamp(n) for n in imgs)
        frames = [f for f in frames if stamp(f) - t0 >= args.skip_first_s]
    args.out.mkdir(parents=True, exist_ok=True)
    folders, jobs, sources = {}, [], {}
    for entry in args.splat:
        name, path, T = parse_entry(entry)
        sources[name] = str(path) + (" (moved by a 4x4 transform)" if T is not None else "")
        if path.is_dir():
            folders[name] = path
            continue
        print(f"loading {name}: {path}", flush=True)
        _SPLATS[name] = load_splats(path)
        d = args.out / f"renders_{name}"
        d.mkdir(exist_ok=True)
        folders[name] = d
        jobs += [(name, f, *imgs[f], T, d) for f in frames if not (d / f"{f}.png").exists()]
    if jobs:
        print(f"drawing {len(jobs)} views with {args.workers} workers "
              f"(about {len(jobs) * 55 / args.workers / 60:.0f} min)", flush=True)
        t0 = time.time()
        with mp.get_context("fork").Pool(args.workers) as pool:
            for i, (name, f, dt) in enumerate(pool.imap_unordered(_render_one, jobs), 1):
                if i % 10 == 0 or i == len(jobs):
                    print(f"  {i}/{len(jobs)} drawn, {(time.time() - t0) / 60:.1f} min", flush=True)
    rep, A = score(args.dataset, frames, folders)
    rep_c, A_c = score(args.dataset, frames, folders, match_colours=True)
    rep_a, A_a = score(args.dataset, frames, folders, cams=imgs)
    rep = {"exact_colours": rep, "colours_matched_per_photo": rep_c,
           "colours_matched_and_views_aligned": rep_a, "sources": sources,
           "skip_first_s": args.skip_first_s, "frame_names": frames}
    (args.out / "report.json").write_text(json.dumps(rep, indent=1))
    np.save(args.out / "psnr_per_frame.npy", A)
    np.save(args.out / "psnr_per_frame_colour_matched.npy", A_c)
    np.save(args.out / "psnr_per_frame_aligned.npy", A_a)
    centre = [f for f in frames if "_center_" in f]
    pick = [centre[len(centre) * k // 4] for k in (1, 2, 3)] if len(centre) >= 4 else frames[:2]
    side_by_side(args.dataset, pick, folders, args.out / "side_by_side.jpg")
    print(json.dumps({k: v for k, v in rep.items() if k != "frame_names"}, indent=1))


if __name__ == "__main__":
    main()
