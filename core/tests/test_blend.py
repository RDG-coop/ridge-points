"""The blend on made-up grids: scan ground where dense, state elsewhere, a smooth band, flags."""

import numpy as np
import pytest
from sites import wkt_6590

from points_core.grids import Grid, GridSpec
from points_core.report import Report, Stop
from points_core.units import crs_units

SETTINGS = {"cell": 1.0, "band": 15.0, "tolerance": 1.0, "scan_hole": 3.0, "state_fill": 30.0, "min_scan_points": 2}


def _grids(scan_level=100.0, state_level=100.0, n=120, r=40.0):
    spec = GridSpec(0, 0, 1.0, n, n)
    yy, xx = np.mgrid[0:n, 0:n]
    dist = np.hypot(xx - n / 2, yy - n / 2)
    state = Grid(spec, np.full(spec.shape, state_level))
    state_count = Grid(spec, np.where((xx + yy) % 3 == 0, 1.0, np.nan))  # sparse state ground
    scan = Grid(spec, np.where(dist < r, scan_level, np.nan))
    count = Grid(spec, np.where(dist < r, 10.0, np.nan))
    return spec, state, state_count, scan, count, dist


def test_scan_ground_used_inside_state_outside_and_smooth_between():
    from points_core.ground import blend

    _spec, state, sc, scan, count, dist = _grids(scan_level=101.0, state_level=100.0)
    b = blend(state, sc, scan, count, SETTINGS)
    g, w = b.ground.values, b.weight.values
    assert g[60, 60] == pytest.approx(101.0)  # centre: scan
    assert g[5, 5] == pytest.approx(100.0)  # outside: state
    ring = (dist > 25) & (dist < 39)
    assert ((w[ring] > 0) & (w[ring] < 1)).any()
    # Along a line out from the centre the ground never jumps by more than the band allows.
    line = g[60, 60:]
    assert np.max(np.abs(np.diff(line))) < 0.2
    assert (np.diff(w[60, 60:]) <= 1e-9).all()  # weight only falls going outward


def test_small_holes_in_the_scan_are_not_edges():
    from points_core.ground import blend

    _spec, state, sc, scan, count, _dist = _grids(scan_level=101.0)
    scan.values[58:60, 58:60] = np.nan  # a trunk's foot
    count.values[58:60, 58:60] = np.nan
    b = blend(state, sc, scan, count, SETTINGS)
    assert b.weight.values[58, 58] == pytest.approx(1.0)
    assert b.ground.values[58, 58] == pytest.approx(101.0)
    assert b.stats["scan_holes_filled"] == 4


def test_disagreement_is_flagged_not_averaged():
    from points_core.ground import blend

    _spec, state, sc, scan, count, _dist = _grids(scan_level=103.0, state_level=100.0)
    b = blend(state, sc, scan, count, SETTINGS)
    assert b.stats["flagged_cells"] == b.stats["compared_cells"] > 0
    assert b.ground.values[60, 60] == pytest.approx(103.0)


def test_no_scan_means_state_ground_with_gaps_filled():
    from points_core.ground import blend

    _spec, state, sc, _scan, _count, _dist = _grids()
    b = blend(state, sc, None, None, SETTINGS)
    assert np.isfinite(b.ground.values).all()
    assert (b.weight.values == 0).all()


def test_pair_check_stops_when_one_scan_is_in_metres():
    from points_core.checks import pair_units

    units = crs_units(wkt_6590())
    rng = np.random.default_rng(0)
    state = 900 + rng.uniform(0, 40, 500)
    rep = Report()
    with pytest.raises(Stop, match="metres in the ground-based scan"):
        pair_units(state * 0.3048, state, units, rep, 1.0)
    with pytest.raises(Stop, match="metres in the airborne scan"):
        pair_units(state, state * 0.3048, units, Report(), 1.0)


def test_pair_check_warns_on_an_offset_and_reports_agreement():
    from points_core.checks import pair_units

    units = crs_units(wkt_6590())
    state = 900 + np.linspace(0, 40, 500)
    rep = Report()
    pair_units(state + 5.0, state, units, rep, 1.0)
    assert any("height datums" in w for w in rep.warnings)
    rep = Report()
    pair_units(state + 0.05, state, units, rep, 1.0)
    assert not rep.warnings
    assert "agrees" in rep.text()


def test_a_scan_in_local_heights_stops_the_run_instead_of_being_blended():
    """Woodland, 261215: a house scan in local heights (945 ft below the map) was warned about and blended in
    anyway, so buildings got a ground of 155 ft and -7 ft. Far off now stops, saying what to do."""
    from points_core.checks import pair_units

    units = crs_units(wkt_6590())
    state = 940 + np.linspace(0, 10, 500)
    with pytest.raises(Stop, match="Shear to the airborne ground"):
        pair_units(state - 945.0, state, units, Report(), 1.0)


def test_a_scan_a_few_feet_off_is_a_heights_warning_with_the_numbers():
    """Farmhouse, 261215: the scan's ground 0.84 ft below the airborne's in the middle, half of it 0-2 ft off,
    said only as figures. Now a warning that names the fix, and the numbers are returned for the panel."""
    from points_core.checks import pair_units

    units = crs_units(wkt_6590())
    rng = np.random.default_rng(1)
    state = 900 + np.linspace(0, 10, 2000)
    rep = Report()
    out = pair_units(state - 0.84 + rng.normal(0, 1.0, 2000), state, units, rep, 1.0)
    assert any("Shear to the airborne ground" in w for w in rep.warnings)
    assert out["off"] > 0.25 and abs(out["median"] + 0.84) < 0.15 and out["cells"] == 2000


def test_canopy_check_warns_when_trees_look_like_metres():
    from points_core.checks import canopy_units

    units = crs_units(wkt_6590())
    ground = np.zeros((40, 40))
    rep = Report()
    canopy_units(ground + 25.0, ground, units, rep)  # 25 "ft" trees everywhere
    assert rep.warnings
    rep = Report()
    canopy_units(ground + 80.0, ground, units, rep)
    assert not rep.warnings


def test_default_fills_gaps_up_to_20_ft_but_keeps_a_house_sized_gap():
    """RDG's sample: 3 ft left dozens of faded patches under shrubs; a house should still fade."""
    from points_core.ground import GroundSettings, blend
    from points_core.units import crs_units

    cs = GroundSettings().in_crs(crs_units(wkt_6590()))
    _spec, state, sc, scan, count, _dist = _grids(scan_level=101.0, n=200, r=90.0)
    for vals in (scan.values, count.values):
        vals[95:105, 60:70] = np.nan  # a 10 ft gap under a shrub
        vals[60:100, 110:150] = np.nan  # a 40 ft house
    b = blend(state, sc, scan, count, cs)
    assert b.weight.values[100, 65] == pytest.approx(1.0)
    assert b.weight.values[80, 130] == 0.0
