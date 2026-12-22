"""roofer (TU Delft's 3D BAG roof finder): finding it, installing it, running it.

roofer makes the roof faces from the airborne scan's roof points inside each building's outline
(Fen chose it over our own roof fitting, 2026-12-06). It is a separate program; the plugin finds it
(a copy it installed, a ROOFER environment variable, or one on the PATH), or installs it into the
plugin's own folder from roofer's GitHub releases when asked (the panel's "Install roofer").
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

VERSION = "v1.1.0-beta.2"
BASE = f"https://github.com/3DBAG/roofer/releases/download/{VERSION}/"
RELEASES = {
    ("Darwin", "arm64"): f"roofer-macOS-arm64-{VERSION}.tar.gz",
    ("Linux", "x86_64"): f"roofer-linux-x86_64-{VERSION}.tar.gz",
    ("Windows", "AMD64"): f"roofer-windows-x86_64-{VERSION}.zip",
    ("Windows", "x86_64"): f"roofer-windows-x86_64-{VERSION}.zip",
}


def home() -> Path:
    """Where the plugin keeps the roofer it installs (in the user's own folders, not the plugin's,
    so updating the plugin keeps it)."""
    from . import home as _home

    return _home.place("roofer")


def release() -> tuple:
    """(file name, URL) of the roofer build for this computer, or (None, reason)."""
    key = (platform.system(), platform.machine())
    name = RELEASES.get(key)
    if name is None:
        return None, (
            f"roofer has no ready-made build for {key[0]} on {key[1]} "
            "(there are builds for Macs with Apple chips, Windows and Linux)."
        )
    return name, BASE + name


def find() -> str | None:
    """The roofer program to use, or None."""
    exe = "roofer.exe" if platform.system() == "Windows" else "roofer"
    env = os.environ.get("ROOFER")
    if env and Path(env).is_file():
        return env
    for p in sorted(home().glob(f"**/bin/{exe}")) + sorted(home().glob(f"**/{exe}")):
        if p.is_file():
            return str(p)
    return shutil.which("roofer")


def status() -> tuple:
    """(installed?, plain-language line for the panel)."""
    exe = find()
    if exe:
        return True, f"roofer is installed ({exe})."
    name, why = release()
    if name is None:
        return False, f"roofer isn't installed, and {why} Buildings are then their roof outlines only."
    return False, "roofer isn't installed: buildings will be their roof outlines only. Click Install roofer."


def install(progress=None) -> str:
    """Download roofer's build for this computer from GitHub and unpack it into home(). Returns
    the program's path. Raises RuntimeError with a plain message when it can't."""
    import urllib.request

    name, url = release()
    if name is None:
        raise RuntimeError(url)
    dest = home()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / name
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(archive, "wb") as f:  # noqa: S310 (fixed https URL)
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if progress and total:
                        progress(got / total, f"Downloading roofer ({got >> 20} of {total >> 20} MB)")
        except OSError as e:
            raise RuntimeError(f"roofer couldn't be downloaded from {url} ({e}).") from e
        target = dest / VERSION
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        try:
            if name.endswith(".zip"):
                with zipfile.ZipFile(archive) as z:
                    z.extractall(target)
            else:
                with tarfile.open(archive) as t:
                    t.extractall(target, filter="data")
        except (OSError, tarfile.TarError, zipfile.BadZipFile) as e:
            raise RuntimeError(f"roofer's download couldn't be unpacked ({e}).") from e
    exe = find()
    if not exe:
        raise RuntimeError(f"roofer was downloaded into {target}, but its program wasn't found there.")
    if platform.system() != "Windows":
        os.chmod(exe, os.stat(exe).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


def run(exe: str, cloud: str, outlines: str, out_dir: str, unit_scale: float, id_field: str = "bid") -> dict:
    """Run roofer on a point cloud (classes 2 ground, 6 building) and the outlines (a GeoPackage
    with an integer id field). Returns {id: [ring (n × 3 array), ...]} of roof faces (LoD 2.2).
    Raises RuntimeError with roofer's own message when it fails."""
    import numpy as np

    out = Path(out_dir).resolve()  # full paths: roofer is started inside its output folder (below)
    cloud, outlines = Path(cloud).resolve(), Path(outlines).resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    cmd = [
        exe,
        "--lod22",
        "--no-clip-terrain",
        "--unit-scale",
        f"{unit_scale:.7f}",
        "--id-attribute",
        id_field,
        str(cloud),
        str(outlines),
        str(out),
    ]
    flags = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}  # no console window
    try:
        # run in its own output folder: roofer writes a log into the folder it is started in
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, cwd=str(out), **flags)  # noqa: S603 (our own command)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"roofer couldn't be started ({e}).") from e
    (out / "roofer.log").write_text(r.stdout + r.stderr)
    files = [
        f
        for f in out.iterdir()
        if (f.suffix in (".jsonl", ".json") or f.name.endswith(".city.jsonl")) and f.name != "roofer.log.json"
    ]
    if r.returncode != 0 or not files:
        tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
        raise RuntimeError("roofer failed: " + (" / ".join(tail) or f"exit code {r.returncode}"))
    faces: dict = {}
    for path in files:
        lines = path.read_text().splitlines()
        if not lines:
            continue
        tr = json.loads(lines[0]).get("transform", {"scale": [1, 1, 1], "translate": [0, 0, 0]})
        for line in lines[1:]:
            feat = json.loads(line)
            V = np.array(feat["vertices"], dtype=float) * tr["scale"] + tr["translate"]
            for co in feat["CityObjects"].values():
                for g in co.get("geometry", []):
                    if str(g.get("lod")) != "2.2":
                        continue
                    types = [s["type"] for s in g["semantics"]["surfaces"]]
                    vals = g["semantics"]["values"]
                    for si, shell in enumerate(g["boundaries"]):
                        for fi, face in enumerate(shell):
                            if types[vals[si][fi]] == "RoofSurface":
                                faces.setdefault(int(feat["id"]), []).append(V[face[0]])
    return faces
