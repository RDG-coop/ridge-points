"""A project's folders (contract 6.0, Fen 261220), and moving a project made by an earlier version into them.

    <project>/
      Ridge Points to Ridge_<code>_<YYMMDD>.gpkg
      Lidar Air Scan_<code>/      the airborne scan labelled, the two grounds, README; backend/ for the rest
      Lidar Ground Scan_<code>/   the ground scans labelled, the scan paths, styles, README, mesh/, splat/; backend/

Fen: "do the folders … have anything the end user would need? … can you place those other folders all in a backend
folder?" In each folder the files on top are the ones a person opens; `backend/` is Ridge Points' own.

Until 0.8.7 the folders were `Lidar_<code>` and `Lidar Scan_<code>`, with `working/`, `details/`, `scans/`,
`not placed/` and `quality/` on top. `migrate` moves such a project: the folders renamed, the working files and
everything a person doesn't open into `backend/`, and every full path the scan engine wrote in its records and links
changed to the new place, so a built site carries on (locating, remerging, adding a mesh) without building again.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

BACKEND = "backend"
WORKING = f"{BACKEND}/working"  # made on the way: lets a run resume and skip finished steps
DETAILS = f"{BACKEND}/details"  # explains the results (where the scans disagreed, the run's record)
AIR, GROUND = "Lidar Air Scan_{code}", "Lidar Ground Scan_{code}"
AIR_WAS, GROUND_WAS = "Lidar_{code}", "Lidar Scan_{code}"
# what moves into backend/ in a ground scan folder made by an earlier version (the final cloud stays on top)
GROUND_BACK = ("working", "scans", "not placed", "quality")
GROUND_BACK_FILES = ("_scan_unclassified", "_scan_smoothed_unclassified", "_scan_classified_all_points", "_scans",
                     "_scans_smoothed", "_scans_points")  # fmt: skip
AIR_BACK = ("working", "details")


def safe_code(code: str) -> str:
    return "".join(ch for ch in (code or "").strip() if ch.isalnum() or ch in "-_ ") or "Site"


def folders(project: str, code: str) -> dict:
    """{"ground", "airborne", "downloads", "name"}: where a project's files go ("" while no folder is chosen)."""
    code = safe_code(code)
    if not (project or "").strip():
        return {"ground": "", "airborne": "", "downloads": "", "name": code}
    base = project.rstrip("/\\")
    sep = "\\" if ("\\" in base and "/" not in base) else "/"
    return {
        "ground": f"{base}{sep}{GROUND.format(code=code)}",
        "airborne": f"{base}{sep}{AIR.format(code=code)}",
        "downloads": f"{base}{sep}Lidar Airborne_{code}",  # airborne tiles downloaded for the site (a source)
        "name": code,
    }


def migrate(project, code) -> list:
    """An earlier version's folders moved to this layout (nothing done when there are none, or the new ones exist).
    Returns [(old path, new path)] of what moved, for the panel to follow (the paths it saved). Raises OSError in
    plain words when a move fails part-way; what moved stays moved, and running again finishes it."""
    if not project or not Path(project).is_dir():
        return []
    code, base, moved = safe_code(code), Path(project), []
    for was, now, back, files in (
        (GROUND_WAS, GROUND, GROUND_BACK, GROUND_BACK_FILES),
        (AIR_WAS, AIR, AIR_BACK, ()),
    ):
        old, new = base / was.format(code=code), base / now.format(code=code)
        if not old.is_dir() or new.exists():
            continue
        os.replace(old, new)
        pairs = []
        for name in back:
            if (new / name).exists():
                pairs.append((old / name, new / BACKEND / name))
        for f in sorted(new.iterdir()):
            if f.is_file() and any(f.name.startswith(f"{code}{e}.") for e in files):
                pairs.append((old / f.name, new / BACKEND / f.name))
        (new / BACKEND).mkdir(exist_ok=True)
        for a, b in pairs:
            os.replace(new / a.name, b)
        pairs.append((old, new))  # (everything else kept its place in the renamed folder)
        rewrite(new, pairs)
        moved += pairs
    return moved


def follow(path: str, moved: list) -> str:
    """A path as it is after `migrate`'s moves (unchanged when none applies)."""
    for a, b in sorted(moved, key=lambda ab: -len(str(ab[0]))):
        a = str(a)
        if path == a or path.startswith(a + os.sep) or path.startswith(a + "/"):
            return str(b) + path[len(a) :]
    return path


def rewrite(root, moved: list) -> int:
    """Every full path the moved folders hold, in the scan engine's records (.json) and its links between folders,
    changed to where it now is. Returns how many files or links changed."""
    n = 0

    def fix(v):
        if isinstance(v, str):
            return follow(v, moved)
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        return v

    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            if p.is_symlink():
                to = os.readlink(p)
                if os.path.isabs(to) and follow(to, moved) != to:
                    p.unlink()
                    os.symlink(follow(to, moved), p)
                    n += 1
        for name in filenames:
            p = Path(dirpath) / name
            if not name.endswith(".json") or p.is_symlink():
                continue
            try:
                text = p.read_text()
                data = json.loads(text)
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            new = fix(data)
            if new != data:
                tmp = p.with_name(p.name + ".part")
                tmp.write_text(json.dumps(new, indent=1, default=str))
                os.replace(tmp, p)
                n += 1
    return n
