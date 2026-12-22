#!/usr/bin/env python3
"""Stage 8, Gaussian splats: train with Brush (Apache-2.0) on the stage-5 dataset, headless.

Brush runs wherever there is a build of it: on a Mac the native app; on a Windows PC with Ubuntu (WSL) the Windows
build, started from Ubuntu (WSL runs Windows programs; paths are converted with wslpath), so
it uses the RTX 5090 without a CUDA toolchain in Ubuntu. Without --with-viewer Brush trains
with no window and exports the splat as a 3DGS PLY, which Blender 5.3 imports natively
(scan/blender/import_scan.py picks up splats/*.ply).

Masks: the dataset's 'masks' folder makes Brush IGNORE masked-out pixels (Brush README, 0.3).
Intermediate exports are switched off (export only at the last step), so splats/ holds one
PLY per run and Blender imports only that.

Writes <work>/splats/<name>_<steps>.ply, brush.log, report.json.
Usage (Ubuntu under WSL):
  python -m points_engine.scan.splats --work <work> \
      --brush /mnt/c/Users/<you>/Tools/brush/brush_app.exe [--steps 30000]
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path

from .common import Stage


def to_brush_path(p: Path, windows_exe: bool) -> str:
    """A path as the Brush process sees it (Windows path for a Windows build under WSL)."""
    if not windows_exe:
        return str(p)
    return subprocess.run(["wslpath", "-w", str(p)], check=True, capture_output=True,
                          text=True).stdout.strip()


def main():
    ap = argparse.ArgumentParser(description="Stage 8: Gaussian splats with Brush")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--brush", type=Path, required=True, help="Brush executable")
    ap.add_argument("--dataset", type=Path, help="default: <work>/splat_dataset")
    ap.add_argument("--name", default="splat")
    ap.add_argument("--steps", type=int, default=30000)
    ap.add_argument("--max-resolution", type=int, default=1600)
    ap.add_argument("--max-splats", type=int, default=3_000_000,
                    help="upper bound; ~1 GB of PLY per 4M splats. Lower for small laptops")
    ap.add_argument("--eval-split-every", type=int, default=30,
                    help="hold out every nth image to measure quality (0 = off)")
    ap.add_argument("--with-viewer", action="store_true", help="open Brush's window to watch")
    ap.add_argument("--out-name", default="splats", help="output folder name")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, args.out_name)
    if stage.done() and not args.force:
        print(f"splats already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    dataset = args.dataset or args.work / "splat_dataset"
    if not (dataset / "sparse" / "0" / "images.txt").exists():
        raise SystemExit(f"no COLMAP dataset at {dataset}: run export_colmap first")
    if not args.brush.exists():
        raise SystemExit(f"Brush not found at {args.brush}")
    win = args.brush.suffix.lower() == ".exe" and shutil.which("wslpath") is not None

    cmd = [str(args.brush), to_brush_path(dataset, win),
           "--total-steps", str(args.steps),
           "--max-resolution", str(args.max_resolution),
           "--max-splats", str(args.max_splats),
           "--export-every", str(args.steps),
           "--export-path", to_brush_path(out, win),
           "--export-name", f"{args.name}_{{iter}}.ply"]
    if args.eval_split_every:
        # held-out views are rendered and saved, so quality is measured here, not guessed
        cmd += ["--eval-split-every", str(args.eval_split_every),
                "--eval-every", str(max(1000, args.steps // 6)), "--eval-save-to-disk"]
    if args.with_viewer:
        cmd.append("--with-viewer")
    print("running:", " ".join(cmd), flush=True)
    final = out / f"{args.name}_{args.steps}.ply"
    if final.exists():
        final.unlink()  # a stale file from an earlier run would end the wait at once
    t0 = time.time()
    # Brush may stay open after its last export (2026-12-02: the PLY was written at the end of
    # training but the process did not exit). So: wait for the final PLY, wait until it stops
    # growing, then close Brush. Training progress is printed every minute.
    # Brush writes a GPU speed-test cache (target/autotune/) into its working folder; give it
    # a fixed one per project so the cache is reused and never lands in a code repo (it did:
    # a target/ folder in another repository, 2026-12-03)
    brush_cwd = args.work / "brush_cache"
    brush_cwd.mkdir(exist_ok=True)
    with open(out / "brush.log", "w") as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=brush_cwd)
        last_size, stable_since, last_note = -1, None, t0
        while True:
            time.sleep(5)
            if proc.poll() is not None:
                break
            if final.exists():
                # 'stable' = the PLY stopped growing and no other file changed (the last
                # evaluation renders are written around the final export)
                size = final.stat().st_size + newest_mtime(out)
                if size == last_size and size > 0:
                    stable_since = stable_since or time.time()
                    if time.time() - stable_since > 30:
                        proc.terminate()
                        try:
                            proc.wait(timeout=30)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        break
                else:
                    last_size, stable_since = size, None
            if time.time() - last_note > 60:
                last_note = time.time()
                print(f"  training... {(time.time() - t0) / 60:.0f} min", flush=True)
    secs = time.time() - t0
    if not final.exists():
        raise SystemExit(f"Brush ended (exit code {proc.returncode}) without writing {final.name};"
                         f" see {out / 'brush.log'}")
    ply = final
    quality = score_eval_renders(out, dataset) if args.eval_split_every else "off"
    print(json.dumps(stage.finish({
        "ply": ply.name, "ply_mb": round(ply.stat().st_size / 1e6, 1),
        "wall_seconds": round(secs, 1),
        "brush_exit": "closed by the pipeline after export" if proc.returncode not in (0, None)
        else proc.returncode,
        "held_out_quality": quality,
        "settings": {k: getattr(args, k) for k in ("steps", "max_resolution", "max_splats",
                                                   "eval_split_every")}}),
        indent=1))


def newest_mtime(folder: Path) -> int:
    return int(max((p.stat().st_mtime for p in folder.rglob("*") if p.is_file()), default=0))


def score_eval_renders(out: Path, dataset: Path):
    """PSNR of Brush's saved held-out renders against the real (straightened) photos, over the
    unmasked pixels only. Renders are matched to photos by name; files Brush names
    differently are counted but not scored."""
    import re
    import numpy as np
    from PIL import Image
    names = {p.stem: p for p in (dataset / "images").iterdir()
             if p.suffix.lower() in (".jpg", ".jpeg", ".png")}
    renders = [p for p in out.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
    if not renders:
        return {"renders_found": 0, "note": "Brush saved no evaluation images"}
    # keep the latest iteration's renders (the largest number in the path)
    def iteration(p):
        # Brush writes eval_<step>/<photo name>.png; the step is in the folder name only
        # (photo names contain timestamps, which must not be read as steps)
        m = re.search(r"eval_(\d+)", str(p.relative_to(out)))
        return int(m.group(1)) if m else -1
    last = max(iteration(p) for p in renders)
    psnr, kinds = [], []
    for r in (p for p in renders if iteration(p) == last):
        gt_name = next((s for s in names if s in r.stem), None)
        if gt_name is None:
            continue
        gt = np.asarray(Image.open(names[gt_name]).convert("RGB"), dtype=np.float64)
        ren = Image.open(r).convert("RGB")
        if ren.size != (gt.shape[1], gt.shape[0]):
            ren = ren.resize((gt.shape[1], gt.shape[0]))
        ren = np.asarray(ren, dtype=np.float64)
        mpath = dataset / "masks" / f"{gt_name}.png"
        m = (np.asarray(Image.open(mpath)) > 0) if mpath.exists() else np.ones(gt.shape[:2], bool)
        if m.sum() < 100:
            continue
        mse = np.mean((gt[m] - ren[m]) ** 2)
        psnr.append(10 * np.log10(255.0 ** 2 / max(mse, 1e-9)))
        parts = gt_name.split("_")
        kinds.append(parts[1] if len(parts) >= 3 else "all")
    res = {"renders_found": len(renders), "iteration": last, "scored": len(psnr)}
    if psnr:
        res.update({"psnr_db_median": round(float(np.median(psnr)), 2),
                    "psnr_db_p10": round(float(np.percentile(psnr, 10)), 2),
                    "psnr_db_p90": round(float(np.percentile(psnr, 90)), 2)})
        # per view kind (centre, down, ...), so datasets with different views compare fairly
        for kind in sorted(set(kinds)):
            vals = [v for v, k in zip(psnr, kinds) if k == kind]
            res[f"psnr_db_median_{kind}"] = round(float(np.median(vals)), 2)
            res[f"scored_{kind}"] = len(vals)
    else:
        res["note"] = "renders found but none matched a photo by name; see the splats folder"
    return res


if __name__ == "__main__":
    main()
