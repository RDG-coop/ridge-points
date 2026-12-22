#!/usr/bin/env python3
"""Stage 1, masks: which pixels of each camera show the scene.

A pixel is masked out (0) when it is outside the fisheye circle (black border and the bright
lens rim) or inside the operator region (arm, shoulder, hand), which the device carries with it.
First version: a fixed mask per camera. The circle comes from the calibration; the operator
regions are polygons drawn once from the median of ~200 frames (scan/discovery: the arm sits in
the same place because the operator holds the scanner the same way). A different grip or
operator may need new polygons (--polygons FILE); a segmentation model is the later option.

Writes <work>/masks/<camera>.png (3000x4000, 255 = use, 0 = ignore) and check sheets.
Usage: python -m points_engine.scan.masks --work <work> [--polygons file.json] [--radius 1700]
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .common import Stage

# Upright 3000x4000 pixel coordinates. Drawn 2026-12-02 from the Courtyard medians, with a margin.
DEFAULT_POLYGONS = {
    "left": [[[0, 1900], [320, 2440], [680, 3040], [1040, 3400], [1700, 3760], [1700, 4000],
              [0, 4000]],
             [[0, 560], [200, 560], [200, 1300], [0, 1300]]],
    "right": [[[1240, 3840], [1800, 3480], [2240, 3320], [2700, 3120], [3000, 2980],
               [3000, 4000], [1240, 4000]]],
}


def circle_mask(cam, radius):
    K = np.array(cam["K"])
    h, w = cam["height"], cam["width"]
    yy, xx = np.mgrid[0:h, 0:w]
    return (xx - K[0, 2]) ** 2 + (yy - K[1, 2]) ** 2 <= radius ** 2


def build(cam, polys, radius):
    m = Image.fromarray((circle_mask(cam, radius) * 255).astype(np.uint8))
    d = ImageDraw.Draw(m)
    for p in polys:
        d.polygon([tuple(v) for v in p], fill=0)
    return m


def overlay(img, mask, size=(750, 1000)):
    img = img.convert("RGB").resize(size)
    m = np.asarray(mask.resize(size)) < 128
    a = np.asarray(img).copy()
    a[m] = (0.35 * a[m] + 0.65 * np.array([255, 0, 160])).astype(np.uint8)
    return Image.fromarray(a)


def main():
    ap = argparse.ArgumentParser(description="Stage 1: masks")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--polygons", type=Path, help="JSON {camera: [[[x,y],...], ...]}")
    ap.add_argument("--radius", type=float, default=1700.0,
                    help="usable fisheye radius, px from the principal point")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    stage = Stage(args.work, "masks")
    if stage.done() and not args.force:
        print(f"masks already done: {stage.marker.read_text()}")
        return
    out = stage.start()
    ing = args.work / "ingest"
    calib = json.loads((ing / "calibration.json").read_text())
    polys = json.loads(args.polygons.read_text()) if args.polygons else DEFAULT_POLYGONS
    (out / "polygons.json").write_text(json.dumps(polys))
    frames = list(csv.DictReader(open(ing / "frames.csv")))
    summary = {"radius_px": args.radius}
    for name, cam in calib["cameras"].items():
        mask = build(cam, polys.get(name, []), args.radius)
        mask.save(out / f"{name}.png")
        summary[f"{name}_usable_fraction"] = round(float((np.asarray(mask) > 0).mean()), 3)
        files = [f["file"] for f in frames if f["camera"] == name]
        picks = [files[int(i)] for i in np.linspace(0, len(files) - 1, 4)]
        sheet = Image.new("RGB", (3000, 1000))
        for j, f in enumerate(picks):
            im = Image.open(ing / f)
            im.draft("RGB", (750, 1000))
            sheet.paste(overlay(im, mask), (750 * j, 0))
        sheet.save(out / f"check_{name}.jpg", quality=85)
    print(json.dumps(stage.finish(summary), indent=1))


if __name__ == "__main__":
    main()
