"""The engine's command line: `python -m points_engine <command>`.

  check [--json]                       what is installed here, and what is missing
  sources <path> ...                   what kind of scan each path is
  stages                               every stage, in order
  build --source S --work W [...]      one scan, restartable
  site --scans S ... --out DIR --epsg N [...]   several scans: build, check, merge, map files
  status --work W | --site DIR         where a job or a site stands (its record, as JSON)

The QGIS panel runs these as a separate program and reads the records (job.json, site.json).
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import platform
import shutil
import sys
from pathlib import Path

from . import __version__, sources, stages

# module, what it is for, needed (True) or optional
MODULES = [
    ("numpy", "all arithmetic", True),
    ("scipy", "neighbour searches", True),
    ("laspy", "writing LAZ files", True),
    ("pyproj", "coordinate systems", True),
    ("PIL", "photos", True),
    ("rosbags", "reading recordings", True),
    ("kiss_icp", "the walking path", True),
    ("open3d", "fitting scans together", True),
    ("gtsam", "path correction", False),
    ("pye57", "E57 clouds", False),
    ("torch", "masking people in photos", False),
]
PROGRAMS = [
    ("ogr2ogr", "GeoPackages of the walking paths (GDAL)", False),
    ("pcl_mls_smoothing", "the better smoother (PCL tools); without it a simpler one is used", False),
    ("rnx2rtkp", "GPS post-processing (RTKLIB)", False),
    ("colmap", "camera refinement for splats", False),
]


def environment() -> dict:
    """What this engine has to work with."""
    mods, progs, missing = {}, {}, []
    for name, what, needed in MODULES:
        found = importlib.util.find_spec(name) is not None
        ver = None
        if found:
            try:
                ver = getattr(importlib.import_module(name), "__version__", "installed")
                ver = ver if isinstance(ver, str) else "installed"  # some keep a module there
            except Exception as e:  # noqa: BLE001 (an import that breaks is reported, not hidden)
                found, ver = False, f"installed but broken: {e}"
        mods[name] = {"found": found, "version": ver, "for": what, "needed": needed}
        if needed and not found:
            missing.append(f"{name} ({what})")
    for name, what, needed in PROGRAMS:
        progs[name] = {"found": shutil.which(name), "for": what, "needed": needed}
    lazrs = importlib.util.find_spec("lazrs") is not None or importlib.util.find_spec("laszip") is not None
    if mods["laspy"]["found"] and not lazrs:
        missing.append("lazrs (LAZ compression for laspy)")
    mem = None
    try:
        import os

        mem = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9, 1)
    except (ValueError, OSError, AttributeError):
        pass
    return {
        "engine": __version__,
        "python": platform.python_version(),
        "system": f"{platform.system()} {platform.machine()}",
        "memory_gb": mem,
        "ok": not missing,
        "missing": missing,
        "modules": mods,
        "programs": progs,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="points_engine", description="The Ridge Points engine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="what is installed here")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("sources", help="what kind of scan each path is")
    p.add_argument("paths", nargs="+")
    sub.add_parser("stages", help="every stage, in order")
    p = sub.add_parser("build", help="one scan, restartable")
    p.add_argument("--source", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--epsg", type=int)
    p.add_argument("--lever-arm", type=float, nargs=3)
    p.add_argument("--until", default="export")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("site", help="several scans of one place")
    p.add_argument("--scans", nargs="+", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--epsg", type=int, required=True)
    p.add_argument("--lever-arm", type=float, nargs=3)
    p.add_argument("--dem")
    p.add_argument("--anchor", help="the scan the others are merged onto (default: chosen)")
    p.add_argument(
        "--airborne",
        nargs="*",
        default=[],
        help="airborne scan(s) of the site (LAZ/LAS): the position reference each scan with GPS is fitted to",
    )
    p.add_argument(
        "--shear-spacing-ft",
        type=float,
        default=100.0,
        help="the loose shear follows what is wider than this (50 ft at least)",
    )
    p.add_argument(
        "--ties",
        nargs="*",
        default=[],
        metavar="SCAN=FILE",
        help="transform points (S/D pairs) for a scan without GPS: its name = a point layer",
    )
    p.add_argument(
        "--ties-local",
        nargs="*",
        default=[],
        metavar="SCAN",
        help="scans whose S points were picked on Ridge Points' own local-feet file (--s-frame says for the others)",
    )
    p.add_argument(
        "--tie-floors",
        nargs="*",
        default=[],
        metavar="SCAN=ELEVATION",
        help="the elevation of a scan's floor, in the project's units, where no airborne ground gives its height",
    )
    p.add_argument(
        "--remerge",
        nargs="+",
        metavar="SCAN",
        help="build nothing: merge the finished site again with these scans where points_engine.scan.locate put them",
    )
    p.add_argument(
        "--s-frame",
        choices=["raystudio", "raystudio-cloud", "local"],
        default="raystudio",
        help="what the S points were picked on (default: RayStudio's own export)",
    )
    p.add_argument(
        "--survey-points",
        nargs="*",
        default=[],
        help="surveyed GPS points (Emlid RTK FIX; a point layer with elevations): they correct "
        "the airborne ground wherever they are, and the scans are sheared onto them",
    )
    p.add_argument(
        "--tight-shear",
        action="store_true",
        help="also press each scan's ground onto the reference at fine detail (imposed)",
    )
    p.add_argument(
        "--cut-doubled",
        action="store_true",
        help="leave out the later pass where a walk doubles itself (removes data)",
    )
    p.add_argument(
        "--cut-ft",
        type=float,
        default=1.5,
        help="with --cut-doubled: where a return is doubled by more than this many feet",
    )
    p.add_argument(
        "--path-correct",
        action="store_true",
        help="level and bend a walk that doubles itself so its passes agree (kept only if its walls do too)",
    )
    p.add_argument("--products", nargs="*", default=[], choices=["mesh", "splat"], help="add-ons to make")
    p.add_argument("--product-settings", default="", help="how the add-ons are made (JSON, as the panel sends it)")
    p.add_argument("--brush", help="the Brush program, for a Gaussian splat")
    p.add_argument(
        "--deliver",
        help="a folder for the finished files alone (the merged cloud, the paths, each scan, the quality "
        "map), apart from the working files in --out",
    )
    p.add_argument("--name", default="", help="the site's short name: the finished files are named by it")
    p.add_argument(
        "--backend",
        help="where the finished files a person doesn't open go (the merged and smoothed clouds, each scan, the "
        "scans not placed, the quality maps): contract 6.0's backend/ (default: --deliver itself)",
    )
    p = sub.add_parser("status", help="where a job or a site stands")
    p.add_argument("--work")
    p.add_argument("--site")
    a = ap.parse_args(argv)

    if a.cmd == "check":
        env = environment()
        if a.json:
            print(json.dumps(env, indent=1))
        else:
            print(
                f"Ridge Points engine {env['engine']} on {env['system']}, Python {env['python']}, "
                f"{env['memory_gb']} GB of memory"
            )
            for kind in ("modules", "programs"):
                for name, m in env[kind].items():
                    mark = "ok     " if m["found"] else ("MISSING" if m["needed"] else "absent ")
                    print(f"  [{mark}] {name:18s} {m['for']}")
            print("Ready." if env["ok"] else "Not ready. Missing: " + "; ".join(env["missing"]))
        return 0 if env["ok"] else 1
    if a.cmd == "sources":
        for path in a.paths:
            try:
                src = sources.detect(path)
                print(json.dumps({**src.facts(), "label": src.label, "problems": src.problems()}))
            except ValueError as e:
                print(json.dumps({"path": path, "problems": [str(e)]}))
        return 0
    if a.cmd == "stages":
        for k in stages.all_stages():
            print(f"{k.name:15s} {k.group:8s} {k.title}" + (f"  (reads {', '.join(k.reads)})" if k.reads else ""))
        return 0
    if a.cmd == "build":
        try:
            src = sources.detect(a.source)
        except ValueError as e:
            print(e)
            return 2
        bad = src.problems()
        if bad:
            print(" ".join(bad))
            return 2
        from .scan import run as R

        argv2 = ["run", "--work", a.work, "--until", a.until, "--skip", "person_masks", "--only", *src.stage_names()]
        if isinstance(src, sources.RavenRecording):
            argv2 += ["--raw", str(src.path)]
        if a.epsg:
            argv2 += ["--epsg", str(a.epsg)]
        if a.lever_arm:
            argv2 += ["--lever-arm", *map(str, a.lever_arm)]
        if a.dry_run:
            argv2.append("--dry-run")
        sys.argv = argv2
        R.main()
        return 0
    if a.cmd == "site":
        from .site import Site

        try:
            site = Site(
                a.out,
                a.scans,
                a.epsg,
                lever_arm=a.lever_arm,
                dem=a.dem,
                anchor=a.anchor,
                airborne=a.airborne,
                shear_spacing_ft=a.shear_spacing_ft,
                ties=dict(t.split("=", 1) for t in a.ties if "=" in t),
                s_frame=a.s_frame,
                ties_local=a.ties_local,
                tie_floors=dict(t.split("=", 1) for t in a.tie_floors if "=" in t),
                survey_points=a.survey_points,
                tight_shear=a.tight_shear,
                cut_doubled=a.cut_doubled,
                cut_ft=a.cut_ft,
                path_correct=a.path_correct,
                deliver=a.deliver,
                backend=a.backend,
                name=a.name,
                products=a.products,
                product_settings=json.loads(a.product_settings) if a.product_settings else None,
                brush=a.brush,
                say=lambda m: print(m, flush=True),
            )
        except ValueError as e:
            print(e)
            return 2
        try:
            rec = site.remerge(a.remerge) if a.remerge else site.build()
        except OSError as e:  # (a file held open, a full disk: the record says so, not only the log)
            site._step(f"Stopped: {e}.")
            site._save(state="failed", now=f"Stopped: {e}.")
            raise
        print(json.dumps({"state": rec["state"], "outputs": rec["outputs"]}, indent=1))
        return 0 if rec["state"] == "done" else (3 if rec["state"] == "paused" else 1)
    if a.cmd == "status":
        path = Path(a.site) / "site.json" if a.site else Path(a.work or ".") / "job.json"
        if not path.exists():
            print(json.dumps({"state": "none", "why": f"no record at {path}"}))
            return 1
        print(path.read_text())
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
