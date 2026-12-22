"""Run the tests and the style checks (before delivering).

    python tools/test.py            # everything
    python tools/test.py -k ground  # a quick check while working (arguments go to pytest)

Needs Python with numpy, scipy, GDAL's Python bindings, laspy[lazrs], pyproj, pytest and ruff; the
engine's tests also need KISS-ICP and Open3D (they are skipped, and said, where those are missing).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(args: list) -> int:
    """Run pytest (with args), then ruff when running everything."""
    rc = subprocess.call([sys.executable, "-m", "pytest", "-q", *args], cwd=ROOT)
    if args:
        return rc
    rc |= engine_tests()
    where = ["core", "qgis", "tools", "engine"]
    import importlib.util
    import shutil

    # ruff as a Python module (pip) or as a program on the PATH (conda)
    ruff = [sys.executable, "-m", "ruff"] if importlib.util.find_spec("ruff") else [shutil.which("ruff") or "ruff"]
    for cmd in (["check", *where], ["format", "--check", *where]):
        rc |= subprocess.call([*ruff, *cmd], cwd=ROOT)
    # private words (the maintainers' list, outside the repository): none in any tracked file
    rc |= subprocess.call([sys.executable, str(ROOT / "tools" / "check_private.py")], cwd=ROOT)
    return rc


def engine_tests() -> int:
    """The scan engine's own tests (unittest). They need the engine's libraries (KISS-ICP, Open3D):
    where those aren't installed the tests are skipped, and that is said."""
    import importlib.util
    import os

    gone = [m for m in ("kiss_icp", "open3d", "laspy", "pyproj") if importlib.util.find_spec(m) is None]
    if gone:
        print(f"Engine tests SKIPPED: this Python has no {', '.join(gone)}. Run them with the engine's Python.")
        return 0
    env = dict(os.environ, PYTHONPATH=str(ROOT / "engine" / "src"))
    return subprocess.call(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=ROOT / "engine", env=env
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
