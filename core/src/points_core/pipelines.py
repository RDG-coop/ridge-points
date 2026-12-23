"""The PDAL pipelines, as small builder functions (plain PDAL JSON; existing components first).

1. `clean_and_ground`: forget the file's classes, mark stray points as noise (filters.elm,
   filters.outlier), find the ground (filters.smrf), count the classes (filters.stats) and write a
   working copy. The source file is only read.
2. `grid`: points of some classes into a raster on the run's grid (writers.gdal): the mean or
   highest height in each cell, and how many points fell in it.

Lengths in the presets are in metres or feet as their sources give them, and are converted into
the CRS's units here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .grids import NODATA, GridSpec
from .units import US_SURVEY_FOOT_M, CrsUnits

NOISE = 7
GROUND = 2


@dataclass(frozen=True)
class SmrfPreset:
    """SMRF settings: lengths in metres, slope and scalar unitless."""

    name: str
    cell_m: float
    window_m: float
    threshold_m: float
    slope: float = 0.15
    scalar: float = 1.25
    source: str = ""

    def in_crs(self, units: CrsUnits) -> dict:
        """The filters.smrf options in the CRS's units."""
        return {
            "cell": round(units.to_crs(self.cell_m), 4),
            "window": round(units.to_crs(self.window_m), 4),
            "threshold": round(units.z_to_crs(self.threshold_m), 4),
            "slope": self.slope,
            "scalar": self.scalar,
        }


# PDAL reads a COPC file on 15 threads, and its points come in another order each time. Where two trees' branches
# meet, which point is looked at first can decide whose it is (Newbuild, 261221: 4 trees of 222 a little wider or
# narrower from one run to the next). One thread always gives the same order, for a tenth more time.
ONE = 1
FT = US_SURVEY_FOOT_M
# PDAL's own defaults (in metres) for airborne lidar.
STATE_SMRF = SmrfPreset("state (airborne)", 1.0, 18.0, 0.5, source="PDAL's defaults")
# RDG's lidar models (Ridge lidar.SMRF: cell 1, window 18, threshold 0.5, in feet).
SCAN_SMRF = SmrfPreset("ground-based scan", 1 * FT, 18 * FT, 0.5 * FT, source="RDG's lidar models")


@dataclass(frozen=True)
class CleanSettings:
    """Outlier settings: filters.elm (low noise) and filters.outlier (statistical)."""

    elm_cell_m: float = 10.0  # PDAL's default (10, in the CRS's units, taken here as metres)
    elm_threshold_m: float = 1.0
    mean_k: int = 8
    multiplier: float = 3.0
    # The statistical filter on ground-based scans. Off for a scan whose strays were already
    # removed (one the scan engine built): on the Woodland barn it set aside 281,613 real points,
    # mostly the thin tops of tree crowns (looked at, 2026-12-11).
    scan_outliers: bool = True

    def as_dict(self) -> dict:
        """For the run's settings record."""
        return asdict(self)


def clean_and_ground(
    src: str,
    dst: str,
    units: CrsUnits,
    smrf: SmrfPreset,
    clean: CleanSettings | None = None,
    keep_ground: bool = False,
    crop: str | None = None,
):
    """Pipeline: read src, reset classes, mark noise, find ground, count classes, write dst (LAZ).

    keep_ground: the file's own ground (2) and noise (7, and 18 "high noise") are kept as they come,
    and neither the noise filters nor SMRF are run (a airborne scan always comes classified; Fen
    2026-12-06: the first run was slow redoing what the airborne scan had done). Every other class starts
    unclassified. crop: a polygon (WKT, in the cloud's CRS) outside which points are left out."""
    clean = clean or CleanSettings()
    if crop and str(src).lower().endswith(".copc.laz"):
        # a COPC file is read only where the boundary is (it is indexed by area): a whole tile isn't read
        stages = [{"type": "readers.copc", "threads": ONE, "filename": str(src), "polygon": crop}]
    else:
        stages = [{"type": "readers.las", "filename": str(src)}]
        if crop:
            stages.append({"type": "filters.crop", "polygon": crop})
    if keep_ground:
        stages.append(
            {
                "type": "filters.assign",
                "value": [
                    f"Classification = {NOISE} WHERE Classification == 18",
                    f"Classification = 1 WHERE Classification != {GROUND} && Classification != {NOISE}",
                ],
            }
        )
    else:  # the file's own classes aren't trusted (DESIGN §2)
        stages += [
            {"type": "filters.assign", "value": ["Classification = 1"]},
            {
                "type": "filters.elm",
                "cell": round(units.to_crs(clean.elm_cell_m), 4),
                "threshold": round(units.z_to_crs(clean.elm_threshold_m), 4),
                "class": NOISE,
            },
            *(
                [
                    {
                        "type": "filters.outlier",
                        "method": "statistical",
                        "mean_k": clean.mean_k,
                        "multiplier": clean.multiplier,
                        "class": NOISE,
                    }
                ]
                if clean.scan_outliers
                else []
            ),
            {"type": "filters.smrf", "ignore": f"Classification[{NOISE}:{NOISE}]", **smrf.in_crs(units)},
        ]
    stages += [
        {
            "type": "filters.stats",
            "dimensions": "Classification",
            "enumerate": "Classification",
            "count": "Classification",
        },
        {"type": "writers.las", "filename": str(dst), "minor_version": 4, "forward": "all", "extra_dims": "all"},
    ]
    return stages


