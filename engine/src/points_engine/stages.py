"""Every stage of the engine, registered once (docs/ARCHITECTURE.md §4.2).

A stage is a `StageKind`: its name, the module that does the work, the earlier stages it reads,
the arguments it is run with, the numbers it shows, and the picture to look at. The runner runs
whatever is registered, in the order registered, so **a new stage is one `register` call**: no
edit to the runner, the job record or the panel.

A stage is out of date when what it was made from changed: a result it `reads`, a file it `needs` that no stage
makes, or the settings in its `args` (content.py). Keep `reads` in step with what the module opens (a test compares
the two).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .scan import config as C

# what a stage belongs to (the panel groups by this; add-ons are never run unless asked for)
BUILD, PLACE, CLEAN, OUTPUT, ADDON = "build", "place", "clean", "output", "add-on"


@dataclass(frozen=True)
class StageKind:
    """One step of the engine."""

    name: str  # also its folder in the work folder, and its done marker's folder
    module: str  # points_engine.scan.<module>
    title: str  # what it does, in plain words (the panel and the record show this)
    reads: tuple = ()  # earlier stages whose results it opens
    args: Callable = field(default=lambda a, c: [], repr=False)  # (run options, config) -> argv
    done_file: str | None = None  # its done marker, when not <name>/DONE.json
    show: tuple = ()  # the numbers of its DONE.json worth showing
    picture: str | None = None  # a picture it writes that should be looked at
    group: str = BUILD
    optional: bool = False  # may be skipped with a reason and nothing after it waits
    needs: tuple = ()  # files it opens that no stage makes (patterns in the work folder)


_REGISTRY: dict[str, StageKind] = {}


def register(kind: StageKind) -> StageKind:
    """Add a stage. Everything it reads must be registered before it."""
    if kind.name in _REGISTRY:
        raise ValueError(f"stage '{kind.name}' is registered twice")
    for r in kind.reads:
        if r not in _REGISTRY:
            raise ValueError(f"stage '{kind.name}' reads '{r}', which isn't registered before it")
    _REGISTRY[kind.name] = kind
    return kind


def all_stages() -> list[StageKind]:
    """Every stage, in running order."""
    return list(_REGISTRY.values())


def get(name: str) -> StageKind:
    """The stage of that name (KeyError with the known names otherwise)."""
    try:
        return _REGISTRY[name]
    except KeyError:
        raise KeyError(f"unknown stage '{name}'. Stages: {', '.join(_REGISTRY)}") from None


def names() -> list[str]:
    """Every stage's name, in running order."""
    return list(_REGISTRY)


def _lever(c):
    return ["--lever-arm", *map(str, c["lever_arm"])] if c.get("lever_arm") else []


def _raw(a, c):
    return ["--raw", str(a.raw)] if getattr(a, "raw", None) else []


