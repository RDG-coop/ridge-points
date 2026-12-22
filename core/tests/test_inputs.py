"""Inputs of every kind made ready (points_core.inputs), each test a form a file really came in (261219: the same
piece of a USGS tile was saved 30 ways; before, 5 were refused, 6 ended the program, and 4 gave wrong results)."""

import struct

import laspy
import numpy as np
import pyproj
import pytest
from fakepdal import FakeRunner
from osgeo import ogr, osr
from sites import X0, Y0, ground_scan, state_scan, wkt_6590, write_cloud

from points_core import adjust, checks, convert, heights
from points_core.inputs import beam_heights, prepare
from points_core.lasheader import read_header
from points_core.report import Report, Stop
from points_core.units import crs_units, degrees_outside, stretched

FT = 3937 / 1200


def wkt(epsg, vertical=None):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    if vertical is None:
        return s.ExportToWkt()
    v, c = osr.SpatialReference(), osr.SpatialReference()
    v.ImportFromEPSG(vertical)
    c.SetCompoundCS("both", s, v)
    return c.ExportToWkt()


def old_las(path, epsg, vertical=None):
    """A LAS 1.2 file: its coordinate system in GeoTIFF keys, as older state tiles have it."""
    h = laspy.LasHeader(point_format=1, version="1.2")
    h.offsets, h.scales = [X0, Y0, 0], [0.01, 0.01, 0.01]
    keys = [1, 1, 0, 3 if vertical else 2, 1024, 0, 1, 1, 3072, 0, 1, epsg] + (
        [4096, 0, 1, vertical] if vertical else []
    )
    h.vlrs.append(laspy.VLR("LASF_Projection", 34735, "", struct.pack(f"<{len(keys)}H", *keys)))
    las = laspy.LasData(h)
    las.x, las.y, las.z = (np.array(v) for v in ([X0, X0 + 10], [Y0, Y0 + 10], [900.0, 905.0]))
    las.write(str(path))
    return str(path)


def test_a_coordinate_system_in_geotiff_keys_is_read(tmp_path):
    u = crs_units(read_header(old_las(tmp_path / "a.las", 6590)).wkt)
    assert (u.epsg, u.horizontal.name, u.vertical_declared) == (6590, "US survey foot", False)
    u = crs_units(read_header(old_las(tmp_path / "b.las", 6590, 5703)).wkt)
    assert (u.epsg, u.vertical.name, u.vertical_declared) == (6590, "metre", True)


def test_a_coordinate_system_at_the_end_of_the_file_is_read(tmp_path):
    """USGS's Massachusetts tiles: the WKT in an extended record after the points."""
    las = laspy.read(state_scan(tmp_path / "s.laz", size=30))
    las.header.vlrs = laspy.vlrs.vlrlist.VLRList([v for v in las.header.vlrs if v.record_id != 2112])
    las.evlrs = laspy.vlrs.vlrlist.VLRList(
        [laspy.VLR("other", 9, "", b"x" * 99), laspy.VLR("LASF_Projection", 2112, "", wkt_6590().encode() + b"\0")]
    )
    las.write(str(tmp_path / "end.laz"))
    assert crs_units(read_header(tmp_path / "end.laz").wkt).epsg == 6590


