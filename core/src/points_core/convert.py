"""A point cloud brought into the project's coordinate system, heights included.

Airborne lidar arrives in whatever system the state or USGS published it in, often metres both
ways; RDG works in the project's own system, usually state plane in US survey feet with NAVD88
heights in feet. Until 0.8 this was done by hand in QGIS (reproject, then scale Z). `to_project`
does it with PDAL's filters.reprojection: positions and heights together, into a new file beside
the results. The source file is only read. Nothing is converted that is already right, and
nothing is converted twice (a key of the source's fingerprint and the target).

When a file declares no vertical system, its heights are taken to be in the same unit as its
positions (as the rest of Ridge Points takes them), and the report says so.
"""

from __future__ import annotations

import json
from pathlib import Path

from .lasheader import fingerprint, read_header
from .report import Report
from .units import crs_units, stretched

# NAVD88 heights, by unit: EPSG's vertical systems
NAVD88 = {"US survey foot": 6360, "foot": 8228, "metre": 5703}
METRES = {"US survey foot": 1200 / 3937, "foot": 0.3048, "metre": 1.0}
CHECKED = "heights checked"  # (in the cache key: copies made before the heights were checked are made again)


def unit_words(name: str) -> str:
    """A unit's name for amounts ("US survey feet")."""
    return {"US survey foot": "US survey feet", "foot": "feet", "metre": "metres"}.get(name, name)


def target_srs(epsg: int) -> tuple:
    """(the compound system to convert into, its horizontal unit's name) for a project EPSG."""
    from osgeo import osr

    srs = osr.SpatialReference()
    if srs.ImportFromEPSG(int(epsg)) != 0 or not srs.IsProjected():
        raise ValueError(f"EPSG:{epsg} isn't a projected coordinate system (feet or metres, not degrees).")
    if stretched(srs.ExportToWkt()):
        raise ValueError(
            f"EPSG:{epsg} ({srs.GetName()}) is a web map's system: its metres are stretched, so nothing measured in "
            "it would be true. Choose your state plane, or a UTM zone."
        )
    unit = crs_units(srs.ExportToWkt()).horizontal
    if unit.name not in NAVD88:
        raise ValueError(f"EPSG:{epsg} is in {unit.plural}, which Ridge Points has no height system for.")
    return f"EPSG:{int(epsg)}+{NAVD88[unit.name]}", unit.name


def source_units(path, assigned: str | None = None) -> tuple:
    """(the file's CrsUnits, True when they come from `assigned`). assigned: the coordinate system set on the
    file's layer in QGIS (an EPSG code like "EPSG:6590", or WKT), used only when the file itself declares none
    (Fen's Mac, 261218: QGIS keeps a layer's CRS in the project, not in the file)."""
    h = read_header(path)
    if h.wkt or not assigned:
        return crs_units(h.wkt, h.name), False
    from osgeo import osr

    srs = osr.SpatialReference()
    if srs.SetFromUserInput(str(assigned)) != 0:
        raise ValueError(f"The coordinate system set on {h.name}'s layer in QGIS ({assigned}) can't be read.")
    return crs_units(srs.ExportToWkt(), h.name), True


def with_heights(u, unit: str) -> str:
    """The system to read a file as: its own positions, with NAVD88 heights in `unit`."""
    if u.epsg:
        return f"EPSG:{u.epsg}+{NAVD88[unit]}"
    from osgeo import osr

    h, v, both = osr.SpatialReference(), osr.SpatialReference(), osr.SpatialReference()
    h.ImportFromWkt(u.wkt)
    if h.IsCompound():
        h.StripVertical()
    v.ImportFromEPSG(NAVD88[unit])
    both.SetCompoundCS(f"{h.GetName()} + {v.GetName()}", h, v)
    return both.ExportToWkt()


def needs_converting(path, epsg: int, assigned: str | None = None, heights: str | None = None) -> tuple:
    """(True or False, why in plain words, the system to read the file as or None). A file is right
    already when it is in the project's system and its heights are in that system's unit. A file with no
    coordinate system of its own, given the one set on its QGIS layer (`assigned`), is always written again,
    with it: every later step reads the coordinate system from the file. heights: the unit its heights were
    found to be in (`heights.beam_factor`), whatever the file says."""
    u, from_layer = source_units(path, assigned)
    _out, unit = target_srs(epsg)
    in_srs = None
    if heights:
        return True, f"its heights are really in {unit_words(heights)}", with_heights(u, heights)
    if not u.vertical_declared and u.horizontal.name in NAVD88 and not u.ellipsoidal:
        in_srs = with_heights(u, u.horizontal.name)  # heights taken to be in its own unit
    if from_layer:
        if in_srs is None:
            in_srs = u.wkt
        where = f"{u.name} (EPSG:{u.epsg})" if u.epsg else u.name
        return True, f"it has no coordinate system in the file; {where}, set on its layer in QGIS, was used", in_srs
    if u.epsg == int(epsg) and u.vertical.name == unit:
        return False, "it is already in the project's system", None
    if u.epsg == int(epsg):
        return True, f"its heights are in {u.vertical.plural}, the project's in {unit_words(unit)}", in_srs
    return True, f"it is in {u.name}, not the project's EPSG:{epsg}", in_srs


