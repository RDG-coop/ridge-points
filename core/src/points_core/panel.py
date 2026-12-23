"""The Ridge Points panel, described once (as Ridge's is): its sections, the fields in each, their
labels, tips and units, and how the values become the run's settings. The QGIS plugin draws it
(qgis/ridge_points/dock.py with panel_qt.py, copied from Ridge's).

Values are kept in the feet (or inches) Fen works in and shown with their unit; the run converts
them (`site_settings`). Field and OptionsView have the same shape as Ridge's (ridge_core.panel), so
Ridge's form renderer draws them unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .pipelines import FT

# ---------------------------------------------------------------------------- Ridge's form model


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    type: str  # "float", "int", "bool", "str", "choice", "button" (its key the action), "note"
    tip: str = ""
    min: float = 0.0
    max: float = 1e6
    step: float = 0.1
    decimals: int = 2
    group: str = ""  # drawn inside a collapsed section with this title
    depends: str = ""  # shown only when this bool field is on, or "key=a|b"
    choices: tuple = ()  # for "choice": ((value, label), ...)
    unit: str = ""  # shown after the label
    heading: str = ""
    buttons: tuple = ()
    beside: str = ""
    inherited: bool = False
    note: str = ""  # a short line shown under the input (Fen 261213: notes under the inputs, not in brackets)


@dataclass
class OptionsView:
    """What a section shows: fields (with values) and lines of text."""

    fields: list = field(default_factory=list)  # [(Field, value)]
    summary: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    buttons: list = field(default_factory=list)
    sublist: str = ""
    disabled: set = field(default_factory=set)
    length: str = "ft"


LABELS: dict = {}
TIPS: dict = {}
FIELD_ICONS: dict = {}
UNITS: dict = {}


def with_unit(label: str, unit: str, length: str = "ft") -> str:
    """'Smallest DBH' and 'in' → 'Smallest DBH (in)'."""
    u = length if unit == "L" else unit
    return f"{label} ({u})" if u else label


def field_label(f, length: str = "ft") -> str:
    """A field's label with its unit."""
    return with_unit(f.label, f.unit or UNITS.get(f.key, ""), length)


def depends_met(f, values: dict) -> bool:
    """Is field f shown, given the other fields' values? ("key": that bool on; "key=a|b": one of those.)"""
    if not f.depends:
        return True

    def one(cond):
        key, eq, wanted = cond.partition("=")
        if key not in values:
            return True
        return bool(values[key]) if not eq else str(values[key]) in wanted.split("|")

    return any(all(one(c) for c in alt.split("&")) for alt in f.depends.split(";"))


def drawn_last(group: str) -> bool:
    """Advanced sections go at the bottom."""
    return group.split(" (")[0] == "Advanced"


def grouped(fields) -> list:
    """[(group title, [(Field, value) ...])] in order, "" first."""
    out: dict = {"": []}
    for f, v in fields:
        out.setdefault(f.group, []).append((f, v))
    return [(g, fs) for g, fs in out.items() if fs or not g]


def one_line(lines) -> tuple:
    """Several info lines as one (the first, with "…" when there are more; all of them for hover)."""
    lines = [str(x) for x in lines if str(x).strip()]
    if not lines:
        return "", ""
    return (lines[0] + ("  …" if len(lines) > 1 else "")), "\n".join(lines)


# ---------------------------------------------------------------------------- the panel


FOREST_CHOICES = (("trunks", "By trunk size (estimate)"), ("points", "Followed through the points"))
WALL_CHOICES = (
    ("roof", "Straight down from the roof's edge"),
    ("scan", "From the ground-based scan (experimental)"),
)


@dataclass(frozen=True)
class Section:
    """A caret in the panel. parent: the caret it sits inside ("" = the panel itself). check: the
    setting its title's check box switches (Buildings, Trees: whether that part is run). built:
    False for a part shown so its place is settled, with nothing behind it yet."""

    key: str
    title: str
    hint: str = ""
    parent: str = ""
    check: str = ""
    built: bool = True


