"""What the panel runs in the background, each a QGIS task."""

from __future__ import annotations

import os
import time
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsTask,
)

from .points_core import engine
from .points_core import panel as P


class AdjustTask(QgsTask):
    """Moving the finished ground scans by transform points (or again, after a rebuild), in the background."""

    def __init__(self, folder, work, name, fit=None, points=""):
        super().__init__("Ridge Points: adjusting the merged ground scan")
        self.folder, self.work, self.name, self.fit, self.points = folder, work, name, fit, points
        self.error, self.moved = None, []

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        from .points_core import adjust
        from .points_core.inuse import InUse
        from .points_core.pdaltools import PdalNotFound, PdalTools

        try:
            pd = PdalTools(app_prefix=QgsApplication.prefixPath())
            if self.fit is None:
                self.moved = [adjust.apply_again(pd, self.folder, self.work, self.name)]
            else:
                self.moved = adjust.apply(pd, self.folder, self.work, self.name, self.fit, self.points)
            return True
        except (adjust.AdjustFailed, PdalNotFound, InUse, OSError) as e:
            self.error = str(e)
        except Exception as e:  # anything else: said in plain words, with what it was
            self.error = f"Something went wrong while adjusting the scan: {e}"
        return False


class PhotoTask(QgsTask):
    """The ground photo, made from the scanner's photos in the background."""

    def __init__(self, work, folder, name, ground, gpkg):
        flag = getattr(getattr(QgsTask, "Flag", QgsTask), "CanCancel", None) or QgsTask.CanCancel
        super().__init__("Ridge Points: making the ground photo", flag)
        self.work, self.folder, self.name, self.ground, self.gpkg = work, folder, name, ground, gpkg
        self.error, self.made, self.text = None, None, "Starting"

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        from .points_core import groundphoto
        from .points_core.inuse import InUse

        def progress(pct, text):
            self.text = text
            self.setProgress(float(pct))

        try:
            self.made = groundphoto.make(
                self.work, self.folder, self.name, self.ground, self.gpkg, progress, self.isCanceled
            )
            return True
        except (groundphoto.PhotoFailed, InUse, OSError) as e:
            self.error = str(e)
        except Exception as e:  # anything else: said in plain words, with what it was
            self.error = f"Something went wrong while making the ground photo: {e}"
        return False


class RunTask(QgsTask):
    """The whole run (SiteJob) in the background, with real progress and cancelling."""

    def __init__(self, inputs: dict, values: dict):
        flag = getattr(getattr(QgsTask, "Flag", QgsTask), "CanCancel", None) or QgsTask.CanCancel
        super().__init__("RidgePoints: finding trees and buildings", flag)
        self.inputs, self.values = inputs, values
        self.text = "Starting"
        self.job = None
        self.error = None
        self.found_at = self.photo_done = self.photo = None  # when all was found; the ground photo: percent, result
        from .points_core.report import Report

        self.report = Report()

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        from .points_core.inuse import InUse
        from .points_core.pdaltools import PdalNotFound, PdalTools
        from .points_core.report import Stop
        from .points_core.runner import PdalRunner
        from .points_core.site import SiteJob

        def progress(pct, text):
            self.setProgress(float(pct))
            if text:
                self.text = text

        try:
            v = self.values
            from .points_core.inputs import prepare

            runner = PdalRunner(PdalTools(app_prefix=QgsApplication.prefixPath()))
            if self.inputs.get("crs_note"):
                self.report.warn(self.inputs["crs_note"])
            for name, why in self.inputs.get("left_out") or []:  # first, and counted (Fen 261219)
                self.report.warn(f"The recording {name} is NOT in these results: {why}.")

            def say(text):
                self.text = text

            got = prepare(self.inputs, runner, self.report, say)
            airborne, cleaned = got.airborne, got.cleaned
            self.inputs["ground"], self.inputs["smoothed"] = got.ground, got.smoothed
            out = self.inputs.get("out") or ""
            # in a project, the labelled clouds go in its two folders, not beside their sources
            scans_dir = self.inputs.get("scan_out") or ""
            dirs = {"state": out, "scan": scans_dir if os.path.isdir(scans_dir) else out} if out else None
            self.job = SiteJob(
                airborne,
                self.inputs["ground"],
                out_dir=self.inputs.get("out") or None,
                name=self.inputs.get("name") or None,
                settings=P.site_settings(v),
                buildings=bool(v.get("elements", True) and v.get("buildings", True)),
                shells=True,
                trees=bool(v.get("elements", True) and v.get("trees", True)),
                clouds=bool(v.get("clouds", True)),
                runner=runner,
                progress=progress,
                report=self.report,
                cancelled=self.isCanceled,
                boundary=self.inputs.get("boundary_wkt"),
                cloud_dirs=dirs,
                readme=bool(out),
                cleaned=sorted(cleaned),
                smoothed=self.inputs.get("smoothed") or {},
                drawn_buildings=self.inputs.get("drawn_file") or None,
                categories_dir=self.inputs.get("project") if out else None,
                delivered={"scan_paths": self.inputs.get("scan_paths") or ""},  # (contract 6.0's list)
            )
            self.job.run()
            self.found_at = time.time()
            if v.get("ground_photo", True) and dirs:
                self._ground_photo(dirs["scan"])
            if out and not v.get("keep_working", False):  # (Fen 261219: deleted once a run has finished)
                self.text = "Clearing the working files"
                self._clear_working(out)
            return True
        except (Stop, PdalNotFound, InUse) as e:
            self.error = str(e)
        except Exception as e:  # anything else: said in plain words, with what it was
            import traceback

            self.error = f"Something went wrong: {e} (Advanced › Diagnostics › Copy diagnostics, and send it to RDG)"
            self.report.warn(traceback.format_exc())
        return False

    def _ground_photo(self, scans_dir):
        """The ground photo, last (Fen 261223: "make it a default for a run"). Never in the way of a run that has
        finished: what can't be made, or was stopped, is said."""
        from .points_core import groundphoto

        work = engine.work_folder(scans_dir)
        if not os.path.isfile(os.path.join(work, "merged", "DONE.json")):
            self.report.info("No ground photo: it is made from Raven recordings' photos, and none are in this run.")
            return
        later = "The rest of the run is complete; Step 6 › D makes the ground photo any time."
        out, name = self.job.outputs, self.inputs.get("name")
        self.photo_done = 0.0

        def progress(pct, text):
            self.photo_done, self.text = float(pct), f"The ground photo: {text[:1].lower()}{text[1:]}"

        try:
            if not name:
                from .points_core import names

                name = names.site_of(out.get("gpkg") or "site")
            made = groundphoto.make(
                work, scans_dir, name, out.get("ground"), out.get("gpkg"), progress, self.isCanceled, again=False
            )
        except Exception as e:  # (its own words, or whatever went wrong: the results stand)
            if self.isCanceled():
                self.report.skipped(f"The ground photo was stopped. {later}")
            else:
                self.report.warn(f"The ground photo wasn't made: {e} {later}")
            return
        self.photo = made
        if made.get("kept"):
            self.report.info("The ground photo is as it was: nothing it is made from has changed.")
            return
        self.report.info(
            f"Ground photo: {Path(made['path']).name}, {made['acres']:.2f} acres at "
            f"{made['pixel_in']:.1f} in a pixel."
        )
        if made.get("without_photos"):
            self.report.info(f"Not in the ground photo, as they have no photos: {', '.join(made['without_photos'])}.")

    def _clear_working(self, out):
        """Never in the way of a run that has finished: what can't be cleared is said."""
        from .points_core import tidy

        try:
            freed, failed = tidy.after_run(out)
            scans = self.inputs.get("scan_out") or ""
            if scans and os.path.isdir(scans):  # (Fen 261220: the ground scans' build too)
                more, bad = tidy.photos(engine.work_folder(scans))
                freed, failed = freed + more, failed + bad
        except OSError as e:
            freed, failed = 0, [str(e)]
        if failed:
            self.report.warn(f"Some working files couldn't be removed: {'; '.join(failed[:3])}.")
        elif freed:
            self.report.info(
                f"Working files deleted: {tidy.words(freed)} (tick Keep working files under Advanced › Working "
                "files to keep them)."
            )


