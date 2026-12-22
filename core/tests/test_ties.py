"""Transform points picked in the panel (Fen 261220)."""

import pytest

from points_core import adjust, ties


def test_picks_go_s_first_then_d_and_can_be_taken_back():
    p = ties.Picks()
    names = [p.add(*xy) for xy in ((0, 0), (10, 0), (500, 500))]
    assert names == ["S1", "S2", "D1"] and p.next == "D2" and not p.on_scan
    assert p.undo() == "D1" and p.undo() == "S2" and p.next == "S2" and p.on_scan
    p.add(10, 0)
    p.set_pairs(3)
    assert p.next == "S3"
    p.add(0, 5)
    p.add(500, 500)
    p.set_pairs(2)  # (the D points have begun: no S point is dropped)
    assert p.pairs == 3 and p.next == "D2"
    p.add(500, 510)
    p.add(495, 500)
    assert p.next == "" and p.add(1, 1) == ""
    assert p.apart()[0] == (1, 2, 10.0, 10.0)


def test_the_file_is_the_layer_a_person_would_make_and_fits_the_scan(tmp_path):
    path = ties.file_for(tmp_path / "Lidar Ground Scan_Newbuild", "House/2")
    assert path.parent.name == "Transform Points" and path.name.startswith("Transform Points_House")
    ties.write(path, [(0, 0), (10, 0)], [(1000, 2000), (1000, 2010)], 6590, "House", "house.laz")
    assert ties.file_for(tmp_path / "Lidar Ground Scan_Newbuild", "House/2").name.endswith("_2.gpkg")  # kept
    from osgeo import osr

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(6590)
    f = adjust.fit(str(path), srs.ExportToWkt())
    assert f.angle_deg == pytest.approx(90) and max(f.residuals.values()) < 1e-6
    with pytest.raises(ValueError, match="each S needs its D"):
        ties.write(tmp_path / "x.gpkg", [(0, 0)], [], 6590)