# The steps Fen set out on 2026-12-19, in the order they are done, one open at a time (as in Ridge): Inputs,
# Optional Processes, Assess Inputs, Run, Results, Post Processing; then Advanced, with the diagnostics and the
# dependencies. A step that is complete has a green check after its title; one that needs something, a caution sign.
SECTIONS = (
    Section("inputs", "Step 1: Inputs", "The project's folder and code, the boundary, and the scans."),
    Section(
        "scans",
        "Ground Scan(s)",
        "Raven recordings (their folders: each is built into a coloured, placed point cloud first) and point "
        "clouds you already have. One or more; they are used together.",
        parent="inputs",
    ),
    Section(
        "site",
        "Airborne Scan(s)",
        "The state's or USGS's airborne lidar of the site: where the ground scans are held to in position and "
        "height, and where roofs and treetops are seen.",
        parent="inputs",
    ),
    Section(
        "settings",
        "Settings",
        "The coordinate system the work is done in, and the detailed settings.",
        parent="inputs",
    ),
    Section("inputs_adv", "Advanced", "Settings you rarely need to change.", parent="settings"),
    Section(
        "optional",
        "Step 2: Optional Processes",
        "What is made from the scans beyond the placed, merged points: tick the ones to run.",
    ),
    Section(
        "elements",
        "Categorize Elements (Experimental)",
        "Find the buildings and trees and label their points. Off: only the ground is found.",
        parent="optional",
        check="elements",
    ),
    Section(
        "buildings",
        "Buildings",
        "Roofs from the airborne scan (roofer); walls down to the ground.",
        parent="elements",
        check="buildings",
    ),
    Section(
        "trees",
        "Trees",
        "Traced from the trunk up where your scans cover them well; the airborne canopy elsewhere.",
        parent="elements",
        check="trees",
    ),
    Section(
        "elements_adv",
        "Advanced",
        "Settings for buildings and trees you rarely need to change.",
        parent="elements",
    ),
    Section(
        "run_photo",
        "Ground Photo",
        "A map picture of the ground from straight above, made from the scanner's own photos, as the last step of a "
        "run. Off: make it any time under Step 6 › D.",
        parent="optional",
        check="ground_photo",
    ),
    Section(
        "mesh",
        "Mesh (Experimental)",
        "A surface mesh of each ground scan built from a recording (the engine's mesh stage). Slow, and the "
        "least finished of the outputs: buildings come out well, thin things and plants poorly.",
        parent="optional",
        check="mesh",
    ),
    Section(
        "splat",
        "Gaussian Splat (Experimental)",
        "A Gaussian splat of each ground scan built from a recording, trained by the Brush program. Needs "
        "Brush and a graphics card; slow.",
        parent="optional",
        check="splat",
    ),
    Section(
        "assess",
        "Step 3: Assess Inputs",
        "Look at the inputs before anything is run: what each scan has (GPS and how good, its size, its "
        "coordinate system), how each will be placed, how each recording was walked, and anything needed from you.",
    ),
    Section("run", "Step 4: Run", "What to do next, Run, and how far it is."),
    Section("results", "Step 5: Results", "Where the files are, and loading them."),
    Section(
        "post",
        "Step 6: Post Processing",
        "In order (Fen 261220): A, single scans put in or nudged; B, the merged ground scan put in place; C, what "
        "was found coloured and fixed, then run again.",
    ),
    Section(
        "locate",
        "A. Locate individual scans",
        "Put any built scan where your transform points say (one the merge left out, one that sits a little off, or "
        "a new site with no place on the map yet); look at it on the map, and merge again.",
        parent="post",
    ),
    Section(
        "adjust",
        "B. Adjust merged ground scan",
        "Nudge the merged ground scan into place with transform points, or shear it to the airborne ground. Every "
        "scan in it moves together.",
        parent="post",
    ),
    Section(
        "categories",
        "C. Adjust categories",
        "Colour the clouds, merge or reassess trees, draw buildings; then run again so the ground, buildings and "
        "trees follow the scans as they now are.",
        parent="post",
    ),
    Section(
        "photo",
        "D. Ground photo",
        "A map picture of the ground, seen from straight above, made from the scanner's own photos.",
        parent="post",
    ),
    Section("advanced", "Advanced", "Diagnostics, updating the plugin, and what it needs on this computer."),
    Section(
        "report",
        "Diagnostics",
        "Versions, inputs, settings, what is running now, and what the last run did, skipped and warned about.",
        parent="advanced",
    ),
    Section(
        "needs",
        "Dependencies",
        "What Ridge Points uses on this computer, and anything that is missing, with how to install it.",
        parent="advanced",
    ),
    Section(
        "upkeep",
        "Working files",
        "What is kept after a run: what was made on the way is deleted when a run finishes, unless you keep it.",
        parent="advanced",
    ),
)
TOPS = tuple(x.key for x in SECTIONS if not x.parent)  # only one of these is open at a time
OPEN = ("inputs", "scans", "site", "elements")  # the carets open at first
DONE, CAUTION = "\u2705", "\u26a0\ufe0f"  # the green check box and the caution sign after a title
NOT_BUILT = "Not in the panel yet: its place is kept here. The scan engine has the stages for it."
PHOTO_NOTE = (
    "Made last in a run, from Raven recordings: a GeoTIFF beside the final ground scan, and a layer, Ground photo. "
    "A few minutes, and only when the scans or the ground changed."
)
MESH_NOTE = (
    "Experimental. A surface mesh of each scan built from a Raven recording, in feet, in the scan's own local "
    "coordinates (for Blender, not for the map). Buildings come out well, thin things and plants poorly. A few "
    "minutes a scan, and 6 to 7 GB of memory. Ticked after the scans are built, it is made from them as they are."
)
SPLAT_NOTE = (
    "Experimental. A Gaussian splat of each scan built from a Raven recording, trained from its photos by Brush, "
    "in feet, in the scan's own local coordinates (Blender 5.3 opens it). It needs Brush and a graphics card; an "
    "Apple silicon Mac's is meant to work, and is untried. At full quality a scan takes about 40 minutes on a fast "
    "NVIDIA card."
)