def merge(srcs: list, dst: str):
    """Pipeline: several working copies into one (the ground-based scans, taken together)."""
    return [
        *({"type": "readers.las", "filename": str(s)} for s in srcs),
        {"type": "filters.merge"},
        {"type": "writers.las", "filename": str(dst), "minor_version": 4, "forward": "all", "extra_dims": "all"},
    ]


def points_las(src: str, conditions, dst: str, extra: tuple = (), step: int = 1, crop: list | None = None):
    """Pipeline: the points meeting every condition (every step-th of them) written as an
    uncompressed LAS 1.4 file, point format 6, with the extra dimensions as float64, for
    `lasraw.read` to load quickly (no laspy in QGIS; CSV is too slow for millions of points)."""
    stages = [{"type": "readers.las", "filename": str(src)}, *_conditions(conditions)]
    if crop:  # only the points inside these polygons (WKT)
        stages.append({"type": "filters.crop", "polygon": list(crop)})
    if step > 1:
        stages.append({"type": "filters.decimation", "step": int(step)})
    stages.append(
        {
            "type": "writers.las",
            "filename": str(dst),
            "minor_version": 4,
            "dataformat_id": 6,
            "scale_x": 0.001,
            "scale_y": 0.001,
            "scale_z": 0.001,
            "offset_x": "auto",
            "offset_y": "auto",
            "offset_z": "auto",
            # (PDAL refuses an empty list)
            **({"extra_dims": ",".join(f"{d}=double" for d in extra)} if extra else {}),
        }
    )
    return stages


def pulses(src: str, dst: str) -> list:
    """Pipeline: a few million neighbouring points with their times and scan angles (runner.pulses)."""
    from .lasheader import read_header

    h = read_header(src)
    reader = {"type": "readers.las", "filename": str(src), "count": 3_000_000}
    if h.copc and h.point_count > 3_000_000:
        share = (3_000_000 / h.point_count) ** 0.5 / 2
        box = []
        for i in (0, 1):
            mid, half = (h.mins[i] + h.maxs[i]) / 2, (h.maxs[i] - h.mins[i]) * share
            box.append(f"[{mid - half:.3f},{mid + half:.3f}]")
        reader = {"type": "readers.copc", "threads": ONE, "filename": str(src), "bounds": f"({','.join(box)})"}
    out = points_las(src, [], dst)
    return [reader, *out[1:]]


def _conditions(conditions) -> list:
    """filters.range stages, one per condition, so they are all required (AND). (Ranges of one
    dimension inside a single filters.range are ORed by PDAL, which is not what is meant here.)"""
    if isinstance(conditions, str):
        conditions = [conditions]
    return [{"type": "filters.range", "limits": c} for c in conditions if c]


def grid(src: str, spec: GridSpec, outputs: dict, conditions, dimension: str = "Z"):
    """Pipeline: points meeting every condition (PDAL ranges, e.g. "Classification[2:2]") into
    rasters of `dimension` on the run's grid. outputs is {output_type: path}, e.g.
    {"mean": a, "count": b}.

    A point counts in the cells whose centre is within half a cell's diagonal of it (no window
    filling), so empty cells stay empty and gaps are filled later, on purpose, by `grids.fill_gaps`."""
    radius = round(spec.cell * 0.7072, 6)
    stages = [{"type": "readers.las", "filename": str(src)}, *_conditions(conditions)]
    for output_type, path in outputs.items():
        stages.append(
            {
                "type": "writers.gdal",
                "filename": str(path),
                "dimension": dimension,
                "output_type": output_type,
                "resolution": spec.cell,
                "radius": radius,
                "window_size": 0,
                "origin_x": spec.xmin,
                "origin_y": spec.ymin,
                "width": spec.width,
                "height": spec.height,
                "data_type": "float32",
                "nodata": NODATA,
                "gdaldriver": "GTiff",
                "gdalopts": "COMPRESS=DEFLATE",
            }
        )
    return stages


