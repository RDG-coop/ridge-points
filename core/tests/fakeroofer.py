"""A stand-in for roofer (TU Delft) in the tests: run as a program, with roofer's arguments.

For each outline it fits two planes (a gable: the roof points either side of the outline's long axis)
and writes them as roofer does: CityJSONSeq, LoD 2.2 RoofSurface faces. Enough to test that the
plugin runs roofer, reads its faces, and checks, trims and walls them.
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src")]
from osgeo import ogr  # noqa: E402

from points_core import lasraw  # noqa: E402


def main(argv):
    args = [a for a in argv[1:]]
    out = Path(args[-1])
    outlines, cloud = args[-2], args[-3]
    P = lasraw.read(cloud)
    roof = P["Classification"] == 6
    ds = ogr.Open(outlines)
    lines = [json.dumps({"type": "CityJSON", "transform": {"scale": [1, 1, 1], "translate": [0, 0, 0]}})]
    for f in ds.GetLayer(0):
        g = f.GetGeometryRef()
        ring = np.array(g.GetGeometryRef(0).GetGeometryRef(0).GetPoints())[:, :2]
        lo, hi = ring.min(0), ring.max(0)
        mid = (lo[1] + hi[1]) / 2  # the made-up house's ridge runs east-west
        verts, faces = [], []
        for side in (0, 1):
            ys = (lo[1], mid) if side == 0 else (mid, hi[1])
            m = roof & (P["X"] >= lo[0]) & (P["X"] <= hi[0]) & (P["Y"] >= ys[0]) & (P["Y"] <= ys[1])
            A = np.c_[np.ones(m.sum()), P["X"][m], P["Y"][m]]
            c, *_ = np.linalg.lstsq(A, P["Z"][m], rcond=None)
            corners = [(lo[0], ys[0]), (hi[0], ys[0]), (hi[0], ys[1]), (lo[0], ys[1])]
            k = len(verts)
            verts += [[x, y, c[0] + c[1] * x + c[2] * y] for x, y in corners]
            faces.append([[k, k + 1, k + 2, k + 3]])
        bid = f.GetField("bid")
        lines.append(json.dumps({
            "type": "CityJSONFeature", "id": str(bid), "vertices": verts,
            "CityObjects": {str(bid): {"geometry": [{"lod": "2.2", "boundaries": [faces],
                                                     "semantics": {"surfaces": [{"type": "RoofSurface"}],
                                                                   "values": [[0, 0]]}}]}},
        }))  # fmt: skip
    out.mkdir(parents=True, exist_ok=True)
    (out / "roofs.city.jsonl").write_text("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
