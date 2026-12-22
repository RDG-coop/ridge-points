"""A person's tree edits (Fen's request, 2026-12-05): merge trees into one, or reassess a tree (look
for more trees in its crown). An edit is stored in the GeoPackage's `edits` table by where the trees
stood, and the next run (the panel starts one straight away; everything before the trees is kept
from the last run) re-applies it after finding the trees again.

Edits apply to the trees from the airborne scan's canopy. A tree traced from its trunk is its trunk's;
it can't be merged or split this way, and the plugin says so rather than doing something else.
"""

from __future__ import annotations

import time

import numpy as np

from . import gpkg


class EditRefused(ValueError):
    """An edit that can't be made, with the reason in plain words."""


def record(gpkg_path, kind: str, tree_ids: list, parts: int | None = None) -> dict:
    """Store a merge ("merge", two or more trees) or a reassess ("split", one tree) in the edits
    table. Returns the edit. Raises EditRefused with the reason when it can't be made."""
    rows = {int(r["tree_id"]): r for r in gpkg.rows(gpkg_path, "trees") if r.get("tree_id") is not None}
    ids = sorted({int(t) for t in tree_ids})
    missing = [t for t in ids if t not in rows]
    if missing:
        raise EditRefused(
            f"Trees {', '.join(map(str, missing))} aren't in this run's trees. Were they from another run?"
        )
    traced = [t for t in ids if rows[t].get("method") == "traced"]
    if traced:
        many = len(traced) > 1
        raise EditRefused(
            f"Tree{'s' if many else ''} {', '.join(map(str, traced))} {'were' if many else 'was'} traced from the "
            "trunk up; only trees from the airborne scan's canopy can be merged or reassessed."
        )
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    where = [[float(rows[t]["x"]), float(rows[t]["y"])] for t in ids]
    if kind == "merge":
        if len(ids) < 2:
            raise EditRefused("Choose at least two trees to merge.")
        edit = {"kind": "merge", "points": where, "made_at": now, "note": f"merged trees {', '.join(map(str, ids))}"}
    elif kind == "split":
        if len(ids) != 1:
            raise EditRefused("Reassess one tree at a time.")
        edit = {"kind": "split", "points": where, "made_at": now, "note": f"reassessed tree {ids[0]}"}
        if parts:
            edit["parts"] = int(parts)
    else:
        raise EditRefused(f"Unknown edit {kind!r}.")
    gpkg.append_edit(gpkg_path, edit)
    return edit


def nearest(gpkg_path, x: float, y: float) -> dict | None:
    """The tree whose point is nearest (x, y)."""
    rows = gpkg.rows(gpkg_path, "trees")
    return min(rows, key=lambda r: np.hypot(r["x"] - x, r["y"] - y), default=None)
