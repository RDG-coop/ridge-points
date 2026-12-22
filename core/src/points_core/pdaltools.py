"""Finding and running PDAL, without asking for a path.

Started from Ridge's (ridge_core/pdaltools.py); the two may differ (Fen 261220, the outside review's P5). Added:
the plugin's own wording and `run(..., metadata=True)`, which returns PDAL's metadata (stage
statistics) by either route. Looked for in this order:

1. PDAL's Python bindings (``import pdal``), when the app's Python has them;
2. the ``pdal`` command: a path saved once in the plugin's settings, then PATH, then the app's own
   folders (QGIS ships PDAL tools), then the usual install places (MacPorts, Homebrew,
   OSGeo4W, conda environments).

When none is found it says so in plain words, with how to install PDAL. Pipelines are plain PDAL
JSON; both routes run the same JSON.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


class PdalNotFound(RuntimeError):
    """No way to run PDAL here; the message says what to do."""


class PdalFailed(RuntimeError):
    """A pipeline ran and failed; the message has PDAL's own words."""


HOW_TO_INSTALL = (
    "RidgePoints needs PDAL (free point cloud software) for this step and couldn't find it.\n"
    "• macOS: install it with Homebrew (brew install pdal) or MacPorts (sudo port install pdal).\n"
    "• Windows: install it with OSGeo4W (choose the pdal package) or conda (conda install -c conda-forge pdal).\n"
    "Then run this again: the plugin finds it by itself. If it is somewhere unusual, give its path in the "
    "algorithm's 'PDAL command' setting (find it with 'which pdal' on macOS, 'where pdal' on Windows)."
)


class PdalTools:
    """How PDAL is run on this computer (bindings or the pdal command)."""

    def __init__(self, saved_path: str = "", app_prefix: str = "", log=None, prefer_command: bool = False):
        self.saved_path = (saved_path or "").strip()
        self.app_prefix = app_prefix or ""
        self.log = log or (lambda *_a: None)
        self.prefer_command = prefer_command
        self._exe = None
        self._bindings = None

    # ------------------------------------------------------------------ finding

    @property
    def bindings(self) -> bool:
        """True when PDAL's Python bindings can be imported (and the command isn't preferred)."""
        if self.prefer_command and self.executable:
            return False
        if self._bindings is None:
            try:
                import pdal  # noqa: F401

                self._bindings = True
            except ImportError:
                self._bindings = False
        return self._bindings

    def candidates(self) -> list:
        """Places a pdal command may be, most specific first."""
        home = Path.home()
        out = []
        if self.saved_path:
            out.append(self.saved_path)
        w = shutil.which("pdal")
        if w:
            out.append(w)
        pre = self.app_prefix
        if pre:
            out += [
                os.path.join(pre, "bin", "pdal"),
                os.path.join(pre, "bin", "pdal.exe"),
                os.path.join(pre, "MacOS", "pdal"),
                os.path.join(os.path.dirname(pre), "MacOS", "pdal"),
                os.path.normpath(os.path.join(pre, "..", "MacOS", "bin", "pdal")),
            ]
        out += [
            "/opt/local/bin/pdal",  # MacPorts
            "/opt/homebrew/bin/pdal",  # Homebrew (Apple silicon)
            "/usr/local/bin/pdal",  # Homebrew (Intel), source builds
            "/usr/bin/pdal",
            r"C:\OSGeo4W\bin\pdal.exe",
            r"C:\OSGeo4W64\bin\pdal.exe",
            os.path.join(sys.prefix, "bin", "pdal"),
            os.path.join(sys.prefix, "Library", "bin", "pdal.exe"),
        ]
        for root in ("miniconda3", "miniforge3", "mambaforge", "anaconda3", "micromamba", ".conda"):
            out += sorted(glob.glob(str(home / root / "envs" / "*" / "bin" / "pdal")))
            out += sorted(glob.glob(str(home / root / "envs" / "*" / "Library" / "bin" / "pdal.exe")))
            out.append(str(home / root / "bin" / "pdal"))
        return list(dict.fromkeys(out))

    @property
    def executable(self) -> str | None:
        """The pdal command found, or None."""
        if self._exe is None:
            self._exe = next((c for c in self.candidates() if os.path.isfile(c) and os.access(c, os.X_OK)), "")
        return self._exe or None

    @property
    def available(self) -> bool:
        """True when PDAL can be run by either route."""
        return self.bindings or self.executable is not None

    def describe(self) -> str:
        """Which route is used, in words."""
        if self.bindings:
            return "PDAL's Python bindings"
        if self.executable:
            return f"the pdal command at {self.executable}"
        return "not found"

    def require(self):
        """Raise PdalNotFound (with how to install) when PDAL can't be run."""
        if not self.available:
            raise PdalNotFound(HOW_TO_INSTALL)

    # ------------------------------------------------------------------ running

    def run(self, pipeline: list | dict, label: str = "PDAL", metadata: bool = False):
        """Run a pipeline (list of stages, or {"pipeline": [...]}).

        Returns the point count when known (bindings), else -1; with metadata=True returns
        (count, metadata dict). Raises PdalNotFound / PdalFailed."""
        self.require()
        spec = pipeline if isinstance(pipeline, dict) else {"pipeline": pipeline}
        text = json.dumps(spec)
        self.log(f"{label}: running with {self.describe()}")
        if self.bindings:
            import pdal

            try:
                p = pdal.Pipeline(text)
                n = int(p.execute())
            except RuntimeError as e:
                raise PdalFailed(f"{label} failed: {e}") from e
            if not metadata:
                return n
            md = p.metadata
            return n, (json.loads(md) if isinstance(md, str) else md)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pipeline.json")
            mdpath = os.path.join(tmp, "metadata.json")
            with open(path, "w") as fh:
                fh.write(text)
            cmd = [self.executable, "pipeline", path]
            if metadata:
                cmd += ["--metadata", mdpath]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0:
                err = "\n".join(line for line in (r.stderr or r.stdout or "").splitlines() if line.strip())[-1500:]
                raise PdalFailed(f"{label} failed (PDAL said):\n{err}")
            if not metadata:
                return -1
            try:
                with open(mdpath) as fh:
                    return -1, json.load(fh)
            except (OSError, ValueError) as e:
                raise PdalFailed(f"{label} ran but PDAL wrote no readable metadata ({e})") from e

    def info(self, path) -> dict:
        """pdal info --summary of a file (bounds, count, srs)."""
        self.require()
        if self.bindings:
            import pdal

            p = pdal.Pipeline(json.dumps({"pipeline": [str(path)]}))
            p.execute()
            return json.loads(p.metadata) if isinstance(p.metadata, str) else p.metadata
        r = subprocess.run([self.executable, "info", "--summary", str(path)], capture_output=True, text=True)
        if r.returncode != 0:
            raise PdalFailed(f"Couldn't read {Path(path).name}: {r.stderr.strip()[-500:]}")
        return json.loads(r.stdout)