def pipeline(src: str, dst: str, out_srs: str, in_srs: str | None = None, scales=None) -> list:
    """The PDAL pipeline: read, reproject (positions and heights), write COPC keeping every field. The whole
    numbers a file stores count from an offset of its own: that is worked out anew, since another zone's
    coordinates lie millions of feet from the old one's and didn't fit (261219: PDAL ended the program). scales:
    the source's; one for degrees, or finer than a tenth of a millimetre, becomes a thousandth."""
    reader = {
        "type": "readers.copc" if str(src).lower().endswith(".copc.laz") else "readers.las",
        "filename": str(src),
    }
    if in_srs:
        reader["override_srs"] = in_srs
    return [
        reader,
        {"type": "filters.reprojection", "out_srs": out_srs},
        {
            "type": "writers.copc",
            "filename": str(dst),
            "forward": "all",
            "a_srs": out_srs,
            "extra_dims": "all",
            **{f"offset_{a}": "auto" for a in "xyz"},
            **{f"scale_{a}": 0.001 for a, s in zip("xyz", scales or (), strict=False) if s < 1e-4},
        },
    ]


def only_roughly(in_srs: str, out_srs: str, at: tuple) -> bool:
    """Can PROJ on this computer do this conversion only roughly (it lacks the grid for it)? It then says nothing
    and leaves, for instance, GPS heights as they are: about 90 ft from sea level in New England."""
    from osgeo import osr

    def system(text):
        s = osr.SpatialReference()
        s.SetFromUserInput(text)
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        return s

    def works(rough: bool) -> bool:
        from osgeo import gdal

        gdal.PushErrorHandler("CPLQuietErrorHandler")
        try:
            opts = osr.CoordinateTransformationOptions()
            opts.SetBallparkAllowed(rough)
            t = osr.CoordinateTransformation(system(in_srs), system(out_srs), opts)
            return abs(t.TransformPoint(*at)[0]) < 1e12
        except (RuntimeError, TypeError, AttributeError):
            return False
        finally:
            gdal.PopErrorHandler()

    return works(True) and not works(False)


def _check_heights(
    src, dst: Path, unit: str, runner, out_srs: str, report: Report, assigned: str | None = None, heights=None
):
    """Fen's Mac, 261216: PROJ there converted the positions into US survey feet but left the heights in metres,
    and the file said feet. The middle height before and after is compared with the unit change expected; heights
    left in the old unit are scaled here (as RDG scaled Z by hand before 0.8), and the report says so."""
    a, b = read_header(src), read_header(str(dst))
    u, _ = source_units(src, assigned)
    was = METRES.get(heights, u.vertical.metres)
    factor = was / METRES.get(unit, was)
    if abs(factor - 1) < 0.01:
        return
    mid_a, mid_b = (a.mins[2] + a.maxs[2]) / 2, (b.mins[2] + b.maxs[2]) / 2
    if abs(mid_b - mid_a * factor) <= abs(mid_b - mid_a):
        return  # converted (a datum shift of a few feet aside)
    part = dst.with_name(dst.name + ".part.copc.laz")
    runner.scale_heights(str(dst), str(part), factor, out_srs)
    part.replace(dst)
    report.warn(
        f"Converting {Path(src).name}, this computer's PROJ moved the positions but left the heights in "
        f"{unit_words(heights) if heights else u.vertical.plural} (middle height {mid_a:,.1f} before and "
        f"{mid_b:,.1f} after): the heights were scaled by {factor:.6f} into {unit_words(unit)} here. If the "
        "heights look wrong, check this computer's PROJ "
        "installation (its grids)."
    )


def to_project(
    path, epsg: int, out_dir, runner, report: Report, assigned: str | None = None, heights: str | None = None
) -> str:
    """path in the project's system: itself when it is right already, else a converted copy in
    out_dir (<name>_epsg<code>.copc.laz), made once. assigned: the coordinate system set on its layer in
    QGIS, used when the file declares none. heights: the unit its heights were found to be in."""
    path = str(path)
    need, why, in_srs = needs_converting(path, epsg, assigned, heights)
    if not need:
        return path
    out_srs, unit = target_srs(epsg)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(path).name
    for ext in (".copc.laz", ".laz", ".las"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    dst, stamp = out / f"{stem}_epsg{int(epsg)}.copc.laz", out / f"{stem}_epsg{int(epsg)}.key.json"
    key = json.dumps([fingerprint(path), out_srs, in_srs, CHECKED])
    if not (dst.exists() and stamp.exists() and stamp.read_text() == key):
        runner.reproject(path, str(dst), out_srs, in_srs)
        _check_heights(path, dst, unit, runner, out_srs, report, assigned, heights)
        stamp.write_text(key)
    h, (u, _) = read_header(path), source_units(path, assigned)
    middle = tuple((h.mins[i] + h.maxs[i]) / 2 for i in range(3))
    if only_roughly(in_srs or u.wkt, out_srs, middle):
        above = (
            " Its heights are GPS heights (above the ellipsoid) and still are: about 90 ft off sea level in New "
            "England. Download the same scan with NAVD88 heights if you can."
            if u.ellipsoidal
            else " Positions or heights may be off by a few feet."
        )
        report.warn(
            f"{Path(path).name} could only be converted roughly: this computer's PROJ lacks the correction grid "
            f"from {u.name} to {out_srs}.{above}"
        )
    assumed = ""
    if in_srs and not heights and not u.vertical_declared:
        assumed = " Its heights were taken to be in the same unit as its positions (it declares none)."
    report.info(
        f"{Path(path).name} was converted into the project's coordinate system ({why}): positions and heights "
        f"in {unit_words(unit)}, as {dst.name}. The original is unchanged.{assumed}"
    )
    return str(dst)
