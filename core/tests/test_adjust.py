"""Nudging the merged ground scan with transform points (Fen 261213: "an option to apply transform points
to the final merged ground scan point cloud, in case it needs minor tweaking at the end")."""

import math
import os
import shutil

import laspy
import numpy as np
import pytest
from osgeo import ogr, osr
from sites import X0, Y0, wkt_6590, write_cloud

from points_core import adjust


def pairs_file(path, pairs, epsg=6590):
    """A GeoPackage of S/D points: pairs = {"S1": (x, y), "D1": ...}."""
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    lyr = ds.CreateLayer("ties", srs, ogr.wkbPoint)
    lyr.CreateField(ogr.FieldDefn("Type", ogr.OFTString))
    for k, (x, y) in pairs.items():
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("Type", k)
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint_2D(x, y)
        f.SetGeometry(g)
        lyr.CreateFeature(f)
    ds = None
    return str(path)


def turned(p, deg, about, dx, dy):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    x, y = p[0] - about[0], p[1] - about[1]
    return (about[0] + c * x - s * y + dx, about[1] + s * x + c * y + dy)


S = {"1": (X0 + 10, Y0 + 20), "2": (X0 + 150, Y0 + 40), "3": (X0 + 90, Y0 + 210)}


def test_pairs_give_the_move_and_turn(tmp_path):
    about = (X0 + 50, Y0 + 50)
    pts = {}
    for n, p in S.items():
        pts[f"S{n}"] = p
        pts[f"D{n}"] = turned(p, 0.8, about, 2.5, -1.25)
    f = adjust.fit(pairs_file(tmp_path / "t.gpkg", pts), wkt_6590())
    assert f.pairs == 3 and abs(f.angle_deg - 0.8) < 1e-6
    assert max(f.residuals.values()) < 1e-6 and not f.warnings
    m = f.matrix
    for n, p in S.items():  # the matrix takes each S onto its D
        x, y = m[0][0] * p[0] + m[0][1] * p[1] + m[0][3], m[1][0] * p[0] + m[1][1] * p[1] + m[1][3]
        assert math.dist((x, y), pts[f"D{n}"]) < 1e-6
    said = f.describe()
    assert "turns it +0.800°" in said and "3 pairs agree within 0.00 ft" in said and "Heights" in said


def test_one_pair_only_moves_and_strays_are_said(tmp_path):
    pts = {"S1": S["1"], "D1": (S["1"][0] + 3, S["1"][1]), "S2": S["2"]}
    f = adjust.fit(pairs_file(tmp_path / "t.gpkg", pts), wkt_6590())
    assert f.pairs == 1 and f.angle_deg == 0 and abs(f.dx - 3) < 1e-9
    assert any("S2 or D2 has no partner" in w for w in f.warnings)
    assert "moved only, not turned" in f.describe()
    with pytest.raises(adjust.AdjustFailed, match="no S and D pairs"):
        adjust.fit(pairs_file(tmp_path / "none.gpkg", {"S1": S["1"]}), wkt_6590())


def test_mismatched_pairs_are_flagged(tmp_path):
    pts = {"S1": S["1"], "D1": S["1"], "S2": S["2"], "D2": (S["2"][0] + 30, S["2"][1])}
    f = adjust.fit(pairs_file(tmp_path / "t.gpkg", pts), wkt_6590())
    assert any("Pairs 1 and 2 disagree" in w for w in f.warnings)


def test_points_in_another_coordinate_system_are_converted(tmp_path):
    # the layer in metres (EPSG:32145, Vermont metres), the cloud in US survey feet (EPSG:6590)
    m_per_ftus = 1200 / 3937
    to_m = osr.CoordinateTransformation(*(_srs(e) for e in (6590, 32145)))
    pts = {}
    for n, p in S.items():
        pts[f"S{n}"] = to_m.TransformPoint(*p)[:2]
        pts[f"D{n}"] = to_m.TransformPoint(p[0] + 2, p[1])[:2]
    f = adjust.fit(pairs_file(tmp_path / "t.gpkg", pts, epsg=32145), wkt_6590())
    assert abs(f.dx - 2) < 0.01 and abs(f.angle_deg) < 1e-4  # 2 ft, not 2 / m_per_ftus
    assert m_per_ftus  # (the unit the mistake would have used)


def _srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


class CopyPdal:
    """Stands in for PDAL: 'moves' a cloud by copying it and remembering the matrix."""

    def __init__(self):
        self.matrices = []

    def run(self, pipeline, label=""):
        self.matrices.append(pipeline[1]["matrix"])
        shutil.copy(pipeline[0]["filename"], pipeline[2]["filename"])


