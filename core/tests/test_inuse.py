"""A finished file open in QGIS on Windows (a colleague of Fen's, 261221): the next run stopped with GDAL's "Deleting
…_combined_ground.tif failed: Permission denied" until the files were deleted by hand."""

import os

import numpy as np
import pytest

from points_core import inuse
from points_core.grids import Grid, GridSpec


@pytest.fixture
def windows(monkeypatch):
    """Files in `open_` can be neither replaced nor renamed, as on Windows."""
    open_, replace, rename = set(), os.replace, os.rename

    def refuse(real):
        def move(a, b):
            if {str(a), str(b)} & open_:
                raise PermissionError(13, "Access is denied")
            return real(a, b)

        return move

    monkeypatch.setattr(inuse, "HELD", True)
    monkeypatch.setattr(inuse.os, "replace", refuse(replace))
    monkeypatch.setattr(inuse.os, "rename", refuse(rename))
    return open_


def test_a_ground_open_in_qgis_is_said_to_be_and_stays_whole(tmp_path, windows, monkeypatch):
    spec = GridSpec(0, 0, 1.0, 4, 3, "")
    path = tmp_path / "Newbuild_combined_ground.tif"
    Grid(spec, np.ones(spec.shape)).write(path)
    windows.add(str(path))
    assert inuse.held([path, tmp_path / "gone.tif"]) == [str(path)]
    real = inuse.replace
    monkeypatch.setattr(inuse, "replace", lambda a, b: real(a, b, wait=0.3))
    with pytest.raises(inuse.InUse, match="Newbuild_combined_ground.tif can't be replaced: open in another program"):
        Grid(spec, np.full(spec.shape, 2.0)).write(path)
    assert (Grid.read(path).values == 1).all()
    windows.clear()  # (the layer is gone)
    Grid(spec, np.full(spec.shape, 2.0)).write(path)
    assert (Grid.read(path).values == 2).all() and not list(tmp_path.glob("*.part.tif"))


def test_a_file_let_go_a_moment_late_is_replaced(tmp_path, windows, monkeypatch):
    (tmp_path / "a").write_text("new")
    (tmp_path / "b").write_text("old")
    windows.add(str(tmp_path / "b"))
    monkeypatch.setattr(inuse.time, "sleep", lambda _s: windows.clear())
    inuse.replace(tmp_path / "a", tmp_path / "b")
    assert (tmp_path / "b").read_text() == "new"