def project_folders(project: str, code: str) -> dict:
    """Where a project's files go, from its folder and code (Fen 2026-12-12; the names of contract 6.0, 261220): the
    built ground scans in "Lidar Ground Scan_<code>", everything found from the airborne scan in
    "Lidar Air Scan_<code>" (`layout`). Empty strings while the folder isn't chosen."""
    from .layout import folders

    return folders(project, code)


S_FRAMES = {
    "raystudio": "RayStudio's export",
    "local": "Ridge Points' local-feet file",
}  # what S points are picked on

MESH_CHOICES = (("10", "Coarse (quick, light)"), ("11", "Standard"), ("12", "Fine (about 4 times the memory)"))
SPLAT_CHOICES = (
    ("quick", "Quick look (7,000 steps)"),
    ("standard", "Standard (20,000 steps, for a laptop)"),
    ("full", "Full (30,000 steps)"),
)
SPLAT_SETTINGS = {  # what each choice asks of the engine (its presets, and a short one to look at first)
    "quick": {
        "splat_dataset": {"views": "center", "width": 960, "height": 1280, "sky_level": 0},
        "splats": {"steps": 7000, "max_resolution": 960, "max_splats": 1_000_000},
    },
    "standard": {
        "splat_dataset": {"views": "center", "width": 960, "height": 1280, "sky_level": 0},
        "splats": {"steps": 20000, "max_resolution": 1280, "max_splats": 1_500_000},
    },
    "full": {
        "splat_dataset": {"views": "center,down", "width": 1200, "height": 1600, "sky_level": 0},
        "splats": {"steps": 30000, "max_resolution": 1600, "max_splats": 3_000_000},
    },
}


def product_settings(values: dict) -> dict:
    """What the engine makes the mesh and the splat with, from the panel's values (only for those ticked)."""
    val = {**DEFAULTS, **{k: v for k, v in values.items() if v is not None}}
    out = {}
    if val["mesh"]:
        out["mesh"] = {"depth": int(val["mesh_detail"]), "float_above": 1.5 if val["mesh_floaters"] else 0}
        if val["mesh_texture"]:
            out["textured"] = True
            out["texture"] = {"triangles": 600_000, "size": 4096, "stride": 3}
            out["splat_dataset"] = SPLAT_SETTINGS["standard"]["splat_dataset"]
    if val["splat"]:
        out.update(SPLAT_SETTINGS[val["splat_quality"]])
        out["refine"] = bool(val["splat_refine"])
    return out


