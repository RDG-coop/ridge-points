"""Working files: how much room they take, and clearing them (Fen 261212).

Each results folder keeps what was made on the way in a `working` folder. It is what lets a run
carry on where it stopped and skip finished steps; it is not a backup, and the finished files do
not need it. A run that finishes clears its own (Fen 261219) unless the person keeps it; the ground scans' build,
hours of work, is only ever cleared by a person, from the panel.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from .layout import DETAILS, WORKING


def size(folder) -> int:
    """Bytes clearing would free: files that exist only here (a finished file linked from the
    working files stays on disk, so it is not counted)."""
    total = 0
    for root, _dirs, files in os.walk(folder):
        for f in files:
            try:
                st = os.lstat(os.path.join(root, f))
            except OSError:
                continue
            if st.st_nlink <= 1:
                total += st.st_size
    return total


def words(n: int) -> str:
    """A size in plain words: '14.8 GB', '312 MB', 'nothing'."""
    if n <= 0:
        return "nothing"
    for unit, div in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= div:
            return f"{n / div:.1f} {unit}" if n < 100 * div else f"{n / div:.0f} {unit}"
    return f"{n} bytes"


COMPARED = "ground_compared"  # in details: the two grounds, which shearing a scan to the airborne one reads
GROUNDS = ("scan_ground_mean.tif", "scan_ground_count.tif", "state_ground_mean.tif", "state_ground_count.tif")


def after_run(out) -> tuple:
    """The results' working folder cleared after a run that finished (`clear`'s answer). The small grids that a later
    shear to the airborne ground needs move to details first."""
    work, kept = Path(out) / WORKING, Path(out) / DETAILS / COMPARED
    if kept.is_dir():  # (an earlier run's)
        shutil.rmtree(kept)
    if all((work / g).is_file() for g in GROUNDS):
        kept.mkdir(parents=True)
        for g in GROUNDS:
            shutil.copyfile(work / g, kept / g)
    freed, failed = clear(work)
    if work.is_dir() and not any(work.iterdir()):
        work.rmdir()
    return freed, failed


def grounds(out) -> str:
    """The folder that holds the last run's two grounds: working where it was kept, else details."""
    work = Path(out) / WORKING
    return str(work if all((work / g).is_file() for g in GROUNDS) else Path(out) / DETAILS / COMPARED)


def clear(folder, keep: tuple = ()) -> tuple:
    """Remove everything in a working folder except the names in keep (the small records that say
    what was built). Returns (bytes freed, [what could not be removed, in plain words])."""
    folder = Path(folder)
    if folder.name != "working":  # (backend/working since 0.8.8: its name is still working)
        raise ValueError(f"{folder} is not a working folder, so nothing in it was removed.")
    freed, failed = 0, []
    if not folder.is_dir():
        return 0, []
    for item in sorted(folder.iterdir()):
        if item.name in keep:
            continue
        try:
            if item.is_dir() and not item.is_symlink():
                n = size(item)
                shutil.rmtree(item)
            else:
                st = item.lstat()
                n = st.st_size if st.st_nlink <= 1 else 0
                item.unlink()
            freed += n
        except OSError as e:
            failed.append(f"{item.name} ({e})")
    return freed, failed


PHOTOS_GONE = "PHOTOS_TAKEN_OUT"  # (the scan engine's jobs.PHOTOS_GONE: it takes them out again when needed)


def photos(engine_work) -> tuple:
    """After a run that finished (Fen 261220: "by default … delete all unnecessary process files"): the photos the
    scan engine took out of each recording, two thirds of its build (Woodland: 55 of 82 GB). The engine takes them out
    of the recording again, before anything that needs them runs (a scan made again, a textured mesh, a splat).
    What locating scans and merging again read is kept. Returns (bytes freed, [what couldn't be removed])."""
    freed, failed = 0, []
    root = Path(engine_work)
    if not root.is_dir():
        return 0, []
    for ingest in sorted(root.glob("*/ingest")):
        if ingest.is_symlink() or not (ingest / "images").is_dir() or not (ingest / "DONE.json").is_file():
            continue  # (a corrected scan's links to its first build; a build not finished)
        n = size(ingest / "images")
        try:
            (ingest / PHOTOS_GONE).write_text("deleted after a run; taken out of the recording again when needed\n")
            shutil.rmtree(ingest / "images")
            freed += n
        except OSError as e:
            failed.append(f"{ingest.parent.name}'s photos ({e})")
    return freed, failed
