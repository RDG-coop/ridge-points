"""Minimal PCD (Point Cloud Library format) reader and writer, x y z only, for handing clouds to
PCL's command-line tools."""
from __future__ import annotations

from pathlib import Path

import numpy as np


def write_pcd(path: Path, P: np.ndarray):
    """Binary PCD with float32 x y z."""
    P = np.ascontiguousarray(P, dtype=np.float32)
    hdr = ("VERSION .7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\n"
           f"WIDTH {len(P)}\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS {len(P)}\nDATA binary\n")
    with open(path, "wb") as f:
        f.write(hdr.encode())
        f.write(P.tobytes())


def read_pcd(path: Path) -> np.ndarray:
    """x y z (float64) from an ascii or binary PCD; other fields are skipped."""
    with open(path, "rb") as f:
        hdr = {}
        while True:
            line = f.readline()
            if not line:
                raise ValueError(f"{path}: no DATA line")
            k, *v = line.decode().split()
            hdr[k] = v
            if k == "DATA":
                break
        fields, sizes, types = hdr["FIELDS"], [int(s) for s in hdr["SIZE"]], hdr["TYPE"]
        counts = [int(c) for c in hdr.get("COUNT", ["1"] * len(fields))]
        n = int(hdr["POINTS"][0])
        kind = hdr["DATA"][0]
        if kind == "ascii":
            cols = []
            for fl, c in zip(fields, counts):
                cols += [fl] * c
            a = np.loadtxt(f, max_rows=n, ndmin=2)
            return a[:, [cols.index("x"), cols.index("y"), cols.index("z")]].astype(float)
        if kind != "binary":
            raise ValueError(f"{path}: PCD data '{kind}' not supported")
        dt = []
        for i, (fl, s, t, c) in enumerate(zip(fields, sizes, types, counts)):
            code = {"F": "f", "U": "u", "I": "i"}[t] + str(s)
            name = fl if fl != "_" else f"_pad{i}"
            dt.append((name, code, (c,)) if c > 1 else (name, code))
        rec = np.frombuffer(f.read(), dtype=np.dtype(dt), count=n)
        return np.c_[rec["x"], rec["y"], rec["z"]].astype(float)