FIELDS = {
    "mesh": (
        Field("mesh_detail", "Detail", "choice", "How fine a surface the mesh is built to", choices=MESH_CHOICES),
        Field(
            "mesh_texture",
            "Also a photo-textured copy",
            "bool",
            "A second, lighter mesh with the photos laid on it (OBJ with an image), sharper to look at. Adds some "
            "minutes.",
        ),
        Field(
            "mesh_floaters",
            "Leave out floating pieces",
            "bool",
            "Pieces that start more than 5 ft above the ground (bits of tree canopy, roof scraps) are dropped",
        ),
    ),
    "splat": (
        Field(
            "splat_quality",
            "Quality",
            "choice",
            "More steps and larger photos: sharper, slower",
            choices=SPLAT_CHOICES,
        ),
        Field(
            "splat_refine",
            "Refine the cameras first (COLMAP)",
            "bool",
            "Lines the photos up with each other before training: clearly sharper (Courtyard, 1.35 dB), and slow (up "
            "to two hours for a 6 minute walk). Needs COLMAP on this computer (on a Mac: brew install colmap); "
            "without it the splat is made without this, and the log says so.",
        ),
    ),
    "inputs_adv": (
        Field(
            "lever_arm",
            "GPS antenna from the lidar",
            "str",
            "Where the scanner's GPS antenna sits relative to its lidar: right, forward, up, in metres "
            "(the Raven as RDG measured it: 0 0.071 -0.008)",
            unit="m",
        ),
        Field(
            "s_frame",
            "S points picked on (unless said per scan)",
            "choice",
            "Where you clicked the S (source) points of your transform points: on RayStudio's own export of "
            "the scan, or on Ridge Points' own local-feet file of it",
            choices=tuple(S_FRAMES.items()),
        ),
        Field(
            "tight_shear",
            "Tight shear (imposed)",
            "bool",
            "Also press each ground scan's ground onto the reference ground at fine detail. This is imposed on "
            "the scan: use it only with a reference you trust (surveyed GPS points, or an airborne scan of a "
            "site not regraded since). On a regraded site it presses the new grading back onto the old",
        ),
        Field(
            "cut_doubled",
            "Leave out doubled passes",
            "bool",
            "Where a walk comes back to a place and its second pass puts the same wall somewhere else, leave "
            "the second pass out and build the points again. It removes data (the first pass is kept), and "
            "refuses when it would remove more than 40 % of the walk. On unless you untick it; unticking and Run New "
            "builds the scan whole again",
        ),
        Field(
            "path_correct",
            "Correct the walk's path where it doubles itself",
            "bool",
            "Where a walk comes back to a place more than 1 ft off, level its path by the scanner's gravity sensor "
            "and bend it so the two passes agree. It is kept only if the walls and ground it saw twice then agree "
            "at least as well as before. On by default: it does nothing to a walk that agrees with itself",
        ),
        Field(
            "shear_spacing",
            "Loose shear follows what is wider than",
            "float",
            "The loose shear is the last, automatic height correction: it follows only broad warp, so the "
            "scan's own grading is kept. Smaller follows the reference ground more closely; under 50 ft it "
            "would press new grading back onto an older airborne scan, so 50 ft is the least",
            50,
            400,
            10,
            0,
            unit="ft",
        ),
        Field(
            "anchor",
            "Main scan",
            "str",
            "The scan the others are fitted to. Empty: Ridge Points chooses the best-placed one and says why. "
            "Or type a recording's folder name",
            note="Empty: chosen for you.",
        ),
        Field(
            "blend_band",
            "Blend band",
            "float",
            "The distance over which the ground scans' ground fades into the airborne scan's ground category, "
            "measured in from the edge of the scans' dense ground. A scan's ground is least sure at its edge, "
            "where its points are sparse. The airborne scan is never changed. Wider is gentler; a part of the "
            "scan narrower than twice this never counts fully",
            5,
            200,
            1,
            0,
            unit="ft",
            note="The distance over which the ground scans' ground blends into the airborne scan's ground.",
        ),
        Field(
            "trust_state_ground",
            "Use the airborne scan's own ground",
            "bool",
            "An airborne scan comes with its ground found; off: find it again with SMRF (slow)",
        ),
    ),
    "buildings": (
        Field(
            "walls",
            "Walls",
            "choice",
            "Straight down from the roof's edge (simplest, follows the airborne scan's roof), or the walls your "
            "ground-based scan saw, with the roof reaching past them (experimental)",
            choices=WALL_CHOICES,
            depends="buildings",
        ),
        Field("roofer_status", "", "note", depends="buildings"),
        Field("install_roofer", "Install roofer", "button", "Download roofer (TU Delft) for this computer"),
    ),
    "trees": (
        Field(
            "min_dbh",
            "Smallest DBH",
            "float",
            "Thinner stems aren't counted as trees (Fen 2026-12-06: 2 in)",
            0.5,
            24,
            0.5,
            1,
            depends="trees",
            unit="in",
        ),
    ),
    "buildings_adv": (
        Field(
            "roof_join",
            "Straighten jogs under",
            "float",
            "Parallel roof edges closer than this become one edge (removes small jogs the points don't show)",
            0.5,
            20,
            0.5,
            1,
            unit="ft",
        ),
        Field(
            "roof_min_edge",
            "Shortest roof edge",
            "float",
            "Roof outline edges shorter than this are removed",
            1,
            30,
            0.5,
            1,
            unit="ft",
        ),
        Field(
            "roof_min_height",
            "Roof at least",
            "float",
            "Roof points are at least this high above the ground (lower roofs, like a porch, are left out)",
            2,
            30,
            0.5,
            1,
            unit="ft",
        ),
        Field(
            "overhang",
            "Overhang where not measured",
            "float",
            "Experimental walls: how far the roof reaches past a wall the scan didn't see",
            0,
            6,
            0.25,
            2,
            unit="ft",
            depends="walls=scan",
        ),
    ),
    "trees_adv": (
        Field(
            "forest_crowns",
            "Crowns in dense forest",
            "choice",
            "Where crowns touch all round, one tree's branches can't be told from the next one's. By trunk size: the "
            "canopy is shared out round the trunks your scan found, a bigger trunk taking more. Followed: each "
            "branch goes to the trunk its points lead to. Trees standing free are always followed",
            choices=FOREST_CHOICES,
        ),
        Field(
            "tree_detail",
            "Tree detail",
            "float",
            "How readily the airborne canopy is divided into trees. Higher: more, smaller trees (too high cuts one "
            "crown into several). Lower: fewer, wider trees. 1 is the usual; try 1.5 or 2 in dense woods. (It "
            "narrows the search window round each treetop, which foresters call the window size)",
            0.5,
            3,
            0.25,
            2,
            unit="×",
        ),
        Field(
            "max_lean",
            "Most a trunk leans",
            "float",
            "A trunk leaning more than this from upright isn't followed as one",
            5,
            75,
            1,
            0,
            unit="°",
        ),
        Field(
            "min_span",
            "A trunk rises at least",
            "float",
            "Shorter stems from the ground are kept as less sure trees (at least 5 ft)",
            4,
            30,
            0.5,
            1,
            unit="ft",
        ),
        Field(
            "trace_top",
            "Trunks followed up to",
            "float",
            "How high trunks are followed in the ground-based scan",
            10,
            100,
            1,
            0,
            unit="ft",
        ),
    ),
    "upkeep": (
        Field(
            "keep_working",
            "Keep working files",
            "bool",
            "Off (Fen 261220): after a run that finishes, everything not needed later is deleted: what was made on "
            "the way to the results, and from the ground scans' build the photos taken out of the recordings (they "
            "are taken out again if a textured mesh or a splat is asked for later). What locating scans, merging "
            "again and adding a mesh need is kept. On: all of it is kept, so the next run skips what hasn't changed",
        ),
    ),
    "run": (
        Field("clouds", "Write labelled clouds", "bool", "A copy of each cloud with classes, TreeID and BuildingID"),
    ),
}

