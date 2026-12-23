"""The GeoPackage Ridge reads (docs/CONTRACT.md), written with GDAL's OGR.

Layers: trees (points at the trunk), dbh (the same trees as circles as wide as their trunks), crowns (polygons),
stems (every trunk found), buildings (footprints), building_walls (lines), building_roofs (polygons with Z), run_info
(a table, one row per run) and edits (a table of a person's tree edits, kept and re-applied by every run). Each
layer's description says the units. Empty values are NULL, never a made-up number.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .grids import gdal_errors
from .inuse import replace
from .units import CrsUnits

CONTRACT_VERSION = 6  # (the major: a reader must change when it goes up)
CONTRACT_MINOR = 1  # (6.1, Fen 261222: the layer dbh; what a reader may ignore, so it takes any minor of a 6)

TREE_FIELDS = [
    ("tree_id", "int"),
    ("ground_z", "real"),
    ("height", "real"),
    ("canopy_width", "real"),
    ("canopy_width_max", "real"),
    ("canopy_width_min", "real"),
    ("crown_base", "real"),
    ("dbh", "real"),
    ("dbh_height", "real"),
    ("dbh_fit", "real"),
    ("base_diameter", "real"),
    ("base_height", "real"),
    ("trunk_count", "int"),
    ("confidence", "real"),
    ("trunk_found", "str"),
    ("understory", "int"),
    ("edited", "str"),
    ("source", "str"),
    ("method", "str"),
    ("forks", "int"),
    ("dbh_estimated", "int"),
    ("trunk_sure", "int"),
    ("crown_from", "str"),
]
TRUNK_FIELDS = [
    ("tree_id", "int"),
    ("kind", "str"),
    ("dbh", "real"),
]
STEP_FIELDS = [
    ("building_id", "int"),
    ("step_id", "int"),
]
WALL_FACE_FIELDS = [
    ("building_id", "int"),
    ("wall_id", "int"),
    ("seen", "real"),
]
STEM_FIELDS = [
    ("tree_id", "int"),
    ("role", "str"),
    ("kind", "str"),
    ("measured_at", "real"),
    ("diameter", "real"),
    ("fit", "real"),
    ("points", "int"),
]
EDIT_FIELDS = [
    ("kind", "str"),
    ("points", "str"),
    ("parts", "int"),
    ("seeds", "str"),
    ("made_at", "str"),
    ("note", "str"),
]
BUILDING_FIELDS = [
    ("building_id", "int"),
    ("footprint_from", "str"),
    ("ground_z", "real"),
    ("roof_z", "real"),
    ("eave_z", "real"),
    ("area", "real"),
    ("overhang", "real"),
    ("confidence", "real"),
    ("roof_from", "str"),
]
WALL_FIELDS = [
    ("building_id", "int"),
    ("wall_id", "int"),
    ("base_z", "real"),
    ("top_z", "real"),
    ("peak_z", "real"),
    ("thickness", "real"),
    ("thickness_measured", "int"),
    ("seen", "real"),
    ("confidence", "real"),
]
ROOF_FIELDS = [
    ("building_id", "int"),
    ("face_id", "int"),
    ("kind", "str"),
    ("slope", "real"),
    ("aspect", "real"),
    ("confidence", "real"),
]
RUN_FIELDS = [
    ("contract_version", "int"),
    ("contract_minor", "int"),
    ("outputs", "str"),
    ("plugin_version", "str"),
    ("run_at", "str"),
    ("sources", "str"),
    ("crs", "str"),
    ("units", "str"),
    ("vertical_unit_source", "str"),
    ("settings", "str"),
    ("notes", "str"),
]


def previous_trees(path, method: str | None = None) -> tuple:
    """((x, y, tree_id) list, note) from an earlier run's trees layer (only those found by `method`,
    "canopy" or "traced", when given; a layer from before v5 counts as canopy); empty when there is none."""
    path = Path(path)
    if not path.exists():
        return [], None
    from osgeo import ogr

    try:
        with gdal_errors():
            ds = ogr.Open(str(path))
            layer = ds.GetLayerByName("trees") if ds else None
            if layer is None:
                return [], None
            out = []
            has_method = layer.GetLayerDefn().GetFieldIndex("method") >= 0
            for f in layer:
                g = f.GetGeometryRef()
                found = (f.GetField("method") if has_method else None) or "canopy"
                if method is not None and found != method:
                    continue
                if g is not None and f.GetField("tree_id") is not None:
                    out.append((g.GetX(), g.GetY(), int(f.GetField("tree_id"))))
            return out, None
    except RuntimeError as e:
        return [], f"The last run's trees couldn't be read from {path.name} ({e}); every tree gets a new number."


def write(path, units: CrsUnits, trees=None, buildings=None, run_info: dict | None = None, start_from=None) -> list:
    """Write (or replace) the plugin's layers in the GeoPackage; returns the layer names written. start_from: the file
    whose other layers, edits and run history go on in it (the file itself unless given); it is left as it was.

    The work is done on a copy that replaces the file only when complete, so a run that stops
    part-way leaves the last good GeoPackage (with its edits and run history) as it was."""
    import shutil

    path = Path(path)
    part = path.with_name(path.name + ".part.gpkg")
    if part.exists():
        part.unlink()
    source = Path(start_from or path)
    if source.exists():
        shutil.copyfile(source, part)
    written = _write(part, units, trees, buildings, run_info)
    replace(part, path)
    return written


def _write(path, units: CrsUnits, trees=None, buildings=None, run_info: dict | None = None) -> list:
    from osgeo import ogr, osr

    srs = osr.SpatialReference()
    srs.ImportFromWkt(units.wkt)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    h, v = units.horizontal.plural, units.vertical.plural
    unit_note = f"Positions in {h}; heights, elevations and widths in {v}."
    written = []
    with gdal_errors():
        drv = ogr.GetDriverByName("GPKG")
        ds = drv.Open(str(path), 1) if Path(path).exists() else drv.CreateDataSource(str(path))

        def layer(name, geom, fields, desc, keep=False):
            for i in range(ds.GetLayerCount()):
                if ds.GetLayerByIndex(i).GetName() == name:
                    if keep:  # run_info keeps one row per run (with the fields added since)
                        lyr = ds.GetLayerByIndex(i)
                        have = {
                            lyr.GetLayerDefn().GetFieldDefn(j).GetName()
                            for j in range(lyr.GetLayerDefn().GetFieldCount())
                        }
                        for fname, ftype in fields:
                            if fname not in have:
                                kind = {"int": ogr.OFTInteger, "real": ogr.OFTReal, "str": ogr.OFTString}[ftype]
                                lyr.CreateField(ogr.FieldDefn(fname, kind))
                        written.append(name)
                        return lyr
                    ds.DeleteLayer(i)
                    break
            lyr = ds.CreateLayer(name, srs if geom != ogr.wkbNone else None, geom, [f"DESCRIPTION={desc}"])
            for fname, ftype in fields:
                lyr.CreateField(
                    ogr.FieldDefn(fname, {"int": ogr.OFTInteger, "real": ogr.OFTReal, "str": ogr.OFTString}[ftype])
                )
            written.append(name)
            return lyr

        def add(lyr, fields, values, geom=None):
            f = ogr.Feature(lyr.GetLayerDefn())
            for fname, _t in fields:
                val = values.get(fname)
                if val is None:
                    f.SetFieldNull(fname)
                else:
                    f.SetField(fname, val)
            if geom is not None:
                f.SetGeometry(geom)
            lyr.CreateFeature(f)

        if trees is not None:
            lyr = layer(
                "trees",
                ogr.wkbPoint,
                TREE_FIELDS,
                f"One point per tree, at the trunk. method: traced (followed from the trunk up in the ground-based "
                f"scan; trunk_sure 0 = a short, partly hidden or swelling stem) or canopy (from the airborne scan's "
                f"canopy; trunk_found stem = trunk seen, under_top = under the crown's highest point). {unit_note} "
                f"crown_from: "
                f"points, or trunk size (closed canopy shared out by DBH: an estimate). DBH "
                f"measured at dbh_height above ground, base_diameter at base_height. Empty = not measured.",
            )
            lyr.StartTransaction()
            for rec in trees.records:
                p = ogr.Geometry(ogr.wkbPoint)
                p.AddPoint_2D(rec["x"], rec["y"])
                add(lyr, TREE_FIELDS, rec, p)
            lyr.CommitTransaction()
            lyr = layer(
                "dbh",
                ogr.wkbPolygon,
                TREE_FIELDS,
                f"Each tree's trunk as a circle as wide as its DBH, centred on its point in trees, with its fields "
                f"(several stems: one circle, the equivalent DBH). A tree with no DBH has no circle. {unit_note}",
            )
            lyr.StartTransaction()
            for rec in trees.records:
                if rec.get("dbh"):
                    add(lyr, TREE_FIELDS, rec, _circle(rec["x"], rec["y"], rec["dbh"] / 2))
            lyr.CommitTransaction()
            lyr = layer(
                "trunks",
                ogr.wkbLineString25D,
                TRUNK_FIELDS,
                f"Each traced tree's trunks as 3D lines up their centres (kind: ground = a stem from the ground, "
                f"fork = a stem starting higher up, at a trunk); dbh: the tree's. {unit_note}",
            )
            lyr.StartTransaction()
            dbh_of = {r["tree_id"]: r.get("dbh") for r in trees.records}
            for t in getattr(trees, "trunks", None) or []:
                ln = ogr.Geometry(ogr.wkbLineString25D)
                gz = t.get("ground_z")
                for lvl, cx, cy, _r in t["rings"]:
                    ln.AddPoint(float(cx), float(cy), float((gz or 0.0) + lvl))
                if ln.GetPointCount() >= 2:
                    add(lyr, TRUNK_FIELDS, {**t, "dbh": dbh_of.get(t["tree_id"])}, ln)
            lyr.CommitTransaction()
            lyr = layer(
                "crowns", ogr.wkbMultiPolygon, [("tree_id", "int")], f"Crown outlines, by tree_id. {unit_note}"
            )
            lyr.StartTransaction()
            for tid, g in sorted(trees.crowns.items()):
                add(lyr, [("tree_id", "int")], {"tree_id": int(tid)}, _multi(g))
            lyr.CommitTransaction()
            lyr = layer(
                "crowns_outside",
                ogr.wkbMultiPolygon,
                [],
                f"Crowns reaching in from trees that stand outside the boundary: not counted as trees. {unit_note}",
            )
            lyr.StartTransaction()
            for g in getattr(trees, "outside", None) or []:
                add(lyr, [], {}, _multi(g))
            lyr.CommitTransaction()
            lyr = layer(
                "stems",
                ogr.wkbPoint,
                STEM_FIELDS,
                f"Every trunk circle fitted in the ground-based scan: kind base (near the ground, at measured_at) "
                f"or dbh (at breast height). role: base or trunk (of tree_id), under crown (thin, under tree_id's "
                f"crown: sapling, low branch, shrub stem), understory tree, too short, at building, not under a "
                f"tree. {unit_note}",
            )
            lyr.StartTransaction()
            for s in trees.stems:
                p = ogr.Geometry(ogr.wkbPoint)
                p.AddPoint_2D(s["x"], s["y"])
                add(
                    lyr,
                    STEM_FIELDS,
                    {
                        **s,
                        "kind": s.get("kind", "dbh"),
                        "measured_at": s.get("at"),
                        "diameter": round(s["dbh"], 3),
                        "fit": s.get("dbh_fit"),
                    },
                    p,
                )
            lyr.CommitTransaction()
        if buildings is not None:
            lyr = layer(
                "buildings",
                ogr.wkbMultiPolygon,
                BUILDING_FIELDS,
                f"Building footprints (roof outlines, eaves included): ground_z = ground just outside, roof_z = "
                f"highest point, eave_z = typical roof edge (elevations); area in square {h}. {unit_note}",
            )
            lyr.StartTransaction()
            for rec in buildings.records:
                g = rec.get("geometry")
                add(lyr, BUILDING_FIELDS, rec, _multi(g) if g is not None else None)
            lyr.CommitTransaction()
            shells = getattr(buildings, "shells", None) or []
            lyr = layer(
                "building_walls",
                ogr.wkbLineString,
                WALL_FIELDS,
                f"One line per straight wall along its outer face, drawn with the building on its left "
                f"(counter-clockwise); thickness goes inward. base_z = ground at the wall, top_z = the roof's edge "
                f"over it (eaves), peak_z = highest roof over it (a gable end's peak); seen = share of its length "
                f"the ground-based scan saw (0 = inferred). Elevations. {unit_note}",
            )
            lyr.StartTransaction()
            for sh in shells:
                for k, w in enumerate(sh.walls, start=1):
                    ln = ogr.Geometry(ogr.wkbLineString)
                    ln.AddPoint_2D(*w["p"])
                    ln.AddPoint_2D(*w["q"])
                    add(
                        lyr,
                        WALL_FIELDS,
                        {
                            **w,
                            "building_id": sh.building_id,
                            "wall_id": k,
                            "thickness_measured": w.get("measured", 0),
                        },
                        ln,
                    )
            lyr.CommitTransaction()
            lyr = layer(
                "building_wall_faces",
                ogr.wkbPolygon25D,
                WALL_FACE_FIELDS,
                f"Each wall's outer face in 3D: from the ground (base_z) up to the roof's underside along it (a "
                f"gable end rises to its peak), same wall_id as building_walls. {unit_note}",
            )
            lyr.StartTransaction()
            for sh in shells:
                for k, w in enumerate(sh.walls, start=1):
                    g = wall_face(w)
                    if g is not None:
                        add(lyr, WALL_FACE_FIELDS, {**w, "building_id": sh.building_id, "wall_id": k}, g)
            lyr.CommitTransaction()
            lyr = layer(
                "building_roof_steps",
                ogr.wkbPolygon25D,
                STEP_FIELDS,
                f"Vertical faces where two roof faces meet at different heights (a higher roof's edge over a lower "
                f"one). {unit_note}",
            )
            lyr.StartTransaction()
            for sh in shells:
                for k, q in enumerate(getattr(sh, "steps", None) or [], start=1):
                    ring = ogr.Geometry(ogr.wkbLinearRing)
                    for x, y, z in q:
                        ring.AddPoint(x, y, z)
                    ring.AddPoint(*q[0])
                    g = ogr.Geometry(ogr.wkbPolygon25D)
                    g.AddGeometry(ring)
                    add(lyr, STEP_FIELDS, {"building_id": sh.building_id, "step_id": k}, g)
            lyr.CommitTransaction()
            lyr = layer(
                "building_roofs",
                ogr.wkbPolygon25D,
                ROOF_FIELDS,
                f"One planar roof face per row, its corners at their real elevations (eaves overhang included). "
                f"kind: pitched or flat; slope in degrees from horizontal; aspect in degrees clockwise from north, "
                f"the way it drains. {unit_note}",
            )
            lyr.StartTransaction()
            for sh in shells:
                for k, r in enumerate(sh.roofs, start=1):
                    ring = ogr.Geometry(ogr.wkbLinearRing)
                    for x, y, z in r["ring"]:
                        ring.AddPoint(x, y, z)
                    ring.AddPoint(*r["ring"][0])
                    g = ogr.Geometry(ogr.wkbPolygon25D)
                    g.AddGeometry(ring)
                    add(lyr, ROOF_FIELDS, {**r, "building_id": sh.building_id, "face_id": k}, g)
            lyr.CommitTransaction()
        if run_info is not None:
            lyr = layer(
                "run_info", ogr.wkbNone, RUN_FIELDS, "One row per run: what was done, with which settings.", True
            )
            row = {k: (json.dumps(v, default=str) if isinstance(v, dict | list) else v) for k, v in run_info.items()}
            row["contract_version"], row["contract_minor"] = CONTRACT_VERSION, CONTRACT_MINOR
            add(lyr, RUN_FIELDS, row)
        ds = None
    return written


def wall_face(w: dict):
    """A wall's outer face as a 3D polygon: along the ground from p to q, then back along its top
    (the roof's underside: w["top"] as [distance along, z]); None without a base or a top."""
    from osgeo import ogr

    top = w.get("top") or []
    base = w.get("base_z")
    if base is None or len(top) < 2:
        return None
    p, q = w["p"], w["q"]
    L = ((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2) ** 0.5
    if L <= 0:
        return None
    dx, dy = (q[0] - p[0]) / L, (q[1] - p[1]) / L
    ring = ogr.Geometry(ogr.wkbLinearRing)
    ring.AddPoint(p[0] + dx * top[0][0], p[1] + dy * top[0][0], base)
    ring.AddPoint(p[0] + dx * top[-1][0], p[1] + dy * top[-1][0], base)
    for t, z in reversed(top):
        ring.AddPoint(p[0] + dx * t, p[1] + dy * t, z)
    ring.AddPoint(p[0] + dx * top[0][0], p[1] + dy * top[0][0], base)
    g = ogr.Geometry(ogr.wkbPolygon25D)
    g.AddGeometry(ring)
    return g


def _circle(x: float, y: float, r: float, sides: int = 72):
    """A round polygon (72 sides: within 0.1 % of the radius), counter-clockwise."""
    from osgeo import ogr

    ring = ogr.Geometry(ogr.wkbLinearRing)
    for k in range(sides):
        a = 2 * math.pi * k / sides
        ring.AddPoint_2D(x + r * math.cos(a), y + r * math.sin(a))
    ring.CloseRings()
    g = ogr.Geometry(ogr.wkbPolygon)
    g.AddGeometry(ring)
    return g


def _multi(wkb: bytes):
    """An OGR multipolygon from WKB."""
    from osgeo import ogr

    return ogr.ForceToMultiPolygon(ogr.CreateGeometryFromWkb(wkb))


def rows(path, name: str) -> list:
    """Every feature of a layer as a dict of its fields, with x and y for points (empty if none)."""
    path = Path(path)
    if not path.exists():
        return []
    from osgeo import ogr

    with gdal_errors():
        ds = ogr.Open(str(path))
        layer = ds.GetLayerByName(name) if ds else None
        if layer is None:
            return []
        out = []
        for f in layer:
            row = f.items()
            g = f.GetGeometryRef()
            if g is not None and g.GetGeometryType() in (ogr.wkbPoint, ogr.wkbPoint25D):
                row["x"], row["y"] = g.GetX(), g.GetY()
            out.append(row)
        return out


def read_edits(path) -> list:
    """A person's tree edits, oldest first: {kind, points, parts, seeds, made_at, note}."""
    out = []
    for r in rows(path, "edits"):
        out.append(
            {
                "kind": r.get("kind"),
                "points": json.loads(r.get("points") or "[]"),
                "parts": r.get("parts"),
                "seeds": json.loads(r["seeds"]) if r.get("seeds") else None,
                "made_at": r.get("made_at"),
                "note": r.get("note"),
            }
        )
    return out


def append_edit(path, edit: dict):
    """Add one edit to the edits table (created if needed)."""
    from osgeo import ogr

    with gdal_errors():
        ds = ogr.Open(str(path), 1)
        lyr = ds.GetLayerByName("edits")
        if lyr is None:
            lyr = ds.CreateLayer(
                "edits",
                None,
                ogr.wkbNone,
                ["DESCRIPTION=Tree edits made by a person (merge, reassess), re-applied by every run, oldest first."],
            )
            for fname, ftype in EDIT_FIELDS:
                lyr.CreateField(ogr.FieldDefn(fname, {"int": ogr.OFTInteger, "str": ogr.OFTString}[ftype]))
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("kind", edit["kind"])
        f.SetField("points", json.dumps(edit.get("points", [])))
        if edit.get("parts"):
            f.SetField("parts", int(edit["parts"]))
        if edit.get("seeds"):
            f.SetField("seeds", json.dumps(edit["seeds"]))
        f.SetField("made_at", edit.get("made_at") or "")
        f.SetField("note", edit.get("note") or "")
        lyr.CreateFeature(f)
        ds = None


def set_outputs(path, outputs: list):
    """The last run's `outputs` in run_info (contract 6.0): every file the run made, written once they all exist (the
    labelled clouds come after the GeoPackage). outputs: [{"role", "path", "bytes", "sha256"}]."""
    import sqlite3

    con = sqlite3.connect(str(path))
    try:
        con.execute(
            "UPDATE run_info SET outputs = ? WHERE fid = (SELECT max(fid) FROM run_info)", (json.dumps(outputs),)
        )
        con.commit()
    finally:
        con.close()


def outputs_list(gpkg_path, files: dict) -> list:
    """{role: path or [paths]} as contract 6.0's list: each path relative to the GeoPackage's folder, with its size
    and fingerprint (sha256); files that aren't there are left out."""
    import hashlib
    import os

    base, out = Path(gpkg_path).parent, []
    for role, paths in files.items():
        for p in [paths] if isinstance(paths, str | Path) else paths:
            p = Path(p)
            if not p.is_file():
                continue
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            rel = os.path.relpath(p, base).replace(os.sep, "/")
            out.append({"role": role, "path": rel, "bytes": p.stat().st_size, "sha256": h.hexdigest()})
    return out


def sources_list(scans, project) -> list:
    """run_info.sources (contract 6.0): each input's role and file name, and its path relative to the project folder
    when it is inside it (else null): no computer's full paths in a file meant to be shared."""
    import os

    out = []
    for role, path in scans:
        p = Path(path)
        rel = None
        if project:
            r = os.path.relpath(p, project)
            rel = None if r.startswith("..") or os.path.isabs(r) else r.replace(os.sep, "/")
        out.append({"role": role, "name": p.name, "path": rel})
    return out


def plain_paths(text: str, project, files=()) -> str:
    """The run's notes with no computer's full paths (contract 6.0): what is in the project folder as a path
    relative to it, the input files by name, the home folder as ~."""
    import os

    for f in sorted((str(f) for f in files if f), key=len, reverse=True):
        text = text.replace(f, Path(f).name)
    if project:
        p = str(Path(project))
        text = text.replace(p + os.sep, "").replace(p, ".")
    home = os.path.expanduser("~")
    return text.replace(home + os.sep, "~" + os.sep) if home and home != "~" else text
