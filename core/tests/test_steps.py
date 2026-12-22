"""Smarter reruns (Fen 261221): a step is done again only when something it depends on changed, also after the working
files are gone, and also after an update that leaves its code alone."""

from pathlib import Path

import pytest
from fakepdal import FakeRunner
from test_site_job import fake_roofer, site  # noqa: F401 (fixtures)

from points_core import steps, tidy
from points_core.site import SiteJob, SiteSettings
from points_core.trees import TreeSettings


def _run(site, **more):  # noqa: F811
    state, scan, folder = site
    job = SiteJob(state, scan, out_dir=folder / "out", runner=FakeRunner(), **more)
    job.run()
    return job


def test_a_rerun_after_the_working_files_are_gone_keeps_what_it_can(site, fake_roofer):  # noqa: F811
    first = _run(site)
    tidy.after_run(first.out_dir)
    assert not (first.work).exists()
    again = _run(site)
    assert {"roofs", "trunks", "scan_buildings", "state_cloud", "scan1_cloud"} <= set(again.reused)
    assert not any(c[0] == "label" for c in again.runner.calls)
    assert "Kept from the last run" in again.report.text() and "the labelled ground scan" in again.report.text()
    assert Path(again.outputs["scan1_cloud"]).is_file()


def test_a_cloud_changed_outside_a_run_is_written_again(site, fake_roofer):  # noqa: F811
    first = _run(site)
    cloud = Path(first.outputs["scan1_cloud"])
    cloud.write_bytes(cloud.read_bytes()[:-50])
    again = _run(site)
    assert "scan1_cloud" in again.ran and "state_cloud" in again.reused


def test_another_tree_setting_writes_only_what_it_changes(site, fake_roofer):  # noqa: F811
    _run(site)
    again = _run(site, settings=SiteSettings(trees=TreeSettings(min_height_m=6.0)))
    assert {"roofs", "trunks"} <= set(again.reused)


def test_an_update_that_leaves_a_steps_code_alone_does_not_do_it_again(tmp_path, monkeypatch):
    for name, text in (
        ("a", '"""A."""\nfrom . import b\nx = 1\n'),
        ("b", "y = 1\n"),
        ("c", "from . import b\nz = 1\n"),
    ):
        (tmp_path / f"{name}.py").write_text(text)
    monkeypatch.setattr(steps, "__file__", str(tmp_path / "steps.py"))

    def now(*m, **k):
        steps.code.cache_clear()
        return steps.code(*m, **k)

    first, alone = now("a"), now(own=("c",))
    (tmp_path / "a.py").write_text('"""Said better."""\n# a comment\nfrom . import b\n\nx = 1\n')
    assert now("a") == first
    (tmp_path / "b.py").write_text("y = 2\n")
    assert now("a") != first and now(own=("c",)) == alone  # (what a step's own module imports isn't followed)
    (tmp_path / "a.py").write_text("x = (\n")
    assert now("a") == steps.__version__  # (unreadable: by version, as before)
    steps.code.cache_clear()


def test_every_module_a_steps_code_names_is_there():
    import re

    top = Path(steps.__file__).parent
    for f in top.glob("*.py"):
        for m in re.findall(r"\bcode\(([^)]*\)?[^)]*)\)", f.read_text()):
            for name in re.findall(r'"([a-z0-9_]+)"', m):
                assert (top / f"{name}.py").is_file(), (f.name, name)


if __name__ == "__main__":
    pytest.main([__file__])