class WalkTask(QgsTask):
    """How each recording was walked, read by the scan engine in the background (some seconds each)."""

    def __init__(self, todo: list):
        flag = getattr(getattr(QgsTask, "Flag", QgsTask), "CanCancel", None) or QgsTask.CanCancel
        super().__init__("Ridge Points: reading how the scans were walked", flag)
        self.todo, self.found = todo, {}  # [(recording, its work folder)]; {recording: what was found}

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        for k, (rec, work) in enumerate(self.todo):
            if self.isCanceled():
                return False
            try:
                self.found[rec] = engine.technique(rec, work)
            except Exception as e:  # never in the way of the rest of what Assess says
                self.found[rec] = {"error": str(e)[:200]}
            self.setProgress(100.0 * (k + 1) / len(self.todo))
        return True


class LocateTask(QgsTask):
    """One scan tried where its transform points put it, by the scan engine in the background (Fen 261220)."""

    def __init__(self, rec, *args):
        super().__init__(f"Ridge Points: previewing {Path(rec).name}")
        self.rec, self.args, self.got, self.error = rec, args, {}, None

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        try:
            self.got = engine.locate(*self.args)
        except Exception as e:  # said in plain words, with what it was
            self.got = {"ok": False, "problem": str(e)[:300]}
        return True


class OwnFileTask(QgsTask):
    """A scan in the merge written by itself in its own local feet, to pick its S points on (seconds)."""

    def __init__(self, work, scan):
        super().__init__(f"Ridge Points: writing {scan} by itself")
        self.work, self.scan, self.path, self.error = work, scan, "", None

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        try:
            self.path = engine.write_own_file(self.work, self.scan)
        except Exception as e:  # said in plain words, with what it was
            self.error = str(e)[:300]
        return True


class InstallTask(QgsTask):
    """Installing the scan engine in the background (a few minutes), with real progress."""

    def __init__(self):
        super().__init__("Ridge Points: installing the scan engine")
        self.text = "Starting"
        self.error = None
        self.log = []

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        def progress(frac, text):
            self.setProgress(100.0 * float(frac))
            self.text = text

        try:
            engine.install(progress, self.log.append)
            return True
        except engine.InstallFailed as e:
            self.error = str(e)
        except Exception as e:  # anything else: said in plain words, with what it was
            self.error = f"Something went wrong while installing the scan engine: {e}"
        return False


class DownloadTask(QgsTask):
    """Downloading airborne lidar tiles in the background, with real progress."""

    def __init__(self, collection, folder):
        super().__init__(f"Ridge Points: downloading {collection.name}")
        self.collection, self.folder = collection, folder
        self.files, self.error = [], None

    def run(self):  # noqa: D102 (QGIS's name; runs in a background thread)
        from .points_core import airborne

        try:
            self.files = airborne.download(
                self.collection, self.folder, lambda f, _t: self.setProgress(100.0 * f), self.isCanceled
            )
            return True
        except airborne.DownloadFailed as e:
            self.error = str(e)
        except Exception as e:  # anything else: said in plain words, with what it was
            self.error = f"Something went wrong while downloading: {e}"
        return False