HAG = "HeightAboveGround"
GROUND_ONLY = f"Classification[{GROUND}:{GROUND}]"
NOT_NOISE = f"Classification![{NOISE}:{NOISE}]"
NOT_GROUND = f"Classification![{GROUND}:{GROUND}]"


NO_GROUND, NO_GROUND_HAG = -1e7, 2000  # (no tree, roof or mast on a site is 2,000 ft or metres up)


def ground_for_heights(ground_tif: str, dst: str) -> str:
    """The ground raster for measuring heights from: two cells more at its edges (each the mean of its neighbours), so
    a point on the last known cell isn't mixed with an empty one, and far below everything where it isn't known."""
    import numpy as np

    from . import rasterops as ro
    from .grids import Grid

    g = Grid.read(ground_tif)
    z = np.where(g.filled, g.values, np.nan).astype(float)
    for _ in range(2):
        near = [ro.shifted(z, dr, dc, np.nan) for dr, dc in ro.N8]
        n = sum(np.isfinite(a) for a in near)
        mean = sum(np.nan_to_num(a) for a in near) / np.maximum(n, 1)
        z = np.where(np.isfinite(z), z, np.where(n > 0, mean, np.nan))
    Grid(g.spec, np.where(np.isfinite(z), z, NO_GROUND)).write(dst, "The ground, for measuring heights from")
    return str(dst)


def hag(src: str, dst: str, ground_tif: str):
    """Pipeline: add HeightAboveGround (from the blended ground raster as `ground_for_heights` writes it,
    filters.hag_dem) to a working copy. A point where no ground is known gets 0, as a ground point does: PDAL mixes a
    raster's empty cells in as -9999, which gave points thousands of feet, and trees of them (261219)."""
    return [
        {"type": "readers.las", "filename": str(src)},
        {"type": "filters.hag_dem", "raster": str(ground_tif)},
        {"type": "filters.assign", "value": f"HeightAboveGround = 0 WHERE HeightAboveGround > {NO_GROUND_HAG}"},
        {"type": "writers.las", "filename": str(dst), "minor_version": 4, "forward": "all", "extra_dims": "all"},
    ]


def points(src: str, conditions, dims: list, csv_path: str | None = None):
    """Pipeline: the points meeting every condition; with csv_path, written as CSV (writers.text)
    for the pdal command, whose results can't come back into Python otherwise."""
    stages = [{"type": "readers.las", "filename": str(src)}, *_conditions(conditions)]
    if csv_path:
        stages.append(
            {
                "type": "writers.text",
                "filename": str(csv_path),
                "format": "csv",
                "order": ",".join(f"{d}:4" for d in dims),
                "keep_unspecified": False,
                "write_header": True,
            }
        )
    return stages


@dataclass(frozen=True)
class LabelRules:
    """How points are classed in the labelled clouds (heights in the CRS's units)."""

    low_max: float  # vegetation below this is low (3)
    medium_max: float  # below this medium (4), above high (5)
    building_min: float  # points of a footprint at least this high are building (6)
    tree_min: float  # points of a crown at least this high carry its TreeID
    wall_min: float = 0.0  # in a wall's column, points from this height up are building (6); 0: not used


@dataclass(frozen=True)
class Slabs:
    """A raster of IDs in horizontal slabs: band k holds the IDs of points from bottom + k × step
    to bottom + (k + 1) × step above ground (the last band: everything above). Trees are labelled
    in 3D this way, so two crowns that interleave keep their own points (Fen 2026-12-06)."""

    path: str  # (or a list: one single-band file per slab)
    bottom: float
    step: float
    bands: int
    window: tuple | None = None  # (xmin, ymin, xmax, ymax): the slabs cover only this (elsewhere TreeID is 2D)


WALL = "WallCell"  # 1 in the cells where a wall stands (buildings.wall_cells); never written out
ROOF = "RoofTop"  # how high above the ground a building reaches there (buildings.roof_tops); never written out
STRUCT = "StructureCell"  # 1 where an upright structure that isn't a building stands; never written out


