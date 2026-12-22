"""Buildings found from the ground-based scan's walls (Fen 261213: Newbuild's new house, not in the airborne scan,
came out as trees), upright structures that are never trees, and buildings the person draws."""

import laspy
import numpy as np
from fakepdal import FakeRunner
from osgeo import ogr, osr
from sites import X0, Y0, ground_scan, state_scan, terrain, write_cloud

NEW_HOUSE = (95.0, 175.0, 125.0, 195.0)  # x0, y0, x1, y1 (offsets from X0, Y0): 30 × 20 ft, walls 10 ft
FENCE = ((170.0, 90.0), (200.0, 90.0))  # 30 ft long, 8.5 ft high, thin


def _sheet(rng, a, b, top, step=0.15):
    """Points on an upright sheet from a to b (offsets), from the ground to top ft."""
    a, b = np.asarray(a) + (X0, Y0), np.asarray(b) + (X0, Y0)
    L = np.linalg.norm(b - a)
    t, h = np.meshgrid(np.arange(0, L, step), np.arange(0.2, top, step))
    t, h = t.ravel(), h.ravel()
    d = (b - a) / L
    x = a[0] + d[0] * t + rng.normal(0, 0.03, t.size)
    y = a[1] + d[1] * t + rng.normal(0, 0.03, t.size)
    return x, y, terrain(x, y) + h


def scan_with_new_house(path, fence=True):
    """The ground-based scan, plus a house the airborne scan doesn't have (walls only: its roof is out of
    sight from the ground, and inside it the scan sees no ground), plus a fence."""
    tmp = str(path) + ".base.laz"
    ground_scan(tmp)
    las = laspy.read(tmp)
    x, y, z = np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)
    c = np.asarray(las.classification)
    x0, y0, x1, y1 = NEW_HOUSE
    out = ~((x > X0 + x0) & (x < X0 + x1) & (y > Y0 + y0) & (y < Y0 + y1))
    parts = [(x[out], y[out], z[out], c[out])]
    rng = np.random.default_rng(5)
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    for k in range(4):
        wx, wy, wz = _sheet(rng, corners[k], corners[(k + 1) % 4], 10.0)
        parts.append((wx, wy, wz, np.ones(wx.size)))
    if fence:
        fx, fy, fz = _sheet(rng, *FENCE, 8.5)
        parts.append((fx, fy, fz, np.ones(fx.size)))
    x, y, z, c = (np.concatenate([p[i] for p in parts]) for i in range(4))
    return write_cloud(path, x, y, z, c)


def run(tmp_path, **kw):
    from points_core.site import SiteJob

    state, scan = state_scan(tmp_path / "state.laz"), scan_with_new_house(tmp_path / "scan.laz")
    job = SiteJob(state, scan, runner=FakeRunner(), shells=False, **kw)
    job.run()
    return job


def _buildings(job):
    ds = ogr.Open(job.outputs["gpkg"])
    lyr = ds.GetLayerByName("buildings")
    out = []
    for f in lyr:
        g = f.GetGeometryRef()
        out.append(
            {
                k: f.GetField(k)
                for k in ("building_id", "footprint_from", "roof_from", "area", "eave_z", "ground_z", "roof_z")
            }
            | {"env": g.GetEnvelope()}
        )
    return out


def test_a_house_newer_than_the_airborne_scan_is_found_from_its_walls(tmp_path):
    job = run(tmp_path)
    blds = _buildings(job)
    new = [b for b in blds if b["footprint_from"] == "scan_walls"]
    assert len(new) == 1, blds
    b = new[0]
    x0, y0, x1, y1 = NEW_HOUSE
    e = b["env"]
    assert abs(e[0] - (X0 + x0)) < 1.5 and abs(e[1] - (X0 + x1)) < 1.5  # its outline is the walls'
    assert abs(e[2] - (Y0 + y0)) < 1.5 and abs(e[3] - (Y0 + y1)) < 1.5
    assert 520 < b["area"] < 700  # 30 × 20 ft = 600 sq ft
    assert b["roof_from"] == "not seen" and abs(b["eave_z"] - b["ground_z"] - 10) < 1.0  # the walls' top
    assert b["roof_z"] == b["eave_z"]  # no roof made up
    assert any(o["footprint_from"] != "scan_walls" and o["roof_from"] == "airborne" for o in blds)  # the old house
    text = job.report.text()
    assert "from the ground-based scan's walls" in text and "wasn't seen from the ground" in text

    # its points are building, with its ID, and no tree's
    las = laspy.read(job.outputs["scan1_cloud"] if "scan1_cloud" in job.outputs else job.outputs["scan_cloud"])
    x, y, h = np.asarray(las.x), np.asarray(las.y), np.asarray(las.HeightAboveGround)
    on = (x > X0 + x0 - 0.3) & (x < X0 + x1 + 0.3) & (y > Y0 + y0 - 0.3) & (y < Y0 + y1 + 0.3) & (h > 1)
    cls = np.asarray(las.classification)[on]
    assert (cls == 6).mean() > 0.95
    assert (np.asarray(las.TreeID)[on] == 0).all()
    assert (np.asarray(las.BuildingID)[on] == b["building_id"]).mean() > 0.95