def beams(z_factor=1.0, cone=False, n=4000):
    """Pulses of three returns each along slanted beams."""
    rng = np.random.default_rng(3)
    angle = rng.uniform(-28, 28, n)
    lean = np.radians(np.full(n, 20.0) if cone else angle)
    way = rng.uniform(0, 2 * np.pi, n) if cone else np.zeros(n)
    x, y, top = rng.uniform(0, 500, n), rng.uniform(0, 500, n), rng.uniform(40, 80, n)
    parts = []
    for k, part in enumerate((1.0, 0.5, 0.0), start=1):
        h = top * part
        run = (top - h) * np.tan(lean)
        parts.append((x + run * np.cos(way), y + run * np.sin(way), h * z_factor, np.full(n, k)))
    X, Y, Z, R = (np.concatenate([p[i] for p in parts]) for i in range(4))
    rest = {
        "GpsTime": np.tile(np.arange(1, n + 1), 3),
        "PointSourceId": np.ones(3 * n),
        "ScanAngle": np.tile(angle, 3),
    }
    if cone:
        rest["ScanAngle"] = np.tile(rng.uniform(-4, 4, n), 3)
    return {"X": X, "Y": Y, "Z": Z, "ReturnNumber": R, **{k: v.astype(float) for k, v in rest.items()}}


def test_the_laser_beams_show_the_heights_unit():
    assert heights.beam_factor(beams()) == 1.0
    assert heights.beam_factor(beams(1 / FT)) == pytest.approx(FT)
    assert heights.beam_factor(beams(FT)) == pytest.approx(1 / FT)
    assert heights.beam_factor(beams(cone=True)) == 1.0  # (Woodland's scanner sweeps a cone)
    assert heights.beam_factor(beams(1 / FT, cone=True)) == pytest.approx(FT)
    one = {k: v[:4000] for k, v in beams().items()}  # single returns say nothing
    assert heights.beam_factor(one) is None
    assert heights.beam_factor({k: np.zeros(0) for k in one}) is None


def test_heights_in_metres_that_the_file_does_not_mention_are_converted(tmp_path):
    class Runner(FakeRunner):
        def pulses(self, src):
            self.calls.append(("pulses", src))
            return beams(1 / FT)

    air, r = state_scan(tmp_path / "a.laz", size=30), Runner()
    u = crs_units(read_header(air).wkt)
    assert beam_heights(air, u, tmp_path / "w", r) == "metre"
    beam_heights(air, u, tmp_path / "w", r)
    assert len(r.calls) == 1  # looked at once
    need, why, in_srs = convert.needs_converting(air, 6590, heights="metre")
    assert need and "really in metres" in why and in_srs == "EPSG:6590+5703"
    with pytest.raises(Stop, match="choose the target coordinate system"):
        prepare({"states": [air], "out": str(tmp_path / "o")}, r, Report())


def test_a_move_to_another_zone_gets_a_new_offset():
    """PDAL ended the program: "Unable to convert scaled value (-4614401185) to int32"."""
    w = convert.pipeline("a.laz", "b.copc.laz", "EPSG:6590+6360", None, (0.001, 0.001, 0.001))[-1]
    assert [w[f"offset_{a}"] for a in "xyz"] == ["auto"] * 3 and "scale_x" not in w
    w = convert.pipeline("a.laz", "b.copc.laz", "EPSG:6590+6360", None, (1e-7, 1e-7, 0.01))[-1]  # from degrees
    assert w["scale_x"] == w["scale_y"] == 0.001 and "scale_z" not in w


def test_systems_nothing_can_be_measured_in_are_refused(tmp_path):
    assert stretched(wkt(3857)) and not stretched(wkt(6590))
    with pytest.raises(ValueError, match="web map"):
        convert.target_srs(3857)
    air = write_cloud(
        tmp_path / "d.laz",
        np.array([-73.1, -73.0]),
        np.array([42.8, 42.9]),
        np.array([1.0, 2]),
        np.array([2, 2]),
        wkt(6318, 5703),
    )
    u = crs_units(read_header(air).wkt)
    assert u.degrees and "degrees" in u.describe()
    from points_core.ground import GroundJob

    with pytest.raises(Stop, match="in degrees"):
        GroundJob(air, out_dir=tmp_path, runner=FakeRunner()).run()
    assert crs_units(wkt(6319)).ellipsoidal and not u.ellipsoidal


