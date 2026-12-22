"""The shared grid: alignment, GeoTIFF round trip, gap filling, distance, sieve."""

import numpy as np
import pytest
from sites import wkt_6590

from points_core.grids import Grid, GridSpec, distance_to, fill_gaps, sieve, smoothstep


def test_covering_snaps_to_cells_and_covers_everything():
    spec = GridSpec.covering([(10.3, 20.7, 30.1, 25.0), (15.0, 18.2, 40.9, 22.0)], 2.0)
    assert (spec.xmin, spec.ymin) == (10.0, 18.0)
    assert spec.xmax >= 40.9 and spec.ymax >= 25.0
    row, col = spec.index(np.array([10.0, 40.9]), np.array([25.0, 18.2]))
    assert row[0] == 0 and col[0] == 0
    assert row[1] == spec.height - 1 and col[1] == spec.width - 1


def test_geotiff_round_trip_keeps_values_crs_and_empty_cells(tmp_path):
    spec = GridSpec(100.0, 200.0, 1.0, 4, 3, wkt_6590())
    vals = np.arange(12, dtype=float).reshape(3, 4)
    vals[1, 2] = np.nan
    path = Grid(spec, vals).write(tmp_path / "g.tif", "test")
    back = Grid.read(path, expect=spec)
    assert np.array_equal(np.isnan(back.values), np.isnan(vals))
    assert np.allclose(back.values[~np.isnan(vals)], vals[~np.isnan(vals)])


@pytest.mark.parametrize("coded", [True, False])
def test_a_grid_has_a_plain_epsg_code_and_says_its_height_system(tmp_path, coded):
    """Fen's Mac, 261219: Ridge stopped with "CRS NAD83(NSRS2007) / Massachusetts Mainland (ftUS) + NAVD88 height
    (ftUS) has no EPSG code" on the ground DEM: a system with heights in it has no code of its own."""
    import re

    from osgeo import gdal, osr

    srs = osr.SpatialReference()
    srs.SetFromUserInput("EPSG:3586+6360")
    wkt = srs.ExportToWkt(["FORMAT=WKT1_GDAL"])
    if not coded:  # some files name their system without its code
        wkt = re.sub(r',AUTHORITY\["EPSG","\d+"\]', "", wkt)
    path = Grid(GridSpec(790000.0, 2960000.0, 1.0, 4, 3, wkt), np.ones((3, 4))).write(tmp_path / "g.tif", "ground")
    ds = gdal.Open(path)
    out = ds.GetSpatialRef()
    assert not out.IsCompound()
    assert (out.GetAuthorityName(None), out.GetAuthorityCode(None)) == ("EPSG", "3586")
    assert "NAVD88 height (ftUS)" in ds.GetMetadataItem("HEIGHT_SYSTEM")
    assert ds.GetRasterBand(1).GetUnitType() == "US survey foot"


def test_read_says_when_a_grid_does_not_line_up(tmp_path):
    spec = GridSpec(100.0, 200.0, 1.0, 4, 3)
    path = Grid(spec, np.zeros(spec.shape)).write(tmp_path / "g.tif")
    with pytest.raises(ValueError, match="doesn't line up"):
        Grid.read(path, expect=GridSpec(101.0, 200.0, 1.0, 4, 3))


def test_fill_gaps_fills_small_gaps_only():
    spec = GridSpec(0, 0, 1.0, 30, 30)
    vals = np.full(spec.shape, 5.0)
    vals[10:12, 10:12] = np.nan  # small gap
    vals[:, 25:] = np.nan  # wide empty strip
    out = fill_gaps(Grid(spec, vals), max_distance=2.0).values
    assert np.allclose(out[10:12, 10:12], 5.0)
    assert np.isnan(out[:, 29]).all()


def test_distance_is_in_crs_units():
    spec = GridSpec(0, 0, 2.0, 10, 1)
    mask = np.zeros(spec.shape, bool)
    mask[0, 0] = True
    d = distance_to(mask, spec)
    assert d[0, 0] == 0
    assert d[0, 5] == pytest.approx(10.0)


def test_sieve_closes_small_holes_and_keeps_big_ones():
    spec = GridSpec(0, 0, 1.0, 40, 40)
    m = np.ones(spec.shape, bool)
    m[5:7, 5:7] = False  # 4-cell hole
    m[20:35, 20:35] = False  # 225-cell hole
    out = sieve(m, spec, 9)
    assert out[5:7, 5:7].all()
    assert not out[25, 25]


def test_smoothstep_ends():
    assert smoothstep(np.array([-1.0, 0.0, 0.5, 1.0, 2.0])).tolist() == [0.0, 0.0, 0.5, 1.0, 1.0]
