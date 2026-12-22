"""The rolling diagnostics file (Fen 261219: "like ridge, can we keep rolling diagnostics in the Ridge Points folder
assigned to a project so there's easy access to the diagnostics?"). After Ridge's `log.py`.

One file for each computer in the project folder's `Ridge Points Diagnostics`, so two people never write the same file
through a shared drive. What is noted while the panel is used (a run's start, each step and message, how it ended) and
each whole diagnostics text go in it as they happen, so it is there even when QGIS closed by itself. Entries older
than KEEP_S are dropped. An entry is a dated line and the lines set in under it.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

FOLDER = "Ridge Points Diagnostics"
KEEP_S = 7 * 24 * 3600.0  # a week: runs are long and days apart (Ridge keeps a day)
_STAMP = "%Y-%m-%dT%H:%M:%S"


def file_for(project: str) -> Path | None:
    """This computer's diagnostics file for a project folder (None while none is chosen)."""
    import platform

    if not (project or "").strip():
        return None
    name = "".join(c if c.isalnum() or c in "-_" else "-" for c in platform.node().split(".")[0]) or "this computer"
    return Path(project) / FOLDER / f"Diagnostics (QGIS on {name}).txt"


class Rolling:
    """The diagnostics file of the project in hand."""

    def __init__(self):
        self.path: Path | None = None
        self.failed = ""  # why it can't be written, in words ("" while it can)
        self._last = self._step = ""

    def follow(self, project: str):
        """Write to this project folder's file from now on (no file while the folder doesn't exist)."""
        path = file_for(project)
        if path == self.path:
            return
        self.path, self.failed, self._last, self._step = path, "", "", ""
        self.purge()

    def note(self, text: str):
        """One dated entry; the same one again and again is written once."""
        if text and text != self._last:
            self._last = text
            self._write(text)

    def step(self, text: str):
        """What a run is doing: once per step, not again for every number that changes in it."""
        key = "".join(c for c in text or "" if not c.isdigit())
        if key and key != self._step:
            self._step = key
            self.note(text)

    def block(self, title: str, text: str):
        """A whole text under one dated line."""
        self._last = ""
        self._write(title + "\n" + "\n".join("    " + ln for ln in str(text).splitlines()))

    def _write(self, text: str):
        if self.path is None or not self.path.parent.parent.is_dir():
            return
        from .panel import shorten_paths

        first, *rest = shorten_paths(text).splitlines()
        rest = [ln if ln.startswith("    ") else "    " + ln for ln in rest]
        try:
            self.path.parent.mkdir(exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write("\n".join([f"{time.strftime(_STAMP)} {first}", *rest]) + "\n")
            self.failed = ""
        except OSError as e:  # said in the diagnostics themselves; Copy diagnostics still works
            self.failed = str(e)

    def purge(self, now: float | None = None) -> int:
        """Drop entries older than KEEP_S. Returns how many lines went."""
        if self.path is None or not self.path.is_file():
            return 0
        now = time.time() if now is None else now
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
            keep, on = [], True
            for ln in lines:
                if not ln.startswith("    "):
                    try:
                        on = now - time.mktime(time.strptime(ln[:19], _STAMP)) <= KEEP_S
                    except ValueError:
                        pass  # not a dated line: kept or dropped with the one before it
                if on:
                    keep.append(ln)
            if len(keep) < len(lines):
                new = self.path.with_name(self.path.name + ".new")
                new.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
                os.replace(new, self.path)
            return len(lines) - len(keep)
        except OSError as e:
            self.failed = str(e)
            return 0