def test_a_wrong_coordinate_system_is_said(tmp_path):
    """Metres (Vermont's) in a file that says feet."""
    x, y = np.array([486880.0, 487080]), np.array([40840.0, 41040])
    bad = write_cloud(tmp_path / "bad.laz", x, y, np.array([290.0, 300]), np.array([2, 2]), wkt_6590())
    good = write_cloud(tmp_path / "good.laz", x, y, np.array([290.0, 300]), np.array([2, 2]), wkt(6589))
    assert degrees_outside(read_header(good), crs_units(wkt(6589))) == 0
    assert degrees_outside(read_header(bad), crs_units(wkt_6590())) > 3
    with pytest.raises(Stop, match="wrong coordinate system"):
        prepare({"states": [bad], "epsg": 6590, "out": str(tmp_path / "o")}, FakeRunner(), Report())


def test_ground_scans_alone_are_made_ready_and_no_scans_is_said(tmp_path):
    scan = ground_scan(tmp_path / "s.laz")
    r = FakeRunner()
    got = prepare(
        {"states": [], "state": "", "ground": [scan], "epsg": 6590, "out": str(tmp_path / "o")}, r, Report()
    )
    assert got.airborne == "" and got.ground == [scan] and not r.calls  # nothing to check its heights against
    with pytest.raises(Stop, match="There are no scans"):
        prepare({"states": [], "state": "", "ground": []}, r, Report())


def _scan(tmp_path, name, change, crs=None):
    """The test site's ground scan, its (x, y, z) changed."""
    las = laspy.read(ground_scan(tmp_path / "s.laz"))
    x, y, z = (np.asarray(v) for v in (las.x, las.y, las.z))
    return write_cloud(tmp_path / name, *change(x, y, z), np.asarray(las.classification), crs), x, y, z


def test_a_ground_scan_with_heights_in_metres_or_from_gps_is_stood_on_the_site(tmp_path):
    air, r = state_scan(tmp_path / "state_copc.laz"), FakeRunner()
    for name, change, says in (
        ("m.laz", lambda x, y, z: (x, y, z / FT), "heights were in metres"),
        ("gps.laz", lambda x, y, z: (x, y, z - 92.5), "heights are in another system"),
    ):
        scan, _x, _y, z = _scan(tmp_path, name, change)
        rep = Report()
        out = adjust.settled_heights(scan, air, tmp_path / "w", r, rep)
        assert out != scan and says in rep.text()
        assert abs(np.median(np.asarray(laspy.read(out).z) - z)) < 0.4
        n, again = len(r.calls), Report()
        assert adjust.settled_heights(scan, air, tmp_path / "w", r, again) == out and len(r.calls) == n
        assert says in again.text()  # made once, said every time
    here, *_ = _scan(tmp_path, "ok.laz", lambda x, y, z: (x, y, z + 4))  # a few feet off: left, and judged by the run
    assert adjust.settled_heights(here, air, tmp_path / "w", r, Report()) == here


