"""The docs check, run with the tests (`core/tests/test_docs.py`): what can be checked by reading.

- the version is the same in the four places it lives;
- `AGENTS.md`'s map names every module, and no module that is gone;
- `docs/CHANGELOG.md` has a heading for the version being built;
- briefs are named `YYYY-MM-DD-<author>-<topic>.md` (plus `README.md` and `_TEMPLATE.md`);
- no email address in the docs.

Whether a document says the right thing stays a person's job. Prints each problem; exits 1 if there are any."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE_DIRS = [
    "core/src/points_core",
    "qgis/ridge_points",
    "engine/src/points_engine",
    "engine/src/points_engine/scan",
    "tools",
]
DOCS = ["AGENTS.md", "README.md", "CONTRIBUTING.md", "CLAUDE.md", *(str(p) for p in Path("docs").rglob("*.md"))]
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")
BRIEF = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*-[a-z0-9][a-z0-9.-]*\.md$")


def versions() -> dict:
    out = {}
    m = re.search(r"^version=(.+)$", (ROOT / "qgis/ridge_points/metadata.txt").read_text(), re.M)
    out["metadata.txt"] = m.group(1).strip() if m else None
    for f in ("core/src/points_core/__init__.py", "engine/src/points_engine/__init__.py"):
        m = re.search(r'__version__ = "(.+)"', (ROOT / f).read_text())
        out[f] = m.group(1) if m else None
    m = re.search(r'^version = "(.+)"', (ROOT / "pyproject.toml").read_text(), re.M)
    out["pyproject.toml"] = m.group(1) if m else None
    return out


def modules() -> dict:
    """{name without .py: path} of every module the map should name (vendored copies and __init__ left out)."""
    out = {}
    for d in MODULE_DIRS:
        for p in sorted((ROOT / d).glob("*.py")):
            if p.name != "__init__.py" and p.name != "__main__.py":
                out[p.stem] = str(p.relative_to(ROOT))
    return out


def problems() -> list:
    out = []
    v = versions()
    if len(set(v.values())) != 1:
        out.append(f"the version differs: {v}")
    agents = (ROOT / "AGENTS.md").read_text()
    named = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)(?:\.py)?`", agents))
    mods = modules()
    for name, path in mods.items():
        if name not in named:
            out.append(f"AGENTS.md's map doesn't name {path}")
    for name in sorted(set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)\.py`", agents))):
        if name not in mods and not list(ROOT.glob(f"**/{name}.py")):
            out.append(f"AGENTS.md names {name}.py, which isn't there")
    version = next(iter(v.values()))  # (each build has its entry: the docs kept up to date, Fen 261220)
    if not re.search(rf"^## {re.escape(version)}\b", (ROOT / "docs" / "CHANGELOG.md").read_text(), re.M):
        out.append(f"docs/CHANGELOG.md has no heading for {version} (## {version} …)")
    for p in sorted((ROOT / "docs/briefs").glob("*.md")):
        if p.name not in ("README.md", "_TEMPLATE.md") and not BRIEF.match(p.name):
            out.append(f"brief not named YYYY-MM-DD-<author>-<topic>.md: {p.name}")
    for d in DOCS:
        p = ROOT / d
        if p.is_file():
            for n, line in enumerate(p.read_text().splitlines(), start=1):
                if EMAIL.search(line):
                    out.append(f"an email address in {d}, line {n}")
    return out


if __name__ == "__main__":
    ps = problems()
    for x in ps:
        print(x)
    sys.exit(1 if ps else 0)