def project(tmp_path):
    """A scans' folder as the engine delivers it: finished files hard-linked to its working copies."""
    folder, work = tmp_path / "Lidar Scan_Farmhouse", tmp_path / "Lidar Scan_Farmhouse" / "working"
    (work / "merged").mkdir(parents=True)
    (folder / "scans").mkdir()
    rng = np.random.default_rng(1)
    for rel in ("Farmhouse_scans.laz", "Farmhouse_scans_smoothed.laz", "scans/scan_1_A.laz"):
        src = work / "merged" / rel.replace("/", "_")
        x, y = X0 + rng.uniform(0, 100, 50), Y0 + rng.uniform(0, 100, 50)
        write_cloud(src, x, y, np.full(50, 900.0), np.full(50, 2), wkt_6590())
        os.link(src, folder / rel)
    srs = _srs(6590)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(work / "paths.gpkg"))
    lyr = ds.CreateLayer("paths", srs, ogr.wkbLineString25D)
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetGeometry(ogr.CreateGeometryFromWkt(f"LINESTRING Z ({X0} {Y0} 900, {X0 + 10} {Y0} 901)"))
    lyr.CreateFeature(f)
    ds = None
    os.link(work / "paths.gpkg", folder / "Farmhouse_scan_paths.gpkg")
    return folder, work


def first_point(path):
    ds = ogr.Open(str(path))
    feat = ds.GetLayer(0).GetNextFeature()
    g = feat.GetGeometryRef()
    return g.GetX(0), g.GetY(0), g.GetZ(0)


def test_the_finished_files_move_and_the_working_copies_dont(tmp_path):
    folder, work = project(tmp_path)
    pts = {"S1": S["1"], "D1": (S["1"][0] + 3, S["1"][1] - 1)}
    f = adjust.fit(pairs_file(tmp_path / "t.gpkg", pts), wkt_6590())
    pd = CopyPdal()
    moved = adjust.apply(pd, str(folder), str(work), "Farmhouse", f, str(tmp_path / "t.gpkg"))
    assert {p.name for p in moved} == {
        "Farmhouse_scans.laz",
        "Farmhouse_scans_smoothed.laz",
        "scan_1_A.laz",
        "Farmhouse_scan_paths.gpkg",
    }
    assert len(pd.matrices) == 3  # the three clouds
    for p in moved:  # each written anew: no longer the working copy
        assert os.stat(p).st_nlink == 1
    assert os.stat(work / "merged" / "Farmhouse_scans.laz").st_nlink == 2  # the working copy, kept for Undo
    x, y, z = first_point(folder / "Farmhouse_scan_paths.gpkg")
    assert abs(x - (X0 + 3)) < 1e-6 and abs(y - (Y0 - 1)) < 1e-6 and z == 900
    assert first_point(work / "paths.gpkg")[0] == X0  # the working copy unchanged
    assert not adjust.needs_again(str(folder), str(work), "Farmhouse")
    assert "Moves the scan 3.16 ft" in adjust.adjusted(str(work))[0]

    # a rebuild delivers fresh files: the adjustment is needed again, and made again, once
    for rel in ("Farmhouse_scans.laz",):
        (folder / rel).unlink()
        os.link(work / "merged" / rel, folder / rel)
    assert adjust.needs_again(str(folder), str(work), "Farmhouse")
    assert adjust.apply_again(pd, str(folder), str(work), "Farmhouse") == 1
    assert not adjust.needs_again(str(folder), str(work), "Farmhouse")

    # Undo: the files as the engine made them, the record gone
    assert adjust.undo(str(folder), str(work)) == 4
    assert os.stat(folder / "Farmhouse_scans.laz").st_ino == os.stat(work / "merged" / "Farmhouse_scans.laz").st_ino
    assert adjust.adjusted(str(work)) == [] and not (work / adjust.BEFORE).exists()
    with pytest.raises(adjust.AdjustFailed, match="can't be undone"):
        adjust.undo(str(folder), str(work))


def test_two_adjustments_compose_in_order():
    a = adjust.Fit(90.0, 0, 0, {}, 2).matrix  # a quarter turn about the origin
    b = adjust.Fit(0.0, 5, 0, {}, 1).matrix  # then 5 east
    m = adjust.compose([a, b])
    x, y = m[0][0] * 1 + m[0][3], m[1][0] * 1 + m[1][3]  # (1, 0) → (0, 1) → (5, 1)
    assert abs(x - 5) < 1e-9 and abs(y - 1) < 1e-9


def test_a_real_cloud_is_moved_by_pdal(tmp_path):
    from points_core.pdaltools import PdalTools

    pd = PdalTools()
    if not pd.available:
        pytest.skip("PDAL isn't installed here")
    src = tmp_path / "a.laz"
    write_cloud(
        src, np.array([X0, X0 + 10]), np.array([Y0, Y0]), np.array([900.0, 901.0]), np.array([2, 2]), wkt_6590()
    )
    f = adjust.Fit(0.0, 1.5, -2.0, {}, 1)
    adjust._write(pd, src, [{"matrix": f.matrix}])
    las = laspy.read(src)
    assert np.allclose(las.x, [X0 + 1.5, X0 + 11.5], atol=0.01) and np.allclose(las.y, Y0 - 2, atol=0.01)
    assert np.allclose(las.z, [900, 901], atol=0.01) and list(las.classification) == [2, 2]


