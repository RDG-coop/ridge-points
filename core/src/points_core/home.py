"""Where Ridge Points keeps what it installs on this computer (the scan engine, roofer).

One folder, in the user's own folders so updating the plugin keeps it. The person can choose it
(Fen, 261212); otherwise it is `ridge-points` in their home folder: a plain, visible name, so it
can be found and deleted. Things installed by 0.8.0 in the hidden `.ridgepoints` are still found
there. `RIDGEPOINTS_HOME` (for tests and servers) overrides everything.
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT = "ridge-points"
OLD = ".ridgepoints"  # 0.8.0 and before
_chosen: list = [None]


def choose(folder) -> None:
    """Use this folder from now on (None or "": back to the default). The panel remembers it."""
    _chosen[0] = str(folder) if folder else None


def chosen() -> str | None:
    return _chosen[0]


def base() -> Path:
    """The folder new things are installed into."""
    env = os.environ.get("RIDGEPOINTS_HOME")
    if env:
        return Path(env)
    return Path(_chosen[0]) if _chosen[0] else Path.home() / DEFAULT


def place(name: str) -> Path:
    """Where `name` (engine, roofer) is: in the folder in use, or, when it isn't there but was
    installed by an earlier version, where that version put it."""
    here = base() / name
    old = Path.home() / OLD / name
    if not here.exists() and not os.environ.get("RIDGEPOINTS_HOME") and old.exists():
        return old
    return here
