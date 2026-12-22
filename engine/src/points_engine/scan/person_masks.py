#!/usr/bin/env python3
"""Stage 1b, per-frame masks of people (the operator, passers-by).

The fixed mask (stage 1) covers the operator's usual grip only; when the grip changes, face,
body and legs appear elsewhere and smear into splats. Here each frame is run through two
torchvision segmentation models (BSD-3; weights trained on COCO with VOC labels) and every
pixel either calls 'person' is masked, grown by --grow pixels to cover edges, and combined with
the fixed mask.

Tested 2026-12-02 on four frames with the operator visible: ResNet-50 covers body, arm and legs
well in three (1.2 s/frame on CPU); MobileNet is patchier but adds some leg pixels (0.13 s).
Both miss a body seen only as a strip at the very edge of the fisheye. Hence the union.

Writes <work>/masks/frames/<camera>/<stamp>.png (full size, 255 = use) and person_report.json.
The splat dataset export uses these per-frame masks when present.
Needs: torch, torchvision, and the model weights in the torch cache (no network at run time).
Usage: python -m points_engine.scan.person_masks --work <work> [--grow 12] [--threads 12]
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

VOC_PERSON = 15


def main():
    import torch
    import torchvision.models.segmentation as S
    ap = argparse.ArgumentParser(description="Stage 1b: per-frame person masks")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--grow", type=int, default=12, help="pixels (at 750x1000) to grow masks")
    ap.add_argument("--threads", type=int, default=12)
    ap.add_argument("--models", default="resnet50,mobilenet")
    ap.add_argument("--limit", type=int, default=0, help="for tests: first N frames")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    out = args.work / "masks" / "frames"
    report_path = args.work / "masks" / "person_report.json"
    if report_path.exists() and not args.force:
        print(f"person masks already done: {report_path.read_text()}")
        return
    torch.set_num_threads(args.threads)
    nets = {}
    for name in args.models.split(","):
        if name == "resnet50":
            nets[name] = S.deeplabv3_resnet50(weights="DEFAULT").eval()
        elif name == "mobilenet":
            nets[name] = S.deeplabv3_mobilenet_v3_large(weights="DEFAULT").eval()
    mean = torch.tensor([0.485, 0.456, 0.406]).view(3, 1, 1)
    std = torch.tensor([0.229, 0.224, 0.225]).view(3, 1, 1)
    ing = args.work / "ingest"
    frames = list(csv.DictReader(open(ing / "frames.csv")))
    if args.limit:
        frames = frames[: args.limit]
    fixed = {c: np.asarray(Image.open(args.work / "masks" / f"{c}.png")) > 0
             for c in {f["camera"] for f in frames}}
    disk = ndimage.generate_binary_structure(2, 1)
    t0 = time.time()
    frac = []
    for n, f in enumerate(frames):
        dst = out / f["camera"] / f"{f['stamp']}.png"
        if dst.exists() and not args.force:
            continue
        im = Image.open(ing / f["file"])
        W, H = im.size
        im.draft("RGB", (W // 4, H // 4))
        small = im.convert("RGB").resize((750, 1000))
        x = (torch.from_numpy(np.asarray(small)).permute(2, 0, 1).float() / 255 - mean) / std
        person = np.zeros((1000, 750), bool)
        with torch.no_grad():
            for net in nets.values():
                person |= (net(x[None])["out"][0].argmax(0) == VOC_PERSON).numpy()
        if args.grow:
            person = ndimage.binary_dilation(person, disk, iterations=args.grow)
        big = np.asarray(Image.fromarray(person).resize((W, H), Image.NEAREST))
        m = fixed[f["camera"]] & ~big
        dst.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray((m * 255).astype(np.uint8)).save(dst, optimize=True)
        frac.append(float(person.mean()))
        if n % 100 == 0:
            el = time.time() - t0
            print(f"  frame {n + 1}/{len(frames)}  {el:.0f} s, ~"
                  f"{el / (n + 1) * (len(frames) - n - 1):.0f} s left", flush=True)
    rep = {"frames": len(frames), "models": list(nets), "grow_px": args.grow,
           "seconds": round(time.time() - t0, 1),
           "frames_with_person_pixels": int(sum(1 for v in frac if v > 0)),
           "person_fraction_median_of_frames_with_person": round(float(np.median(
               [v for v in frac if v > 0])), 4) if any(v > 0 for v in frac) else 0.0}
    if not args.limit:
        report_path.write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
