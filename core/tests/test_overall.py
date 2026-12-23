""" "Step 3 of 11" and the time left (Fen 261220), replayed on the stage times of real runs."""

import json
import time

import pytest

from points_core import overall as O

T0 = time.mktime((2026, 12, 20, 8, 0, 0, 0, 0, -1))
# Woodland's five recordings as they were built (Dec 2026): thousands of sweeps, then the minutes of refine, cloud and
# clean in the scan's own folder and in each corrected one
WOODLAND = {
    "A": (6.24, {"": (16.1, 17.6, 2.9), "_path": (16.6, 15.9, 2.3), "_height": (0, 12.1, 1.9)}),
    "B": (11.92, {"": (28.4, 24.5, 3.5), "_path": (30.3, 25.0, 3.5)}),
    "C": (7.93, {"": (22.6, 12.4, 2.0), "_height": (0, 12.5, 1.9)}),
    "D": (1.92, {"": (7.0, 6.5, 1.2), "_path": (7.6, 9.2, 1.8)}),
    "E": (3.08, {"": (11.6, 20.1, 2.4), "_path": (18.6, 21.0, 2.2), "_cut": (0, 15.1, 1.9)}),
}


def replay(out, site, merge, speed=1.0, pace=None, find=True):
    """A run played back: [(minutes since its start, what `Overall` said)], and the run's length."""
    o = O.Overall([(n, k) for n, (k, _f) in site.items()], find=find, pace=pace)
    rec, said, now = {"started": stamp(T0)}, [], T0

    def look(minutes):
        nonlocal now
        for _ in range(4):
            said.append(((now - T0) / 60, o.building(out, now)))
            now += 60 * minutes / 4

    def save():
        (out / "site.json").write_text(json.dumps(rec))

    for name, (_k, folders) in site.items():
        rec["phase"] = {"key": f"scan:{name}", "at": now}
        for f, minutes in folders.items():
            if f == "_path" or (f and "correcting" not in rec["phase"]):
                rec["phase"]["correcting"] = now
            save()
            stages = {s: {"state": "waiting", "minutes": None} for s in ("refine", "cloud", "clean")}
            (out / f"{name}{f}").mkdir()
            for stage, m in zip(stages, minutes, strict=True):
                stages[stage] = {"state": "running" if m else "done", "started": stamp(now)}
                (out / f"{name}{f}" / "job.json").write_text(json.dumps({"state": "running", "stages": stages}))
                if m:
                    look(m * speed)
                stages[stage].update(state="done", minutes=m * speed or None)
            (out / f"{name}{f}" / "job.json").write_text(json.dumps({"state": "done", "stages": stages}))
    if len(site) > 1:
        rec["phase"] = {"key": "merge", "at": now}
        save()
        look(merge * speed)
    return said, (now - T0) / 60