def find_stage_metadata(metadata: dict, stage: str) -> list:
    """Every metadata block PDAL wrote for a stage type (e.g. "filters.stats"), by either route.

    The bindings give {"metadata": {"filters.stats": {...}}}; the command's --metadata file gives
    {"stages": {"filters.stats": {...}}}; a stage used twice may be a list."""
    out = []

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == stage:
                    out.extend(v if isinstance(v, list) else [v])
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(metadata or {})
    return out


LAST_UNREAD: list = []  # the stats PDAL wrote that couldn't be read (for the report and diagnostics)


def class_counts(metadata: dict) -> dict:
    """{class code: point count} from a filters.stats stage run with enumerate=Classification.

    PDAL has written the counts as "2.000000/12345" strings, and as a list of counts beside a list of
    values; both are read. When neither is found, what PDAL wrote is kept in LAST_UNREAD."""
    LAST_UNREAD.clear()
    for block in find_stage_metadata(metadata, "filters.stats"):
        stats = block.get("statistic", block.get("statistics", []))
        stats = stats if isinstance(stats, list) else [stats]
        for s in stats:
            if not isinstance(s, dict) or s.get("name") != "Classification":
                continue
            counts = s.get("counts") or []
            values = s.get("values") or []
            out = {}
            if isinstance(s.get("bins"), dict):  # {"2.000000": 120527}
                for k, v in s["bins"].items():
                    if _is_number(str(k)) and str(v).isdigit():
                        out[int(float(k))] = int(v)
                if out:
                    return out
            if isinstance(counts, dict):
                counts = [f"{k}/{v}" for k, v in counts.items()]
            for i, c in enumerate(counts):
                value, sep, n = str(c).partition("/")
                if sep and _is_number(value) and n.strip().isdigit():
                    out[int(float(value))] = int(n)
                elif not sep and str(c).strip().isdigit() and i < len(values) and _is_number(str(values[i])):
                    out[int(float(values[i]))] = int(c)
            if out:
                return out
            LAST_UNREAD.append(json.dumps(s)[:400])
    return {}


def _is_number(text: str) -> bool:
    """True when text reads as a number ("2", "2.000000")."""
    head, _, tail = text.strip().partition(".")
    return head.lstrip("-").isdigit() and (tail == "" or tail.isdigit())