def _tree_slab_stages(id_rasters: dict, tree_slabs) -> list:
    """TreeID band by band from the tree slabs, each for its slab of heights (id_rasters gains TreeID)."""
    stages = []
    if tree_slabs is not None:
        if "TreeID" not in id_rasters:
            stages.append({"type": "filters.ferry", "dimensions": "=>TreeID"})
        id_rasters["TreeID"] = tree_slabs.path[0] if isinstance(tree_slabs.path, list | tuple) else tree_slabs.path
        box = ""
        if tree_slabs.window is not None:
            x0, y0, x1, y1 = tree_slabs.window
            box = f"X >= {x0:.3f} && X < {x1:.3f} && Y >= {y0:.3f} && Y < {y1:.3f} && "
        for k in range(tree_slabs.bands):
            lo = round(tree_slabs.bottom + k * tree_slabs.step, 4)
            hi = round(lo + tree_slabs.step, 4)
            where = box + f"{HAG} >= {lo}" + ("" if k == tree_slabs.bands - 1 else f" && {HAG} < {hi}")
            one_file = isinstance(tree_slabs.path, list | tuple)
            stages.append(
                {
                    "type": "filters.colorization",
                    "raster": str(tree_slabs.path[k] if one_file else tree_slabs.path),
                    "dimensions": f"TreeID:{1 if one_file else k + 1}:1.0",
                    "where": where,
                }
            )
    return stages


AT_A_BUILDING = (3, 4, 6)  # the classes kept where a building goes on past the boundary's line


def _and_over_the_line(stages: list, also: str) -> list:
    """The stages, and after them the points of another labelled cloud (also) taken in: the parts of buildings that
    stand past the boundary's line (site_clouds). Its low and medium points come too, since the foot of a wall seen
    from far off is classed so, inside the line as well; its ground, noise and trees over the roof don't."""
    stages[-1]["tag"] = "inside"
    return stages + [
        {"type": "readers.las", "filename": str(also), "tag": "past_the_line"},
        {
            "type": "filters.expression",
            "expression": " || ".join(f"Classification == {k}" for k in AT_A_BUILDING),
            "inputs": ["past_the_line"],
            "tag": "buildings",
        },
        {"type": "filters.merge", "inputs": ["inside", "buildings"]},
    ]


def final(
    smoothed: str,
    labelled: str,
    dst: str,
    ground_tif: str,
    id_rasters: dict,
    rules: LabelRules,
    tree_slabs=None,
    spacing: float = 0.04,
    crop: str | None = None,
    also: str | None = None,
):
    """Pipeline: the final ground-scan cloud (Fen 261215: "make the final cloud the smoothed"): the scan engine's
    smoothed copy (each scan's noise taken out, one scan per 3 cm spot), each point given the class of the nearest
    point of the labelled cloud (filters.neighborclassifier), its height above the same ground, and its
    BuildingID and TreeID from the same rasters as the labelled cloud. Points closer than `spacing` (the CRS's
    units; half an inch) to one already kept are left out: the same spot measured again adds nothing.
    crop: a polygon (WKT) outside which points are left out; also: as in label."""
    stages = [
        {"type": "readers.las", "filename": str(smoothed)},
        *([{"type": "filters.crop", "polygon": crop}] if crop else []),
        # points piled on one spot (a walk passing a wall again and again): one kept per half inch (Fen 261215)
        {"type": "filters.sample", "radius": float(spacing)},
        {"type": "filters.assign", "value": "Classification = 1"},
        {"type": "filters.hag_dem", "raster": str(ground_tif)},
        {"type": "filters.neighborclassifier", "k": 1, "candidate": str(labelled)},
    ]
    id_rasters = dict(id_rasters)
    for dim, tif in id_rasters.items():
        stages.append({"type": "filters.colorization", "raster": str(tif), "dimensions": f"{dim}:1:1.0"})
    stages += _tree_slab_stages(id_rasters, tree_slabs)
    assigns, extra = [], [f"{HAG}=float"]
    if "BuildingID" in id_rasters:
        assigns.append("BuildingID = 0 WHERE Classification != 6")
        extra.append("BuildingID=uint32")
    if "TreeID" in id_rasters:
        assigns.append(
            f"TreeID = 0 WHERE Classification == {GROUND} || Classification == {NOISE} || Classification == 6"
            f" || Classification == 1 || {HAG} < {rules.tree_min}"
        )
        extra.append("TreeID=uint32")
    if assigns:
        stages.append({"type": "filters.assign", "value": assigns})
    if also:
        stages = _and_over_the_line(stages, also)
    stages.append(
        {
            "type": "filters.stats",
            "dimensions": "Classification",
            "enumerate": "Classification",
            "count": "Classification",
        }
    )
    stages.append({"type": "writers.copc", "filename": str(dst), "forward": "all", "extra_dims": ",".join(extra)})
    return stages