def stamp(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


@pytest.mark.parametrize("speed", [0.6, 1.0, 2.0])
def test_the_time_left_on_a_real_five_scan_run(tmp_path, speed):
    said, took = replay(tmp_path, WOODLAND, 76.4, speed, find=False)
    assert all(s for _t, s in said)
    steps = [s["step"] for _t, s in said]
    assert steps == sorted(steps) and steps[0] == 1 and steps[-1] == said[0][1]["of"] == 6
    bar = [s["fraction"] for _t, s in said]
    assert bar == sorted(bar) and bar[-1] < 1
    off = [
        (t / took, (t + s["minutes"]) / took) for t, s in said
    ]  # (the length of the run it foresees, over the real)
    print([(round(a, 2), round(b, 2)) for a, b in off[::6]])
    assert all(0.7 < f < 1.35 for a, f in off if a > 0.15), off
    assert all(0.8 < f < 1.25 for a, f in off if a > 0.6), off
    assert said[0][1]["first"] and not said[-1][1]["first"]


def test_a_computer_whose_pace_is_known_is_right_from_the_start(tmp_path):
    said, took = replay(tmp_path, WOODLAND, 76.4, 2.0, pace=2.0, find=False)
    assert 0.75 < said[0][1]["minutes"] / took < 1.25 and not said[0][1]["first"]


def test_the_steps_of_a_run(tmp_path):
    full = O.Overall([("A", 2), ("B", 3)], products=["mesh"])
    assert [s.key for s in full.steps] == [
        "scan:A", "scan:B", "merge", "products", "find:ground", "find:buildings", "find:trees", "find:files",
    ]  # fmt: skip
    assert full.steps[1].title == "Building the ground scan B (2 of 2)"
    assert [s.key for s in O.Overall([("A", 2)], remerge=True, find=False).steps] == ["merge"]
    ground = O.Overall(buildings=False, trees=False)
    assert [s.key for s in ground.steps] == ["find:ground", "find:files"]
    assert full.building(tmp_path) is None  # (nothing written yet, or an engine that doesn't say)


def test_finding_goes_on_from_the_building_steps():
    o = O.Overall([("A", 2), ("B", 3)])
    at = [o.finding(p, m) for p, m in ((0, 0), (59, 3), (70, 4), (96, 5))]
    assert [a["step"] for a in at] == [4, 5, 6, 7] and {a["of"] for a in at} == {7}
    assert [a["fraction"] for a in at] == sorted(a["fraction"] for a in at)
    assert at[0]["minutes"] > at[2]["minutes"] > at[3]["minutes"]
    alone = O.Overall()
    assert alone.finding(2, 0.1)["minutes"] is None  # never timed here: not guessed
    assert alone.finding(50, 10)["minutes"] == pytest.approx(7.5, abs=3)


def test_the_words():
    assert [O.lasting(m) for m in (1, 5, 24, 60, 150, 700)] == [
        "a minute or two", "about 5 minutes", "about 25 minutes", "about 1 hour", "about 2½ hours", "about 12 hours",
    ]  # fmt: skip
    assert O.clock(150, T0) == "10:30 AM" and O.clock(17 * 60, T0) == "1:00 AM tomorrow"
    at = {"step": 3, "of": 11, "title": "Building", "minutes": 150, "first": False, "untimed": False}
    assert O.lines(at, T0) == ("Step 3 of 11: Building", "About 2½ hours left (done around 10:30 AM)")
    assert O.lines({**at, "first": True}, T0)[1].startswith("First estimate: about 2½ hours left")
    assert "splat" in O.lines({**at, "untimed": True}, T0)[1]
    assert O.lines({**at, "minutes": None})[1].startswith("Working out") and O.lines(None) == ("", "")


def test_writing_a_labelled_cloud_has_a_timed_estimate():
    """Fen 261220: at 95% "it looks stuck" while PDAL writes the clouds, saying nothing until it ends."""
    o = O.Overall()
    text = "Writing the labelled ground-based scan (20.0 million points): one PDAL step"
    a = o.finding(82, 4.0, text, now=T0)
    assert a["note"].startswith("an estimate") and a["minutes"] == pytest.approx(20 * O.WRITE_MIN, abs=0.6)
    b = o.finding(82, 6.0, text, now=T0 + 120)
    assert b["minutes"] < a["minutes"] and b["fraction"] > a["fraction"]
    late = o.finding(82, 20.0, text, now=T0 + 3600)
    assert late["note"].startswith("taking longer than expected") and late["fraction"] < 1
    o.finding(99, 21.0, "Measuring", now=T0 + 3660)  # (it ended: 61 minutes for 20 million points)
    assert o.write_known and o.write_rate == pytest.approx(61 / 20, abs=0.01)
    assert O.lines(late, T0)[1].endswith(
        "(taking longer than expected, still writing (PDAL shows no progress while it writes))"
    )


def test_the_ground_photo_is_the_last_step():
    """Fen 261223: made by default in a run."""
    o = O.Overall([("A", 2)], photo=True, find_minutes=6, photo_minutes=4)
    assert o.steps[-1].key == "photo" and O.Overall(photo=True).steps[-1].minutes == O.PHOTO_MIN
    at = [o.finding(0, 0), o.finding(99, 6), o.photo(0, 0), o.photo(50, 2), o.photo(100, 4)]
    assert [a["step"] for a in at] == [3, 6, 7, 7, 7] and {a["of"] for a in at} == {7}
    assert [a["fraction"] for a in at] == sorted(a["fraction"] for a in at) and at[1]["fraction"] < 0.9
    assert at[0]["minutes"] == pytest.approx(10) and at[1]["minutes"] == pytest.approx(4, abs=0.2)
    assert at[3]["minutes"] == pytest.approx(2) and at[4]["minutes"] == 0
    assert O.Overall(photo=True).finding(2, 0.1)["minutes"] is None  # never timed here: not guessed
    assert O.Overall().photo(10, 1) is None