def test_a_fence_is_never_a_tree(tmp_path):
    job = run(tmp_path)
    las = laspy.read(job.outputs["scan1_cloud"] if "scan1_cloud" in job.outputs else job.outputs["scan_cloud"])
    x, y, h = np.asarray(las.x), np.asarray(las.y), np.asarray(las.HeightAboveGround)
    (ax, ay), (bx, by) = FENCE
    on = (x > X0 + ax + 1) & (x < X0 + bx - 1) & (np.abs(y - (Y0 + ay)) < 0.3) & (h > 1)
    assert on.sum() > 1000
    cls = np.asarray(las.classification)[on]
    assert (cls == 1).mean() > 0.95  # unclassified: an upright structure, not vegetation
    assert (np.asarray(las.TreeID)[on] == 0).all()
    assert "upright structure" in job.report.text()
    assert not any(b["footprint_from"] == "scan_walls" and b["env"][2] < Y0 + 100 for b in _buildings(job))


def test_trees_are_not_buildings(tmp_path):
    # the made-up site's trees (crowns, a trunk, an understory tree) give no walls
    from points_core.site import SiteJob

    state, scan = state_scan(tmp_path / "state.laz"), ground_scan(tmp_path / "scan.laz")
    job = SiteJob(state, scan, runner=FakeRunner(), shells=False)
    job.run()
    assert not any(b["footprint_from"] == "scan_walls" for b in _buildings(job))
    assert "upright structure" not in job.report.text()


def test_a_drawn_building_wins(tmp_path):
    """Fen 261213: "the fallback I control" — a polygon drawn over what was found replaces it."""
    x0, y0, x1, y1 = NEW_HOUSE
    path = tmp_path / "drawn.gpkg"
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(6590)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    lyr = ds.CreateLayer("drawn", srs, ogr.wkbPolygon)
    f = ogr.Feature(lyr.GetLayerDefn())
    a, b, c_, d = X0 + x0 - 2, Y0 + y0 - 2, X0 + x1 + 2, Y0 + y1 + 2
    f.SetGeometry(ogr.CreateGeometryFromWkt(f"POLYGON (({a} {b}, {c_} {b}, {c_} {d}, {a} {d}, {a} {b}))"))
    lyr.CreateFeature(f)
    ds = None
    job = run(tmp_path, drawn_buildings=str(path))
    blds = _buildings(job)
    assert not any(b_["footprint_from"] == "scan_walls" for b_ in blds)  # replaced
    drawn = [b_ for b_ in blds if b_["footprint_from"] == "drawn"]
    assert len(drawn) == 1 and abs(drawn[0]["area"] - 34 * 24) < 1
    assert "Drawn buildings replace 1 found one" in job.report.text()


