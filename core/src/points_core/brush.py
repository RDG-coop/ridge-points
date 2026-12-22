"""Brush (Arthur Brussee, Apache-2.0), the program that trains Gaussian splats: finding it and installing it.

A separate program (decision D23): it uses the computer's graphics card, an Apple silicon Mac's as well as an NVIDIA,
AMD or Intel one. The plugin uses the copy a person chose, else one it installed, a BRUSH environment variable, or one
on the PATH. Installing (the panel's "Install Brush") downloads the official build from Brush's GitHub releases into
the plugin's own folder, and keeps it only when its fingerprint is the published one.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import tarfile
import tempfile
import zipfile
from pathlib import Path

VERSION = "v0.3.0"
BASE = f"https://github.com/ArthurBrussee/brush/releases/download/{VERSION}/"
_MAC = ("brush-app-aarch64-apple-darwin.tar.xz", "65b2631398c839be3c1d4d7160fe2326389dec87830aac0710985e6690a1048c")
_WIN = ("brush-app-x86_64-pc-windows-msvc.zip", "b68e3e9cf052d51bf3ee30776fa5a364de7f2ba13b58443128ff797bb7bcfcd6")
_LINUX = (
    "brush-app-x86_64-unknown-linux-gnu.tar.xz",
    "4f0f9a8785d1951c62df26aae247c02c5bba32b00f40b06df4e1c9b867399e20",
)
RELEASES = {
    ("Darwin", "arm64"): _MAC,
    ("Windows", "AMD64"): _WIN,
    ("Windows", "x86_64"): _WIN,
    ("Linux", "x86_64"): _LINUX,
}
SIZES_MB = {_MAC[0]: 40, _WIN[0]: 151, _LINUX[0]: 42}
NAMES = ("brush_app", "brush", "brush-app")


def home() -> Path:
    """Where the plugin keeps the Brush it installs."""
    from . import home as _home

    return _home.place("brush")


def release() -> tuple:
    """(file name, URL) of the Brush build for this computer, or (None, reason)."""
    key = (platform.system(), platform.machine())
    if key not in RELEASES:
        return None, (
            f"Brush has no ready-made build for {key[0]} on {key[1]} (there are builds for Macs with Apple chips, "
            "Windows and Linux)."
        )
    name = RELEASES[key][0]
    return name, BASE + name


def find(chosen: str = "") -> str | None:
    """The Brush program to use, or None. chosen: the one picked in the panel."""
    for p in (chosen, os.environ.get("BRUSH")):
        if p and Path(p).is_file():
            return str(p)
    end = ".exe" if platform.system() == "Windows" else ""
    for n in NAMES:
        for p in sorted(home().glob(f"**/{n}{end}")):
            if p.is_file():
                return str(p)
    return next((w for w in map(shutil.which, NAMES) if w), None)


def status(chosen: str = "") -> tuple:
    """(installed?, plain-language line for the panel)."""
    exe = find(chosen)
    if exe:
        return True, f"Brush is installed ({exe})."
    name, why = release()
    if name is None:
        return False, f"Brush isn't installed, and {why} No Gaussian splat can be made."
    return False, "Brush isn't installed: needed only for a Gaussian splat. Click Install Brush."


def install(progress=None) -> str:
    """Download Brush's build for this computer, check its fingerprint and unpack it into home(). Returns the
    program's path. Raises RuntimeError with a plain message when it can't."""
    import urllib.request

    name, url = release()
    if name is None:
        raise RuntimeError(url)
    want = next(h for n, h in RELEASES.values() if n == name)
    dest = home()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive, sha = Path(tmp) / name, hashlib.sha256()
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(archive, "wb") as f:  # noqa: S310 (fixed https URL)
                total, got = int(r.headers.get("Content-Length") or 0), 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    sha.update(chunk)
                    got += len(chunk)
                    if progress and total:
                        progress(got / total, f"Downloading Brush ({got >> 20} of {total >> 20} MB)")
        except OSError as e:
            raise RuntimeError(f"Brush couldn't be downloaded from {url} ({e}).") from e
        if sha.hexdigest() != want:
            raise RuntimeError(
                "Brush's download isn't the file its makers published (its fingerprint differs), so it wasn't "
                "installed. Try again; if it happens twice, tell RDG."
            )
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
        except (OSError, tarfile.TarError, zipfile.BadZipFile, ImportError) as e:
            raise RuntimeError(f"Brush's download couldn't be unpacked ({e}).") from e
    end = ".exe" if platform.system() == "Windows" else ""
    exe = next((p for n in NAMES for p in sorted(target.glob(f"**/{n}{end}")) if p.is_file()), None)
    if exe is None:
        raise RuntimeError(f"Brush was downloaded into {target}, but its program wasn't found there.")
    if platform.system() != "Windows":
        os.chmod(exe, os.stat(exe).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(exe)