CUT_LIMITS = (  # (feet, what it is called): Post Processing › A, Where a walk doubles itself (Fen 261221)
    (1.5, "1.5 ft (what a run does)"),
    (1.0, "1 ft"),
    (0.75, "9 in"),
    (0.5, "6 in"),
)


def doubled_text(walks: list) -> str:
    """Post Processing's line on how much each walk doubles itself where it returns: walks from engine.walks()."""
    if not walks:
        return "Once the scans are built, how far each walk doubles itself where it returns is said here."
    out = []
    for w in walks:
        if w.get("worst_ft") is None:
            out.append(f"{w['scan']}: its returns couldn't be measured")
            continue
        said = f"{w['scan']}: doubled up to {w['worst_ft']:g} ft where the walk returns"
        if w.get("cut"):
            said += f"; the later pass left out over {w.get('limit_ft', 1.5):g} ft ({w['cut']})"
        out.append(said)
    return ". ".join(out) + "."


DEFAULTS = {
    "lever_arm": "0 0.071 -0.008",
    "s_frame": "raystudio",
    "tight_shear": False,
    "path_correct": True,  # (Fen 261216: on by default; it acts only where a walk doubles itself by over 1 ft)
    "cut_doubled": True,  # (Fen 261216: on by default; untick it to keep every pass)
    "cut_ft": 1.5,  # where a return is doubled by more than this (feet), its later pass is left out (Post Processing)
    "anchor": "",
    "elements": True,
    "buildings": True,
    "walls": "roof",
    "roof_join": 3.0,
    "roof_min_edge": 6.0,
    "roof_min_height": 6.0,
    "overhang": 1.5,
    "trees": True,
    "min_dbh": 2.0,
    "max_lean": 40.0,
    "tree_detail": 1.0,
    "forest_crowns": "trunks",  # (Fen 261219: by default, with the other as an option)
    "min_span": 8.0,
    "trace_top": 40.0,
    "ground_photo": True,  # (Fen 261223: "Can you make it a default for a run? Keep in post also")
    "mesh": False,
    "mesh_detail": "11",
    "mesh_texture": False,
    "mesh_floaters": True,
    "splat": False,
    "splat_quality": "standard",
    "splat_refine": False,
    "clouds": True,
    "keep_working": False,  # (Fen 261219: "the working files should also be deleted upon successful run")
    "blend_band": 36.0,
    "trust_state_ground": True,
    "shear_spacing": 100.0,
}