def _grounds(tmp_path, scan_z, state_z, spec):
    from points_core.grids import Grid

    for role, z in (("scan", scan_z), ("state", state_z)):
        Grid(spec, z).write(tmp_path / f"{role}_ground_mean.tif")
        Grid(spec, np.where(np.isfinite(z), 5.0, np.nan)).write(tmp_path / f"{role}_ground_count.tif")


def test_the_shear_puts_a_scan_three_feet_low_onto_the_airborne_ground(tmp_path):
    """Farmhouse, 261215: the scan's ground about 3 ft off the airborne's, with a gentle warp. The shear surface
    takes it out, measured on ground it wasn't worked out from."""
    from points_core.grids import GridSpec

    spec = GridSpec.covering([(X0, Y0, X0 + 300, Y0 + 300)], 1.0, wkt_6590())
    yy, xx = np.indices(spec.shape)
    state = 900 + 0.02 * xx
    rng = np.random.default_rng(3)
    scan = state - 3.0 - 0.004 * yy + rng.normal(0, 0.15, state.shape)  # 3 ft low, sagging a little to one side
    scan[:, 250:] = np.nan  # the scan doesn't reach the east end
    _grounds(tmp_path, scan, state, spec)
    f = adjust.height_fit(str(tmp_path), str(tmp_path / "fix.tif"), 50.0, 1.0)
    assert f.before < 0.1 and f.after > 0.95 and not f.warnings
    assert 2.9 < f.middle < 4.3 and "Nothing moves sideways" in f.describe()
    from points_core.grids import Grid

    s = Grid.read(tmp_path / "fix.tif").values
    assert np.isfinite(s).all()  # it covers the scan's points beyond its own ground too
    assert abs(s[150, 100] - (3.0 + 0.004 * 150)) < 0.2


def test_the_shear_says_when_it_makes_things_worse(tmp_path):
    from points_core.grids import GridSpec

    spec = GridSpec.covering([(X0, Y0, X0 + 200, Y0 + 200)], 1.0, wkt_6590())
    rng = np.random.default_rng(4)
    state = 900 + rng.normal(0, 0.05, spec.shape)
    scan = state + np.where(rng.random(spec.shape) < 0.5, 0.9, -0.9)  # fine noise, nothing broad to take out
    _grounds(tmp_path, scan, state, spec)
    f = adjust.height_fit(str(tmp_path), str(tmp_path / "fix.tif"), 50.0, 1.0)
    assert f.after <= f.before + 0.02


def test_no_last_run_means_nothing_to_shear_onto(tmp_path):
    with pytest.raises(adjust.AdjustFailed, match="run first"):
        adjust.height_fit(str(tmp_path), str(tmp_path / "fix.tif"), 50.0, 1.0)


def test_a_real_cloud_is_sheared_by_pdal_and_keeps_how_far(tmp_path):
    from points_core.grids import Grid, GridSpec
    from points_core.pdaltools import PdalTools

    pd = PdalTools()
    if not pd.available:
        pytest.skip("PDAL isn't installed here")
    spec = GridSpec.covering([(X0 - 5, Y0 - 5, X0 + 20, Y0 + 5)], 1.0, wkt_6590())
    Grid(spec, np.full(spec.shape, 2.5)).write(tmp_path / "fix.tif")
    src = tmp_path / "a.laz"
    write_cloud(
        src, np.array([X0, X0 + 10]), np.array([Y0, Y0]), np.array([900.0, 920.0]), np.array([2, 6]), wkt_6590()
    )
    adjust._write(
        pd, src, [{"heights": str(tmp_path / "fix.tif")}, {"matrix": adjust.Fit(0.0, 1.0, 0, {}, 1).matrix}]
    )
    las = laspy.read(src)
    assert np.allclose(las.z, [902.5, 922.5], atol=0.01) and np.allclose(las.x, [X0 + 1, X0 + 11], atol=0.01)
    assert np.allclose(las["HeightShift"], 2.5) and list(las.classification) == [2, 6]


