"""The final ground-scan cloud (Fen 261215: "make the final cloud the smoothed"): the scan engine's smoothed copy,
labelled from the nearest point of the labelled cloud, with points piled on one spot thinned to half an inch."""

import laspy
import numpy as np
import pytest
from sites import X0, Y0, wkt_6590

from points_core import pipelines


def _cloud(path, x, y, z, cls, extra=None):
    h = laspy.LasHeader(point_format=6, version="1.4")
    for name, dt in (extra or {}).items():
        h.add_extra_dims([laspy.ExtraBytesParams(name, dt)])
    h.offsets, h.scales = [X0, Y0, 0], [0.001] * 3
    h.add_crs(__import__("pyproj").CRS.from_wkt(wkt_6590()))
    las = laspy.LasData(h)
    las.x, las.y, las.z, las.classification = x, y, z, cls.astype(np.uint8)
    return las


def test_the_smoothed_points_take_the_nearest_labels_and_doubles_go(tmp_path):
    from points_core.grids import Grid, GridSpec
    from points_core.pdaltools import PdalTools

    pd = PdalTools()
    if not pd.available:
        pytest.skip("PDAL isn't installed here")
    rng = np.random.default_rng(0)
    # labelled: a wall (building 3) along y = Y0 + 5, and a tree (5, TreeID 7) at x = X0 + 30
    n = 3000
    wx, wz = X0 + rng.uniform(0, 20, n), 900 + rng.uniform(0.5, 10, n)
    tx, ty, tz = X0 + 30 + rng.normal(0, 2, n), Y0 + 20 + rng.normal(0, 2, n), 905 + rng.uniform(0, 20, n)
    x, y, z = np.r_[wx, tx], np.r_[np.full(n, Y0 + 5.0), ty], np.r_[wz, tz]
    cls = np.r_[np.full(n, 6), np.full(n, 5)]
    lab = _cloud(tmp_path / "a_classified.copc.laz", x, y, z, cls)
    lab.write(tmp_path / "labelled.las")
    # smoothed: the same wall a little thinner, each point twice (a second pass), and the tree
    sx = np.r_[wx[::2], wx[::2] + 0.001, tx[::2]]
    sy = np.r_[np.full(n // 2, Y0 + 5.02), np.full(n // 2, Y0 + 5.021), ty[::2]]
    sz = np.r_[wz[::2], wz[::2], tz[::2]]
    _cloud(tmp_path / "smoothed.laz", sx, sy, sz, np.zeros(len(sx))).write(tmp_path / "smoothed.laz")
    spec = GridSpec.covering([(X0 - 5, Y0 - 5, X0 + 40, Y0 + 30)], 1.0, wkt_6590())
    Grid(spec, np.full(spec.shape, 900.0)).write(tmp_path / "ground.tif")
    b = np.zeros(spec.shape)
    b[spec.height - 7 : spec.height - 9 + 5, 4:26] = 3
    Grid(spec, b).write(tmp_path / "bld.tif", dtype="UInt32")
    t = np.zeros(spec.shape)
    t[:, 30:] = 7
    Grid(spec, t).write(tmp_path / "trees.tif", dtype="UInt32")
    rules = pipelines.LabelRules(low_max=2.0, medium_max=6.0, building_min=6.0, tree_min=3.0, wall_min=0.5)
    pd.run(
        pipelines.final(
            str(tmp_path / "smoothed.laz"),
            str(tmp_path / "labelled.las"),
            str(tmp_path / "final.copc.laz"),
            str(tmp_path / "ground.tif"),
            {"BuildingID": str(tmp_path / "bld.tif"), "TreeID": str(tmp_path / "trees.tif")},
            rules,
            spacing=0.04,
        )
    )
    f = laspy.read(tmp_path / "final.copc.laz")
    c = np.asarray(f.classification)
    wall = np.abs(np.asarray(f.y) - (Y0 + 5.02)) < 0.1
    assert (c[wall] == 6).mean() > 0.99 and (c[~wall] == 5).mean() > 0.99  # each took its neighbour's class
    assert wall.sum() < 0.6 * n  # the second pass, a thousandth of a foot away, is gone
    assert (np.asarray(f.TreeID)[~wall] == 7).mean() > 0.95 and (np.asarray(f.TreeID)[wall] == 0).all()
    assert np.allclose(np.asarray(f.HeightAboveGround), np.asarray(f.z) - 900.0, atol=0.01)