def options(section: str, values: dict, roofer_line: str = "", hide: tuple = ()) -> OptionsView:
    """The fields of a section with their current values (hide: keys left out, such as an install
    button for something already installed)."""
    v = OptionsView()
    for f in FIELDS.get(section, ()):
        if f.key in hide:
            continue
        if f.type == "note":
            v.fields.append((f, roofer_line if f.key == "roofer_status" else ""))
        elif f.type == "button":
            v.fields.append((f, None))
        else:
            v.fields.append((f, values.get(f.key, DEFAULTS.get(f.key))))
    return v


def site_settings(values: dict):
    """The run's settings from the panel's values (feet and inches converted to metres)."""
    from .roofs import RoofSettings
    from .site import SiteSettings
    from .trees import TreeSettings
    from .trunks import TraceSettings

    val = {**DEFAULTS, **{k: v for k, v in values.items() if v is not None}}
    roofs = RoofSettings(
        walls=val["walls"],
        join_m=float(val["roof_join"]) * FT,
        min_edge_m=float(val["roof_min_edge"]) * FT,
        roof_min_m=float(val["roof_min_height"]) * FT,
        overhang_m=float(val["overhang"]) * FT,
    )
    trace = replace(
        TraceSettings(),
        min_dbh_in=float(val["min_dbh"]),
        max_lean_deg=float(val["max_lean"]),
        min_span_ft=float(val["min_span"]),
        top_ft=float(val["trace_top"]),
    )
    from .ground import GroundSettings
    from .pipelines import CleanSettings

    return SiteSettings(
        ground=GroundSettings(
            trust_state_ground=bool(val["trust_state_ground"]),
            band_m=float(val["blend_band"]) * FT,
            clean=CleanSettings(scan_outliers=not bool(val.get("scans_cleaned", False))),
        ),
        roofs=roofs,
        trace=trace,
        forest_crowns=val["forest_crowns"],
        trees=replace(TreeSettings(), split=1.0 / max(0.1, float(val["tree_detail"]))),
    )


def shorten_paths(text: str, home: str = "") -> str:
    """Paths made safe to paste into a GitHub issue (Fen 261216): the home folder becomes ~, a cloud drive's
    folder (which names the account) becomes <cloud drive>, and another person's home folder becomes ~."""
    import os

    home = home or os.path.expanduser("~")
    if home and home not in ("/", "~"):
        text = text.replace(home, "~")
    text = re.sub(r"~/Library/CloudStorage/[^/\n]+", "<cloud drive>", text)
    text = re.sub(r"/(Users|home)/[^/\s]+", "~", text)
    return re.sub(r"[A-Za-z]:\\Users\\[^\\\s]+", "~", text)


def diagnostics(values: dict, scans: dict, report_text: str, versions: dict) -> str:
    """The text "Copy diagnostics" copies: versions, inputs, settings and the last report."""
    lines = ["RidgePoints diagnostics"]
    lines += [f"{k}: {v}" for k, v in versions.items()]
    lines.append(f"Airborne scan: {scans.get('state') or '(none)'}")
    for i, s in enumerate(scans.get("ground", []), start=1):
        tie = (scans.get("ties") or {}).get(s)
        lines.append(f"Ground-based scan {i}: {s} (transform points: {tie or 'none'})")
    lines.append(f"Boundary: {'a layer' if scans.get('boundary') else '(the whole airborne scan)'}")
    lines.append(f"Output folder: {scans.get('out') or '(beside the airborne scan)'}")
    lines.append("Settings: " + ", ".join(f"{k}={values.get(k, DEFAULTS[k])}" for k in DEFAULTS))
    for i, s in enumerate(scans.get("recordings", []), start=1):
        tie = (scans.get("ties") or {}).get(s)
        on = (scans.get("tie_frames") or {}).get(s) or values.get("s_frame") or DEFAULTS["s_frame"]
        lines.append(f"Recording {i}: {s} (transform points: {f'{tie}, picked on {on}' if tie else 'none'})")
    if scans.get("recordings"):
        crs = scans.get("scan_crs") or "(the project's)"
        lines.append(f"Scans folder: {scans.get('scan_out') or '(not chosen)'}; CRS: {crs}")
    for line in scans.get("scan_notes", []):
        lines.append(f"  scans: {line}")
    lines.append("")
    lines.append("Last run's report:")
    lines.append(report_text or "(no run yet)")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- the status (what to do next)


