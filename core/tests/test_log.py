"""The rolling diagnostics file in the project folder (Fen 261219)."""

import time

from points_core import log


def test_the_diagnostics_file_rolls_in_the_project_folder(tmp_path):
    r = log.Rolling()
    r.follow("")
    r.note("nothing is chosen yet")  # no project: no file, no error
    r.follow(str(tmp_path))
    r.note("Run started")
    r.note("Run started")  # the same again: once
    r.block("Run ended", "line one\nline two")
    text = r.path.read_text()
    assert r.path.parent == tmp_path / log.FOLDER and not r.failed
    assert text.count("Run started") == 1 and "\n    line one\n    line two\n" in text
    assert r.purge() == 0
    assert r.purge(now=time.time() + log.KEEP_S + 60) == 4 and r.path.read_text() == ""


def test_a_step_is_written_once_though_its_numbers_change(tmp_path):
    r = log.Rolling()
    r.follow(str(tmp_path))
    for k in range(5):
        r.step(f"{k}% Trunks: {k} of 5")
    r.step("72% Reading the points")
    assert len(r.path.read_text().splitlines()) == 2


def test_a_folder_that_is_gone_or_cannot_be_written_never_stops_the_panel(tmp_path):
    r = log.Rolling()
    r.follow(str(tmp_path / "gone"))
    r.note("hello")
    assert not (tmp_path / "gone").exists()  # a project folder is never made by this
    (tmp_path / log.FOLDER).write_text("a file where the folder goes")
    r.follow(str(tmp_path))
    r.note("hello")
    assert r.failed
