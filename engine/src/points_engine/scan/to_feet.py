#!/usr/bin/env python3
"""Stage 9, feet: copies of the local deliverables in feet, for Fen and other tools.

The pipeline computes in metres (lidar, ICP, COLMAP and splat trainers all do); Fen works in
feet (2026-12-06: "we'll always want to be going to feet from meters generally"). The
georeferenced LAZ exports are already in US survey feet (EPSG:3586, D7). This stage writes the
LOCAL deliverables again with every length multiplied by 3.28084 (the international foot,
0.3048 m exactly; it differs from the US survey foot by 2 parts per million, 0.2 mm over 100 m,
which is nothing at local scale):
  feet/cloud_clean_ft.ply   the cleaned coloured cloud (positions scaled; colours, normals kept)
  feet/mesh_ft.ply          the vertex-coloured mesh (faces copied byte for byte)
  feet/mesh_textured_ft.obj the textured mesh (its .mtl and image copied next to it)
  feet/splat_ft.ply         the chosen splat (splat_choice.txt, else splats/): positions
                            scaled, and each splat's size: log-scale + ln 3.28084
Same origin, axes and colours as the metre files (X east, Y north, Z up); only the unit
changes. A splat named in splat_choice.txt with a 4x4 (trained on an older path) is moved onto
the current path first: positions and rotations; the view-dependent colour terms are not
turned (the turn is about 2 degrees, invisible).

Usage: python -m points_engine.scan.to_feet --work <work> [--only cloud mesh textured splat]
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

import numpy as np

FT_PER_M = 1 / 0.3048
PLY_TYPES = {"char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2",
             "int16": "i2", "ushort": "u2", "uint16": "u2", "int": "i4", "int32": "i4",
             "uint": "u4", "uint32": "u4", "float": "f4", "float32": "f4", "double": "f8",
             "float64": "f8"}


def read_header(path: Path):
    """Header bytes, vertex count and vertex dtype of a binary little-endian PLY whose first
    element is 'vertex' with fixed-size properties (what the pipeline and the trainers write)."""
    with open(path, "rb") as f:
        head = b""
        while not head.endswith(b"end_header\n"):
            line = f.readline()
            if not line:
                raise ValueError(f"{path}: no end_header")
            head += line
    lines = head.decode("ascii", "replace").splitlines()
    if "format binary_little_endian 1.0" not in lines:
        raise ValueError(f"{path}: not a binary little-endian PLY")
    count, fields, in_vertex, seen_vertex = 0, [], False, False
    for ln in lines:
        p = ln.split()
        if p[:1] == ["element"]:
            if not seen_vertex and p[1] != "vertex":
                raise ValueError(f"{path}: the first element is not 'vertex'")
            in_vertex = p[1] == "vertex"
            seen_vertex = seen_vertex or in_vertex
            if in_vertex:
                count = int(p[2])
        elif p[:1] == ["property"] and in_vertex:
            if p[1] == "list":
                raise ValueError(f"{path}: list property in the vertex element")
            fields.append((p[2], "<" + PLY_TYPES[p[1]]))
    return head, count, np.dtype(fields)


def scale_ply(src: Path, dst: Path, splat=False, move=None):
    """Copy a PLY with positions in feet. splat: also log-scales (+ ln factor), and with a 4x4
    `move` (metres) the positions and rotations are moved first. Returns the vertex count."""
    head, n, dt = read_header(src)
    v = np.fromfile(src, dtype=dt, count=n, offset=len(head))
    xyz = np.c_[v["x"], v["y"], v["z"]].astype(np.float64)
    if move is not None:
        M = np.asarray(move, dtype=np.float64)
        xyz = xyz @ M[:3, :3].T + M[:3, 3]
        if splat:
            from scipy.spatial.transform import Rotation as R
            q = np.c_[v["rot_1"], v["rot_2"], v["rot_3"], v["rot_0"]].astype(np.float64)
            q /= np.linalg.norm(q, axis=1, keepdims=True)
            turned = (R.from_matrix(M[:3, :3]) * R.from_quat(q)).as_quat()
            for k, name in enumerate(("rot_1", "rot_2", "rot_3", "rot_0")):
                v[name] = turned[:, k]
    xyz *= FT_PER_M
    v["x"], v["y"], v["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    if splat:
        for name in ("scale_0", "scale_1", "scale_2"):
            v[name] = v[name] + np.log(FT_PER_M)
    text = head.decode("ascii", "replace")
    text = text.replace("end_header\n", "comment units: feet (international, 0.3048 m)\n"
                                         "end_header\n")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as f:
        f.write(text.encode("ascii"))
        f.write(v.tobytes())
        with open(src, "rb") as s:  # anything after the vertices (faces) unchanged
            s.seek(len(head) + n * dt.itemsize)
            shutil.copyfileobj(s, f, 64 << 20)
    return n


def scale_obj(src: Path, dst: Path):
    """An OBJ with its vertex positions ('v x y z') in feet; texture coordinates, normals and
    faces unchanged. Its material file and images are copied alongside."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(src) as fi, open(dst, "w") as fo:
        for line in fi:
            if line.startswith("v "):
                x, y, z = (float(t) * FT_PER_M for t in line.split()[1:4])
                fo.write(f"v {x:.4f} {y:.4f} {z:.4f}\n")
                n += 1
            else:
                fo.write(line)
    for extra in src.parent.iterdir():
        if extra.suffix.lower() in (".mtl", ".png", ".jpg", ".jpeg"):
            shutil.copy2(extra, dst.parent / extra.name)
    return n