def key_of(name: str) -> str:
    """A recording's name as the engine writes it (no spaces or signs), to match the two."""
    return re.sub(r"[^A-Za-z0-9]", "", Path(name).name).lower()


def located_text(name: str, got: dict) -> str:
    """What a preview of one scan's transform points found, in plain words."""
    unit = got.get("unit") or "ft"
    if got.get("problem") and not got.get("pairs"):
        return f"{name} can't be placed: {got['problem'].rstrip('.')}."
    off = ", ".join(f"S{p['name']} lands {p['off']:g} {unit} from D{p['name']}" for p in got.get("pairs") or [])
    said = [f"{name}: {off}."]
    if not got.get("ok"):
        return " ".join([*said, f"It can't be merged yet: {got.get('problem', '').rstrip('.')}."])
    if got.get("floor") is not None:
        how = "as you typed" if got.get("height") == "typed" else "from the airborne ground"
        said.append(f"Its floor or ground is at {got['floor']:,.1f} {unit} ({how}).")
    if got.get("walls_apart_cm") is not None:
        apart = got["walls_apart_cm"] / 30.48
        said.append(
            f"Where it and the merged scan both saw a wall, they are {apart:.1f} ft apart"
            + (" (few walls shared: look closely)." if got.get("walls_places", 0) < 5 else ".")
        )
    else:
        said.append("It shares no walls with the merged scan to check it by, so judge it by eye.")
    return " ".join(said)


def left_out_text(left: list, total: int) -> str:
    """Which recordings the results don't hold, in one line ("" when they hold them all)."""
    if not left:
        return ""
    total = max(total, len(left))
    return (
        f"{len(left)} of your {total} recordings {'is' if len(left) == 1 else 'are'} NOT in the results: "
        f"{', '.join(n for n, _why in left)}."
    )


def attention(st: dict) -> list:
    """The sections the status line's warning is about, with every section they sit in: a caution sign goes after
    their titles (Fen 261217: "can the text of the tab that the attention is needed under be bold?"; a sign in the
    place of the green check, 261219). Same st as next_step; gone_where says which list holds a missing file
    ("scans" or "site")."""
    if st.get("busy"):
        return []
    if st.get("missing"):
        key = "needs"
    elif st.get("gone"):
        key = st.get("gone_where") or "inputs"
    elif st.get("ask"):
        key = "assess"
    elif st.get("off_map"):
        return ["locate", "post"]
    elif st.get("left_out"):
        return ["scans", "inputs", "results", "locate", "post"]
    elif st.get("doubled"):
        key = "inputs_adv"
    elif st.get("heights"):
        key = "post"
    else:
        return []
    parent, out = {x.key: x.parent for x in SECTIONS}, []
    while key:
        out.append(key)
        key = parent.get(key)
    return out


def complete(st: dict) -> list:
    """The steps that are complete, for the green check after their titles (Fen 261219: "when each item is complete
    and ready to move to the rest"). A step is never checked before the ones it rests on. st as next_step, and:
    optional_needs (what a ticked process still lacks), loaded (the results are in the map)."""
    if st.get("gone") or not st.get("project") or not (st.get("airborne") or st.get("scans")):
        return []
    out = ["inputs"]
    if not st.get("optional_needs"):
        out.append("optional")
    done = bool(st.get("done")) and not st.get("partial")
    if st.get("ask"):
        return out
    if st.get("assessed") or done:
        out.append("assess")
    if done and not st.get("busy"):
        out.append("run")
        if st.get("loaded"):
            out.append("results")
            if not st.get("heights") and not st.get("doubled") and not st.get("left_out"):
                out.append("post")
    return out


