"""The ground photo (Fen 261223: "a geolocated photo of the ground, similar to an ortho image from satellite"): the
ground it is laid on, the adjustments taken back, the GeoTIFF, and what is said when it can't be made."""

import json
import sys

import numpy as np
import pytest
from sites import wkt_6590

from points_core import groundphoto as G
from points_core.grids import Grid, GridSpec

X0, Y0 = 1000.0, 2000.0


def ground(path, n=40, height=12.0):
    values = np.full((n, n), height)
    values[:5, :5] = np.nan  # not seen by the scan
    Grid(GridSpec(X0, Y0, 1.0, n, n, wkt_6590()), values).write(path)
    return path


def house(path):
    from osgeo import ogr, osr

    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    srs = osr.SpatialReference()
    srs.ImportFromWkt(wkt_6590())
    lyr = ds.CreateLayer("buildings", srs, ogr.wkbPolygon)
    f = ogr.Feature(lyr.GetLayerDefn())
    x, y = X0 + 10, Y0 + 10
    ring = ", ".join(f"{a} {b}" for a, b in ((x, y), (x + 10, y), (x + 10, y + 10), (x, y + 10), (x, y)))
    f.SetGeometry(ogr.CreateGeometryFromWkt(f"POLYGON(({ring}))"))
    lyr.CreateFeature(f)
    ds = None
    return path


def test_the_photos_are_laid_where_the_scans_were_before_they_were_adjusted(tmp_path):
    lift = Grid(GridSpec(X0 - 500, Y0 - 500, 10.0, 100, 100, wkt_6590()), np.full((100, 100), 0.5))
    lift.write(tmp_path / "up.tif")
    a = np.radians(3.0)
    turn = [[np.cos(a), -np.sin(a), 0, 5.0], [np.sin(a), np.cos(a), 0, -2.0], [0, 0, 1, 0.25], [0, 0, 0, 1]]
    x, y, z = np.array([1010.0, 1050.0]), np.array([2020.0, 2050.0]), np.array([10.0, 11.0])
    m = np.array(turn)
    moved = [m[i, 0] * x + m[i, 1] * y + m[i, 2] * z + m[i, 3] for i in range(3)]
    moved[2] = moved[2] + 0.5  # turned and moved, then sheared
    back = G.before_adjusting(*moved, [{"matrix": turn}, {"heights": str(tmp_path / "up.tif")}])
    np.testing.assert_allclose(back, [x, y, z], atol=1e-3)


def test_the_plan_leaves_out_buildings_and_ground_no_scan_saw(tmp_path):
    tif, gp = ground(tmp_path / "g.tif"), house(tmp_path / "b.gpkg")
    grid = G.plan(tif, gp, tmp_path, tmp_path / "photo" / "plan.npz")
    p = np.load(tmp_path / "photo" / "plan.npz")
    assert not p["use"][:5, :5].any()
    assert not p["use"][24, 15]  # the middle of the building
    assert p["use"][19, 15] and p["use"][5, 30]  # its eaves' edge, and open ground
    assert np.isfinite(p["z"]).all() and grid["per"] == int(p["per_cell"]) == 24  # (half an inch, in feet)
    assert p["x"][0, 0] == X0 + 0.5 and p["y"][0, 0] == Y0 + 39.5


def test_the_geotiff_is_in_place_and_empty_where_there_is_no_photo(tmp_path):
    from osgeo import gdal

    spec, per = GridSpec(X0, Y0, 1.0, 40, 40, wkt_6590()), 24
    a = np.zeros((10 * per, 10 * per, 4), np.uint8)
    a[..., :3], a[..., 3] = (200, 60, 30), 255
    a[: 2 * per, :, 3] = 0
    np.save(tmp_path / "tile_10_20.npy", a)  # from 10 cells down, 20 across
    dst = G.geotiff(tmp_path, {"spec": spec, "per": per}, tmp_path / "New_ground_photo.tif")
    ds = gdal.Open(str(dst))
    t = ds.GetGeoTransform()
    assert (t[0], t[3]) == (X0 + 20, Y0 + 30) and t[1] == pytest.approx(1 / 24) and "6590" in ds.GetProjection()
    assert ds.GetRasterBand(1).GetMaskFlags() == gdal.GMF_PER_DATASET
    mask = ds.GetRasterBand(1).GetMaskBand().ReadAsArray()
    assert not mask[: 2 * per].any() and mask[2 * per :].all()
    assert np.abs(ds.ReadAsArray()[:, 5 * per, 5 * per].astype(int) - (200, 60, 30)).max() <= 4
    assert not list(tmp_path.glob("*.part*"))