# ----------------------------------------------------------------------------- the stages
# Building one scan from a recording.
register(
    StageKind(
        "ingest", "ingest", "Reading the recording", (), lambda a, c: ["--raw", str(a.raw)], show=("lidar", "images")
    )
)
register(
    StageKind("masks", "masks", "Masking the scanner in the photos", ("ingest",), picture="masks/check_left.jpg")
)
register(
    StageKind(
        "person_masks",
        "person_masks",
        "Masking people in the photos",
        ("ingest", "masks"),
        lambda a, c: C.args_for(c, "person_masks"),
        "masks/person_report.json",
        ("frames_with_person_pixels",),
        optional=True,
    )
)
register(
    StageKind(
        "trajectory",
        "trajectory",
        "Working out the walking path",
        ("ingest",),
        show=("path_length_m", "vs_reference"),
        picture="trajectory/topview.png",
    )
)
register(
    StageKind(
        "georeference",
        "georeference",
        "Levelling the path and placing it with GPS",
        ("ingest", "trajectory"),
        lambda a, c: ["--out-epsg", str(c["epsg"])] + _lever(c),
        show=("used", "residual_used_horizontal_m"),
        picture="georeference/residuals.png",
        group=PLACE,
    )
)
# GNSS post-processing, tested against the lidar path; informs, never makes things worse
register(
    StageKind(
        "ppk",
        "ppk",
        "Post-processing the GPS",
        ("ingest", "trajectory", "georeference"),
        lambda a, c: ["--raw", str(a.raw)] + _lever(c),
        show=("dgps_baseline_residual_median_m", "accepted_source"),
        group=PLACE,
        optional=True,
    )
)
register(
    StageKind(
        "refine",
        "refine",
        "Lining the cameras up with the lidar",
        ("ingest", "masks", "trajectory"),
        show=("time_offset_s", "cam_rot_deg"),
    )
)
register(
    StageKind(
        "cloud",
        "colorize",
        "Building and colouring the points",
        ("ingest", "masks", "trajectory", "georeference", "refine"),
        show=("points_coloured", "coloured_fraction"),
        picture="cloud/topview.png",
    )
)
# Cleaning. "As measured" is what classification reads: strays out, nothing moved (§5.4).
register(
    StageKind(
        "asmeasured",
        "asmeasured",
        "Removing stray points (nothing moved)",
        ("cloud",),
        show=("points_in", "strays_removed", "points_out"),
        group=CLEAN,
    )
)
register(
    StageKind(
        "clean",
        "clean",
        "Removing stray points and smoothing",
        ("cloud",),
        show=("outliers_removed", "smoother", "wall_thickness_cm_before_after"),
        group=CLEAN,
    )
)
# Placement from USGS 3DEP airborne lidar (the default where tiles exist); the exports use it
# if it passes its checks, else the GNSS placement.
register(
    StageKind(
        "align3dep",
        "align_3dep",
        "Fitting the scan to airborne lidar",
        ("georeference", "clean"),
        lambda a, c: ["--raw", str(a.raw)],
        show=("accepted", "shift_from_gnss_m"),
        picture="align3dep/overlay.png",
        group=PLACE,
        optional=True,
        needs=("3dep/*.la[sz]", "reference/*"),
    )
)
register(
    StageKind(
        "dem",
        "dem_height",
        "Taking the height from a DEM",
        ("georeference", "clean", "align3dep"),
        lambda a, c: ["--dem", c["dem"]] + _raw(a, c),
        show=("accepted", "up_ft"),
        group=PLACE,
        optional=True,
    )
)
# Transform points carry no height: for a scan placed by them it comes from the airborne ground.
register(
    StageKind(
        "tiesheight",
        "ties_height",
        "Taking the height from the airborne ground",
        ("ingest", "trajectory", "clean"),
        show=("accepted", "up_ft", "ground_points_compared"),
        group=PLACE,
        optional=True,
        needs=("ties/placement.json", *("3dep/*.la[sz]", "reference/*")),
    )
)
register(
    StageKind(
        "export",
        "export_geo",
        "Writing the map files",
        ("georeference", "cloud", "asmeasured", "clean", "align3dep", "dem", "tiesheight"),
        _raw,
        show=("placement", "crs"),
        group=OUTPUT,
        needs=("ties/placement.json",),
    )
)
# Add-ons: nothing in the main workflow waits on these (§5.6).
register(
    StageKind(
        "planes",
        "planes",
        "Finding flat surfaces",
        ("clean",),
        lambda a, c: ["--max-planes", "200"],
        show=("patches",),
        picture="planes/patches.png",
        group=ADDON,
    )
)
register(
    StageKind(
        "mesh",
        "mesh",
        "Building the mesh",
        ("cloud", "clean", "planes"),
        lambda a, c: C.args_for(c, "mesh"),
        show=("triangles_kept", "peak_memory_gb"),
        group=ADDON,
    )
)
# the texture uses the splat dataset's straightened photos and masks, so it comes after
register(
    StageKind(
        "splat_dataset",
        "export_colmap",
        "Preparing photos for splats",
        ("ingest", "masks", "person_masks", "trajectory", "georeference", "refine", "cloud"),
        lambda a, c: C.args_for(c, "splat_dataset"),
        show=("images", "views"),
        group=ADDON,
    )
)
register(
    StageKind(
        "textured",
        "texture",
        "Texturing the mesh from the photos",
        ("cloud", "mesh", "splat_dataset"),
        lambda a, c: C.args_for(c, "texture"),
        show=("texel_cm", "texels_seen_by_photos"),
        group=ADDON,
    )
)
register(
    StageKind(
        "splats",
        "splats",
        "Training the splat (Brush)",
        ("splat_dataset",),
        lambda a, c: ["--brush", str(a.brush)] + C.args_for(c, "splats"),
        show=("ply_mb", "held_out_quality"),
        group=ADDON,
        optional=True,
    )
)
register(
    StageKind(
        "splats_trimmed",
        "trim_splats",
        "Trimming the splat",
        ("cloud", "splats"),
        done_file="splats/trim_report.json",
        show=("kept", "removed_too_big"),
        group=ADDON,
        optional=True,
    )
)
# copies of the local deliverables in feet (Fen, 2026-12-06); the metre files stay
register(
    StageKind(
        "feet",
        "to_feet",
        "Writing copies in feet",
        ("clean", "mesh", "textured", "splats", "splats_trimmed"),
        show=("files",),
        group=ADDON,
    )
)
