"""What the result files are called (Fen 261219: names that say what is in a file, and which scans it came from).

<site>_<from>_ground.tif, where <from> is "air", "scan" (ground scans alone) or "combined" (both; "airborne"
until 0.8.7.8), and the labelled clouds <site>_air_scan_FINAL.copc.laz and <site>_ground_scan_FINAL.copc.laz
(contract 6.0). A site has one of each: a run that finds an earlier name (of 0.8.7.4 and before, or of
another <from>) takes the earlier file away once the new one is written, as writing over it would have.

Ridge Points to Ridge_<site>_<YYMMDD>.gpkg (Ridge Points Categories_… in 0.8.7.8) holds everything categorized,
from all the scans together, and is in the project's own folder (Fen 261220). A run takes the trees' numbers and the
person's edits from the latest one. One of the same day is written over; those of earlier days are kept. Names it had
before are taken away like the others."""

from __future__ import annotations

import re
import time
from pathlib import Path

CATEGORIES = "Ridge Points to Ridge"  # (contract 6.0, Fen 261220)
CATEGORIES_WAS = ("Ridge Points Categories",)  # (0.8.7.8): carried over, then taken away
SOURCES = ("air", "combined", "scan")
SOURCES_WAS = ("airborne",)  # (0.8.7.5 to 0.8.7.8)
AIR_FINAL, GROUND_FINAL = "{site}_air_scan_FINAL.copc.laz", "{site}_ground_scan_FINAL.copc.laz"  # (6.0)
KINDS = {  # kind: (ending, the ending before 0.8.7.5); the GeoPackage's are both earlier names
    "gpkg": ("trees_and_buildings.gpkg", "points.gpkg"),
    "ground": ("ground.tif", "points_ground.tif"),
}
SIDECARS = (".aux.xml", "-wal", "-shm", "-journal")


def source(alone: bool, has_scan: bool) -> str:
    """Which scans a result came from, in a word for its name."""
    return "scan" if alone else "combined" if has_scan else "air"


def result(folder, site: str, kind: str, made_from: str) -> Path:
    """Where a result goes."""
    return Path(folder) / f"{site}_{made_from}_{KINDS[kind][0]}"


def categories(folder, site: str, day: str | None = None) -> Path:
    """Where the file of everything categorized goes (day: YYMMDD, today unless given)."""
    return Path(folder) / f"{CATEGORIES}_{site}_{day or time.strftime('%y%m%d')}.gpkg"


def earlier_names(folder, site: str, kind: str) -> list:
    """This site's results of a kind under the names that are replaced, not kept, newest first."""
    new, old = KINDS[kind]
    all_ = [Path(folder) / f"{site}_{s}_{new}" for s in SOURCES + SOURCES_WAS] + [Path(folder) / f"{site}_{old}"]
    if kind == "gpkg":  # (the categories file's name before 6.0, any day)
        all_ += [p for _day, p in _dated(folder, site, CATEGORIES_WAS)]
    return sorted((p for p in all_ if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)


def existing(folders, site: str, kind: str) -> list:
    """This site's results of a kind that are in these folders, under any of their names, the latest first: the dated
    ones by their date, then the earlier names by when they were written."""
    folders = list(dict.fromkeys(map(Path, [folders] if isinstance(folders, str | Path) else folders)))
    dated = []
    if kind == "gpkg":
        for d in folders:
            dated += _dated(d, site, (CATEGORIES, *CATEGORIES_WAS))
    seen = {p for _day, p in dated}
    old = [p for d in folders for p in earlier_names(d, site, kind) if p not in seen]
    return [p for _day, p in sorted(dated, key=lambda dp: (dp[0], CATEGORIES in dp[1].name), reverse=True)] + sorted(
        old, key=lambda p: p.stat().st_mtime, reverse=True
    )


def _dated(folder, site: str, prefixes) -> list:
    """[(YYMMDD, path)]: the categories files in a folder under these names."""
    folder, out = Path(folder), []
    if not folder.is_dir():
        return out
    for prefix in prefixes:
        ours = re.compile(rf"{re.escape(f'{prefix}_{site}')}_(\d{{6}})\.gpkg")
        out += [(m[1], p) for p in folder.iterdir() if (m := ours.fullmatch(p.name)) and p.is_file()]
    return out


def site_of(path) -> str:
    """The site a GeoPackage of results is of, from its name."""
    name = Path(path).name
    for prefix in (CATEGORIES, *CATEGORIES_WAS):
        if m := re.fullmatch(rf"{re.escape(prefix)}_(.+)_\d{{6}}\.gpkg", name):
            return m[1]
    new, old = KINDS["gpkg"]
    for end in [f"_{s}_{new}" for s in SOURCES + SOURCES_WAS] + [f"_{old}"]:
        if name.endswith(end):
            return name[: -len(end)]
    return Path(path).stem


def take_away(paths, report, keep=()):
    """Remove results a newer file has replaced, with what QGIS wrote beside them; never anything in keep (the run's
    own sources and results). A file that can't be removed, or a GeoPackage with changes still waiting in it, stays,
    and is said."""
    import os

    keep = {os.path.realpath(str(k)) for k in keep if k}
    for p in map(Path, paths):
        if not p.is_file() or os.path.realpath(p) in keep:
            continue
        wal = p.with_name(p.name + "-wal")
        try:
            if wal.exists() and wal.stat().st_size:
                report.warn(f"{p.name} is an earlier result, and is still open with changes, so it was left there.")
                continue
            p.unlink()
            for s in SIDECARS:
                p.with_name(p.name + s).unlink(missing_ok=True)
            p.with_suffix(".qml").unlink(
                missing_ok=True
            )  # (its look: the style QGIS opens it with, as QGIS names it)
            report.info(f"{p.name}, an earlier run's name for the same result, was replaced.")
        except OSError as e:
            report.warn(f"{p.name} is an earlier result that couldn't be removed ({e}); use the newer file.")
