"""Finished files that are open somewhere. On Windows a file open in a program can't be deleted or replaced (on a Mac
or Linux it can): the last run's ground, still a layer in QGIS, stopped the next run with "Permission denied" (a
colleague of Fen's, 261221). The panel takes its layers out first (step_run._let_go); what is still held is said here
in plain words, before the work where it can be.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

HELD = os.name == "nt"  # does an open file keep others from replacing it?


class InUse(RuntimeError):
    """A file couldn't be replaced because something has it open."""

    def __init__(self, paths):
        self.paths = [Path(p) for p in paths]
        names = ", ".join(p.name for p in self.paths[:3]) + (" …" if len(self.paths) > 3 else "")
        it = "it" if len(self.paths) == 1 else "them"
        super().__init__(
            f"{names} can't be replaced: open in another program or QGIS window, or still being copied to a shared "
            f"drive. Close {it} (in QGIS, remove the layer), then Run again: finished parts are kept."
        )


def held(paths) -> list:
    """Those of the files that can't be replaced now (none on a Mac or Linux)."""
    out = []
    for p in dict.fromkeys(str(p) for p in paths if p) if HELD else ():
        try:
            if os.path.isfile(p):
                os.rename(p, p)  # (Windows refuses even this while a program holds the file)
        except PermissionError:
            out.append(p)
    return out


def replace(part, dst, wait: float = 5.0):
    """part takes dst's name, dst's old content gone; tried again for a few seconds, as a file is often let go a
    moment late. InUse when it stays held (part is left, dst is as it was)."""
    until = time.monotonic() + wait
    while True:
        try:
            os.replace(part, dst)
            return
        except PermissionError as e:
            if time.monotonic() >= until:
                raise InUse([dst]) from e
            time.sleep(0.25)
