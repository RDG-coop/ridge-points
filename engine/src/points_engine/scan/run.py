#!/usr/bin/env python3
"""Run the whole scan pipeline, stage by stage, resumable; or show where a project stands.

Each stage runs in its own Python process (memory is returned between stages, which matters on
a 16 GB laptop), writes its results into the work folder, and is skipped next time if it has
finished. Settings live in <work>/config.json (see config.py), written on the first run.

Usage:
  python -m points_engine.scan.run --raw <RayStudio project> --work <work> [--brush <Brush program>]
         [--preset desktop|laptop] [--epsg N] [--lever-arm X Y Z] [--until S] [--redo S ...]
         [--skip S ...]
  python -m points_engine.scan.run --work <work> --status
  python -m points_engine.scan.run --work <work> [--raw ...] --dry-run   (what a run would do)

A stage is redone when what it was made from changed (content.py): the result of an earlier stage
(DEPS), a file no stage makes (the airborne tiles, transform points) or the settings it is given;
--status marks such stages OLD. A stage made again with the same result makes nothing after it run
again. Stages made before 0.8.9 have no record of this and go by time: redone when an earlier stage
finished after they did. --keep-old turns all of it off. A setting a stage reads from config.json
itself does not count: use --redo <stage> for that.

Optional stages are skipped with a reason: person masks without torch/torchvision, splats
without --brush (the splat dataset is still written, so any trainer can use it).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import config as C

from .. import content
from .. import stages as S

# The stages are registered once, in points_engine.stages. These tables are views of it, kept
# for the status printout and the tests.
STAGES = [(k.name, k.module, k.args, k.done_file) for k in S.all_stages()]
# Which earlier stages each stage reads. A stage is out of date when one of these finished
# after it did: its result was built on an older input.
DEPS = {k.name: list(k.reads) for k in S.all_stages()}
SHOW = {k.name: list(k.show) for k in S.all_stages() if k.show}  # numbers shown by --status
CHECKS = {k.name: k.picture for k in S.all_stages() if k.picture}  # pictures to look at


def skip_reason(name, a):
    if name in (getattr(a, "skip", None) or []):
        return "skipped on request (--skip)"
    only = getattr(a, "only", None)
    if only and name not in only:
        return "not used for this kind of source"
    if name == "person_masks" and (importlib.util.find_spec("torch") is None
                                   or importlib.util.find_spec("torchvision") is None):
        return "torch/torchvision not installed (optional)"
    if name == "ppk" and (shutil.which("rnx2rtkp") is None or not a.raw):
        return "RTKLIB not installed or no --raw (optional)"
    if name == "dem" and not (Path(a.work) / "config.json").exists():
        return "no config yet"
    if name == "dem":
        cfg_dem = json.loads((Path(a.work) / "config.json").read_text()).get("dem")
        if not cfg_dem:
            return "no DEM given (--dem, saved in config.json)"
    # a no-GNSS scan placed from transform points (place_ties) still gets its map export
    if name == "export" and not has_gnss(a) and (Path(a.work) / "ties" / "placement.json").exists():
        pass
    elif name in ("ppk", "align3dep", "dem", "export") and not has_gnss(a):
        return "no GNSS in this scan: local frame only (place it from another scan by merging)"
    if name in ("splats", "splats_trimmed") and not a.brush:
        return "no --brush given"
    if name == "ingest" and not a.raw:
        return "no --raw given"
    if name == "tiesheight":
        if not (a.work / "ties" / "placement.json").exists():
            return "this scan isn't placed by transform points"
        tiles = a.work / "3dep"
        if not (tiles.exists() and any(tiles.glob("*.la[sz]"))):
            return ("no airborne scan given, so the heights stay relative to the walk's start "
                    "(transform points carry no height)")
        return None
    if name == "align3dep":
        if not a.raw:
            return "no --raw (the geoid separation comes from the scanner's GGA)"
        tiles = a.work / "3dep"
        if not (tiles.exists() and any(tiles.glob("*.la[sz]"))):
            return ("no USGS 3DEP tiles in 3dep/ (download them with fetch_3dep, which needs "
                    "internet; until then the GNSS placement is used)")
    return None


def has_gnss(a):
    """False for a scan recorded without GNSS: no RTK_*.bin, or georeference found too few
    usable fixes."""
    if a.raw and Path(a.raw).is_dir() and not any(Path(a.raw).glob("RTK_*.bin")):
        return False
    geo = a.work / "georeference" / "DONE.json"
    if geo.exists():
        return json.loads(geo.read_text()).get("placed", True) is not False
    return True


def marker(name, work, done_file):
    return work / (done_file or f"{name}/DONE.json")


DONE_FILES = {name: done_file for name, _m, _x, done_file in STAGES}


def reads(name, work):
    """What a stage would read now, by content (content.inputs)."""
    return content.inputs(work, {d: marker(d, work, DONE_FILES[d]) for d in DEPS[name]}, S.get(name).needs)


def stale_inputs(name, work, settings=None):
    """What this stage was made from that has changed since: earlier stages, files no stage makes, its settings (when
    given). Empty if it is up to date or has not run. By content where the stage has its record (content.py); an
    earlier stage without one, by the done markers' times: it finished after this one did."""
    mk = marker(name, work, DONE_FILES[name])
    if not mk.exists():
        return []
    told = content.changed(mk, reads(name, work), settings)
    newer, by_time = told if told is not None else ([], DEPS[name])
    t = mk.stat().st_mtime
    for dep in [d for d in DEPS[name] if d in by_time]:
        dm = marker(dep, work, DONE_FILES[dep])
        if dm.exists() and dm.stat().st_mtime > t:
            newer.append(dep)
    return newer


