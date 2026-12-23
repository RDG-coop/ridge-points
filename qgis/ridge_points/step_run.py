"""Run: the status line, building the scans, finding things in them, and what happens when each ends.

A part of the panel (dock.RidgePointsDock), which holds its inputs, its values and the runs in hand.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsProject,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
)

from .parts import (
    StatusLine,
    layer_crs,
    restart_first,
)
from .points_core import assess, brush, engine, overall, roofer
from .points_core import panel as P
from .points_core.layout import WORKING
from .tasks import AdjustTask, RunTask


class RunStep:
    """Run: the status line, building the scans, finding things in them, and what happens when each ends."""

    def _scan_epsg(self):
        """The EPSG code of the chosen coordinate system, or raises ValueError in plain words."""
        crs = self.scan_crs.crs()
        if not crs.isValid():
            raise ValueError("Choose the coordinate system the scans are written in.")
        if crs.isGeographic():
            raise ValueError(
                f"{crs.description()} is in degrees. Choose a projected system (feet or metres), such as "
                "your state plane."
            )
        auth = str(crs.authid())
        if not auth.upper().startswith("EPSG:"):
            raise ValueError(f"{crs.description()} has no EPSG code; choose a standard projected system.")
        from .points_core.convert import target_srs

        target_srs(int(auth.split(":")[1]))  # (refuses a web map's system, in plain words)
        return int(auth.split(":")[1])

    def _scan_problems(self) -> list:
        out = []
        if not engine.python():
            out.append(engine.status()[1])
        if not self.inputs["recordings"]:
            out.append("Add at least one recording.")
        for p in self.inputs["recordings"]:
            out += engine.recording_problems(p)
        if not self.inputs["scan_out"]:
            out.append("Choose the project folder (Inputs).")
        return out

    def build_scans(self, remerge=()):
        """Start the scan engine on the recordings: to build and merge them, or (remerge: recordings) only to merge
        again with these where they were located."""
        probs = restart_first() + self._scan_problems()
        try:
            epsg = self._scan_epsg()
        except ValueError as e:
            probs.append(str(e))
        if probs:
            self.say(" ".join(probs), True)
            return
        if self.building or not self._let_go():
            return
        self._refresh_layer_exports()  # points taken from layers: written again, with any edits
        try:
            engine.start_site(
                self._scan_work(),
                self.inputs["recordings"],
                epsg,
                str(self.values.get("lever_arm") or ""),
                str(self.values.get("anchor") or "").strip(),
                [t for t in self.inputs["states"] if os.path.isfile(t)],
                float(self.values.get("shear_spacing") or 100.0),
                {
                    assess.scan_name(r): t
                    for r, t in self.inputs.get("ties", {}).items()
                    if r in self.inputs["recordings"] and os.path.isfile(t)
                },
                "raystudio",
                {
                    "ties_local": self._ties_local(),
                    "tie_floors": {assess.scan_name(r): z for r, z in (self.inputs.get("tie_floors") or {}).items()},
                    "remerge": [assess.scan_name(r) for r in remerge],
                    "survey_points": [self.inputs["survey"]]
                    if os.path.isfile(self.inputs.get("survey") or "")
                    else [],
                    "tight_shear": bool(self.values.get("tight_shear")),
                    "cut_doubled": bool(self.values.get("cut_doubled")),
                    "cut_ft": float(self.values.get("cut_ft") or 1.5),
                    "path_correct": bool(self.values.get("path_correct")),
                    "products": [k for k in ("mesh", "splat") if self.values.get(k)],
                    "product_settings": P.product_settings(self.values),
                    "brush": brush.find(self.inputs.get("brush") or "") or "",
                    "deliver": self.inputs["scan_out"],
                    "name": self.inputs.get("name") or "",
                },
            )
        except RuntimeError as e:
            self.say(str(e), True)
            return
        now, was = self._built_from(), self.inputs.get("built_from")
        if remerge and was is not None:  # (points given to another scan since are still to be used by Run)
            now = {**was, **{P.key_of(r): now[P.key_of(r)] for r in remerge}}
        self.inputs["built_from"] = now
        self._save()
        self._plan_run(True, find=self.chain, remerge=bool(remerge))
        self._set_building(True)
        self.scan_progress.setValue(0)
        if not os.path.isfile(self.inputs["state"] or ""):
            self.say(
                "No airborne scan is chosen, so the ground scans are placed by the scanner's GPS alone "
                "(heights can be off by many feet). Choose the airborne scan first for a better fit.",
                True,
            )
        if remerge:
            self._open("run")  # its progress and messages are there
            self.say("Merging again with the scans you located… Nothing is built again.")
            return
        self.say(
            "Building the scans… This keeps going if you close QGIS; the panel picks it up again when you come back."
        )

    def stop_scans(self):
        if engine.stop_site(self._scan_work()):
            self.say("Stopping the build. Finished stages are kept.")
        self._poll_scans()

    def _set_building(self, on: bool):
        self.building = on
        (self.scan_timer.start if on else self.scan_timer.stop)()
        self._refresh_buttons()
        self._refresh_status()  # (the last run's green checks stayed on Run to Post Processing: Fen 261220)

    def _poll_scans(self, first=False):
        out = self._scan_work()
        if not out:
            return
        p = engine.site_progress(out)
        if p["state"] == "none":
            return
        if p["state"] == "running":
            if not self.building:
                self._set_building(True)
            if self.overall is None:  # (QGIS was closed and opened again meanwhile)
                self._plan_run(True, find=self.chain)
            at = self.overall.building(out)
            self._show_where(at)
            self.scan_progress.setValue(int(100 * (at or p)["fraction"]))
            self.scan_step.setText(p["text"], "\n".join(p["notes"][-12:]))
            self.rolling.step(f"Scan engine: {p['text']}")
            return
        self.scan_progress.setValue(int(100 * p["fraction"]))
        self.scan_step.setText(p["text"], "\n".join(p["notes"][-12:]))
        was = self.building
        if was:
            if self.overall is not None and self.overall.measured >= overall.ENOUGH:
                from qgis.core import QgsSettings

                QgsSettings().setValue(self.PACE_KEY, round(self.overall.pace, 3))
            if not self.chain or p["state"] != "done":
                self.overall = None
            self._set_building(False)
            self.scan_step.setText(p["text"], "\n".join(p["notes"][-12:]))
        if first or not was:
            return
        self.inputs["scan_notes"] = p["notes"][-20:]
        self._scans_finished(p)

    def _scans_finished(self, p):
        """The build ended: say how, and put the cloud to classify among the Site's ground-based scans."""
        failed = (p.get("remerge") or {}).get("failed")
        if failed:  # Locate individual scans: the last merge stands
            self.chain = False
            self._fill_located()
            self._take_back()
            self.say(f"The scans weren't merged again: {failed}. The last merge stands.", True)
            return
        if (p.get("remerge") or {}).get("located"):
            self.inputs["rerun"] = True  # what was found came from the last merge
        left = [f"{n} ({why})" for n, why in p.get("left_out") or []]
        cloud = p["outputs"].get("classify")
        if p["state"] == "done" and cloud and os.path.isfile(cloud) and p["outputs"].get("on_map"):
            from .points_core import adjust

            folder, work, name = self.inputs["scan_out"], self._scan_work(), self.inputs.get("name") or ""
            if adjust.needs_again(folder, work, name):  # the rebuild delivered unadjusted files
                self._start_adjust(AdjustTask(folder, work, name), then=lambda: self._scans_ready(p, left))
                return
            self._scans_ready(p, left)
        else:
            self._scans_not_ready(p)

    def _scans_ready(self, p, left):
        """The ground scans are built (and adjusted, if they were): use them, and carry on if Run asked to."""
        cloud = p["outputs"].get("classify")
        if cloud not in self.inputs["ground"]:
            self.inputs["ground"].append(cloud)
            self._fill_scans()
        self._fill_scans()  # (which recordings the merge left out is marked in the list)
        self._save()
        self._refresh_status()
        self._fill_files()
        self._show_adjustments()
        self._fill_located()
        remerged = bool((p.get("remerge") or {}).get("located"))
        self._drop_to_place()
        if self._to_place():
            self._show_to_place()
        if remerged:  # (Fen 261220: see the new merge at once, adjust it in B, then C's Run again)
            self._take_back()
            self._show_merged()
        elif not self.chain:  # nothing more follows: show what was made
            self.load_results()
        msg = f"The ground scans are built: the files are in {self.inputs['scan_out']}."
        if remerged:
            msg = (
                "The scans are merged again, and the new merged scan is shown. Adjust it if it needs it (Post "
                "Processing › B), then C › Run again finds the ground, buildings and trees on it."
            )
        if left:
            msg += " Left out: " + "; ".join(left) + "."
        self.say(msg, bool(left))
        if self.chain:  # Run goes straight on to finding the ground, buildings and trees
            self.chain = False
            self.classify()

    def _scans_not_ready(self, p):
        if p["state"] == "done":
            self.chain = False
            self._save()
            self._fill_scans()
            self._fill_located()
            self._refresh_status()
            self._show_to_place()
            self._open("locate")
            self.say(
                "The scans are built, but none has a place on the map yet (no GPS, no transform points). They are "
                "shown in their own local feet. Under Step 6 › A: select the merged scan, Transform points… › Pick "
                "on the map, Preview, then Remerge.",
                True,
            )
        else:
            self.chain = False
            self._save()
            self._take_back()
            self.say(p["text"] or "The build stopped. Resume picks up where it left off.", True)

    # ------------------------------------------------------------------ Run

    def _status_row(self):
        """The one status, at the top of the Run step above the buttons (Fen 261213: "consolidated to the top
        inside the
        general panel above the run buttons"): the next step for a new user, what is happening during a
        run, and anything needing attention in red after a caution sign."""
        self.where = QLabel()  # during a run: "Step 3 of 11: …", and the time left (Fen 261220)
        self.where.setWordWrap(True)
        self.where.setTextFormat(Qt.TextFormat.RichText)
        self.where.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.where.setMinimumWidth(10)
        self.where.setToolTip(
            "The whole run, from the first step to the last. The time is an estimate: from how long these steps "
            "usually take, the length of your recordings, and how fast this computer has been so far. Whether a scan "
            "needs correcting is only known once it is built, so it can change by an hour or more on a large site."
        )
        self.where.setVisible(False)
        self.boxes["run"].layout().addWidget(self.where)
        self.status = StatusLine()
        self.boxes["run"].layout().addWidget(self.status)

    PACE_KEY = "ridge_points/pace"  # how fast this computer built its last scans, against the usual
    WRITE_KEY = "ridge_points/write_rate"  # minutes per million points to write a labelled cloud here

    def _plan_run(self, building: bool, find: bool, remerge=False):
        """The run about to start (or found going) as steps, for the line above the status."""
        from qgis.core import QgsSettings

        try:
            pace = float(QgsSettings().value(self.PACE_KEY, "") or 0) or None
        except (TypeError, ValueError):
            pace = None
        v = self.values
        products = [k for k in ("mesh", "splat") if v.get(k)]
        if "mesh" in products and P.product_settings(v).get("textured"):
            products.append("textured")
        elements = bool(v.get("elements", True))
        self.overall = overall.Overall(
            [(assess.scan_name(r), overall.size_of(r)) for r in self.inputs["recordings"]] if building else [],
            products if building and not remerge else [],
            find=find,
            buildings=elements and bool(v.get("buildings", True)),
            trees=elements and bool(v.get("trees", True)),
            remerge=remerge,
            pace=pace,
            find_minutes=self.inputs.get("find_minutes"),
            write_rate=self._setting(self.WRITE_KEY),
            photo=find and bool(v.get("ground_photo", True)) and bool(self.inputs["recordings"]),
            photo_minutes=self.inputs.get("photo_minutes"),
        )

    @staticmethod
    def _setting(key):
        from qgis.core import QgsSettings

        try:
            return float(QgsSettings().value(key, "") or 0) or None
        except (TypeError, ValueError):
            return None

    def _show_where(self, at):
        import html

        head, left = overall.lines(at)
        self.where.setText(f"<b>{html.escape(head)}</b><br>{html.escape(left)}")
        self.where.setVisible(bool(head))

    def _run_row(self):
        """Under the status: Run (or Resume and Run New when a run was left part way), Pause, Stop, and
        the progress bar (Fen 2026-12-12)."""
        lay = self.boxes["run"].layout()
        row = QHBoxLayout()
        self.run_button = QPushButton("Run")
        self.run_button.setToolTip(
            "Everything, in order: build the ground scans from their recordings, place and merge them, then "
            "find the ground, buildings and trees. Finished parts are never done again."
        )
        self.run_button.clicked.connect(self.run)
        self.resume_button = QPushButton("Resume")
        self.resume_button.setToolTip("Carry on from where the last run stopped. Finished parts are kept.")
        self.resume_button.clicked.connect(self.run)
        self.new_button = QPushButton("Run New")
        self.new_button.setToolTip(
            "Start again from nothing. The earlier results are not deleted: their folders are renamed "
            "with the date and time."
        )
        self.new_button.clicked.connect(self.run_new)
        self.pause_button = QPushButton("Pause")
        self.pause_button.setToolTip(
            "Finish the step in hand, then stop, so nothing is done twice. Resume carries on from there."
        )
        self.pause_button.setEnabled(False)
        self.pause_button.clicked.connect(self.pause)
        self.cancel_button = QPushButton("Stop")
        self.cancel_button.setToolTip(
            "Stop now. Finished steps are kept; the step in hand is given up and done again next time."
        )
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        for w, stretch in ((self.run_button, 2), (self.resume_button, 1), (self.new_button, 1)):
            row.addWidget(w, stretch)
        row.addWidget(self.pause_button)
        row.addWidget(self.cancel_button)
        lay.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        lay.addWidget(self.progress)
        self.step = self.status  # what a run is doing goes in the one status line
        # a caret shows everything inside it again when it is opened: put the buttons right after
        self.boxes["run"].collapsedStateChanged.connect(lambda *_a: self._refresh_buttons())
        # the ground scans' build reports through the same bar and buttons
        self.scan_progress, self.scan_step = self.progress, self.step
        self.build_button, self.stop_button = self.run_button, self.cancel_button

    def _partial(self) -> bool:
        """Was a run left part way? (The ground scans' build stopped or failed, or things were being
        found and never finished.)"""
        out = self._scan_work()
        if (
            out
            and self.inputs["recordings"]
            and engine.site_progress(out)["state"] in ("stopped", "failed", "paused")
        ):
            return True
        res = self.inputs.get("out")
        if res and os.path.isdir(res):
            work = os.path.join(res, WORKING)
            if not os.path.isdir(work):  # 0.8.0's name for it
                work = os.path.join(res, f"{self.inputs['name']}_points_work")
            from .points_core import names

            return os.path.isdir(work) and not names.existing(
                [self.inputs.get("project") or res, res], self.inputs["name"], "gpkg"
            )
        return False

    def _refresh_buttons(self):
        """Run alone, or Resume and Run New when a run was left part way; Stop while one is going."""
        if not hasattr(self, "run_button"):
            return
        busy = self._busy()
        partial = (not busy) and self._partial()
        self.run_button.setVisible(not partial)
        self.resume_button.setVisible(partial)
        self.new_button.setVisible(partial)
        for w in (self.run_button, self.resume_button, self.new_button):
            w.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        self.pause_button.setEnabled(busy)
        if not busy:
            self.where.setVisible(False)

    def _scans_to_build(self) -> bool:
        """Are there recordings whose build isn't finished yet?"""
        if not self.inputs["recordings"]:
            return False
        p = engine.site_progress(self._scan_work())
        cloud = p["outputs"].get("classify") if p["state"] == "done" else None
        if not (cloud and os.path.isfile(cloud)):
            return True
        # recordings added, or transform points given or changed, since (Fen 261219: points given to a scan that was
        # left out would have changed nothing). Before 0.8.7.6 this wasn't kept: built again if any was left out.
        self._refresh_layer_exports()  # (points taken from a layer, with any edits)
        was = self.inputs.get("built_from")
        if (was != self._built_from()) if was is not None else bool(self._left_out()):
            return True
        asked = [k for k in ("mesh", "splat") if self.values.get(k)]  # (ticked after the scans were built)
        return engine.products_to_make(self._scan_work(), asked, P.product_settings(self.values))

    def run(self):
        """Run (and Resume): build the ground scans if there are recordings not built yet, then find
        the ground, buildings and trees. Each part picks up where it left off."""
        if self.building or self.task is not None:
            return
        if self._busy():
            self.say(
                "Something is still running (an adjustment, a scan being placed or the ground photo): wait for it, "
                "or stop it, first.",
                True,
            )
            return
        if not self.inputs.get("project"):
            self.say("Choose the project folder first (Inputs).", True)
            return
        self._open("run")  # its progress and messages are there
        if self._scans_to_build():
            self.chain = True
            self.build_scans()
            if not self.building:
                self.chain = False
        elif self._off_map() and not self.inputs["ground"]:  # (Fen 261220: a new site, not on the map yet)
            self._open("locate")
            self._refresh_status()
        else:
            self.classify()
        self._refresh_buttons()

    def run_new(self):
        """Start again from nothing: the earlier results' folders are renamed, never deleted."""
        import time

        folders = [f for f in (self.inputs.get("scan_out"), self.inputs.get("out")) if f and os.path.isdir(f)]
        names = "\n".join(folders)
        ask = (
            "Start again from nothing?\n\nThe earlier results are kept: these folders are renamed with "
            f"today's date and time, and new ones are made.\n\n{names}"
        )
        if folders and QMessageBox.question(self, "Ridge Points", ask) != QMessageBox.StandardButton.Yes:
            return
        stamp = time.strftime("%Y%m%d-%H%M")
        for f in folders:
            try:
                os.rename(f, f"{f}_before_{stamp}")
            except OSError as e:
                self.say(f"{Path(f).name} couldn't be renamed ({e}), so nothing was started.", True)
                return
        self.inputs.pop("last_outputs", None)
        self.inputs["ground"] = [g for g in self.inputs["ground"] if os.path.isfile(g)]
        self._fill_scans()
        self._save()
        self.run()

    def _problems(self) -> list:
        gone = [n.title for n in getattr(self, "missing", []) if n.essential]
        out = restart_first()
        out += [f"Not ready: {' and '.join(gone)} missing (see Advanced › Dependencies)."] if gone else []
        if not self.inputs["states"] and not self.inputs["ground"] and not self.inputs["recordings"]:
            out.append("Add ground scans, an airborne scan, or both (Step 1: Inputs).")
        for p in self.inputs["states"]:
            if not os.path.isfile(p):
                out.append(f"{Path(p).name} isn't there any more.")
        for p in self.inputs["ground"]:
            if not os.path.isfile(p):
                out.append(f"{Path(p).name} isn't there any more.")
        return out

    def _refresh_status(self):
        """The next step (or what needs attention), in the status line at the top of Run, and the sign
        after each step's title."""
        if not hasattr(self, "status"):
            return
        gone = [Path(p).name for p in self.inputs["states"] + self.inputs["ground"] if not os.path.isfile(p)]
        missing = [n.title for n in getattr(self, "missing", []) if n.essential]
        busy = self._busy()
        st = {
            "busy": busy,
            "missing": missing,
            "gone": gone,
            "gone_where": "site" if any(not os.path.isfile(p) for p in self.inputs["states"]) else "scans",
            "project": self.inputs.get("project"),
            "scans": len(self.inputs["recordings"]) + len(self.inputs["ground"]),
            "airborne": len(self.inputs["states"]),
            "partial": (not busy) and self._partial(),
            "done": bool(self._outputs()) and not self.inputs.get("rerun"),
            "rerun": bool(self.inputs.get("rerun")),
            "assessed": bool(getattr(self, "assessed", None)),
            "ask": (getattr(self, "assessed", None) or {}).get("ask") or [],
            "heights": "" if busy or self.inputs.get("rerun") else self._heights_off(),
            "left_out": [] if busy else self._left_out(),
            "off_map": (not busy) and bool(self._off_map()),
            "recordings": len(self.inputs["recordings"]),
            "doubled": [] if busy or self.values.get("cut_doubled") else self._doubled(),
            "loaded": self._loaded(),
        }
        lacks = P.optional_needs(
            self.values,
            len(self.inputs["recordings"]),
            bool(roofer.find()),
            brush.find(self.inputs.get("brush") or "") is not None,
        )
        st["optional_needs"] = lacks
        self.optional_line.setText(" ".join(lacks), None, bool(lacks))
        self.optional_line.setVisible(bool(lacks))
        self._mark_steps(st)
        if busy:
            return  # the run's own progress text is shown meanwhile
        text, warn = P.next_step(st)
        self.status.setText(text, None, warn)

    def _loaded(self) -> bool:
        """Are this site's results in the map?"""
        name = f"RidgePoints: {self.inputs.get('name') or ''}"
        return any(g.name() == name for g in QgsProject.instance().layerTreeRoot().findGroups(True))

    def _ours(self) -> list:
        """The finished files a run, a remerge or an adjustment writes over."""

        def flat(v):
            if isinstance(v, dict | list):
                return [y for x in (v.values() if isinstance(v, dict) else v) for y in flat(x)]
            return [v] if isinstance(v, str) else []

        return [p for p in flat([self._scan_outputs(), self._outputs() or {}]) if os.path.isfile(p)]

    def _let_go(self) -> bool:
        """Before finished files are written over: on Windows, where a file open in QGIS can't be replaced, the layers
        made from this project's results are taken out of the map (_take_back loads them again). Layers a person made
        (transform points, drawn buildings) stay. False, and said, when something else still holds a file."""
        from .points_core import inuse, ties

        if not inuse.HELD:
            return True
        proj, gone = QgsProject.instance(), []
        ours = {os.path.normcase(os.path.realpath(p)) for p in self._ours()}
        roots = [os.path.normcase(os.path.realpath(f)) + os.sep for f in self._result_folders()]
        for key, layer in list(proj.mapLayers().items()):
            f = os.path.normcase(os.path.realpath(layer.source().split("|")[0]))
            mine = f in ours or any(f.startswith(r) for r in roots)
            if mine and os.path.normcase(ties.FOLDER) not in f and os.sep + "inputs" + os.sep not in f:
                gone.append(key)
        if gone:
            proj.removeMapLayers(gone)
            self.let_go = True
        for _try in range(20):  # (QGIS closes a layer's file a moment after the layer is gone)
            QApplication.processEvents()
            still = inuse.held(self._ours())
            if not still:
                return True
            time.sleep(0.25)
        self._take_back()
        self.say(str(inuse.InUse(still)), True)
        return False

    def _result_folders(self) -> list:
        return [f for f in (self.inputs.get("scan_out"), self.inputs.get("out")) if f]

    def _take_back(self):
        """The layers _let_go took out, loaded again (what is there now)."""
        if self.__dict__.pop("let_go", False) and (self._outputs() or self._scan_outputs().get("classify")):
            self.load_results()

    def classify(self):
        """Find the ground, buildings and trees (in the background), and write the results."""
        probs = self._problems()
        if probs:
            self.say(" ".join(probs), True)
            return
        if self.task is not None:
            return
        assigned = layer_crs(list(self.inputs["states"]) + list(self.inputs["ground"]))
        away = assess.off_site(self.inputs["ground"], self.inputs["states"], self.inputs.get("ties"), assigned)
        if away:  # nothing found could be right: said before anything runs (Fen 261219)
            self.say(" ".join(away), True)
            return
        epsg, note = None, ""
        try:
            epsg = self._scan_epsg()
        except ValueError as e:
            note = f"{e} Scans are used in the coordinate systems they come in."
            self.say(note, True)
        try:
            boundary = self._boundary_wkt(epsg)
        except (ValueError, OSError) as e:
            self.say(str(e), True)
            return
        built = self._scan_outputs()
        merged = built.get("classify")
        if self.inputs["recordings"] and merged and os.path.isfile(merged) and merged not in self.inputs["ground"]:
            # (Fen 261216: a run went ahead with the airborne scan only, saying nothing, though the recordings
            # were built): the built ground scan is always part of the run
            self.inputs["ground"].append(merged)
            self._fill_scans()
            self._save()
            self.say(f"The built ground scan {Path(merged).name} was added to the run (it wasn't in the list).")
        if not self._let_go():
            return
        cleaned = [g for g in self.inputs["ground"] if g in {built.get("classify"), built.get("smoothed")}]
        if self.overall is None:
            self._plan_run(False, find=True)
        self.find_started = time.time()
        self.task_started = time.strftime("%H:%M")
        self.task = RunTask(
            dict(
                self.inputs,
                ground=list(self.inputs["ground"]),
                scan_paths=self._scan_outputs().get("paths") or "",
                boundary_wkt=boundary,
                epsg=epsg,
                crs_note=note,
                assigned=assigned,
                cleaned=cleaned,
                left_out=self._left_out() if merged in self.inputs["ground"] else [],
                smoothed=(
                    {built["classify"]: built["smoothed"]}
                    if built.get("classify") in self.inputs["ground"] and built.get("smoothed")
                    else {}
                ),
                drawn_file=self._drawn_file(),
            ),
            dict(self.values),
        )
        self.task.taskCompleted.connect(lambda: self._done(True))
        self.task.taskTerminated.connect(lambda: self._done(False))
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        QgsApplication.taskManager().addTask(self.task)
        self.timer.start()
        self._refresh_buttons()
        self._refresh_status()
        self._poll()
        self.rolling.block("Run started", self._diagnostics(False))
        self.say("Finding the ground, buildings and trees… (finished parts are kept)")

    def pause(self):
        """Finish the step in hand, then stop. (Stop gives the step in hand up.)"""
        self.chain = False
        if self.building:
            if engine.pause_site(self._scan_work()):
                self.say("Pausing: the step in hand is finished first. Resume carries on from there.")
            else:
                self.say("The pause couldn't be asked for (the scans' folder can't be written).", True)
        if self.task is not None:
            self.task.cancel()
            self.say("Pausing after the current step…")

    def cancel(self):
        self.chain = False
        if self.building:
            self.stop_scans()
        if self.task is not None:
            self.task.cancel()
            self.say("Stopping after the current step…")
        self.stop_photo()

    def _poll(self):
        if self.install_task is not None:
            self.install_progress.setValue(int(self.install_task.progress()))
            self.install_step.setText(self.install_task.text)
        if self.task is not None:
            done = float(self.task.progress())
            spent = (time.time() - self.find_started) / 60
            photo = self.task.photo_done  # (None until everything is found)
            if photo is None:
                at = self.overall.finding(done, spent, self.task.text) if self.overall else None
            else:
                done = photo
                spent = (time.time() - self.task.found_at) / 60
                at = self.overall.photo(done, spent) if self.overall else None
            self._show_where(at)
            self.progress.setValue(int(100 * at["fraction"] if at else done))
            self.step.setText(self.task.text)
            self.rolling.step(f"{done:.0f}% {self.task.text}")

    def _match_vertical_crs(self, cloud):
        """The QGIS project's vertical system in the run's height unit (Fen 261216: the project's was NAVD88 in
        metres, so QGIS drew the airborne scan's heights, stored in US survey feet, 60 ft low in profiles, while the
        scans, which declare no vertical system, were drawn as stored)."""
        from qgis.core import QgsCoordinateReferenceSystem

        from .points_core.lasheader import read_header

        try:
            vert = QgsCoordinateReferenceSystem.fromWkt(read_header(cloud).wkt).verticalCrs() if cloud else None
            proj = QgsProject.instance()
            have = proj.verticalCrs()
        except (AttributeError, OSError, ValueError):  # an older QGIS, or no airborne cloud: nothing to match
            return
        if vert is None or not vert.isValid():
            return
        if have.isValid() and have.mapUnits() == vert.mapUnits():
            return
        ok = proj.setVerticalCrs(vert)
        if isinstance(ok, tuple):
            ok = ok[0]
        if ok:
            was = have.description() if have.isValid() else "none"
            self.say(
                f"The project's vertical coordinate system is now {vert.description()} (it was {was}), so QGIS draws "
                "every layer's heights in the run's unit in profiles. Change it in Project › Properties › CRS."
            )

    def _done(self, ok):
        if self.install_task is None:
            self.timer.stop()
        task, self.task = self.task, None
        if self.overall is not None and self.overall.write_known:
            from qgis.core import QgsSettings

            QgsSettings().setValue(self.WRITE_KEY, round(self.overall.write_rate, 4))
        self.overall = None
        if task is None:  # its project was closed while it ran
            return
        self._refresh_buttons()
        self.last_report = task.report.text()
        self._show_diagnostics()
        if ok and task.job is not None:
            self.progress.setValue(100)
            self.step.setText("Done")
            self.outputs = task.job.outputs
            self.inputs["last_outputs"] = task.job.outputs
            self.inputs.pop("rerun", None)  # found again on the scan as it now is
            # (the longer of this run and the last: a run that used finished parts again says little)
            found = task.found_at or time.time()
            spent = round((found - self.find_started) / 60, 1)
            if task.photo and not task.photo.get("kept"):
                self.inputs["photo_minutes"] = round((time.time() - found) / 60, 1)
            self.inputs["find_minutes"] = max(spent, float(self.inputs.get("find_minutes") or 0))
            self._save()
            self.__dict__.pop("let_go", None)
            self.load_results()
            self._match_vertical_crs(task.job.outputs.get("state_cloud"))
            warns = len(task.report.warnings)
            left = P.left_out_text(task.inputs.get("left_out") or [], len(self.inputs["recordings"]))
            check = f"{warns} thing{'s' if warns != 1 else ''} to check in the report." if warns else ""
            photo = "The ground photo is made: tick Ground photo in the Layers panel to see it." if task.photo else ""
            self._show_photo_state()
            self.say(" ".join(x for x in ("Done.", left, photo, check) if x), bool(left))
        else:
            self._take_back()
            self._refresh_status()
            self.step.setText("Stopped")
            self.say(task.error or "The run was cancelled. Finished parts are kept.", True)
        self._show_diagnostics()  # (with how it ended)
        self.rolling.block("Run ended", self._diagnostics(False))
