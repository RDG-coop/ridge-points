"""The Ridge Points engine: the heavy work on point clouds, as a stand-alone program.

It builds a scan from a recording (the walking path, the coloured cloud), places it on the map,
merges several scans of one site, cleans them, and makes the add-ons (mesh, splats). It has its
own Python environment and never imports QGIS, so the same engine runs on a laptop, on a
workstation, and for other projects (docs/ARCHITECTURE.md §4).

    python -m points_engine check              what is installed here
    python -m points_engine build ...          one scan, restartable
    python -m points_engine site ...           several scans: build each, merge, write the files
    python -m points_engine status --work W    where a job stands

Parts:
  sources   what points come from (a Raven recording, a plain cloud)
  stages    every step, registered once
  jobs      one restartable run on one work folder, and its record (job.json)
  site      several scans of one place
  scan/     the stages themselves, one module each
"""

__version__ = "0.8.9.6"