def test_a_ground_photo_made_before_the_scans_moved_is_told(tmp_path):
    (tmp_path / "merged").mkdir()
    (tmp_path / "merged" / "DONE.json").write_text('{"merge": 1}')
    np.save(tmp_path / "tile_0_0.npy", np.full((24, 24, 4), 255, np.uint8))
    grid = {"spec": GridSpec(X0, Y0, 1.0, 40, 40, wkt_6590()), "per": 24}
    dst = G.geotiff(tmp_path, grid, tmp_path / "p.tif", G.made_from(tmp_path))
    assert not G.out_of_date(dst, tmp_path)
    (tmp_path / "adjust.json").write_text(json.dumps({"adjustments": [{"matrix": np.eye(4).tolist()}]}))
    assert G.out_of_date(dst, tmp_path)
    (tmp_path / "adjust.json").write_text(json.dumps({"adjustments": []}))  # undone
    assert not G.out_of_date(dst, tmp_path)
    assert not G.out_of_date(dst, tmp_path / "cleared")  # nothing to tell it by


def engine_that(tmp_path, monkeypatch, body):
    """A stand-in for the scan engine: a program with this body, given the plan and the folder to write in."""
    pkg = tmp_path / "src" / "points_engine" / "scan"
    pkg.mkdir(parents=True)
    (pkg.parent / "__init__.py").write_text("")
    (pkg / "__init__.py").write_text("")
    (pkg / "ground_photo.py").write_text("import sys, json, time, pathlib\nout = pathlib.Path(sys.argv[6])\n" + body)
    import os

    monkeypatch.setattr(G.engine, "python", lambda: sys.executable)
    monkeypatch.setattr(G.engine, "source", lambda: str(tmp_path / "src"))
    monkeypatch.setattr(G.engine, "run_env", lambda: {**os.environ, "PYTHONPATH": str(tmp_path / "src")})
    work = tmp_path / "work"
    (work / "House" / "ingest" / "images").mkdir(parents=True)
    (work / "House" / "ingest" / "DONE.json").write_text("{}")
    return work


GOOD = """
import numpy as np
print("PROGRESS 40 Drawing the ground: piece 1 of 1", flush=True)
np.save(out / "tile_0_0.npy", np.full((240, 240, 4), 255, np.uint8))
(out / "DONE.json").write_text(json.dumps({"ground_m2": 404.7, "pixel_m": 0.0127, "without_photos": []}))
"""


def test_it_is_made_beside_the_final_scan_and_leaves_nothing_behind(tmp_path, monkeypatch):
    work = engine_that(tmp_path, monkeypatch, GOOD)
    (work / "House" / "ingest" / "PHOTOS_TAKEN_OUT").write_text("")  # cleared after the run: taken out for this only
    said = []
    made = G.make(work, tmp_path, "New", ground(tmp_path / "g.tif"), None, lambda p, t: said.append((p, t)))
    assert made["path"] == str(tmp_path / "New_ground_photo.tif") and made["acres"] == 0.1 and made["pixel_in"] == 0.5
    assert (40.0, "Drawing the ground: piece 1 of 1") in said
    assert not (work / "ground_photo").exists() and not (work / "House" / "ingest" / "images").exists()


def test_a_run_makes_it_again_only_when_something_it_is_made_from_changed(tmp_path, monkeypatch):
    work = engine_that(tmp_path, monkeypatch, GOOD)
    (work / "merged").mkdir()
    (work / "merged" / "DONE.json").write_text("{}")
    tif = ground(tmp_path / "g.tif")
    assert "kept" not in G.make(work, tmp_path, "New", tif, None, again=False)
    assert G.make(work, tmp_path, "New", tif, None, again=False).get("kept")
    assert "kept" not in G.make(work, tmp_path, "New", tif, None)  # (the button: always)
    ground(tif, height=12.5)
    assert "kept" not in G.make(work, tmp_path, "New", tif, None, again=False)
    (work / "merged" / "DONE.json").write_text('{"again": 1}')
    assert "kept" not in G.make(work, tmp_path, "New", tif, None, again=False)
    assert not (work / "ground_photo").exists()


def test_photos_a_person_kept_stay(tmp_path, monkeypatch):
    work = engine_that(tmp_path, monkeypatch, GOOD)
    G.make(work, tmp_path, "New", ground(tmp_path / "g.tif"), None)
    assert (work / "House" / "ingest" / "images").is_dir()


def test_what_the_engine_couldnt_do_is_said_and_the_last_photo_stays(tmp_path, monkeypatch):
    work = engine_that(tmp_path, monkeypatch, 'raise SystemExit("None of the merged scans has photos")\n')
    was = tmp_path / "New_ground_photo.tif"
    was.write_text("the last one")
    with pytest.raises(G.PhotoFailed, match="None of the merged scans has photos"):
        G.make(work, tmp_path, "New", ground(tmp_path / "g.tif"), None)
    assert was.read_text() == "the last one" and not (work / "ground_photo").exists()
    with pytest.raises(G.PhotoFailed, match="Run first"):
        G.make(work, tmp_path, "New", tmp_path / "none.tif", None)


def test_stopping_it_ends_the_engine(tmp_path, monkeypatch):
    work = engine_that(tmp_path, monkeypatch, 'print("PROGRESS 5 Going", flush=True)\ntime.sleep(60)\n')
    with pytest.raises(G.PhotoFailed, match="Stopped"):
        G.make(work, tmp_path, "New", ground(tmp_path / "g.tif"), None, cancelled=lambda: True)
    assert not (work / "ground_photo").exists()