def optional_needs(values: dict, recordings: int, roofer: bool, brush: bool) -> list:
    """What the ticked processes still lack, in plain words."""
    out = []
    if values.get("elements", True) and values.get("buildings", True) and not roofer:
        out.append("Buildings needs roofer: press Install roofer under Buildings.")
    for key, name in (("mesh", "Mesh"), ("splat", "Gaussian Splat")):
        if values.get(key) and not recordings:
            out.append(f"{name} is made only from Raven recordings, and there are none under Inputs.")
    if values.get("splat") and not brush:
        out.append("Gaussian Splat needs Brush: press Install Brush under Advanced › Dependencies.")
    return out


def next_step(st: dict) -> tuple:
    """The one line at the top of Step 4: Run (Fen 261213: "very easy to follow for a new user ... give step by
    step instructions, for the next step that's needed"), and whether it is a warning (drawn in red with a
    caution sign). st: busy, missing (essential things not installed), project, scans (how many ground scans
    and recordings), airborne (how many airborne tiles), gone (input files that aren't there any more),
    partial (a run left part way), done (a finished run's results exist), rerun (the merged scan was adjusted
    since), assessed, ask (what Assess said is needed before running), doubled ([(scan, ft)]: walks that
    double themselves), left_out ([(recording, why)]: not in the merged scan), recordings (how many),
    off_map (the scans are built and none has a place on the map yet),
    heights (the last run's ground scan disagrees with the airborne ground: how much, in words)."""
    if st.get("busy"):
        return "Running… (the bar shows how far; Pause or Stop below)", False
    if st.get("missing"):
        return (
            f"{' and '.join(st['missing'])} {'is' if len(st['missing']) == 1 else 'are'} missing: install "
            f"{'it' if len(st['missing']) == 1 else 'them'} under Advanced › Dependencies (opened below).",
            True,
        )
    if st.get("gone"):
        return f"{st['gone'][0]} isn't there any more: add it again under Inputs, or remove it.", True
    if not st.get("project"):
        return "Step 1: under Inputs, choose the project folder and give the project a short code.", False
    if not st.get("scans") and not st.get("airborne"):
        return (
            "Step 1: under Inputs › Ground Scan(s), press Add… and add your recordings (their folders) or point "
            "cloud files; or, under Airborne Scan(s), an airborne scan. Both together are best.",
            False,
        )
    if st.get("ask"):
        more = f"and {len(st['ask']) - 1} more: " if len(st["ask"]) > 1 else ""
        return f"Needed before running: {st['ask'][0]} ({more}see Step 3: Assess Inputs)", True
    if st.get("rerun"):
        return (
            "The merged ground scan was adjusted (or put back): press Run to find the ground, buildings and trees "
            "on it again.",
            False,
        )
    if st.get("partial"):
        return "A run was left part way: Resume carries on from there; Run New starts again.", False
    if st.get("off_map"):  # (Fen 261220: a new site, no GPS and no transform points yet)
        return (
            "The scans are built, but none has a place on the map yet: under Step 6 › A, select the merged scan, "
            "Transform points… › Pick on the map, Preview, then Remerge.",
            True,
        )
    if st.get("left_out"):  # (Fen 261219: one scan of five came back, "but didnt report that anywhere")
        return (
            f"{left_out_text(st['left_out'], st.get('recordings') or 0)} Why is in the report (Advanced). To add "
            "one, give it transform points under Step 6 › Locate individual scans: look at where it goes, then "
            "Remerge.",
            True,
        )
    if st.get("doubled"):  # (Fen 261215: two grounds in a section, from one walk; said only as a line)
        name, ft = st["doubled"][0]
        return (
            f"{name}'s walk doubles itself by up to {ft:g} ft where it comes back (two grounds, two walls): under "
            "Inputs › Settings › Advanced, tick Leave out doubled passes, then Run New.",
            True,
        )
    if st.get("heights"):  # (Fen 261215: the scans' heights 3 ft apart, and nothing said so)
        return (
            f"Done, but the ground scan's heights disagree with the airborne ground ({st['heights']}): under Step 6: "
            "Post Processing, press Shear to the airborne ground, then Run again.",
            True,
        )
    if st.get("done"):
        return (
            "Done: the files are under Step 5: Results. Fix trees or nudge the scan under Step 6: Post Processing.",
            False,
        )
    if not st.get("assessed"):
        if not st.get("airborne"):  # (it can run so, Fen 261219; but the download is free, and much surer)
            return (
                "No airborne scan yet: best add one (Step 1 › Airborne Scan(s) › Add… › Download from USGS, free). "
                "To go on with the ground scans alone, open Step 3: Assess Inputs and press Assess.",
                False,
            )
        return "Step 3: open Assess Inputs and press Assess (it runs nothing), then press Run.", False
    return "Ready: press Run.", False