def test_a_point_cloud_scan_is_moved_by_its_transform_points_in_a_copy(tmp_path):
    """Fen's Mac, 261218: transform points couldn't be given to a ground scan that is a point cloud file (only to a
    recording). Now the run moves a copy of it by its S/D pairs, once; the original is unchanged."""
    from fakepdal import FakeRunner

    from points_core.report import Report, Stop

    src = tmp_path / "Home Raw.las"
    write_cloud(src, np.array([X0, X0 + 10]), np.array([Y0, Y0]), np.array([900.0, 901.0]), np.array([2, 2]))
    ties = pairs_file(tmp_path / "ties.gpkg", {"S1": (X0, Y0), "D1": (X0 + 3, Y0 - 4)})
    r, rep = FakeRunner(), Report()
    out = adjust.placed_copy(str(src), ties, tmp_path / "w", r, rep)
    assert out.endswith("Home Raw_placed.laz") and out != str(src)
    las = laspy.read(out)
    assert np.allclose(las.x, [X0 + 3, X0 + 13], atol=0.01) and np.allclose(las.y, Y0 - 4, atol=0.01)
    assert np.allclose(laspy.read(src).x, [X0, X0 + 10], atol=0.01)  # the original is unchanged
    assert "Moves the scan 5.00 ft" in rep.text() and "ties.gpkg" in rep.text()
    n = len(r.calls)
    assert adjust.placed_copy(str(src), ties, tmp_path / "w", r, Report()) == out and len(r.calls) == n  # once

    bad = pairs_file(tmp_path / "bad.gpkg", {"S1": (X0, Y0)})
    with pytest.raises(Stop, match="no S and D pairs"):
        adjust.placed_copy(str(src), bad, tmp_path / "w", r, Report())


def test_a_scan_in_its_own_coordinates_gets_its_height_from_the_airborne_ground(tmp_path):
    """Fen 261219 (Woodland): raw scans near 0, 0 with heights from where the walk began. The D points carry no
    height, so placed in plan alone the scan stood 945 ft under the site. One on the site keeps its own."""
    from fakepdal import FakeRunner
    from sites import ground_scan, state_scan

    from points_core.report import Report, Stop

    state = state_scan(tmp_path / "state_copc.laz")
    las = laspy.read(ground_scan(tmp_path / "s.laz"))
    x, y, z, c = (np.asarray(v) for v in (las.x, las.y, las.z, las.classification))
    raw = tmp_path / "Home Raw.laz"
    write_cloud(raw, x - X0 - 150, y - Y0 - 150, z - 900.0, c)
    ties = pairs_file(
        tmp_path / "t.gpkg",
        {"S1": (0, 0), "D1": (X0 + 150, Y0 + 150), "S2": (50, 0), "D2": (X0 + 200, Y0 + 150)},
    )
    r, rep = FakeRunner(), Report()
    out = laspy.read(adjust.placed_copy(str(raw), ties, tmp_path / "w", r, rep, state))
    assert np.allclose(out.x, x, atol=0.02) and abs(np.median(np.asarray(out.z) - z)) < 0.3
    assert "raised +900" in rep.text() and "Heights are left as they are" not in rep.text()
    n, again = len(r.calls), Report()
    adjust.placed_copy(str(raw), ties, tmp_path / "w", r, again, state)
    assert len(r.calls) == n and "raised +900" in again.text()  # made once, said every time

    here = tmp_path / "Here.laz"  # on the site, 10 ft off: its heights are its own (the run checks them)
    write_cloud(here, x, y, z + 10, c)
    small = pairs_file(tmp_path / "t2.gpkg", {"S1": (X0, Y0), "D1": (X0 + 1, Y0)})
    out = laspy.read(adjust.placed_copy(str(here), small, tmp_path / "w", r, Report(), state))
    assert np.allclose(out.z, z + 10, atol=0.02)

    lost = pairs_file(tmp_path / "t3.gpkg", {"S1": (0, 0), "D1": (X0 + 90000, Y0)})
    with pytest.raises(Stop, match="after its transform points moved it"):
        adjust.placed_copy(str(raw), lost, tmp_path / "w", r, Report(), state)


def test_heights_that_do_not_agree_are_not_made_up():
    from points_core.units import crs_units

    rng = np.random.default_rng(1)
    x, y = rng.uniform(0, 200, (2, 60000))
    u = crs_units(__import__("sites").wkt_6590(), "t")
    flat = {"X": x, "Y": y, "Z": np.zeros(60000)}
    steep = {"X": x, "Y": y, "Z": 0.5 * x}  # the scan on the wrong part of a slope
    assert adjust.height_offset(steep, flat, u)["agree"] < adjust.MIN_AGREE
    assert adjust.height_offset(flat, dict(flat, Z=flat["Z"] + 7), u)["up"] == pytest.approx(7)


def test_points_can_be_read_without_extra_dimensions():
    """PDAL itself refuses an empty extra_dims (261219; the stand-in doesn't)."""
    from points_core import pipelines

    assert "extra_dims" not in pipelines.points_las("a.laz", [], "b.las")[-1]
    assert pipelines.points_las("a.laz", [], "b.las", ("H",))[-1]["extra_dims"] == "H=double"
