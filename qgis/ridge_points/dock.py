"""The RidgePoints panel in QGIS: drawn from points_core.panel (as Ridge's panel is from ridge_core.panel),
with the form parts of Ridge's own renderer (panel_qt.py). Thin: it gathers the inputs, runs
points_core.site.SiteJob in the background (a QGIS task), shows real progress and the report, and loads
the results as layers.
"""

from __future__ import annotations

import json
from pathlib import Path

from qgis.core import (
    QgsProject,
)
from qgis.gui import (
    QgsDockWidget,
    QgsFileWidget,
)
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import panel_qt
from .parts import (
    KEY,
    Caret,
    StatusLine,
)
from .points_core import __version__, assess, engine, log, roofer
from .points_core import panel as P
from .step_advanced import AdvancedStep
from .step_assess import AssessStep
from .step_inputs import InputsStep
from .step_post import PostStep
from .step_results import ResultsStep
from .step_run import RunStep


class RidgePointsDock(InputsStep, AssessStep, RunStep, ResultsStep, PostStep, AdvancedStep, QgsDockWidget):
    """The panel."""

    def __init__(self, iface):
        super().__init__("Ridge Points")
        self.setObjectName("RidgePointsDock")
        self.iface = iface
        self.task = None
        self.locate_task = None
        self.adjust_task = None
        self.forms = {}
        self.values = dict(P.DEFAULTS)
        self.inputs = self._fresh_inputs()
        self.install_task = None
        self.walked, self.walk_task = {}, None  # how each recording was walked (Assess), and the task reading it
        self.rolling = log.Rolling()  # the diagnostics file in the project folder
        from qgis.core import QgsSettings

        from .points_core import home

        home.choose(QgsSettings().value(self.HOME_KEY, "") or None)  # the install folder chosen on this computer
        self.closing = False  # QGIS is closing its project
        self.building = False
        self.chain = False  # a Run that builds the ground scans first goes on to find things after
        self.overall, self.find_started = None, 0.0  # the run in hand as steps, with its time left
        self.last_report = ""
        self.follow_trees = False
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._poll)
        self.scan_timer = QTimer(self)
        self.scan_timer.setInterval(2000)
        self.scan_timer.timeout.connect(self._poll_scans)
        self._load()
        self._build()
        # the inputs and settings belong to the QGIS project (Fen 261212): a new project starts from
        # the defaults, and opening one shows what was saved in it
        proj = QgsProject.instance()
        if hasattr(proj, "aboutToBeCleared"):  # (QGIS 3.32 on)
            proj.aboutToBeCleared.connect(self._project_closing)
        proj.cleared.connect(self._project_closed)
        proj.readProject.connect(self._project_changed)
        proj.crsChanged.connect(self._project_crs_changed)

    @staticmethod
    def _fresh_inputs() -> dict:
        d = {"state": "", "states": [], "ground": [], "out": "", "name": "", "boundary": ""}
        d.update(
            recordings=[],
            scan_out="",
            scan_crs="",
            scan_notes=[],
            project="",
            code="",
            ties={},
            tie_frames={},
            tie_floors={},
            located={},
            survey="",
        )
        d.update(brush="")
        return d

    def _project_closing(self, *_a):
        """QGIS is closing its project: nothing is saved until it has. It forgets what the project saved first and
        takes the layers away after, and the boundary's box, seeing its layer go, saved the old inputs into the empty
        project (Fen 261219: the last file's data still shown)."""
        self.closing = True

    def _project_closed(self, *_a):
        self.closing = False
        proj = QgsProject.instance()
        if proj.readEntry(KEY, "panel", "")[0]:  # (an older QGIS, which doesn't say it is about to)
            proj.removeEntry(KEY, "panel")
            proj.setDirty(False)
        self._project_changed()

    def _project_changed(self, *_a):
        """Another project (or a new, empty one) is in QGIS now: start from the defaults, take what
        that project saved, and draw the panel again."""
        if self.task is not None:  # its results belong to the project that was closed
            self.task.cancel()
            self.task = None
        if self.__dict__.get("photo_task") is not None:
            self.photo_task.cancel()
            self.photo_task = None
        self.scan_timer.stop()
        self.building, self.chain, self.last_report, self.follow_trees = False, False, "", False
        self.overall = None
        self.outputs, self.assessed = None, None
        if self.walk_task is not None:
            self.walk_task.cancel()
        self.walked = {}
        self.rolling = log.Rolling()
        self.values = dict(P.DEFAULTS)
        self.inputs = self._fresh_inputs()
        self._load()
        try:
            self._build()
        except RuntimeError:  # QGIS is closing and the panel is already gone
            return

    def start_fresh(self):
        """Forget what Ridge Points saved in this QGIS project and start from the defaults (Fen 261216: "an option
        to start fresh from a file where something has been run previously"; deleting the folders left the old
        settings and warnings in the project). Files on disk are left as they are."""
        if self._busy():
            self.say("Stop the run in hand first (Stop), then start fresh.", True)
            return
        text = (
            "Start fresh in this QGIS project?\n\n"
            "• Every input, setting, the last run's report and its warnings are forgotten; the panel goes back to "
            "its defaults.\n"
            "• The Ridge Points layer groups are taken out of the project (Layers panel).\n\n"
            "Nothing on disk is deleted: the Ridge Points folders and their files stay where they are (delete them "
            "yourself if you want them gone, or use Clear working files first).\n\n"
            "Save the QGIS project afterwards to keep it fresh."
        )
        if QMessageBox.question(self, "Ridge Points: start fresh", text) != QMessageBox.StandardButton.Yes:
            return
        proj = QgsProject.instance()
        root = proj.layerTreeRoot()
        gone = 0
        for g in [g for g in root.findGroups(True) if g.name().startswith(("RidgePoints: ", "Ridge Points: "))]:
            ids = [n.layerId() for n in g.findLayers()]
            g.parent().removeChildNode(g)
            proj.removeMapLayers([i for i in ids if not root.findLayer(i)])
            gone += 1
        proj.removeEntry(KEY, "panel")
        self.scan_timer.stop()
        self.building, self.chain, self.last_report, self.follow_trees = False, False, "", False
        self.overall = None
        self.outputs, self.assessed = None, None
        self.values = dict(P.DEFAULTS)
        self.inputs = self._fresh_inputs()
        proj.setDirty(True)
        self._build()
        self.say(
            "Started fresh: the panel is back to its defaults"
            + (f", and {gone} Ridge Points layer group(s) left the project" if gone else "")
            + ". Files on disk are untouched. Save the project to keep it so."
        )

    def _build(self):
        """Draw the whole panel from self.values and self.inputs."""
        if self.inputs.get("state") and not self.inputs.get("states"):  # a project saved by 0.7
            self.inputs["states"] = [self.inputs["state"]]
        self._derive()
        self.forms = {}
        for name in ("run_button", "assess_line"):
            self.__dict__.pop(name, None)
        old = self.widget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self.body = body
        self.layout_ = QVBoxLayout(body)
        self.layout_.setContentsMargins(4, 4, 4, 4)
        scroll.setWidget(body)
        self.setWidget(scroll)
        if old is not None:
            old.deleteLater()

        self.boxes = {}
        self.titles = {x.key: x.title for x in P.SECTIONS}  # (the signs after them are added by _mark_steps)
        for sec in P.SECTIONS:  # a caret each, inside its parent's caret, in the order described
            box = Caret(sec.title)
            box.setObjectName(f"ridgepoints_{sec.key}")
            box.setToolTip(sec.hint)
            if sec.check:  # the check box beside the caret: whether this part is run
                box.setCheckable(True)
                box.setChecked(bool(self.values.get(sec.check)))
                box.toggled.connect(lambda on, k=sec.check: self._set_value(k, bool(on)))
            box.setCollapsed(sec.key not in P.OPEN)
            box._follow()
            box.collapsedStateChanged.connect(lambda *_a: QTimer.singleShot(0, self._align))
            parent = self.boxes[sec.parent].layout() if sec.parent else self.layout_
            self.boxes[sec.key] = box
            parent.addWidget(box)
            if sec.key in P.TOPS or sec.parent == "post":  # one open at a time, as in Ridge (Fen 261219, 261220)
                box.collapsedStateChanged.connect(lambda *_a, k=sec.key: self._only(k))
            if sec.key == "run":
                self._status_row()  # what to do next (or what is happening), then Run and the bar
                self._run_row()
            elif sec.key == "optional":
                self.optional_line = StatusLine()  # what a ticked process still lacks
                self.optional_line.setVisible(False)
                box.layout().addWidget(self.optional_line)
            elif sec.key == "inputs":
                self._inputs_top()  # the project folder, code, boundary and surveyed points, above the scans
            if not sec.built:
                box.layout().addWidget(panel_qt.note_label(P.NOT_BUILT, sec.hint))
        for key, note in (("run_photo", P.PHOTO_NOTE), ("mesh", P.MESH_NOTE), ("splat", P.SPLAT_NOTE)):
            self.boxes[key].layout().addWidget(panel_qt.note_label(note, self.boxes[key].toolTip()))
        form = panel_qt.form_layout()
        self.brush_file = QgsFileWidget()
        self.brush_file.setToolTip(
            "Only to use a copy of Brush (the splat trainer) you have already; empty uses the one installed under "
            "Advanced › Dependencies"
        )
        self.brush_file.setFilePath(self.inputs.get("brush", ""))
        self.brush_file.fileChanged.connect(lambda p: self._set_input("brush", p))
        panel_qt.add_row(
            form,
            "Another Brush program",
            self.brush_file,
            "Leave empty to use the one installed under Advanced › Dependencies.",
            "Only to use a copy of Brush you have already",
        )
        self._assess_section()
        self._results_section()
        self._post_section()
        self._scans_section()
        self._site_section()
        self._settings_section()
        for key in ("buildings", "trees", "mesh", "splat"):
            self._form(key)
        self.boxes["splat"].layout().addLayout(form)
        lay = self.boxes["elements_adv"].layout()  # both lots of settings in one caret (Fen 261219)
        for key, title in (("buildings_adv", "Buildings"), ("trees_adv", "Trees")):
            lay.addWidget(QLabel(f"<b>{title}</b>"))
            self.forms[key] = panel_qt.options_form(P.options(key, self.values), self._set_value, self._act)
            panel_qt.narrow(self.forms[key])
            lay.addWidget(self.forms[key])
        foot = QHBoxLayout()
        foot.addWidget(
            panel_qt.small_button(
                "Field guide (PDF)",
                self.open_field_guide,
                "How to scan a site so it processes well: written from what processing has taught, as a PDF",
            )
        )
        foot.addWidget(
            panel_qt.small_button(
                "Start fresh…",
                self.start_fresh,
                "Forget everything Ridge Points saved in this QGIS project (inputs, settings, the last run, its "
                "warnings) and take its layers out of the project. Files on disk are not touched.",
            )
        )
        foot.addWidget(
            panel_qt.small_button(
                "Update from zip…", self.update_plugin, "Install a newer ridge_points zip over this one"
            )
        )
        self.boxes["advanced"].layout().addLayout(foot)
        self.boxes["advanced"].layout().addWidget(panel_qt.note_label(f"Ridge Points {__version__}"))  # (Fen 261216)
        self._needs_section()
        # a caret inside another goes after its parent's own contents (the inputs' Advanced below their
        # settings, Diagnostics and Dependencies below Advanced's buttons)
        for sec in P.SECTIONS:
            if sec.parent in ("settings", "advanced"):
                lay = self.boxes[sec.parent].layout()
                lay.removeWidget(self.boxes[sec.key])
                lay.addWidget(self.boxes[sec.key])
        self.layout_.addStretch(1)
        self._refresh_status()
        self._fill_files()
        self._poll_scans(first=True)  # a build left running when QGIS was closed is picked up again
        self._refresh_buttons()
        QTimer.singleShot(0, self._align)

    def _only(self, key):
        """One step open at a time: the one just opened closes the others."""
        if self.boxes[key].isCollapsed():
            return
        parent = {x.key: x.parent for x in P.SECTIONS}
        same = P.TOPS if key in P.TOPS else [x.key for x in P.SECTIONS if x.parent == parent.get(key)]
        for k in same:
            if k != key and k in self.boxes and not self.boxes[k].isCollapsed():
                self.boxes[k].setCollapsed(True)

    def _open(self, key):
        """Open a step, or a caret inside one with everything round it."""
        parent = {x.key: x.parent for x in P.SECTIONS}
        while key:
            self.boxes[key].setCollapsed(False)
            key = parent[key]

    def _mark_steps(self, st):
        """The sign after each title: a green check when a step is complete, a caution sign where something needs
        attention (in the title, so it shows whether the caret is open or closed)."""
        done, look = set(P.complete(st)), set(P.attention(st))
        if st.get("optional_needs"):
            look.add("optional")
        for key, box in self.boxes.items():
            sign = P.CAUTION if key in look else (P.DONE if key in done else "")
            box.setTitle(self.titles[key] + (f"  {sign}" if sign else ""))

    def _align(self):
        """The inputs' left edges in one column, all down the panel (Fen 261213)."""
        try:
            panel_qt.align_columns(self.body)
        except RuntimeError:  # the panel was drawn again meanwhile
            pass

    def showEvent(self, event):  # noqa: N802 (Qt's name)
        super().showEvent(event)
        QTimer.singleShot(0, self._align)

    def _scan_work(self) -> str:
        """The engine's working folder of this project's ground scans ("" before a project folder is chosen)."""
        out = self.inputs.get("scan_out")
        return str(engine.work_folder(out)) if out else ""

    def _derive(self):
        """The folders and the site's name, from the project folder and code (Fen 2026-12-12): the
        built ground scans in "Lidar Scan_<code>", what is found in "Lidar_<code>"."""
        self._move_earlier_project()
        f = P.project_folders(self.inputs.get("project", ""), self.inputs.get("code", ""))
        self.inputs.update(scan_out=f["ground"], out=f["airborne"], name=f["name"])
        self.rolling.follow(self.inputs.get("project", ""))
        return f

    def _move_earlier_project(self):
        """A project made by 0.8.7 or before, moved to contract 6.0's folders (Fen 261220): the folders renamed,
        what a person doesn't open in backend/, the scan engine's records following, and every path this panel saved.
        Never while the scan engine is working in it."""
        from .points_core import layout

        project, code = self.inputs.get("project", ""), self.inputs.get("code", "")
        if not project or not code:
            return
        old = Path(project) / layout.GROUND_WAS.format(code=layout.safe_code(code))
        for work in (old / engine.WORKING, old):
            if (work / "site.json").exists() and engine.site_progress(work)["state"] == "running":
                return  # (moved once it has finished)
        try:
            moved = layout.migrate(project, code)
        except OSError as e:
            self.say(
                f"The project's folders couldn't be moved to the new names ({e}); they are used where they are.", True
            )
            return
        if not moved:
            return

        def follow(v):
            if isinstance(v, str):
                return layout.follow(v, moved)
            if isinstance(v, list):
                return [follow(x) for x in v]
            if isinstance(v, dict):
                return {follow(k): follow(x) for k, x in v.items()}
            return v

        self.inputs = follow(self.inputs)
        self._save()
        self.say(
            "This project's folders have their new names (Lidar Ground Scan_, Lidar Air Scan_), with what you don't "
            "need to open moved into backend/ in each. Nothing was built again. Layers in the map that were loaded "
            "from the old places need loading again: Step 5 › Load the results."
        )

    # ------------------------------------------------------------------ saved with the project

    def _load(self):
        text, ok = QgsProject.instance().readEntry(KEY, "panel", "")
        if ok and text:
            try:
                saved = json.loads(text)
                self.values.update(saved.get("values", {}))
                self.values.pop("scans_cleaned", None)  # decided per scan since 0.8.2 (Fen 261213)
                self.inputs.update(saved.get("inputs", {}))
                # a folder's path in one form, or its transform points aren't found by it (Fen's Mac, 261219)
                self.inputs["recordings"] = [assess.same_path(p) for p in self.inputs["recordings"]]
                ties = self.inputs.get("ties") or {}
                kept = set(self.inputs["ground"])
                self.inputs["ties"] = {(p if p in kept else assess.same_path(p)): t for p, t in ties.items()}
            except ValueError as e:
                panel_qt.ridge_log.caught(e, "the panel's saved settings couldn't be read; defaults used")

    def _save(self):
        if self.closing:
            return
        QgsProject.instance().writeEntry(KEY, "panel", json.dumps({"values": self.values, "inputs": self.inputs}))

    # ------------------------------------------------------------------ Buildings, Trees (forms)

    def _form(self, key):
        box = self.boxes[key]
        lay = box.layout()
        old = self.forms.get(key)
        if old is not None:
            lay.removeWidget(old)
            old.deleteLater()
        line = roofer.status()[1] if key == "buildings" else ""
        hide = ("install_roofer",) if key == "buildings" and roofer.find() else ()
        form = panel_qt.options_form(P.options(key, self.values, line, hide), self._set_value, self._act)
        panel_qt.narrow(form)
        panel_qt.add_to_box(lay, form)
        self.forms[key] = form
        panel_qt.tidy_closed_boxes(self)

    def _set_value(self, key, value):
        self.values[key] = value
        self._save()
        if key == "splat":
            self._fill_needs()  # (Brush is counted as missing only while a splat is asked for)
        self._refresh_status()

    def _act(self, action):
        if action == "install_roofer":
            self.install_roofer()
        elif action == "install_engine":
            self.install_engine()
        elif action == "install_brush":
            self.install_brush()

    def say(self, text, warn=False):
        """A message in QGIS's message bar and the status line at the top of Run (red after a caution
        sign when it needs attention)."""
        self.status.setText(text, None, warn)
        self.rolling.note(("Attention: " if warn else "") + text)
        if self.iface is not None:
            bar = self.iface.messageBar()
            (bar.pushWarning if warn else bar.pushInfo)("RidgePoints", text)
