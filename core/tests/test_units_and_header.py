"""Units from the CRS (horizontal, vertical declared or assumed) and header reading."""

import pytest
from sites import state_scan, wkt_6590

from points_core.lasheader import fingerprint, read_header
from points_core.units import NoCrs, crs_units


def test_vermont_feet_with_no_vertical_is_assumed_feet():
    u = crs_units(wkt_6590())
    assert u.epsg == 6590
    assert u.horizontal.name == "US survey foot"
    assert not u.vertical_declared
    assert u.vertical == u.horizontal
    assert "taken to be US survey feet" in u.describe()
    assert u.to_crs(1200 / 3937) == pytest.approx(1.0)


def test_declared_vertical_units_are_read():
    feet = crs_units(wkt_6590(6360))  # NAVD88 height (ftUS)
    assert feet.vertical_declared and feet.vertical.name == "US survey foot"
    metres = crs_units(wkt_6590(5703))  # NAVD88 height (m)
    assert metres.vertical_declared and metres.vertical.name == "metre"
    assert metres.horizontal.name == "US survey foot"
    assert metres.z_to_crs(1.0) == 1.0


def test_no_crs_says_what_to_do():
    with pytest.raises(NoCrs, match="Set it on its layer in QGIS"):
        crs_units(None, "scan.laz")


def test_header_reads_without_points(tmp_path):
    p = state_scan(tmp_path / "s.laz", size=50)
    h = read_header(p)
    assert h.point_count == 2500
    assert crs_units(h.wkt).epsg == 6590
    assert h.maxs[0] > h.mins[0]
    assert len(fingerprint(p)) == 64


def test_header_refuses_other_files(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("hello")
    with pytest.raises(ValueError, match="not a LAS/LAZ"):
        read_header(p)


def test_class_counts_in_either_form_pdal_writes():
    """Fen's first real run (PDAL from MacPorts): "PDAL didn't report class counts"."""
    from points_core.pdaltools import LAST_UNREAD, class_counts

    old = {
        "stages": {
            "filters.stats": {"statistic": [{"name": "Classification", "counts": ["2.000000/10", "5.000000/3"]}]}
        }
    }
    new = {
        "stages": {"filters.stats": {"statistic": [{"name": "Classification", "values": [2, 5], "counts": [10, 3]}]}}
    }
    assert class_counts(old) == {2: 10, 5: 3} == class_counts(new)
    assert class_counts({"stages": {"filters.stats": {"statistic": [{"name": "Classification", "x": 1}]}}}) == {}
    assert LAST_UNREAD and '"x": 1' in LAST_UNREAD[0]


def test_the_stats_stage_asks_pdal_for_counts():
    """With PDAL 2.10, enumerate alone lists the classes but not how many points each has (Fen's run:
    "0 found to be ground"); count asks for them."""
    from sites import wkt_6590

    from points_core import pipelines as PL
    from points_core.pdaltools import class_counts
    from points_core.units import crs_units

    st = next(
        s for s in PL.clean_and_ground("a", "b", crs_units(wkt_6590()), PL.SCAN_SMRF) if s["type"] == "filters.stats"
    )
    assert st["count"] == "Classification"
    pdal_2_10 = {
        "stages": {
            "filters.stats": {
                "statistic": [
                    {
                        "name": "Classification",
                        "bins": {"1.000000": 461420, "2.000000": 120527},
                        "counts": ["1.000000/461420", "2.000000/120527"],
                    }
                ]
            }
        }
    }
    assert class_counts(pdal_2_10) == {1: 461420, 2: 120527}


def test_the_stand_in_merge_keeps_each_scan_where_it_is(tmp_path):
    """2026-12-07: merging two scans stored from different offsets moved the second scan 396 ft (the test
    stand-in for PDAL copied the stored whole numbers across). Points keep their real coordinates."""
    import laspy
    import numpy as np
    from fakepdal import FakeRunner

    paths = []
    for i, (off, xs) in enumerate(
        (((1000.0, 2000.0, -16.0), [1001.5, 1002.25]), ((980.0, 2395.6, -5.1), [981.0, 990.5]))
    ):
        h = laspy.LasHeader(point_format=6, version="1.4")
        h.offsets, h.scales = list(off), [0.001] * 3
        h.add_extra_dim(laspy.ExtraBytesParams(name="HeightAboveGround", type=np.float64))
        las = laspy.LasData(h)
        las.x, las.y, las.z = np.array(xs), np.array([2001.0 + 400 * i] * 2), np.array([10.0 + i] * 2)
        las.HeightAboveGround = np.array([0.0, 3.0 + i])
        las.classification = np.array([2, 1], np.uint8)
        p = tmp_path / f"s{i}.las"
        las.write(p)
        paths.append(str(p))
    FakeRunner().merge(paths, str(tmp_path / "m.las"))
    m = laspy.read(tmp_path / "m.las")
    np.testing.assert_allclose(np.asarray(m.x), [1001.5, 1002.25, 981.0, 990.5], atol=1e-6)
    np.testing.assert_allclose(np.asarray(m.y), [2001.0, 2001.0, 2401.0, 2401.0], atol=1e-6)
    np.testing.assert_allclose(np.asarray(m.z), [10.0, 10.0, 11.0, 11.0], atol=1e-6)
    assert list(m.classification) == [2, 1, 2, 1]
    np.testing.assert_allclose(np.asarray(m.HeightAboveGround), [0.0, 3.0, 0.0, 4.0])


def test_a_combined_system_with_a_code_of_its_own_gives_the_maps_code():
    """Ridge, 261220: it compares the first code in run_info.crs with the project's, which is the map projection's."""
    from osgeo import osr

    from points_core.units import crs_units

    for system, code in (("EPSG:7415", 28992), ("EPSG:3586+6360", 3586)):  # 7415: a projection with heights, one code
        srs = osr.SpatialReference()
        srs.SetFromUserInput(system)
        assert srs.IsCompound() and crs_units(srs.ExportToWkt()).epsg == code


def test_a_copc_files_times_are_read_from_its_info_record(tmp_path):
    """Fen 261222: the clouds coloured by time of walk; the first and last time come from its header."""
    import struct

    from points_core.lasheader import copc_times

    info = struct.pack("<3d2d2Q2d", 1, 2, 3, 50, 0.5, 1000, 320, 0.25, 386.5)
    head = (b"LASF" + bytes(373) + b"copc" + bytes(48)) + info + bytes(200)
    f = tmp_path / "walk.copc.laz"
    f.write_bytes(head)
    assert copc_times(f) == (0.25, 386.5)
    f.write_bytes(b"LASF" + bytes(700))  # a plain file
    assert copc_times(f) is None
    assert copc_times(tmp_path / "gone.laz") is None
