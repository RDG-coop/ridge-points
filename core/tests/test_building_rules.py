"""Fen's two basic rules for buildings (261216): 1) walls can't go above the highest roof; 2) walls connect to the
bottom of the roofs. (Round 2: Farmhouse 4's walls went above its roof; Farmhouse 5's and 6's stopped short of it.)"""

import copy

from test_site_job import fake_roofer, site  # noqa: F401 (fixtures)

from points_core.shells import Shell, rules_broken


def gabled(eave=10.0, ridge=16.0, wall_top=None):
    """A 30 x 20 ft house, ridge along x, walls counter-clockwise, gable ends rising to the ridge."""
    top = eave if wall_top is None else wall_top
    long_ = lambda: [[0.0, top], [30.0, top]]  # noqa: E731
    gable = lambda: [[0.0, top], [10.0, ridge - eave + top], [20.0, top]]  # noqa: E731
    walls = [
        {"p": [0, 0], "q": [30, 0], "top": long_()},
        {"p": [30, 0], "q": [30, 20], "top": gable()},
        {"p": [30, 20], "q": [0, 20], "top": long_()},
        {"p": [0, 20], "q": [0, 0], "top": gable()},
    ]
    roofs = [
        {"ring": [(0, 0, eave), (30, 0, eave), (30, 10, ridge), (0, 10, ridge)]},
        {"ring": [(0, 10, ridge), (30, 10, ridge), (30, 20, eave), (0, 20, eave)]},
    ]
    return Shell(1, [(0, 0), (30, 0), (30, 20), (0, 20)], "walls", 0.0, walls=walls, roofs=roofs, roof_z=ridge)


def test_walls_that_meet_the_roof_break_no_rule():
    assert rules_broken(gabled(), tol=0.5, inward=0.3) == []


def test_walls_above_the_roof_break_both_rules():
    broken = rules_broken(gabled(wall_top=19.5), tol=0.5, inward=0.3)  # the gables' peak at 25.5, roof top 16
    assert any("above the highest roof" in b for b in broken)
    assert any("above the roof over it" in b for b in broken)


def test_walls_short_of_the_roof_break_rule_two():
    broken = rules_broken(gabled(wall_top=7.0), tol=0.5, inward=0.3)  # 3 ft short of the eaves
    assert broken and all("below the roof over it" in b for b in broken)
    assert not any("highest roof" in b for b in broken)


def _shells(job):
    return job.result["buildings"].shells


def test_the_made_up_sites_buildings_keep_both_rules(site, fake_roofer):  # noqa: F811
    from fakepdal import FakeRunner

    from points_core.site import SiteJob

    state, scan, _folder = site
    job = SiteJob(state, scan, runner=FakeRunner())
    job.run()
    shells = _shells(job)
    assert shells
    for sh in shells:
        assert rules_broken(sh, tol=1.0, inward=0.3) == [], sh.building_id


def test_a_house_found_from_its_walls_keeps_both_rules(tmp_path):
    from test_scan_buildings import test_a_new_house_with_gable_ends_gets_its_eaves_and_a_pitched_roof as make

    import points_core.site as S

    made = []
    real = S.SiteJob.run

    def run(self):
        out = real(self)
        made.append(self)
        return out

    S.SiteJob.run = run
    try:
        make(tmp_path)
    finally:
        S.SiteJob.run = real
    shells = [sh for sh in _shells(made[0]) if sh.outline_from == "scan_walls"]
    assert shells
    for sh in shells:
        assert rules_broken(copy.deepcopy(sh), tol=1.0, inward=0.3) == [], sh.building_id


def test_walls_are_taken_to_the_roof_and_kept_under_its_top():
    from points_core.shells import fit_walls_to_roof

    for wrong in (7.0, 19.5):  # short of the roof, then above it
        sh = gabled(wall_top=wrong)
        assert rules_broken(sh, tol=0.5, inward=0.3)
        assert fit_walls_to_roof(sh, inward=0.3, step=1.0, tol=0.5) == 4
        assert rules_broken(sh, tol=0.5, inward=0.3) == []


def test_a_wall_under_a_roof_step_jumps_with_it():
    """Farmhouse, round 2: where two roof levels meet over a wall, the wall's top steps straight up, not across."""
    from points_core.shells import fit_walls_to_roof

    walls = [{"p": [0, 0], "q": [30, 0], "top": [[0.0, 12.0], [30.0, 12.0]]}]
    roofs = [  # a low wing over the first 10 ft (eaves 8 ft, flat), the main roof (12 ft, flat) beyond
        {"ring": [(0, 0, 8.0), (10, 0, 8.0), (10, 20, 8.0), (0, 20, 8.0)]},
        {"ring": [(10, 0, 12.0), (30, 0, 12.0), (30, 20, 12.0), (10, 20, 12.0)]},
    ]
    sh = Shell(1, [(0, 0), (30, 0), (30, 20), (0, 20)], "walls", 0.0, walls=walls, roofs=roofs, roof_z=12.0)
    assert rules_broken(sh, tol=0.5, inward=0.3)  # 4 ft above the wing's roof
    fit_walls_to_roof(sh, inward=0.3, step=1.0, tol=0.5)
    assert rules_broken(sh, tol=0.5, inward=0.3) == []
    top = sh.walls[0]["top"]
    assert len(top) == 4 and top[1][0] == top[2][0]  # a straight step
    assert abs(top[1][1] - 8.0) < 1e-6 and abs(top[2][1] - 12.0) < 1e-6
