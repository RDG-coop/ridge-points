"""Contract 6.0 (Fen 261220): two version numbers, every file in run_info.outputs, no full paths; a project's folders
with a backend/, and an earlier version's project moved into them so a built site carries on."""

import json
import os

from fakepdal import FakeRunner
from sites import ground_scan, state_scan

from points_core import gpkg, layout
from points_core.site import SiteJob


def test_a_projects_run_lists_every_file_it_made_with_no_full_paths(tmp_path):
    project = tmp_path / "Woodland site"
    f = layout.folders(str(project), "BiWa")
    (project / "walks").mkdir(parents=True)
    state, walk = state_scan(tmp_path / "USGS_tile.laz"), ground_scan(project / "walks" / "walk.laz")
    paths = tmp_path / "BiWa_scan_paths.gpkg"
    paths.write_bytes(b"made by the scan engine")
    job = SiteJob(
        str(state), [str(walk)], out_dir=f["airborne"], name="BiWa", runner=FakeRunner(), readme=True,
        cloud_dirs={"state": f["airborne"], "scan": f["ground"]}, categories_dir=str(project),
        delivered={"scan_paths": str(paths)},
    )  # fmt: skip
    job.run()
    [info] = gpkg.rows(job.outputs["gpkg"], "run_info")
    assert (info["contract_version"], info["contract_minor"]) == (6, 0)
    out = json.loads(info["outputs"])
    roles = {o["role"]: o["path"] for o in out}
    assert roles["categories"] == os.path.basename(job.outputs["gpkg"])
    assert roles["ground"] == "Lidar Air Scan_BiWa/BiWa_combined_ground.tif"
    assert roles["ground_air"] == "Lidar Air Scan_BiWa/BiWa_air_ground.tif"
    assert roles["ground_change"] == "Lidar Air Scan_BiWa/backend/details/BiWa_ground_change.tif"
    assert roles["cloud_air"] == "Lidar Air Scan_BiWa/BiWa_air_scan_FINAL.copc.laz"
    assert roles["scan_paths"] == "../BiWa_scan_paths.gpkg"
    assert all(len(o["sha256"]) == 64 and o["bytes"] > 0 for o in out)
    for o in out:  # every path leads to the file, from the GeoPackage's folder
        assert (project / o["path"]).is_file(), o
    sources = json.loads(info["sources"])
    assert {s["role"]: (s["name"], s["path"]) for s in sources} == {
        "state": ("USGS_tile.laz", None),  # (outside the project folder: its name alone)
        "scan1": ("walk.laz", "walks/walk.laz"),
    }
    assert all(str(tmp_path) not in info[k] for k in ("sources", "outputs", "notes", "settings"))
    assert "Wrote the ground: Lidar Air Scan_BiWa/BiWa_combined_ground.tif" in info["notes"]


def test_an_earlier_versions_project_is_moved_and_its_records_follow(tmp_path):
    """0.8.7's folders: Lidar Scan_<code> with working/, scans/, not placed/, quality/ and the clouds on top; the
    engine's records and links hold full paths, which must lead to the new places."""
    old_g, old_a = tmp_path / "Lidar Scan_FeJo", tmp_path / "Lidar_FeJo"
    work = old_g / "working"
    (work / "House" / "clean").mkdir(parents=True)
    (work / "House" / "clean" / "cloud.laz").write_bytes(b"x")
    os.symlink(work / "House" / "clean", work / "House_path_clean")  # (corrected scans link to earlier stages)
    (old_g / "scans").mkdir()
    (old_g / "FeJo_scan_unclassified.laz").write_bytes(b"x")
    (old_g / "FeJo_scan_unclassified.copc.laz").write_bytes(b"x")  # (QGIS's copy)
    (old_g / "FeJo_scan_final.copc.laz").write_bytes(b"x")
    (old_g / "FeJo_scan_final - by class.qml").write_text("x")
    site = {
        "outputs": {"classify": str(old_g / "FeJo_scan_unclassified.laz"), "scans": [str(old_g / "scans")]},
        "scans": {"House": {"work_final": str(work / "House")}},
    }
    (work / "site.json").write_text(json.dumps(site))
    (old_a / "details").mkdir(parents=True)
    (old_a / "FeJo_airborne_ground.tif").write_bytes(b"x")
    moved = layout.migrate(str(tmp_path), "FeJo")
    g, a = tmp_path / "Lidar Ground Scan_FeJo", tmp_path / "Lidar Air Scan_FeJo"
    assert not old_g.exists() and not old_a.exists() and moved
    assert sorted(p.name for p in g.iterdir()) == ["FeJo_scan_final - by class.qml", "FeJo_scan_final.copc.laz",
                                                   "backend"]  # fmt: skip
    assert sorted(p.name for p in (g / "backend").iterdir()) == [
        "FeJo_scan_unclassified.copc.laz", "FeJo_scan_unclassified.laz", "scans", "working",
    ]  # fmt: skip
    rec = json.loads((g / "backend" / "working" / "site.json").read_text())
    assert rec["outputs"]["classify"] == str(g / "backend" / "FeJo_scan_unclassified.laz")
    assert rec["scans"]["House"]["work_final"] == str(g / "backend" / "working" / "House")
    assert rec["outputs"]["scans"] == [str(g / "backend" / "scans")]
    link = g / "backend" / "working" / "House_path_clean"
    assert os.readlink(link) == str(g / "backend" / "working" / "House" / "clean") and (link / "cloud.laz").is_file()
    assert sorted(p.name for p in (a / "backend").iterdir()) == ["details"]
    saved = str(old_g / "working" / "inputs" / "Transform_Points_Home.gpkg")  # (a path the panel saved)
    assert layout.follow(saved, moved) == str(g / "backend" / "working" / "inputs" / "Transform_Points_Home.gpkg")
    assert layout.migrate(str(tmp_path), "FeJo") == []  # (done once)


def test_the_shared_results_file_is_what_the_code_writes_now(tmp_path):
    """The made-up results file Ridge's tests read (core/tests/data, the outside review's P3) is made by this code:
    when what the code writes changes, `python tools/make_golden.py` makes it again, and Ridge's tests see it."""
    import sqlite3
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "tools"))
    import make_golden

    sys.path.pop(0)
    now = make_golden.make(tmp_path / "now.gpkg")
    kept = root / "core" / "tests" / "data" / "golden_contract6.gpkg"

    def shape(p):
        c = sqlite3.connect(str(p))
        try:
            tables = sorted(r[0] for r in c.execute("select table_name from gpkg_contents"))
            cols = {t: sorted(r[1] for r in c.execute(f'pragma table_info("{t}")')) for t in tables}
            row = c.execute("select contract_version, contract_minor, outputs from run_info").fetchone()
            return cols, row[:2], sorted(o["role"] for o in json.loads(row[2]))
        finally:
            c.close()

    assert shape(kept) == shape(now), "run `python tools/make_golden.py`, and tell Ridge"
