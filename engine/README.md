# The Ridge Points engine

The heavy work on point clouds, as a stand-alone program: it builds a scan from a handheld lidar
recording (3DMakerPro Raven, a RayStudio project folder), places it on the map, merges several
scans of one site, cleans them, and holds the add-ons (mesh, splats). The QGIS plugin runs it as a
separate program; it also runs on its own, on a laptop or a workstation, and for other projects
(heritage scan datasets). It was the "scan pipeline" of the `studio` repository until Ridge Points 0.8.

The design is in `../docs/ARCHITECTURE.md`. Here: `docs/DECISIONS.md` (D1 to D39, each with its
reasoning), `docs/OPERATIONS.md` (every step and its cost in time), `docs/PIPELINE.md` (the lab
notebook: search it), `docs/PIPELINE-ARCHITECTURE.md` (the pipeline's own older overview).

## Install

From QGIS: the Ridge Points panel, *What's needed* › **Install scan engine**. It makes its own
Python 3.12 in `~/.ridgepoints/engine` and changes nothing else.

By hand (any Python 3.12 environment):

    pip install numpy scipy pyproj "laspy[lazrs]" pillow rosbags kiss-icp open3d pye57 gtsam

Optional programs, used when found: GDAL's `ogr2ogr` (GeoPackages of the walking paths), PCL's
`pcl_mls_smoothing` (the better smoother), RTKLIB (GPS post-processing), COLMAP and Brush (splats).

## Run

    export PYTHONPATH=<this folder>/src
    python -m points_engine check                 # what is installed here
    python -m points_engine site --scans <recording> <recording> ... --out <folder> --epsg <EPSG>
    python -m points_engine status --site <folder>

`site` builds each recording in its own work folder, checks each for doubled areas, chooses the
anchor, merges, and writes `<folder>/merged/gis/`. Stop it at any time; the same command picks up
where it left off. One scan alone: `python -m points_engine build --source <recording> --work <folder>`.
Every stage on its own: `python -m points_engine.scan.<stage> --work <folder>` (`python -m
points_engine stages` lists them).

About 5 to 6 minutes of computing per recorded minute on a 24-core workstation. No graphics card
is needed (splats are the exception).

## Rules

- **A recording is only read.** Nothing is written into it. Its `project_parameters.json` holds an
  NTRIP login: never print, copy or commit it.
- RayStudio's programs are never opened or decompiled; only its files are read (D1).
- Dependencies are permissive only: MIT, BSD, Apache (D3).

## Tests

    cd engine && PYTHONPATH=src python -m unittest discover -s tests -t .