def test_short_straight_runs_in_woods_are_not_a_building(tmp_path):
    """Woodland, 261213: in shrubby woods the wall search found corners of short runs (the longest 11.5 ft) and
    called them buildings. A building has at least one wall 14 ft long."""
    from points_core.site import SiteJob

    tmp = str(tmp_path / "base.laz")
    ground_scan(tmp)
    las = laspy.read(tmp)
    parts = [(np.asarray(las.x), np.asarray(las.y), np.asarray(las.z), np.asarray(las.classification))]
    rng = np.random.default_rng(9)
    for k in range(6):  # six L-shaped clumps of 9 ft runs, 10 ft high
        ox, oy = 100.0 + 12 * k, 120.0 + 5 * (k % 2)
        for a, b in (((ox, oy), (ox + 9, oy)), ((ox, oy), (ox, oy + 9))):
            x, y, z = _sheet(rng, a, b, 10.0)
            parts.append((x, y, z, np.ones(x.size)))
    x, y, z, c = (np.concatenate([p[i] for p in parts]) for i in range(4))
    scan = write_cloud(tmp_path / "scan.laz", x, y, z, c)
    job = SiteJob(state_scan(tmp_path / "state.laz"), scan, runner=FakeRunner(), shells=False)
    job.run()
    assert not any(b["footprint_from"] == "scan_walls" for b in _buildings(job))


def _found(spec_box, rects):
    """A building raster (1 ft cells) with these rectangles (x0, y0, x1, y1, id), in offsets from X0, Y0."""
    from sites import wkt_6590

    from points_core.grids import Grid, GridSpec

    spec = GridSpec.covering(
        [(X0 + spec_box[0], Y0 + spec_box[1], X0 + spec_box[2], Y0 + spec_box[3])], 1.0, wkt_6590()
    )
    v = np.zeros(spec.shape)
    for x0, y0, x1, y1, i in rects:
        c0, c1 = int(x0 - spec_box[0]), int(x1 - spec_box[0])
        r0, r1 = spec.height - int(y1 - spec_box[1]), spec.height - int(y0 - spec_box[1])
        v[r0:r1, c0:c1] = i
    return Grid(spec, v)


def test_a_hedge_taken_for_a_roof_is_left_out_and_a_house_with_walls_stays():
    """Fen's round 1 (Farmhouse 11, 13): a hedge and a clump of trees, flat on top from the air, were buildings. The
    ground-based scan saw round them and found no wall: they aren't. A house the scan saw has walls: it stays."""
    from sites import wkt_6590

    from points_core import scanbuildings as SB
    from points_core.pipelines import HAG
    from points_core.units import crs_units

    rng = np.random.default_rng(2)
    found = _found((0, 0, 200, 100), [(20, 20, 60, 45, 1), (120, 20, 150, 40, 2)])
    xs, ys, hs = [], [], []
    for a, b in (((20, 20), (60, 20)), ((60, 20), (60, 45)), ((60, 45), (20, 45)), ((20, 45), (20, 20))):
        x, y, z = _sheet(rng, a, b, 12.0)  # the house's walls, seen all round
        xs.append(x), ys.append(y), hs.append(z - terrain(x, y))
    n = 60000  # the hedge: a 3 ft thick band of leaves round its edge, 2 to 9 ft up
    t = rng.uniform(0, 1, n)
    side = rng.integers(0, 4, n)
    px = np.where(side % 2 == 0, 120 + 30 * t, np.where(side == 1, 150, 120))
    py = np.where(side % 2 == 1, 20 + 20 * t, np.where(side == 0, 20, 40))
    xs.append(X0 + px + rng.normal(0, 1.2, n)), ys.append(Y0 + py + rng.normal(0, 1.2, n))
    hs.append(rng.uniform(2, 9, n))
    x, y, h = np.concatenate(xs), np.concatenate(ys), np.concatenate(hs)
    P = {"X": x, "Y": y, "Z": terrain(x, y) + h, HAG: h}
    notes = []
    out = SB._without_walls(x, y, h, found, crs_units(wkt_6590()), SB.ScanBuildingSettings(), notes)
    assert out == [2], notes
    assert "no wall under them" in notes[0] and "building 2" in notes[0]
    assert P  # (the points as find() gets them)