def label(
    src: str,
    dst: str,
    id_rasters: dict,
    rules: LabelRules,
    tree_slabs: Slabs | None = None,
    wall_cells=None,
    structures=None,
    roof_tops=None,
    crop: str | None = None,
    also: str | None = None,
):
    """Pipeline: the labelled cloud. IDs sampled from rasters (filters.colorization; TreeID band by
    band from tree_slabs, each for its slab of heights), classes set by height and IDs
    (filters.assign), written as COPC with TreeID / BuildingID (uint32). crop: a polygon (WKT) outside which points
    are left out; also: another labelled cloud, whose points at buildings are taken in (_and_over_the_line)."""
    stages = [{"type": "readers.las", "filename": str(src)}]
    if crop:
        stages.append({"type": "filters.crop", "polygon": crop})
    id_rasters = dict(id_rasters)
    for dim, tif in id_rasters.items():
        stages.append({"type": "filters.colorization", "raster": str(tif), "dimensions": f"{dim}:1:1.0"})
    walls = bool(wall_cells) and "BuildingID" in id_rasters and rules.wall_min > 0
    if walls:
        stages.append({"type": "filters.colorization", "raster": str(wall_cells), "dimensions": f"{WALL}:1:1.0"})
    if roof_tops and "BuildingID" in id_rasters:
        stages.append({"type": "filters.colorization", "raster": str(roof_tops), "dimensions": f"{ROOF}:1:1.0"})
    if structures:
        stages.append({"type": "filters.colorization", "raster": str(structures), "dimensions": f"{STRUCT}:1:1.0"})
    stages += _tree_slab_stages(id_rasters, tree_slabs)
    r = rules
    assigns = [
        f"Classification = 3 WHERE Classification == 1 && {HAG} < {r.low_max}",
        f"Classification = 4 WHERE Classification == 1 && {HAG} >= {r.low_max} && {HAG} < {r.medium_max}",
        f"Classification = 5 WHERE Classification == 1 && {HAG} >= {r.medium_max}",
    ]
    extra = [f"{HAG}=float"]
    if "BuildingID" in id_rasters:
        assigns += [
            f"Classification = 6 WHERE BuildingID > 0 && {HAG} >= {r.building_min} && Classification != {NOISE}"
            f" && Classification != {GROUND}",
            *(
                [  # the foot of a wall: below the building height, but in a column that runs unbroken up it
                    f"Classification = 6 WHERE BuildingID > 0 && {WALL} > 0 && {HAG} >= {r.wall_min}"
                    f" && {HAG} < {r.building_min} && Classification != {NOISE} && Classification != {GROUND}"
                ]
                if walls
                else []
            ),
            *(
                [
                    f"Classification = 5 WHERE Classification == 6 && {ROOF} > 0 && {HAG} > {ROOF}"
                ]  # a tree over a roof
                if roof_tops
                else []
            ),
            "BuildingID = 0 WHERE Classification != 6",
        ]
        extra.append("BuildingID=uint32")
    if structures:  # a fence or freestanding wall (Fen 261213): unclassified (1), never part of a tree
        assigns.append(
            f"Classification = 1 WHERE {STRUCT} > 0 && {HAG} >= {r.wall_min} && Classification != {NOISE}"
            f" && Classification != {GROUND} && Classification != 6"
        )
    if "TreeID" in id_rasters:
        assigns.append(
            f"TreeID = 0 WHERE Classification == {GROUND} || Classification == {NOISE} || Classification == 6"
            f" || Classification == 1 || {HAG} < {r.tree_min}"
        )
        extra.append("TreeID=uint32")
    stages.append({"type": "filters.assign", "value": assigns})
    if also:
        stages = _and_over_the_line(stages, also)
    stages.append(
        {
            "type": "filters.stats",
            "dimensions": "Classification",
            "enumerate": "Classification",
            "count": "Classification",
        }
    )
    if str(dst).lower().endswith(".copc.laz"):
        stages.append({"type": "writers.copc", "filename": str(dst), "forward": "all", "extra_dims": ",".join(extra)})
    else:  # a working file (it may come out empty, which a COPC file can't be)
        out = {"type": "writers.las", "filename": str(dst), "minor_version": 4, "forward": "all"}
        stages.append({**out, "extra_dims": ",".join(extra)})
    return stages


def self_test(work: str, units: CrsUnits):
    """Pipeline for the Environment check: a made-up flat cloud (readers.faux) through every
    stage the ground step uses, written to work/selftest.laz."""
    return [
        {"type": "readers.faux", "mode": "random", "count": 20000, "bounds": "([0,100],[0,100],[0,1])"},
        *clean_and_ground("unused", f"{work}/selftest.laz", units, SCAN_SMRF)[1:],
    ]
