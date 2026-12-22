"""What points come from (docs/ARCHITECTURE.md §4.2).

A `Source` knows what it holds (lidar, photos, GNSS, a walking path) and therefore **where it
joins the workflow**: a Raven recording starts at ingest and needs its path worked out; a cloud
someone already made joins at cleaning. A new kind of input (a heritage dataset with posed
photos, an airborne scan) is a new subclass registered with `register`, and nothing else
changes.

A source is only ever read. Nothing is written into it (principle 2).
"""

from __future__ import annotations

from pathlib import Path

from . import stages


class Source:
    """Something points come from. Subclasses say how to recognise it and which stages apply."""

    kind = "source"
    label = "A point source"

    def __init__(self, path):
        self.path = Path(path)

    @classmethod
    def recognises(cls, path: Path) -> bool:
        """True when path is this kind of source."""
        return False

    @property
    def name(self) -> str:
        """A short name for work folders and reports (letters and digits only)."""
        stem = self.path.stem if self.path.is_file() else self.path.name
        return "".join(ch for ch in stem if ch.isalnum() or ch in "-_") or "scan"

    def stage_names(self) -> list:
        """The stages that apply to this source, in running order."""
        return stages.names()

    def problems(self) -> list:
        """What is wrong with it, in plain words (empty when it can be used)."""
        return [] if self.path.exists() else [f"{self.path} doesn't exist."]

    def facts(self) -> dict:
        """What it holds, for the report."""
        return {"kind": self.kind, "path": str(self.path), "name": self.name}


class RavenRecording(Source):
    """A 3DMakerPro Raven recording: a RayStudio project folder (bags of lidar, motion sensor
    and two fisheye cameras, a calibration, and GNSS logs when it was on)."""

    kind = "raven"
    label = "Raven recording (RayStudio project folder)"

    @classmethod
    def recognises(cls, path: Path) -> bool:
        return path.is_dir() and (path / "calibration" / "calib.json").exists()

    @property
    def has_gnss(self) -> bool:
        """True when the recording holds GNSS logs."""
        return any(self.path.glob("RTK_*.bin"))

    def problems(self) -> list:
        out = super().problems()
        if out:
            return out
        if not any(self.path.rglob("*.bag")):
            out.append(f"{self.path.name} has a calibration but no recording (.bag files).")
        return out

    def facts(self) -> dict:
        bags = list(self.path.rglob("*.bag"))
        return {
            **super().facts(),
            "gnss": self.has_gnss,
            "bags": len(bags),
            "size_gb": round(sum(b.stat().st_size for b in bags) / 1e9, 1),
        }


class PlainCloud(Source):
    """A point cloud someone already made (LAZ, LAS, E57, PLY, or text columns x y z): tripod
    lidar, a registered merge, another program's export. It has no walking path and no photos,
    so it joins at cleaning."""

    kind = "cloud"
    label = "Point cloud file (LAZ, LAS, E57, PLY, text)"
    EXTENSIONS = (".laz", ".las", ".e57", ".ply", ".txt", ".xyz")

    @classmethod
    def recognises(cls, path: Path) -> bool:
        return path.is_file() and path.suffix.lower() in cls.EXTENSIONS

    def stage_names(self) -> list:
        return ["asmeasured", "clean", "planes", "mesh", "feet"]


_KINDS: list = []


def register(cls) -> type:
    """Add a kind of source. Kinds are tried in the order registered."""
    _KINDS.append(cls)
    return cls


def kinds() -> list:
    """Every registered kind of source."""
    return list(_KINDS)


def detect(path) -> Source:
    """The source at path. Raises ValueError, in plain words, when nothing recognises it."""
    p = Path(path)
    for cls in _KINDS:
        if cls.recognises(p):
            return cls(p)
    if not p.exists():
        raise ValueError(f"{p} doesn't exist.")
    known = "; ".join(k.label for k in _KINDS)
    raise ValueError(f"{p.name} isn't a kind of scan the engine knows. It reads: {known}.")


register(RavenRecording)
register(PlainCloud)
