"""Build the QGIS plugin zip: dist/ridge_points-X.zip (install it with QGIS's "Install from ZIP").

    python tools/build.py

The core (core/src/points_core) and the scan engine's code (engine/src/points_engine) are copied
into the plugin folder. The versions in qgis/ridge_points/metadata.txt and both packages'
__init__.py must match.
"""

from __future__ import annotations

import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "core" / "src" / "points_core"
ENGINE = ROOT / "engine" / "src" / "points_engine"
PLUGIN = ROOT / "qgis" / "ridge_points"
DIST = ROOT / "dist"
SKIP = ("__pycache__", ".pyc", ".pytest_cache")
# a sandbox's stand-ins for protected files (empty, unreadable) appear in folders a session worked in: never copied
# or zipped (Fen 261215: the first 0.8.4 zip had 13 of them)
NOT_OURS = (".claude", ".mcp.json", ".vscode", ".idea", ".git")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", *NOT_OURS)


def versions() -> tuple:
    """(plugin version, core version, engine version)."""
    meta = re.search(r"^version=(.+)$", (PLUGIN / "metadata.txt").read_text(), re.M).group(1).strip()
    core = re.search(r'__version__ = "(.+)"', (CORE / "__init__.py").read_text()).group(1)
    eng = re.search(r'__version__ = "(.+)"', (ENGINE / "__init__.py").read_text()).group(1)
    return meta, core, eng


def vendor_core(plugin_dir: Path = PLUGIN) -> Path:
    """Copy the core into the plugin folder (as the zip has it)."""
    target = plugin_dir / "points_core"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(CORE, target, ignore=IGNORE)
    vendor_engine(plugin_dir)
    # the field guide PDF's source, and the GPL-3.0 and the attribution, travel with the plugin
    shutil.copy2(ROOT / "docs" / "SCANNING-TECHNIQUE.md", plugin_dir / "field_guide.md")
    for name in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / name, plugin_dir / name)
    return target


def vendor_engine(plugin_dir: Path = PLUGIN) -> Path:
    """Copy the scan engine's code into the plugin folder. It is never imported by QGIS: the
    engine's own Python runs it (points_core.engine), so updating the plugin updates the engine."""
    target = plugin_dir / "points_engine"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(ENGINE, target, ignore=IGNORE)
    return target


def build() -> Path:
    """Write the zip and return its path."""
    meta, core, eng = versions()
    if not meta == core == eng:
        sys.exit(
            f"Versions differ: metadata.txt says {meta}, points_core {core}, points_engine {eng}. Bump them together."
        )
    vendor_core()
    DIST.mkdir(exist_ok=True)
    out = DIST / f"ridge_points-{meta}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(PLUGIN.rglob("*")):
            rel = f.relative_to(PLUGIN)
            if any(part in NOT_OURS for part in rel.parts):
                continue
            if f.is_file() and not any(s in str(f) for s in SKIP):
                z.write(f, Path("ridge_points") / f.relative_to(PLUGIN))
    with zipfile.ZipFile(out) as z:  # checked, not assumed
        bad = [n for n in z.namelist() if any(p in NOT_OURS for p in Path(n).parts)]
    if bad:
        out.unlink()
        sys.exit(f"The zip would have held files that aren't the plugin's ({bad[:3]} …); nothing was written.")
    return out


if __name__ == "__main__":
    print(build())
