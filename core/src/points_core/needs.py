"""What Ridge Points needs on this computer, and what is missing (the notice at the top of the panel).

Each `Need` is one thing, said in plain words: whether it is there, what it is for, and how to get
it (a button the panel draws, or what to do). `all_needs` is the one list; the panel shows those
that are missing, first what nothing works without.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass

from . import brush, engine, roofer
from .pdaltools import PdalTools


@dataclass(frozen=True)
class Need:
    """One thing Ridge Points uses."""

    key: str
    title: str
    ok: bool
    line: str  # one plain line: what it is for, and where it was found or what its absence means
    essential: bool  # nothing can run without it
    action: str = ""  # the panel's action that installs it ("install_roofer", "install_engine"), or ""
    button: str = ""  # the button's label
    how: str = ""  # what to do when there is no button
    extra: bool = False  # only for an add-on nobody has to use: shown, but not counted as missing


PDAL_HOW = (
    "On a Mac: install Homebrew (https://brew.sh), then in Terminal: brew install pdal. On Windows: the OSGeo4W "
    "installer, Advanced, the pdal package. Then restart QGIS: the plugin finds it by itself."
)
SCIPY_HOW = (
    "scipy usually comes with QGIS. If it is missing, open QGIS's Python console and run: "
    "import pip; pip.main(['install', 'scipy'])  then restart QGIS."
)


def all_needs(app_prefix: str = "", brush_chosen: str = "", splat: bool = False) -> list:
    """Every need, essential ones first. splat: a Gaussian splat is ticked, so Brush counts."""
    pdal = PdalTools(app_prefix=app_prefix)
    out = [
        Need(
            "pdal",
            "PDAL",
            pdal.available,
            f"PDAL (point cloud software): {pdal.describe()}."
            if pdal.available
            else "PDAL (point cloud software) wasn't found: nothing can run without it.",
            True,
            how=PDAL_HOW,
        )
    ]
    scipy = importlib.util.find_spec("scipy") is not None
    out.append(
        Need(
            "scipy",
            "scipy",
            scipy,
            "scipy (calculations) is installed."
            if scipy
            else "scipy (calculations) isn't in QGIS's Python: trees and roofs can't be found without it.",
            True,
            how=SCIPY_HOW,
        )
    )
    ok, line = roofer.status()
    out.append(Need("roofer", "roofer", ok, line, False, "install_roofer", "Install roofer"))
    ok, line = engine.status()
    out.append(Need("engine", "Scan engine", ok, line, False, "install_engine", "Install scan engine"))
    ok, line = brush.status(brush_chosen)
    out.append(Need("brush", "Brush", ok, line, False, "install_brush", "Install Brush", extra=not splat))
    return out


def missing(app_prefix: str = "") -> list:
    """The needs that aren't met."""
    return [n for n in all_needs(app_prefix) if not n.ok]


def headline(needs: list) -> str:
    """One line for the top of the panel: what is missing, or that all is there."""
    gone = [n for n in needs if not n.ok and not n.extra]
    if not gone:
        return "Everything Ridge Points uses is installed."
    hard = [n.title for n in gone if n.essential]
    if hard:
        return f"Missing, and needed before anything can run: {', '.join(hard)}."
    return f"Not installed yet: {', '.join(n.title for n in gone)}."
