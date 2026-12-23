"""Running the PDAL pipelines: the one place the core talks to PDAL.

`PdalRunner` runs `points_core.pipelines` with PDAL (bindings or the pdal command). The tests use a
stand-in with the same methods (core/tests/fakepdal.py) where PDAL isn't installed.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import numpy as np

from . import pipelines
from .grids import GridSpec
from .pdaltools import PdalFailed, PdalTools, class_counts


class PdalRunner:
    """Runs the plugin's PDAL pipelines."""

    def __init__(self, pdal: PdalTools | None = None):
        self.pdal = pdal or PdalTools()

    def describe(self) -> str:
        """Which PDAL is used."""
        return self.pdal.describe()

    def prepare(self, src: str, dst: str, units, smrf, clean, keep_ground: bool = False, crop=None) -> dict:
        """Clean, find ground (or keep the file's own with keep_ground), write the working copy;
        returns {class: count}."""
        _n, md = self.pdal.run(
            pipelines.clean_and_ground(src, dst, units, smrf, clean, keep_ground, crop),
            label=f"{'Cleaning' if keep_ground else 'Ground in'} {Path(src).name}",
            metadata=True,
        )
        return class_counts(md)

    def merge(self, srcs: list, dst: str):
        """Several working copies as one file."""
        self.pdal.run(pipelines.merge(srcs, dst), label="Taking the ground-based scans together")

    def reproject(self, src: str, dst: str, out_srs: str, in_srs: str | None = None):
        """A copy of a cloud in another coordinate system, heights included (COPC)."""
        from . import convert
        from .lasheader import read_header

        self.pdal.run(
            convert.pipeline(src, dst, out_srs, in_srs, read_header(src).scales), label=f"Converting {Path(src).name}"
        )

    def pulses(self, src: str) -> dict:
        """Neighbouring points with their pulse's time and scan angle (degrees), for `heights.beam_factor`: the
        middle of an indexed (COPC) file, else the file's first three million points."""
        from . import lasraw

        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "pulses.las")
            self.pdal.run(pipelines.pulses(src, dst), label=f"Checking the heights of {Path(src).name}")
            return lasraw.read(dst) if os.path.exists(dst) else {k: np.zeros(0) for k in ("X", "Y", "Z")}

    def transform(self, src: str, dst: str, matrix: list):
        """A copy with every point moved by a 4 × 4 matrix (everything else in the file kept)."""
        from . import adjust

        self.pdal.run(adjust.cloud_pipeline(src, dst, matrix), label=f"Moving {Path(src).name}")

    def scale_heights(self, src: str, dst: str, factor: float, srs: str):
        """A copy with every height multiplied by factor (everything else kept)."""
        self.pdal.run(
            [
                {"type": "readers.las", "filename": str(src)},
                {"type": "filters.assign", "value": f"Z = Z * {factor!r}"},
                {"type": "writers.copc", "filename": str(dst), "forward": "all", "a_srs": srs, "extra_dims": "all"},
            ],
            label=f"Scaling the heights of {Path(src).name}",
        )

    def read(self, src: str, conditions, extra: tuple = (), step: int = 1, crop: list | None = None) -> dict:
        """{dimension: array} of the points meeting the conditions (every step-th): X, Y, Z,
        ReturnNumber, NumberOfReturns, Classification and the extra dimensions (e.g.
        HeightAboveGround). Fast for millions of points (a plain LAS file read with numpy)."""
        from . import lasraw

        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "points.las")
            self.pdal.run(
                pipelines.points_las(src, conditions, dst, tuple(extra), step, crop),
                label=f"Reading points from {Path(src).name}",
            )
            if not os.path.exists(dst):
                return {d: np.zeros(0) for d in ("X", "Y", "Z", *extra)}
            return lasraw.read(dst, tuple(extra))

    def grid(self, src: str, spec: GridSpec, outputs: dict, conditions, dimension: str = "Z"):
        """Write rasters of the points meeting the conditions on the run's grid."""
        self.pdal.run(pipelines.grid(src, spec, outputs, conditions, dimension), label=f"Gridding {Path(src).name}")

    def hag(self, src: str, dst: str, ground_tif: str):
        """Working copy with HeightAboveGround from the blended ground."""
        ground = pipelines.ground_for_heights(ground_tif, f"{dst}.ground.tif")
        self.pdal.run(pipelines.hag(src, dst, ground), label=f"Heights above ground in {Path(src).name}")

    def points(self, src: str, conditions, dims: list) -> dict:
        """{dimension: array} of the points meeting the conditions."""
        if self.pdal.bindings:
            import pdal

            p = pdal.Pipeline(__import__("json").dumps({"pipeline": pipelines.points(src, conditions, dims)}))
            try:
                p.execute()
            except RuntimeError as e:
                raise PdalFailed(f"Reading points from {Path(src).name} failed: {e}") from e
            arrays = p.arrays
            if not arrays or len(arrays[0]) == 0:
                return {d: np.zeros(0) for d in dims}
            a = np.concatenate(arrays) if len(arrays) > 1 else arrays[0]
            return {d: np.asarray(a[d], dtype=np.float64) for d in dims}
        with tempfile.TemporaryDirectory() as tmp:
            csv = os.path.join(tmp, "points.csv")
            self.pdal.run(pipelines.points(src, conditions, dims, csv), label=f"Reading points from {Path(src).name}")
            if not os.path.exists(csv) or os.path.getsize(csv) == 0:
                return {d: np.zeros(0) for d in dims}
            data = np.loadtxt(csv, delimiter=",", skiprows=1, ndmin=2)
        if data.size == 0:
            return {d: np.zeros(0) for d in dims}
        return {d: data[:, i] for i, d in enumerate(dims)}

    def label(
        self,
        src: str,
        dst: str,
        id_rasters: dict,
        rules,
        tree_slabs=None,
        wall_cells=None,
        structures=None,
        roof_tops=None,
        crop=None,
        also=None,
    ) -> dict:
        """Write the labelled cloud; returns {class: count}."""
        _n, md = self.pdal.run(
            pipelines.label(src, dst, id_rasters, rules, tree_slabs, wall_cells, structures, roof_tops, crop, also),
            label=f"Labelling {Path(src).name}",
            metadata=True,
        )
        return class_counts(md)