def test_a_scanners_own_metres_with_no_coordinate_system_is_placed_by_its_points(tmp_path):
    """RayStudio's export: metres from 0, 0, turned, no coordinate system. It used to be refused, or placed at a third
    of its size with only a warning."""

    class Runner(FakeRunner):
        def reproject(self, src, dst, out_srs, in_srs=None):
            assert in_srs == "EPSG:6590+6360"
            las = laspy.read(src)
            las.header.add_crs(pyproj.CRS.from_user_input("EPSG:6590"))
            las.write(dst)

    a, cx, cy = np.radians(33), X0 + 150, Y0 + 150

    def local(x, y):
        return ((x - cx) * np.cos(a) + (y - cy) * np.sin(a)) / FT, ((y - cy) * np.cos(a) - (x - cx) * np.sin(a)) / FT

    air = state_scan(tmp_path / "state_copc.laz")
    scan, x, y, z = _scan(tmp_path, "raw.laz", lambda x, y, z: (*local(x, y), (z - 900) / FT), False)
    ties, sr = str(tmp_path / "t.gpkg"), osr.SpatialReference()
    sr.ImportFromEPSG(6590)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(ties)
    lyr = ds.CreateLayer("t", sr, ogr.wkbPoint)
    lyr.CreateField(ogr.FieldDefn("Type", ogr.OFTString))
    for n, (u, v) in enumerate(((cx - 40, cy - 30), (cx + 45, cy), (cx, cy + 50)), start=1):
        for t, (px, py) in ((f"D{n}", (u, v)), (f"S{n}", local(u, v))):
            f, g = ogr.Feature(lyr.GetLayerDefn()), ogr.Geometry(ogr.wkbPoint)
            f["Type"] = t
            g.AddPoint_2D(float(px), float(py))
            f.SetGeometry(g)
            lyr.CreateFeature(f)
    ds = None
    base = {"states": [air], "ground": [scan], "epsg": 6590, "out": str(tmp_path / "o")}
    rep = Report()
    got = prepare({**base, "ties": {scan: ties}}, Runner(), rep)
    las = laspy.read(got.ground[0])
    assert np.abs(np.asarray(las.x) - x).max() < 0.1 and np.abs(np.asarray(las.y) - y).max() < 0.1
    assert abs(np.median(np.asarray(las.z) - z)) < 0.4
    assert "was still in metres" in rep.text() and "place it" not in " ".join(rep.warnings)
    assert checks.own_coordinates(read_header(scan))
    with pytest.raises(Stop, match="give it Transform points"):
        prepare(base, Runner(), Report())


def test_tiles_with_heights_in_different_units_are_not_taken_together(tmp_path):
    from points_core.site import airborne_as_one

    a = state_scan(tmp_path / "a.laz", size=30, wkt=wkt_6590(6360))
    b = state_scan(tmp_path / "b.laz", size=30, wkt=wkt_6590(5703))
    with pytest.raises(Stop, match="heights are in different units"):
        airborne_as_one([a, b], tmp_path, "s", FakeRunner(), Report())


def test_points_where_no_ground_is_known_have_no_height(tmp_path):
    """A 10-acre run had 1,612 points 10,000 ft up, and ground scans alone had trees of them (261219): PDAL mixes a
    raster's empty cells in as -9999. With PDAL itself where it is installed (the stand-in never did this)."""
    from points_core import pipelines
    from points_core.grids import Grid, GridSpec
    from points_core.pdaltools import PdalTools
    from points_core.runner import PdalRunner

    spec = GridSpec.covering([(X0, Y0, X0 + 19.5, Y0 + 19.5)], 1.0, wkt_6590())
    z = np.full(spec.shape, 900.0)
    z[:, spec.width // 2 :] = np.nan
    tif = str(tmp_path / "g.tif")
    Grid(spec, z).write(tif)
    ready = Grid.read(pipelines.ground_for_heights(tif, str(tmp_path / "r.tif"))).values
    half = spec.width // 2
    assert np.allclose(ready[:, : half + 2], 900) and (ready[:, half + 2 :] < -1e6).all()
    if not PdalTools().available:
        pytest.skip("PDAL isn't installed here")
    rng = np.random.default_rng(1)
    x, y = spec.xmin + rng.uniform(0.2, spec.width - 0.2, 4000), spec.ymax - rng.uniform(0.2, spec.height - 0.2, 4000)
    src = write_cloud(tmp_path / "p.laz", x, y, np.full(4000, 930.0), np.ones(4000))
    dst = str(tmp_path / "h.laz")
    PdalRunner().hag(src, dst, tif)
    las = laspy.read(dst)
    h, known = np.asarray(las["HeightAboveGround"]), np.asarray(las.x) < spec.xmin + half
    assert np.allclose(h[known], 30, atol=0.02)
    assert h.max() < 30.1 and (h[np.asarray(las.x) > spec.xmin + half + 4] == 0).all()
