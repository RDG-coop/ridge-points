<img src="qgis/ridge_points/icons/ridgepoints.svg" alt="Ridge Points logo" width="96" align="right">

# Ridge Points

**Start here**: `docs/README.md` (the road map) and `AGENTS.md` (the rules, the contract for briefs and pull
requests, the map of the code). Licence: GPL-3.0 (`LICENSE`, `NOTICE`).

A QGIS plugin by Regenerative Design Group. It takes raw lidar (handheld Raven recordings, and airborne
scans from the state or USGS) and makes **located, aligned, coloured and classified point clouds**, with
the ground, buildings and trees found in them. It writes ordinary files (labelled clouds, a GeoPackage, a
ground DEM) that Ridge, or any GIS, can open. It works without Ridge.

| Part | What it is |
|---|---|
| `core/` | Finds ground, buildings and trees. Pure Python on numpy, scipy, GDAL and PDAL; runs inside QGIS. |
| `engine/` | Builds scans from recordings, places and merges them, cleans them. A stand-alone program with its own Python, installed from the panel. Runs on a laptop or a workstation, without a graphics card. |
| `qgis/` | The panel. |

- Install and use: `docs/INSTALLING.md`.
- The design and why: `docs/ARCHITECTURE.md`.
- How to make good scans in the field: `docs/SCANNING-TECHNIQUE.md`.
- Testing a build on a Mac: `docs/TESTING.md`.

## Develop

    python tools/test.py      # core tests, engine tests, style checks
    python tools/build.py     # the plugin zip

`CLAUDE.md` has the working principles and the layout.
