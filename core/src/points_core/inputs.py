"""Whatever is put in, made ready to work on: one airborne scan and the ground scans, all in one coordinate system,
in true lengths, with heights in the unit they say.

Fen 261219: "My hope is that the system can take anything on the spectrum from raw to processed and work on it from
where it's at." Each input is looked at and only what it still needs is done to it, in a copy; a finished file is
used as it is. In order:

1. airborne tiles: their coordinate system found (in the file, or on the QGIS layer), checked against where the
   points are; their heights' unit checked against the laser beams (`heights`); converted into the project's
   system; merged into one.
2. ground scans that are point clouds: converted the same way; placed by their transform points when they have
   them (from a scanner's own coordinates, in metres or feet, too); stood on the airborne ground when their heights
   are in another unit or system.

What can't be made ready stops the run before anything slow, saying what to do. No QGIS here: the panel's run and
the tests use the same code.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import adjust, checks, convert, heights
from .lasheader import fingerprint, read_header
from .layout import WORKING
from .units import NoCrs, degrees_outside

CHOOSE = "choose the target coordinate system under Settings (a projected one, in feet or metres), then run again"
OUTSIDE = 3.0  # degrees outside its coordinate system's own area: a neighbouring zone is fine, this isn't


@dataclass
class Ready:
    """What the run works on."""

    airborne: str
    ground: list = field(default_factory=list)
    cleaned: set = field(default_factory=set)  # of them, those the scan engine built (strays already out)
    smoothed: dict = field(default_factory=dict)  # ground scan: its smoothed copy


def beam_heights(path: str, units, out_dir: Path, runner) -> str | None:
    """The unit the file's heights are really in ("metre", "US survey foot"), when its laser beams show it isn't the
    one it says; else None. Looked at once (kept beside the converted copies)."""
    if units.degrees or units.horizontal.name not in convert.NAVD88:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = out_dir / f"{Path(path).name}.heights.json"
    key = [fingerprint(path), heights.RULES]
    try:
        rec = json.loads(stamp.read_text())
    except (OSError, ValueError):
        rec = {}
    if rec.get("key") != key:
        rec = {"key": key, "factor": heights.beam_factor(runner.pulses(path))}
        stamp.write_text(json.dumps(rec))
    f = rec["factor"]
    if not f:
        return None
    metres = units.horizontal.metres * f  # what one of its height units measures
    found = "metre" if abs(metres - 1) < 0.02 else "US survey foot" if abs(metres - 0.3048) < 0.006 else None
    if found is None or abs(convert.METRES[found] / units.vertical.metres - 1) < 0.01:
        return None
    return found


def _airborne(path, epsg, assigned, made: Path, runner, report) -> str:
    """One airborne tile, ready."""
    h = read_header(path)
    units, _from_layer = convert.source_units(path, assigned)
    off = degrees_outside(h, units)
    if off is not None and off > OUTSIDE:
        x, y = ((h.mins[i] + h.maxs[i]) / 2 for i in (0, 1))
        report.stop(
            f"{h.name} is in the wrong coordinate system: its points are at about {x:,.0f}, {y:,.0f}, which in "
            f"{units.name} lies far outside the area that system is for. Find the right one where you downloaded the "
            "file, and set it on its layer in QGIS (a file that names a wrong one has to be written again, with "
            "QGIS's Processing tool 'Assign projection' for point clouds)."
        )
    really = beam_heights(path, units, made, runner)
    if really:
        says = "says they are" if units.vertical_declared else "doesn't say, and its positions are"
        report.warn(
            f"{h.name}'s heights are in {convert.unit_words(really)}, though the file {says} in "
            f"{(units.vertical if units.vertical_declared else units.horizontal).plural}: the slant of its laser "
            "beams shows it. They are converted in a copy."
        )
        if not epsg:
            report.stop(f"To convert {h.name}'s heights, {CHOOSE}.")
    if not epsg:
        return path
    return convert.to_project(path, epsg, made, runner, report, assigned, really)


def prepare(inputs: dict, runner, report, say=lambda _text: None) -> Ready:
    """Everything in `inputs` (the panel's: states, ground, epsg, assigned, ties, cleaned, smoothed, out, name) ready
    to work on. Raises report.Stop in plain words."""
    from .site import airborne_as_one

    tiles = [t for t in (inputs.get("states") or [inputs.get("state")]) if t]
    if not tiles and not inputs.get("ground"):
        report.stop("There are no scans: add ground scans, an airborne scan, or both, under Step 1: Inputs.")
    epsg, assigned = inputs.get("epsg"), inputs.get("assigned") or {}
    if not epsg and assigned:
        names = ", ".join(Path(p).name for p in assigned)
        report.stop(f"{names} has no coordinate system in the file. To use the one set on its QGIS layer, {CHOOSE}.")
    out = inputs.get("out") or ""
    work = Path(out) / WORKING if out else None
    beside = Path((tiles or inputs["ground"])[0]).parent
    made = (work or beside / WORKING) / "converted"
    cleaned, smoothed = set(inputs.get("cleaned") or ()), dict(inputs.get("smoothed") or {})
    ties = {g: t for g, t in (inputs.get("ties") or {}).items() if t and os.path.isfile(t)}
    try:
        if tiles:
            say("Checking the airborne scan, and converting it where it needs it")
        tiles = [_airborne(t, epsg, assigned.get(t), made, runner, report) for t in tiles]
        airborne = ""  # (none: the ground scans are worked on alone, Fen 261219)
        if tiles:
            name = inputs.get("name") or Path(tiles[0]).stem
            airborne = airborne_as_one(tiles, work or beside, name, runner, report)
        ground = []
        for g in inputs.get("ground") or []:
            say(f"Checking {Path(g).name}, and converting it where it needs it")
            tie, smooth = ties.get(g), smoothed.pop(g, None)
            system, head = assigned.get(g), read_header(g)
            if not tie and not system and not head.wkt and checks.own_coordinates(head):
                report.stop(
                    f"{head.name} is still in the scanner's own coordinates (they start at 0, 0) and nothing says "
                    "where it belongs: select it under Inputs › Ground Scan(s) and give it Transform points…, "
                    "or remove it."
                )
            if tie and epsg and not system and not head.wkt:
                # a scanner's own export: its transform points say where it is, so it needs no system of its own
                system = f"EPSG:{epsg}"
                report.info(f"{Path(g).name} names no coordinate system: its transform points place it.")
            new, engine = g, g in cleaned
            places = (work or Path(g).parent / WORKING) / "placed"

            def ready(p, system=system, tie=tie, engine=engine, places=places):
                if epsg:
                    p = convert.to_project(p, epsg, made, runner, report, system)
                if tie:
                    return adjust.placed_copy(p, tie, places, runner, report, airborne or None)
                return p if engine or not airborne else adjust.settled_heights(p, airborne, places, runner, report)

            new = ready(g)
            if engine:
                cleaned.add(new)
            if smooth:
                smoothed[new] = ready(smooth)
            ground.append(new)
    except (NoCrs, ValueError, OSError) as e:
        report.stop(str(e))
    return Ready(airborne, ground, cleaned, smoothed)