def chosen_splat(work: Path):
    """(splat PLY, 4x4 or None, how it was chosen); trimmed splats preferred, as in Blender."""
    choice = work / "splat_choice.txt"
    if choice.exists():
        parts = choice.read_text().split()
        if parts and (work / parts[0]).exists():
            move = np.load(work / parts[1]) if len(parts) > 1 else None
            return work / parts[0], move, "splat_choice.txt"
    plys = sorted((work / "splats").glob("*.ply")) if (work / "splats").exists() else []
    trimmed = [p for p in plys if p.stem.endswith("_trimmed")]
    pool = trimmed or plys
    if not pool:
        return None, None, None
    return max(pool, key=lambda p: p.stat().st_mtime), None, "newest in splats/"


def main():
    ap = argparse.ArgumentParser(description="Stage 9: local deliverables in feet")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--only", nargs="+", choices=["cloud", "mesh", "textured", "splat"])
    args = ap.parse_args()
    t0 = time.time()
    out = args.work / "feet"
    want = set(args.only or ["cloud", "mesh", "textured", "splat"])
    report = {"factor_ft_per_m": FT_PER_M, "foot": "international (0.3048 m)", "files": {}}
    jobs = [("cloud", args.work / "clean" / "cloud_clean_local.ply", out / "cloud_clean_ft.ply"),
            ("mesh", args.work / "mesh" / "mesh_local.ply", out / "mesh_ft.ply")]
    for key, src, dst in jobs:
        if key in want and src.exists():
            n = scale_ply(src, dst)
            report["files"][dst.name] = {"from": str(src.relative_to(args.work)), "vertices": n}
    tex = args.work / "textured" / "mesh_textured.obj"
    if "textured" in want and tex.exists():
        n = scale_obj(tex, out / "textured" / "mesh_textured_ft.obj")
        report["files"]["textured/mesh_textured_ft.obj"] = {
            "from": str(tex.relative_to(args.work)), "vertices": n}
    if "splat" in want:
        sp, move, how = chosen_splat(args.work)
        if sp is not None:
            n = scale_ply(sp, out / "splat_ft.ply", splat=True, move=move)
            report["files"]["splat_ft.ply"] = {"from": str(sp.relative_to(args.work)),
                                               "chosen_by": how, "splats": n,
                                               "moved_onto_current_path": move is not None}
    if not report["files"]:
        raise SystemExit("nothing to convert (no clean/, mesh/, textured/ or splat found)")
    report["seconds"] = round(time.time() - t0, 1)
    (out / "DONE.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