def status(work: Path):
    print(f"Project: {work}")
    cfgp = work / "config.json"
    if cfgp.exists():
        cfg = json.loads(cfgp.read_text())
        print(f"Settings: preset {cfg.get('preset')}, EPSG {cfg.get('epsg')}, "
              f"lever arm {cfg.get('lever_arm')}")
    for name, _m, _x, done_file in STAGES:
        mk = marker(name, work, done_file)
        if not mk.exists():
            print(f"  [ -- ] {name}")
            continue
        d = json.loads(mk.read_text())
        secs = d.get("seconds")
        bits = []
        for k in SHOW.get(name, []):
            if k in d:
                v = json.dumps(d[k], default=str)
                bits.append(f"{k}={v[:70]}")
        t = f"{secs / 60:.1f} min" if isinstance(secs, (int, float)) else ""
        newer = stale_inputs(name, work)
        tag = "OLD " if newer else "done"
        print(f"  [{tag}] {name:15s} {t:>9s}  {'; '.join(bits)}")
        if newer:
            print(f"         out of date: made before a change to {', '.join(newer)}; "
                  f"the next run redoes it")
        if name in CHECKS and (work / CHECKS[name]).exists():
            print(f"         look at: {work / CHECKS[name]}")
    print("Blender: run engine/blender/import_scan.py and choose this folder.")


def main():
    ap = argparse.ArgumentParser(description="Run the scan pipeline")
    ap.add_argument("--raw", type=Path, help="RayStudio project folder")
    ap.add_argument("--work", type=Path, required=True, help="where results go")
    ap.add_argument("--brush", type=Path, help="Brush program (for splats)")
    ap.add_argument("--preset", default="desktop", choices=list(C.PRESETS),
                    help="settings preset, used when the project has no config.json yet")
    ap.add_argument("--epsg", type=int, help="output coordinate system (saved in config.json)")
    ap.add_argument("--lever-arm", type=float, nargs=3, metavar=("X", "Y", "Z"),
                    help="GNSS antenna position in the lidar frame, m (saved in config.json)")
    ap.add_argument("--dem", help="bare-earth DEM (GeoTIFF) for the height (saved in config.json)")
    ap.add_argument("--until", help="stop after this stage")
    ap.add_argument("--skip", nargs="*", default=[],
                    help="optional stages to leave out this run (e.g. person_masks)")
    ap.add_argument("--redo", nargs="*", default=[], help="stages to run again")
    ap.add_argument("--only", nargs="*", help="run only these stages (others are skipped)")
    ap.add_argument("--status", action="store_true", help="show where the project stands")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what a run would do (which stages it would run or redo), run nothing")
    ap.add_argument("--keep-old", action="store_true",
                    help="do not redo stages whose inputs changed after they ran (by default they "
                         "are redone, and so is everything after them that uses them)")
    a = ap.parse_args()
    if a.status:
        status(a.work)
        return
    # a dry run writes nothing, not even config.json
    cfg = None if a.dry_run else C.load(a.work, a.preset, {"epsg": a.epsg, "lever_arm": a.lever_arm,
                                                          "dem": a.dem})
    from ..jobs import Job
    try:
        job = Job(a.work, raw=a.raw, brush=a.brush, skip=a.skip, redo=a.redo, until=a.until,
                  keep_old=a.keep_old, only=a.only)
    except KeyError as e:
        sys.exit(e.args[0])
    if a.dry_run:
        for st in job.plan():
            if st.action == "skip":
                print(f"[skip] {st.name}: {st.why}")
            elif st.action == "redo":
                print(f"[would redo] {st.name}" + (" (asked for)" if st.why == "asked for"
                                                    else f": {st.why}"))
            elif st.action == "run":
                print(f"[would run ] {st.name}")
            else:
                print(f"[done] {st.name}")
        print("dry run: nothing was run.")
        return
    from . import runlog
    logpath = runlog.start(a.work, "run")
    t_all = time.time()
    if not job.run(cfg, say=lambda m: print(m, flush=True)):
        print(f"Log: {logpath}", flush=True)
        sys.exit(3 if job.paused else 1)  # 3: paused on request, nothing went wrong
    print(f"pipeline finished in {(time.time() - t_all) / 60:.1f} min. Results: {a.work}")
    status(a.work)
    runlog.run_logged([sys.executable, "-m", "points_engine.scan.report", "--work", str(a.work)],
                      cwd=Path(__file__).resolve().parents[2])
    print(f"log: {logpath}")


if __name__ == "__main__":
    main()