def test_a_new_house_with_gable_ends_gets_its_eaves_and_a_pitched_roof(tmp_path):
    """Fen's round 1, Newbuild's new house: "walls too high ... the roof doesn't have the actual roof pitch". Its
    gable ends rise above the eaves; the eaves are the long walls' top, and the gables give the ridge."""
    from points_core.site import SiteJob

    tmp = str(tmp_path / "base.laz")
    ground_scan(tmp)
    las = laspy.read(tmp)
    x, y, z = np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)
    c = np.asarray(las.classification)
    x0, y0, x1, y1 = NEW_HOUSE  # 30 ft along x, 20 ft along y: gables on the 20 ft ends
    out = ~((x > X0 + x0) & (x < X0 + x1) & (y > Y0 + y0) & (y < Y0 + y1))
    parts = [(x[out], y[out], z[out], c[out])]
    rng = np.random.default_rng(6)
    for a, b in (((x0, y0), (x1, y0)), ((x1, y1), (x0, y1))):  # the long walls, 10 ft
        wx, wy, wz = _sheet(rng, a, b, 10.0)
        parts.append((wx, wy, wz, np.ones(wx.size)))
    for a, b in (((x1, y0), (x1, y1)), ((x0, y1), (x0, y0))):  # the gable ends, up to 16 ft in the middle
        wx, wy, wz = _sheet(rng, a, b, 16.0)
        t = np.abs(wy - (Y0 + (y0 + y1) / 2)) / ((y1 - y0) / 2)
        keep = (wz - terrain(wx, wy)) < 10.0 + 6.0 * (1 - t)
        parts.append((wx[keep], wy[keep], wz[keep], np.ones(keep.sum())))
    x, y, z, c = (np.concatenate([p[i] for p in parts]) for i in range(4))
    scan = write_cloud(tmp_path / "scan.laz", x, y, z, c)
    job = SiteJob(state_scan(tmp_path / "state.laz"), scan, runner=FakeRunner(), shells=False)
    job.run()
    new = [b for b in _buildings(job) if b["footprint_from"] == "scan_walls"]
    assert len(new) == 1
    b = new[0]
    assert abs(b["eave_z"] - b["ground_z"] - 10) < 1.0, b  # the long walls' top, not the gables'
    assert abs(b["roof_z"] - b["ground_z"] - 16) < 1.0 and b["roof_from"] == "walls"
    ds = ogr.Open(job.outputs["gpkg"])
    faces = [f for f in ds.GetLayerByName("building_roofs") if f.GetField("building_id") == b["building_id"]]
    assert len(faces) == 2 and all(abs(f.GetField("slope") - 31) < 6 for f in faces)  # 6 ft over 10 ft: 31°
    assert "a gabled roof with its ridge" in job.report.text()


def test_a_run_of_lumber_beside_a_wall_makes_no_bump_in_the_outline(tmp_path):
    """Fen's round 1, Newbuild: "notches in incorrect places". A 19 ft run of something upright 3 ft off the north
    wall (lumber, a rail) became part of the outline. The outline follows the house's own walls. (A guard: this
    made-up case already passed before the fix; the Newbuild failure itself needs that site's points, which are
    private, and was checked on them: the outline 796 -> 652 sq ft, on the walls.)"""
    from points_core.site import SiteJob

    base = scan_with_new_house(tmp_path / "base.laz", fence=False)
    las = laspy.read(base)
    rng = np.random.default_rng(8)
    x0, y0, x1, y1 = NEW_HOUSE
    lx, ly, lz = _sheet(rng, (x0 + 4, y1 + 3), (x0 + 23, y1 + 3), 6.0)  # 19 ft long, 6 ft high, 3 ft out
    parts = [(lx, ly, lz)]
    for k in range(5):  # things leaning between it and the wall (they join it to the house)
        bx, by, bz = _sheet(rng, (x0 + 5 + 4 * k, y1), (x0 + 5 + 4 * k, y1 + 3), 6.0)
        parts.append((bx, by, bz))
    lx, ly, lz = (np.concatenate([p_[i] for p_ in parts]) for i in range(3))
    x = np.r_[np.asarray(las.x), lx]
    y = np.r_[np.asarray(las.y), ly]
    z = np.r_[np.asarray(las.z), lz]
    c = np.r_[np.asarray(las.classification), np.ones(lx.size)]
    scan = write_cloud(tmp_path / "scan.laz", x, y, z, c)
    job = SiteJob(state_scan(tmp_path / "state.laz"), scan, runner=FakeRunner(), shells=False)
    job.run()
    new = [b for b in _buildings(job) if b["footprint_from"] == "scan_walls"]
    assert len(new) == 1
    e = new[0]["env"]
    assert abs(e[3] - (Y0 + y1)) < 1.5, e  # the north edge on the north wall, not the lumber 3 ft out
    assert 520 < new[0]["area"] < 700
