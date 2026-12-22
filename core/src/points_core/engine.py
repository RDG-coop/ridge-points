"""The scan engine, from the plugin's side: finding it, installing it, starting it, following it.

The engine (`points_engine`) builds scans from recordings. It needs libraries QGIS's own Python
can't install (KISS-ICP, Open3D, GTSAM), so it has **its own Python environment**, installed once
into the user's own folders (`ridge-points/engine` in the home folder unless another is chosen,
beside roofer: `points_core.home`), and is run as a separate
program. The engine's code itself travels inside the plugin, so updating the plugin updates it.

The plugin and the engine talk only through files: the plugin starts `python -m points_engine …`
and reads the records the engine writes (`site.json`, each scan's `job.json`). A run keeps going
if QGIS is closed, and the panel picks it up again from those records.

Nothing here imports the engine or QGIS.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

MICROMAMBA = "2.10.0-0"
BASE = f"https://github.com/mamba-org/micromamba-releases/releases/download/{MICROMAMBA}/"
RELEASES = {
    ("Darwin", "arm64"): "micromamba-osx-arm64",
    ("Darwin", "x86_64"): "micromamba-osx-64",
    ("Linux", "x86_64"): "micromamba-linux-64",
    ("Linux", "aarch64"): "micromamba-linux-aarch64",
    ("Windows", "AMD64"): "micromamba-win-64.exe",
    ("Windows", "x86_64"): "micromamba-win-64.exe",
    ("Windows", "ARM64"): "micromamba-win-arm64.exe",
}
# What the environment holds. conda-forge for what has compiled parts and command-line tools
# (GDAL's ogr2ogr writes the paths' GeoPackages); pip for what is only published there.
CONDA = ["python=3.12", "pip", "numpy", "scipy", "pyproj", "laspy", "lazrs-python", "pillow", "gdal"]
PIP = ["rosbags", "kiss-icp", "open3d", "pye57"]
PIP_OPTIONAL = [("gtsam", "path correction")]  # a failure here is said, and the rest still works
SPEC = 1  # bump when the lists above change: an older environment is then said to need updating
LEVER_ARM = "0 0.071 -0.008"  # the Raven's GNSS antenna relative to its lidar, metres (Fen, 2026-12-02)


def home() -> Path:
    """Where the engine's environment lives (the user's own folders, kept across plugin updates)."""
    from . import home as _home

    return _home.place("engine")


def python() -> str | None:
    """The engine's own Python, or None when it isn't installed. RIDGEPOINTS_ENGINE_PYTHON names
    another one (a workstation's existing environment)."""
    env = os.environ.get("RIDGEPOINTS_ENGINE_PYTHON")
    if env and Path(env).is_file():
        return env
    for p in (home() / "env" / "bin" / "python", home() / "env" / "python.exe"):
        if p.is_file():
            return str(p)
    return None


def source() -> Path | None:
    """The folder that holds the engine's code (the `points_engine` package): inside the plugin
    as built, or the repository's when run from a checkout. RIDGEPOINTS_ENGINE_SRC names another."""
    here = Path(__file__).resolve()
    places = [os.environ.get("RIDGEPOINTS_ENGINE_SRC"), here.parents[1], here.parents[3] / "engine" / "src"]
    for p in places:
        if p and (Path(p) / "points_engine" / "__main__.py").is_file():
            return Path(p)
    return None


def run_env() -> dict:
    """The environment variables the engine is started with: its own libraries and tools first, and
    nothing of QGIS's Python (QGIS sets PYTHONHOME and PYTHONPATH for its own, which would break
    another Python)."""
    env = dict(os.environ)
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__"):
        env.pop(k, None)
    env["PYTHONPATH"] = str(source() or "")
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"  # the engine's code sits inside the plugin: leave it clean
    py = python()
    if py:
        root = Path(py).parent if Path(py).parent.name != "bin" else Path(py).parents[1]
        bins = [root / "bin", root / "Library" / "bin", root / "Scripts", root]
        env["PATH"] = os.pathsep.join([str(b) for b in bins if b.is_dir()] + [env.get("PATH", "")])
        for var, sub in (("PROJ_DATA", "share/proj"), ("GDAL_DATA", "share/gdal")):
            for base in (root, root / "Library"):
                if (base / sub).is_dir():
                    env[var] = str(base / sub)
    return env


def _flags() -> dict:
    return {"creationflags": 0x08000000} if platform.system() == "Windows" else {}  # no console window


def check() -> dict:
    """What the engine says about itself (`python -m points_engine check --json`): versions, what
    is missing. {"ok": False, "why": ...} when it can't be asked."""
    py, src = python(), source()
    if not py:
        return {"ok": False, "why": "The scan engine isn't installed."}
    if not src:
        return {"ok": False, "why": "The scan engine's code wasn't found in the plugin."}
    try:
        r = subprocess.run(  # noqa: S603 (our own program)
            [py, "-m", "points_engine", "check", "--json"],
            capture_output=True,
            text=True,
            timeout=180,
            env=run_env(),
            **_flags(),
        )
        out = json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return {"ok": False, "why": f"The scan engine couldn't be started ({e})."}
    if not out.get("ok"):
        out["why"] = "The scan engine is missing: " + "; ".join(out.get("missing", [])) + "."
    return out


def status(deep: bool = False) -> tuple:
    """(ready?, plain-language line for the panel). deep: also start it and ask (slower)."""
    py = python()
    if not py:
        name, why = release()
        if name is None:
            return False, f"The scan engine isn't installed, and {why}"
        return False, (
            "The scan engine isn't installed: scans can't be built from recordings here "
            "(finding trees and buildings in clouds you already have still works). Click Install scan engine."
        )
    if not deep:
        return True, f"The scan engine is installed ({py})."
    c = check()
    if not c.get("ok"):
        return False, c.get("why", "The scan engine isn't ready.")
    mem = f", {c['memory_gb']:.0f} GB of memory" if c.get("memory_gb") else ""
    return True, f"The scan engine {c.get('engine', '')} is ready ({c.get('system', '')}{mem})."


def release() -> tuple:
    """(file name, URL) of the installer for this computer, or (None, reason)."""
    key = (platform.system(), platform.machine())
    name = RELEASES.get(key)
    if name is None:
        return None, f"there is no ready-made installer for {key[0]} on {key[1]}."
    return name, BASE + name


class InstallFailed(RuntimeError):
    """The engine couldn't be installed; the message says which step and why."""


def install(progress=None, log=None) -> str:
    """Install the engine's environment into home(): download micromamba (a small installer), make
    a Python 3.12 environment from conda-forge, add the rest with pip. Takes a few minutes and
    about 2 GB. Returns the engine's Python. Raises InstallFailed in plain words."""
    import urllib.request

    say = progress or (lambda f, t: None)
    log = log or (lambda t: None)
    name, url = release()
    if name is None:
        raise InstallFailed(f"The scan engine can't be installed here: {url}")
    dest = home()
    dest.mkdir(parents=True, exist_ok=True)
    mamba = dest / ("micromamba.exe" if name.endswith(".exe") else "micromamba")
    if not mamba.is_file():
        say(0.02, "Downloading the installer (micromamba)")
        part = mamba.with_name(mamba.name + ".part")
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(part, "wb") as f:  # noqa: S310 (fixed https URL)
                total, got = int(r.headers.get("Content-Length") or 0), 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    got += len(chunk)
                    if total:
                        say(0.02 + 0.06 * got / total, f"Downloading the installer ({got >> 20} of {total >> 20} MB)")
        except OSError as e:
            raise InstallFailed(f"The installer couldn't be downloaded from {url} ({e}).") from e
        os.replace(part, mamba)
        if platform.system() != "Windows":
            os.chmod(mamba, os.stat(mamba).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    envdir = dest / "env"
    clean = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and not k.startswith("CONDA")}

    def step(frac, text, cmd, optional=False):
        say(frac, text)
        log("$ " + " ".join(map(str, cmd)))
        try:
            r = subprocess.run(  # noqa: S603 (our own command)
                [str(c) for c in cmd], capture_output=True, text=True, timeout=3600, env=clean, **_flags()
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise InstallFailed(f"{text} couldn't be started ({e}).") from e
        log((r.stdout or "")[-4000:] + (r.stderr or "")[-4000:])
        if r.returncode != 0 and not optional:
            tail = " / ".join((r.stderr or r.stdout).strip().splitlines()[-4:])
            raise InstallFailed(f"{text} failed: {tail or 'exit code ' + str(r.returncode)}")
        return r.returncode == 0

    verb = "install" if (envdir / "conda-meta").is_dir() else "create"
    step(
        0.1,
        "Making the engine's Python (about 400 MB to download)",
        [mamba, verb, "-y", "-r", dest / "root", "-p", envdir, "-c", "conda-forge", *CONDA],
    )
    py = python()
    if not py:
        raise InstallFailed(f"The environment was made in {envdir}, but its Python wasn't found there.")
    step(0.55, "Adding the scan libraries (KISS-ICP, Open3D; a few hundred MB)", [py, "-m", "pip", "install", *PIP])
    notes = []
    for pkg, what in PIP_OPTIONAL:
        if not step(0.9, f"Adding {pkg} ({what})", [py, "-m", "pip", "install", pkg], optional=True):
            notes.append(f"{pkg} couldn't be installed on this computer, so {what} isn't available here.")
    (dest / "installed.json").write_text(json.dumps({"spec": SPEC, "at": time.strftime("%Y-%m-%d"), "notes": notes}))
    say(0.97, "Checking the engine")
    c = check()
    if not c.get("ok"):
        raise InstallFailed(c.get("why", "The engine was installed but doesn't start."))
    say(1.0, "The scan engine is installed." + (" " + " ".join(notes) if notes else ""))
    return py


def install_notes() -> list:
    """What the last install could not add (plain words), if anything."""
    try:
        return json.loads((home() / "installed.json").read_text()).get("notes", [])
    except (OSError, ValueError):
        return []


# ---------------------------------------------------------------------------- running a site


def site_command(
    out_dir,
    recordings: list,
    epsg: int,
    lever_arm: str = LEVER_ARM,
    anchor: str = "",
    airborne: str = "",
    shear_spacing_ft: float = 100.0,
    ties: dict | None = None,
    s_frame: str = "raystudio",
    more: dict | None = None,
) -> list:
    """The command that builds, checks and merges these recordings into out_dir. airborne: the site's
    airborne scan, which each scan with GPS is then fitted to (it is the position reference)."""
    cmd = [python(), "-m", "points_engine", "site", "--scans", *map(str, recordings), "--out", str(out_dir)]
    cmd += ["--epsg", str(int(epsg))]
    arm = str(lever_arm or "").split()
    if len(arm) == 3:
        cmd += ["--lever-arm", *arm]
    if anchor:
        cmd += ["--anchor", anchor]
    tiles = [airborne] if isinstance(airborne, str) else list(airborne or [])
    if [t for t in tiles if t]:
        cmd += ["--airborne", *[str(t) for t in tiles if t]]
    cmd += ["--shear-spacing-ft", f"{float(shear_spacing_ft):g}"]
    if ties:  # transform points for scans without GPS, by the engine's name for each scan
        cmd += ["--ties", *[f"{name}={path}" for name, path in ties.items()], "--s-frame", s_frame]
    more = (
        more or {}
    )  # ties_local: [scan names]; survey_points: [files]; tight_shear: bool; products: ["mesh", "splat"]; brush: path
    if ties and more.get("ties_local"):
        cmd += ["--ties-local", *more["ties_local"]]
    if ties and more.get("tie_floors"):  # {scan name: the elevation of its floor}
        cmd += ["--tie-floors", *[f"{n}={float(z):g}" for n, z in more["tie_floors"].items() if n in ties]]
    if more.get("remerge"):  # [scan names]: build nothing, merge again with these where they were located
        cmd += ["--remerge", *more["remerge"]]
    if more.get("survey_points"):
        cmd += ["--survey-points", *map(str, more["survey_points"])]
    if more.get("tight_shear"):
        cmd.append("--tight-shear")
    if more.get("cut_doubled"):
        cmd.append("--cut-doubled")
        if more.get("cut_ft") and float(more["cut_ft"]) != 1.5:
            cmd += ["--cut-ft", f"{float(more['cut_ft']):g}"]
    if more.get("path_correct"):
        cmd.append("--path-correct")
    if more.get("products"):
        cmd += ["--products", *more["products"]]
    if more.get("product_settings"):
        cmd += ["--product-settings", json.dumps(more["product_settings"])]
    if more.get("brush"):
        cmd += ["--brush", str(more["brush"])]
    if more.get("deliver"):  # the finished files alone go here, named by the site's code
        cmd += ["--deliver", str(more["deliver"]), "--name", str(more.get("name") or "")]
        cmd += ["--backend", str(Path(more["deliver"]) / BACKEND)]  # (contract 6.0)
    return cmd


WORKING = "working"
BACKEND = "backend"


def work_folder(root) -> Path:
    """Where the engine keeps a site's working files: <root>/backend/working (Fen 261212 and 261220: the folder a
    person browses holds the finished files only). A site built by 0.8.0 has them in the root itself, one by 0.8.1
    to 0.8.7 in <root>/working, and each carries on there until it is moved (`layout.migrate`)."""
    root = Path(root)
    if (root / "site.json").exists() and not (root / WORKING / "site.json").exists():
        return root
    if (root / WORKING / "site.json").exists() and not (root / BACKEND / WORKING / "site.json").exists():
        return root / WORKING  # (0.8.1 to 0.8.7, not moved yet)
    return root / BACKEND / WORKING  # (0.8.8: in backend/, Fen 261220)


def start_site(
    out_dir,
    recordings: list,
    epsg: int,
    lever_arm: str = LEVER_ARM,
    anchor: str = "",
    airborne: str = "",
    shear_spacing_ft: float = 100.0,
    ties: dict | None = None,
    s_frame: str = "raystudio",
    more: dict | None = None,
) -> int:
    """Start the engine on a site, detached (it keeps going if QGIS is closed), its output in
    out_dir/site.log. Returns its process id. Raises RuntimeError in plain words."""
    if not python() or not source():
        raise RuntimeError(status()[1])
    out = Path(out_dir)
    try:
        out.mkdir(parents=True, exist_ok=True)
        log = open(out / "site.log", "a")  # noqa: SIM115 (handed to the child process)
    except OSError as e:
        raise RuntimeError(f"Can't write in {out} ({e}). Choose another folder for the scans.") from e
    detach = (
        {"creationflags": 0x08000000 | 0x00000200} if platform.system() == "Windows" else {"start_new_session": True}
    )
    try:
        p = subprocess.Popen(  # noqa: S603 (our own program)
            site_command(out, recordings, epsg, lever_arm, anchor, airborne, shear_spacing_ft, ties, s_frame, more),
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=run_env(),
            **detach,
        )
    except OSError as e:
        raise RuntimeError(f"The scan engine couldn't be started ({e}).") from e
    (out / "site.pid").write_text(str(p.pid))
    return p.pid


def alive(pid) -> bool:
    """Is that process still running?"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if platform.system() == "Windows":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, **_flags())  # noqa: S603, S607
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a finished child that nobody has collected yet still answers: collect it
        done, _status = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return True


def pause_site(out_dir) -> bool:
    """Ask the engine working on out_dir to pause: it finishes the stage in hand, then stops, so
    nothing is done twice. True when the request could be left for it."""
    try:
        (Path(out_dir) / "PAUSE").write_text("pause asked for by the panel\n")
    except OSError:
        return False
    return True


def stop_site(out_dir) -> bool:
    """Stop the engine working on out_dir (finished stages are kept). True when one was stopped."""
    try:
        pid = int((Path(out_dir) / "site.pid").read_text())
    except (OSError, ValueError):
        return False
    if not alive(pid):
        return False
    if platform.system() == "Windows":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, **_flags())  # noqa: S603, S607
    else:
        import signal

        try:
            os.killpg(pid, signal.SIGTERM)  # the engine and the stage it is running
        except (ProcessLookupError, PermissionError):
            return False
    return True


def doubled(rec: dict, min_ft: float = 1.0) -> list:
    """[(scan, the largest doubling in feet)] for the scans whose walk doubles itself by min_ft or more where it
    comes back (the engine's revisit check), and which weren't cut (Leave out doubled passes)."""
    out = []
    for name, s in (rec.get("scans") or {}).items():
        d = s.get("doubled_areas")
        if not isinstance(d, dict) or not d.get("flagged_over_10cm"):
            continue
        ft = (d.get("offset_m_max") or 0) / 0.3048
        if ft >= min_ft and not (s.get("cut") or {}).get("used"):
            out.append((name, round(ft, 1)))
    return out


def walks(out_dir) -> list:
    """[{"scan", "worst_ft" (None when not measured), "cut": what was left out ("" for nothing), "limit_ft"}]: how far
    each built walk still doubles itself where it returns, as the last run left it (Post Processing, Fen 261221)."""
    try:
        rec = json.loads((Path(out_dir) / "site.json").read_text())
    except (OSError, ValueError):
        return []
    out = []
    for name, s in (rec.get("scans") or {}).items():
        if s.get("state") != "built":
            continue
        d, c = s.get("doubled_areas") or {}, s.get("cut") or {}
        worst = d.get("offset_m_max")
        cut = f"{c.get('minutes_left_out')} of {c.get('walk_minutes')} minutes" if c.get("used") else ""
        out.append(
            {
                "scan": name,
                "worst_ft": None if worst is None else round(worst / 0.3048, 1),
                "cut": cut,
                "limit_ft": c.get("limit_ft", 1.5),
            }
        )
    return out


def points_key(path) -> str:
    """What a file of transform points says (each point's name and place), so that the same points written again read
    the same, and a moved one doesn't. A file that can't be read so is known by its bytes."""
    from .lasheader import fingerprint

    if not path or not os.path.isfile(path):
        return ""
    try:
        from osgeo import ogr

        ds = ogr.Open(str(path))
        said = []
        for layer in ds or []:
            for f in layer:
                g = f.GetGeometryRef()
                at = [round(v, 4) for v in g.GetPoint()] if g is not None and g.GetPointCount() else []
                said.append([str(v) for v in f.items().values()] + at)
        if said:
            return hashlib.sha256(json.dumps(sorted(said, key=str)).encode()).hexdigest()[:16]
    except (ImportError, RuntimeError, TypeError, AttributeError):
        pass
    return fingerprint(path)[:16]


def left_out(rec: dict) -> list:
    """[(recording, why)]: those a finished build's merged scan does not hold, because they couldn't be built or the
    merge refused them. (Fen 261219: four of five were missing and the results didn't say.)"""
    if rec.get("state") != "done":
        return []
    out = [
        (n, s.get("why") or "it couldn't be built")
        for n, s in rec.get("scans", {}).items()
        if s.get("state") != "built"
    ]
    merge = rec.get("merge") or {}
    said = merge.get("why") or {}
    for n in merge.get("not_placed") or []:
        # 0.8.7.6 named a corrected scan by its folder (Fields_path): the recording is the longest name it starts with
        ours = max((k for k in rec.get("scans", {}) if n == k or n.startswith(k + "_")), key=len, default=n)
        out.append(
            (ours, said.get(n) or "its walls couldn't be matched to the other scans', so the merge refused it")
        )
    return out


def site_progress(out_dir) -> dict:
    """Where a site's run stands, from the records the engine writes: {"state": "none" | "running"
    | "stopped" | "done" | "failed", "fraction": 0 to 1, "text": what is happening, "outputs": {...},
    "notes": [...]}. A real fraction: finished scans, plus the finished stages of the one in hand."""
    out = Path(out_dir)
    try:
        rec = json.loads((out / "site.json").read_text())
    except (OSError, ValueError):
        return {"state": "none", "fraction": 0.0, "text": "", "outputs": {}, "notes": []}
    scans = rec.get("scans", {})
    n = max(int(rec.get("scan_count") or 0), len(scans), 1)
    done = 0.0
    now = ""
    for i, (name, s) in enumerate(scans.items(), start=1):
        if s.get("state") in ("built", "failed", "left out"):
            done += 1
            continue
        try:
            job = json.loads((out / name / "job.json").read_text())
        except (OSError, ValueError):
            continue
        done += float(job.get("progress") or 0.0)
        cur = job.get("now")
        if cur:
            title = job.get("stages", {}).get(cur, {}).get("title", cur)
            now = (f"Scan {i} of {n}: " if n > 1 else "") + f"{name}: {title}"
    state = rec.get("state", "none")
    # building is most of the work; merging and writing the files are the last tenth
    fraction = 1.0 if state == "done" else min(0.9 * done / n + (0.05 if rec.get("anchor") else 0.0), 0.99)
    pid = None
    try:
        pid = int((out / "site.pid").read_text())
    except (OSError, ValueError):
        pass
    if state == "running" and not alive(pid):
        state = "stopped"
    steps = [s.get("text", "") for s in rec.get("steps", [])]
    text = now or rec.get("now") or (steps[-1] if steps else "")
    if state == "stopped":
        text = "Stopped. Resume picks up where it left off (finished stages are kept)."
    if state == "paused":
        text = "Paused. Resume carries on from here (finished stages are kept)."
    return {
        "state": state,
        "fraction": fraction,
        "text": text,
        "outputs": rec.get("outputs", {}),
        "notes": steps,
        "anchor": rec.get("anchor"),
        "merge": rec.get("merge"),  # {"placed": the scans in the merged cloud's order (its scan numbers)}
        "scans": {k: {"state": v.get("state"), "why": v.get("why")} for k, v in scans.items()},
        "left_out": left_out(rec),
        "finished": rec.get("finished"),
        "remerge": rec.get("remerge") or {},  # {"located": [names]} or {"failed": why}, after Locate individual scans
        "doubled": doubled(rec),  # (Fen 261215: two grounds 2 ft apart in the main scan, said only in a line)
    }


def products_to_make(out_dir, products: list, settings: dict) -> bool:
    """Is a mesh or splat asked for that the finished site doesn't have yet, or has with other settings? (A site that
    was built before they were ticked was taken as finished, and they were never made: 261219.)"""
    if not products:
        return False
    try:
        rec = json.loads((Path(out_dir) / "site.json").read_text())
    except (OSError, ValueError):
        return False  # (nothing built: the whole build is still to do)
    have = rec.get("product_settings") or {}
    made = [s.get("products") or {} for s in (rec.get("scans") or {}).values() if s.get("state") == "built"]
    return have != settings or any(m.get(p, "failed") == "failed" for m in made for p in products)


def technique(recording, work="") -> dict:
    """How a recording was walked, against the field guide (the engine's `technique`; some seconds):
    {"path_from", "facts", "checks"}, or {"error": why}. work: its work folder, when it has been built."""
    py, src = python(), source()
    if not py or not src:
        return {}
    cmd = [py, "-m", "points_engine.scan.technique", "--raw", str(recording)]
    try:
        r = subprocess.run(  # noqa: S603 (our own program)
            [*cmd, *(["--work", str(work)] if work else [])],
            capture_output=True,
            text=True,
            timeout=600,
            env=run_env(),
            **_flags(),
        )
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        said = (getattr(r, "stderr", "") if "r" in locals() else "").strip().splitlines()
        return {"error": (said[-1] if said else str(e))[:200].rstrip(".")}


def locate(out_dir, scan: str, recording, points, s_frame: str, epsg: int, floor=None) -> dict:
    """One built scan tried where its transform points put it, changing nothing (the engine's `locate`; seconds to a
    minute): {"ok", "problem", "pairs", "height", "floor", "walls_apart_cm", "walls_places", "preview": a cloud}."""
    py, src = python(), source()
    if not py or not src:
        return {"ok": False, "problem": status()[1]}
    cmd = [py, "-m", "points_engine.scan.locate", "--site", str(out_dir), "--scan", scan, "--raw", str(recording)]
    cmd += ["--points", str(points), "--s-frame", s_frame, "--epsg", str(int(epsg))]
    if floor is not None:
        cmd += ["--floor", f"{float(floor):g}"]
    try:
        r = subprocess.run(  # noqa: S603 (our own program)
            cmd, capture_output=True, text=True, timeout=1800, env=run_env(), **_flags()
        )
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        said = (getattr(r, "stderr", "") if "r" in locals() else "").strip().splitlines()
        return {"ok": False, "problem": (said[-1] if said else str(e))[:300].rstrip(".")}


def not_placed_file(out_dir, scan: str) -> str:
    """The scan the merge left out, in its own local feet, to pick transform points on ("" when there is none)."""
    out = Path(out_dir)
    said = (site_progress(out).get("outputs") or {}).get("not_placed") or {}
    if os.path.isfile(said.get(scan) or ""):
        return said[scan]
    ours = re.compile(rf"unplaced_{re.escape(scan)}(_[a-z]+)*_local_ft\.laz")  # (a site merged before 0.8.7.8)
    gis = out / "merged" / "gis"
    found = [p for p in gis.iterdir() if ours.fullmatch(p.name)] if gis.is_dir() else []
    return str(max(found, key=lambda p: p.stat().st_mtime)) if found else ""


def own_file(out_dir, scan: str) -> str:
    """A scan by itself in its own local feet, to pick its S points on: the file the merge wrote for a scan it left
    out, or one written for a scan in the merge, to move it there (Fen 261221: every built scan can be moved). "" when
    none is written yet."""
    left = not_placed_file(out_dir, scan)
    if left:
        return left
    mine = Path(out_dir) / "own" / f"{scan}_local_ft.laz"
    return str(mine) if mine.is_file() else ""


def write_own_file(out_dir, scan: str) -> str:
    """Write own_file's file for a scan in the merge (the engine's gis_export --alone; seconds). Raises RuntimeError,
    in plain words, when it can't."""
    out = Path(out_dir)
    try:
        s = (json.loads((out / "site.json").read_text()).get("scans") or {}).get(scan) or {}
    except (OSError, ValueError):
        s = {}
    work = Path(s.get("work_final") or out / scan)
    if not (work / "clean" / "cloud_clean_local.ply").is_file():
        raise RuntimeError(f"{scan}'s built files aren't there any more (cleared?): Run builds it again")
    py, src = python(), source()
    if not py or not src:
        raise RuntimeError(status()[1])
    dst = out / "own" / f"{scan}_local_ft.laz"
    cmd = [py, "-m", "points_engine.scan.gis_export", "--alone", str(work), "--out", str(dst)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, env=run_env(), **_flags())  # noqa: S603
    if r.returncode != 0 or not dst.is_file():
        said = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(
            f"{scan} couldn't be written by itself ({(said[-1] if said else 'no reason given')[:200]})"
        )
    return str(dst)


def recording_problems(path) -> list:
    """Why a folder can't be used as a Raven recording (empty when it can), without the engine."""
    p = Path(path)
    if not p.is_dir():
        return [f"{p.name} isn't a folder any more."]
    if not (p / "calibration" / "calib.json").is_file():
        return [f"{p.name} isn't a Raven recording (a RayStudio project folder has a calibration folder in it)."]
    return []


if __name__ == "__main__":  # python -m points_core.engine install | check
    if sys.argv[1:] == ["install"]:
        print(install(lambda f, t: print(f"{100 * f:3.0f}%  {t}", flush=True), print))
    else:
        print(json.dumps(check(), indent=1))
