"""Post Processing: A, scans located; B, the merged scan put in place; C, what was found, fixed.

A part of the panel (dock.RidgePointsDock), which holds its inputs, its values and the runs in hand.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsPointCloudLayer,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.gui import (
    QgsMapLayerComboBox,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from . import panel_qt
from .look import (
    PREVIEW,
    _small_circles,
    _smooth,
)
from .parts import (
    POINT_FILTER,
    layer_file,
    point_menu_button,
)
from .points_core import assess, engine
from .points_core import panel as P
from .points_core.layout import WORKING
from .tasks import AdjustTask, LocateTask, PhotoTask


class PostStep:
    """Post Processing: A, scans located; B, the merged scan put in place; C, what was found, fixed."""

    def _post_section(self):
        """Step 6, Post Processing, in the order of the work (Fen 261220): A, scans left out located and merged again;
        B, the merged ground scan put in place; C, what was found coloured and fixed, then Run again."""
        self._locate_section()
        lay = self.boxes["categories"].layout()
        lay.addWidget(
            panel_qt.note_label(
                "After A or B, what was found (ground, buildings, trees) is still the last run's: Run again finds "
                "it on the scans as they are now."
            )
        )
        lay.addWidget(
            panel_qt.small_button(
                "Run again",
                self.run,
                "Find the ground, buildings and trees again with the settings as they are, on the scans as located "
                "and adjusted (as Run does in Step 4)",
            )
        )
        lay.addWidget(QLabel("<b>Colour the clouds</b>"))  # (Fen 261213: in Post processing)
        row = QHBoxLayout()
        for i, (style, tip) in enumerate(self.STYLES):
            if i == 3:  # (two rows: five side by side don't fit a narrow panel)
                lay.addLayout(row)
                row = QHBoxLayout()
            row.addWidget(panel_qt.small_button(style, lambda _=False, st=style: self.colour_clouds(st), tip))
        lay.addLayout(row)
        lay.addWidget(QLabel("<b>Trees</b>: tick Trees, DBH or Crowns in the Layers panel, and select on the map"))
        from qgis.PyQt.QtWidgets import QCheckBox

        self.follow_box = QCheckBox("Show only the selected trees' points")
        self.follow_box.setToolTip(
            "While this is ticked, selecting trees (or crowns) on the map shows only their points in the "
            "labelled clouds, so you can see whether two are one tree before merging them. With nothing "
            "selected, every point is shown."
        )
        self.follow_box.setChecked(self.follow_trees)
        self.follow_box.toggled.connect(self._set_follow)
        lay.addWidget(self.follow_box)
        row = QHBoxLayout()
        row.addWidget(
            panel_qt.small_button(
                "Merge selected",
                lambda: self.edit_trees("merge"),
                "Merge the selected trees into one, then run again",
            )
        )
        row.addWidget(
            panel_qt.small_button(
                "Reassess selected",
                lambda: self.edit_trees("split"),
                "Look for more trees in the selected tree's crown, then run again",
            )
        )
        lay.addLayout(row)
        lay.addWidget(QLabel("<b>Buildings you draw</b>: for any building missed or wrong"))
        form = panel_qt.form_layout()
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.drawn_box = QgsMapLayerComboBox()
        poly = getattr(getattr(Qgis, "LayerFilter", None), "PolygonLayer", None)
        if poly is None:
            from qgis.core import QgsMapLayerProxyModel

            poly = QgsMapLayerProxyModel.PolygonLayer
        self.drawn_box.setFilters(poly)
        self.drawn_box.setAllowEmptyLayer(True)
        self.drawn_box.setLayer(QgsProject.instance().mapLayer(self.inputs.get("drawn") or ""))
        self.drawn_box.setToolTip(
            "A polygon layer: each shape is a building. Where it overlaps a building that was found, it replaces "
            "it. Heights come from the points inside. Press Run afterwards."
        )
        self.drawn_box.layerChanged.connect(lambda layer: self._set_input("drawn", layer.id() if layer else ""))
        row.addWidget(self.drawn_box, 1)
        draw = QPushButton("Draw…")
        draw.setToolTip("A layer for your buildings, saved in the project folder, ready to draw in")
        draw.clicked.connect(self.draw_buildings)
        row.addWidget(draw)
        panel_qt.add_row(
            form,
            "Drawn buildings",
            holder,
            "Each shape is a building and replaces a found one it overlaps. Press Run afterwards.",
        )
        lay.addLayout(form)
        lay = self.boxes["adjust"].layout()
        lay.addWidget(QLabel("<b>Merged ground scan</b>: nudge it into place with transform points"))
        self.adjust_line = panel_qt.note_label("")
        lay.addWidget(self.adjust_line)
        row = QHBoxLayout()
        b = point_menu_button(
            "Adjust with transform points…",
            self._adjust_from_file,
            lambda layer: self._adjust_points(self._export_layer(layer)),
            tip="Your point layer of S and D pairs (Type = S1, D1, S2, D2 …): S picked on the merged ground scan "
            "as it is, D where those spots really are. One pair moves the scan; two or more also turn it. "
            "Heights are kept. The finished scans and walking paths are moved; run again afterwards. Pick on the map "
            "walks you through them",
            pick=self._pick_adjust,
        )
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(b)
        row.addWidget(
            panel_qt.small_button(
                "Undo adjustments",
                self.undo_adjust,
                "Put the finished ground scans back as the scan engine made them",
            )
        )
        lay.addLayout(row)
        # (Fen 261215: "throw a warning, and offer to shear to the DEM")
        lay.addWidget(
            panel_qt.small_button(
                "Shear to the airborne ground…",
                self.shear_to_airborne,
                "Every point of the finished ground scans moves straight up or down by a smooth surface (the "
                "airborne ground minus the scan's, from the last run), so the scan's heights agree with the "
                "airborne scan's. Nothing moves sideways. Shows how much it helps first; Undo puts it back.",
            )
        )
        self.shear_spin = QDoubleSpinBox()
        self.shear_spin.setRange(10.0, 1000.0)
        self.shear_spin.setDecimals(0)
        self.shear_spin.setSingleStep(10.0)
        self.shear_spin.setValue(float(self.inputs.get("shear_fix_spacing") or 50.0))
        self.shear_spin.setSuffix(" ft")
        self.shear_spin.setToolTip(
            "Smaller follows the airborne ground more closely (and can undo grading done since the airborne "
            "scan was flown); larger keeps more of the scan's own shape and only takes out broad tilt and offset."
        )
        form = panel_qt.form_layout()
        panel_qt.add_row(
            form,
            "Shear spacing",
            self.shear_spin,
            note="It follows what is wider than this; smaller follows the airborne ground more closely.",
        )
        lay.addLayout(form)
        self._show_adjustments()
        self._photo_section()

    # ------------------------------------------------------------------ The ground photo (Fen 261223)

    PHOTO = "Ground photo"

    def _photo_section(self):
        lay = self.boxes["photo"].layout()
        lay.addWidget(
            panel_qt.note_label(
                "Like a satellite picture, from the scanner's own photos: about half an inch a pixel, placed with "
                "the scans. Empty where the photos didn't see the ground well, and under buildings, cars and hedges."
            )
        )
        row = QHBoxLayout()
        self.photo_button = panel_qt.small_button(
            "Make the ground photo",
            self.make_photo,
            "Lay the scanner's photos on the ground the last run found, and save it as a GeoTIFF beside the final "
            "ground scan. A few minutes; QGIS stays usable. The photos reach about 25 ft from where you walked",
        )
        row.addWidget(self.photo_button)
        self.photo_stop = panel_qt.small_button("Stop", self.stop_photo, "Stop making the ground photo")
        row.addWidget(self.photo_stop)
        lay.addLayout(row)
        self.photo_line = panel_qt.note_label("")
        lay.addWidget(self.photo_line)
        self._show_photo_state()

    def _photo_file(self) -> str:
        """Where this project's ground photo is, or would be ("" without a scans folder)."""
        from .points_core import groundphoto, names

        folder = self.inputs.get("scan_out") or ""
        name = self.inputs.get("name") or names.site_of(self._outputs().get("gpkg") or "site")
        return str(groundphoto.path(folder, name)) if folder else ""

    def _show_photo_state(self, *_a):
        """Under the button: what is happening, or what there is."""
        if not hasattr(self, "photo_line"):
            return
        from .points_core import groundphoto

        task = self.__dict__.get("photo_task")
        self.photo_button.setEnabled(task is None)
        self.photo_stop.setEnabled(task is not None)
        if task is not None:
            self.photo_line.setText(f"{task.progress():.0f}%: {task.text}")
            return
        f = self._photo_file()
        if not f or not os.path.isfile(f):
            self.photo_line.setText("")
        elif groundphoto.out_of_date(f, self._scan_work()):
            self.photo_line.setText(
                f"{P.CAUTION} {Path(f).name} was made before the scans were last merged or adjusted: make it again."
            )
        else:
            self.photo_line.setText(f"Made: {Path(f).name}")

    def make_photo(self, *_a):
        if self._busy():
            self.say("Wait for what is running to finish (or stop it) before making the ground photo.", True)
            return
        work, out = self._scan_work(), self._outputs()
        if not self._scan_outputs().get("classify"):
            self.say("The ground photo is made from a Raven recording's photos: build the scans first (Run).", True)
            return
        ground = out.get("ground") or ""
        if not os.path.isfile(ground):
            self.say("The ground photo is laid on the ground a run finds, and there is none yet: Run first.", True)
            return
        if self.inputs.get("rerun"):
            self.say(
                "The scans moved since the last run, so its ground is out of date. Run again (C) first, then make "
                "the ground photo.",
                True,
            )
            return
        if not self._let_go():
            return
        name = Path(self._photo_file()).name[: -len("_ground_photo.tif")]
        task = PhotoTask(work, self.inputs["scan_out"], name, ground, out.get("gpkg") or "")
        self.photo_task = task
        task.progressChanged.connect(self._show_photo_state)
        task.taskCompleted.connect(lambda: self._photo_done(task, True))
        task.taskTerminated.connect(lambda: self._photo_done(task, False))
        QgsApplication.taskManager().addTask(task)
        self._refresh_buttons()
        self._show_photo_state()
        self.say("Making the ground photo… (a few minutes; QGIS stays usable)")

    def stop_photo(self, *_a):
        task = self.__dict__.get("photo_task")
        if task is not None:
            task.cancel()
            self.photo_line.setText("Stopping…")

    def _photo_done(self, task, ok):
        if self.__dict__.get("photo_task") is not task:  # (its project was closed meanwhile)
            return
        self.photo_task = None
        self._take_back()
        self._refresh_buttons()
        self._show_photo_state()
        if not ok:
            self.say(task.error or "Stopped. Nothing was changed.", True)
            return
        made = task.made
        shown = self._show_photo(made["path"])
        self._fill_files()
        text = (
            f"The ground photo is made: {Path(made['path']).name}, {made['acres']:.2f} acres at "
            f"{made['pixel_in']:.1f} in a pixel, beside the final ground scan."
        )
        if shown:
            text += " It is on the map now, with this project's point clouds switched off so it can be seen."
        if made.get("without_photos"):
            text += f" These scans have no photos to add to it: {', '.join(made['without_photos'])}."
        self.say(text, not shown)

    def _show_photo(self, path) -> bool:
        """The new ground photo at once, in the site's group, with the clouds that would cover it switched off."""
        from .points_core import names

        layer = self._photo_layer(path)
        if layer is None:
            self.say(f"QGIS couldn't open {path}.", True)
            return False
        proj, root = QgsProject.instance(), QgsProject.instance().layerTreeRoot()
        name = self.inputs.get("name") or names.site_of(path)
        group = root.findGroup(f"RidgePoints: {name}") or root.insertGroup(0, f"RidgePoints: {name}")
        at = 0
        for node in group.findLayers():
            was = node.layer()
            if isinstance(was, QgsPointCloudLayer):
                node.setItemVisibilityChecked(False)
            elif was is not None and was.name().startswith(self.PHOTO):
                proj.removeMapLayer(was.id())
        for i, node in enumerate(group.children()):  # over the grounds, under what was found
            if node.name().startswith("Ground"):
                at = i
                break
            at = i if node.name() == self.ADVANCED else i + 1
        proj.addMapLayer(layer, False)
        group.insertLayer(at, layer)
        return True

    def _photo_layer(self, path):
        """The ground photo as a layer (bilinear, as the grounds), its name saying when it is out of date."""
        from .points_core import groundphoto

        old = groundphoto.out_of_date(path, self._scan_work())
        layer = QgsRasterLayer(path, self.PHOTO + (" (made before the scans last changed)" if old else ""))
        if not layer.isValid():
            return None
        _smooth(layer)
        return layer

    # ------------------------------------------------------------------ Locate individual scans (Fen 261220)

    def _locate_section(self):
        """Under Post Processing: transform points for one scan at a time, a look at where they put it, Remerge."""
        lay = self.boxes["locate"].layout()
        lay.addWidget(
            panel_qt.note_label(
                "Every built scan is listed: one the merge left out, one that sits a little off, or a new site with "
                "no place on the map yet. Select it, Transform points… › Pick on the map, and Preview. When every "
                "scan you want sits right, Remerge."
            )
        )
        self.locate_list = QListWidget()
        self.locate_list.setToolTip(
            "Every built scan (those the merge left out first). Select one, then Show scan, Transform points…, "
            "Preview; when every scan you want sits right, Remerge"
        )
        self.locate_list.setMaximumHeight(110)
        self.locate_list.currentRowChanged.connect(lambda _row: self._show_located())
        lay.addWidget(self.locate_list)
        row = QHBoxLayout()
        row.addWidget(
            panel_qt.small_button(
                "Show scan",
                self.show_unplaced,
                "Load the selected scan by itself, in its own local feet (near 0, 0), to pick the S points on",
            )
        )
        b = point_menu_button(
            "Transform points…",
            lambda: self._locate_points(None),
            self._locate_points,
            lambda: self._locate_points(""),
            "For the selected scan: pick them on the map (it says which point to click next and shows the clouds), "
            "or your own point layer of S and D pairs (Type = S1, D1, S2, D2 …), two pairs or more",
            self._pick_located,
        )
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(b)
        lay.addLayout(row)
        form = panel_qt.form_layout()
        self.floor_edit = QLineEdit()
        self.floor_edit.setPlaceholderText("from the airborne ground")
        self.floor_edit.setToolTip(
            "For a scan of rooms, which sees no ground outside: the elevation of its floor, in the project's units "
            "(read it off the merged scan in a profile, for example). Empty: from the airborne scan's ground."
        )
        self.floor_edit.editingFinished.connect(self._set_floor)
        panel_qt.add_row(
            form,
            "Floor elevation",
            self.floor_edit,
            note="Only for rooms upstairs, or when Preview asks for it.",
        )
        lay.addLayout(form)
        self.locate_line = panel_qt.note_label("")
        lay.addWidget(self.locate_line)
        row = QHBoxLayout()
        row.addWidget(
            panel_qt.small_button(
                "Preview",
                self.preview_located,
                "Show the selected scan on the map where its points put it, in pink. Nothing is changed.",
            )
        )
        row.addWidget(
            panel_qt.small_button(
                "Remerge",
                self.remerge,
                "Merge again with every scan you have previewed. The scans already merged stay where they are, and "
                "nothing is built again. Press Run afterwards.",
            )
        )
        lay.addLayout(row)
        lay.addWidget(QLabel("<b>Where a walk doubles itself</b>: the last resort, when a wall is still doubled"))
        self.doubled_line = panel_qt.note_label("")
        lay.addWidget(self.doubled_line)
        form = panel_qt.form_layout()
        self.cut_box = panel_qt.choice_box(P.CUT_LIMITS, self.values.get("cut_ft", 1.5))
        self.cut_box.setToolTip(
            "How far apart the two passes must be, where a walk returns, for the later one to be left out"
        )
        panel_qt.add_row(
            form,
            "Leave out the later pass where doubled over",
            self.cut_box,
            tip="Where the walk comes back to a place and the two passes disagree by more than this, the later "
            "pass's points around it are left out; the first pass is kept",
        )
        lay.addLayout(form)
        lay.addWidget(
            panel_qt.small_button(
                "Leave out doubled passes…",
                self.cut_passes,
                "Build the scans again without the later pass wherever a walk is doubled by more than the amount "
                "chosen. It removes points; it asks first.",
            )
        )
        self._fill_located()

    def _fill_doubled(self):
        if hasattr(self, "doubled_line"):
            work = self._scan_work()
            self.doubled_line.setText(P.doubled_text(engine.walks(work) if work and os.path.isdir(work) else []))

    def cut_passes(self):
        """Leave out the later pass where a walk is still doubled by more than the amount chosen, and build again
        (Fen 261221: "that last resort can be offered as an option in post processing")."""
        if self._busy():
            self.say("Wait for what is running to finish first.", True)
            return
        ft = float(self.cut_box.currentData() or 1.5)
        work = self._scan_work()
        over = [w for w in (engine.walks(work) if work and os.path.isdir(work) else []) if (w["worst_ft"] or 0) > ft]
        if not over:
            self.say(f"No walk is doubled by more than {ft:g} ft where it returns: nothing would be left out.", True)
            return
        names = "\n".join(f"{w['scan']}: doubled up to {w['worst_ft']:g} ft" for w in over)
        ask = (
            f"Leave out the later pass wherever a walk is doubled by more than {ft:g} ft?\n\n{names}\n\n"
            "This removes points: everything the later pass saw around those places (often the other side of a tree, "
            "under shrubs, what the first pass missed). The first pass is kept, so the wall is single. It is refused "
            "for a walk where more than 40 % would go. The scans are built again from that step (the rest is kept) "
            "and merged, and the ground, buildings and trees found again."
        )
        if (
            QMessageBox.question(self, "Ridge Points: leave out doubled passes", ask)
            != QMessageBox.StandardButton.Yes
        ):
            return
        for key, value in (("cut_doubled", True), ("cut_ft", ft)):
            self.values[key] = value
            for form in getattr(self, "forms", {}).values():
                box = getattr(form, "widgets", {}).get(key)
                if box is not None and hasattr(box, "setChecked"):
                    box.setChecked(bool(value))
        self._save()
        self._open("run")
        self.chain = True
        self.build_scans()
        if not self.building:
            self.chain = False

    def _off_map(self) -> str:
        """The scan every other was merged onto, when none has a place on the map yet ("" otherwise): the merged scan
        itself, which its transform points place, with every scan merged onto it (Fen 261220: new sites)."""
        work = self._scan_work()
        if not self.inputs["recordings"] or not work or not os.path.isdir(work):
            return ""
        p = engine.site_progress(work)
        if p["state"] != "done" or (p.get("outputs") or {}).get("on_map") is not False:
            return ""
        name = P.key_of((p.get("anchor") or {}).get("scan") or "")
        return next((r for r in self.inputs["recordings"] if P.key_of(r) == name), "")

    def _to_place(self) -> set:
        """The keys of the scans that still need a place: those the merge left out, and the merged scan itself when it
        has none."""
        first = self._off_map()
        return {P.key_of(n) for n, _why in self._left_out()} | ({P.key_of(first)} if first else set())

    def _map_clouds(self) -> list:
        """The clouds that are in their place on the map, to pick D points on: the merged scan, then the airborne."""
        outs, found = self._scan_outputs(), self._outputs() or {}
        clouds = [outs.get("classify")] if outs.get("on_map") else []
        air = found.get("state_cloud")
        if air and os.path.isfile(air):
            return [c for c in [*clouds, air] if c and os.path.isfile(c)]
        shown = [layer_file(y) for y in QgsProject.instance().mapLayers().values()]
        shown = {os.path.normcase(os.path.realpath(f)) for f in shown if f}
        for t in self.inputs["states"]:
            ours = sorted(Path(self._scan_work()).glob(f"*/3dep/{Path(t).name}")) if self._scan_work() else []
            if str(t).lower().endswith(".copc.laz") or os.path.normcase(os.path.realpath(t)) in shown:
                clouds.append(t)
            elif ours:  # (QGIS writes an index beside a plain LAZ file: beside our link, never beside the original)
                clouds.append(str(ours[0]))
        return [c for c in clouds if c and os.path.isfile(c)]

    def _start_picking(self, scan: str, source: str, local: bool, onto: list, called: str, done):
        """Open the window that walks through the points of one scan."""
        from . import picking
        from .points_core import ties

        if getattr(self, "picking", None) is not None:
            self.picking.close()  # one at a time
        try:
            epsg = self._scan_epsg()
        except ValueError as e:
            self.say(str(e), True)
            return
        if not onto:
            self.say(
                "There is nothing on the map to pick the D points on: add an airborne scan (Step 1), or load one "
                "into QGIS and add it from its layer.",
                True,
            )
            return

        def closed():
            self.picking = None

        saved = ties.file_for(self.inputs["scan_out"], called)
        window = picking.Picking(self, scan, source, local, onto, epsg, saved, done, closed, self._site_extent())
        if window.scan_layer is None:
            window.close()
            self.say(f"QGIS couldn't open {source}, so there is nothing to pick the S points on.", True)
            return
        self.picking = window
        window.show()
        self.say(f"Pick the transform points for {scan}: the small window says which to click next.")

    def _site_extent(self):
        """The boundary's extent in the map's coordinates, or None (no boundary layer)."""
        layer = QgsProject.instance().mapLayer(self.inputs.get("boundary") or "")
        if layer is None:
            return None
        try:
            return self.iface.mapCanvas().mapSettings().layerExtentToOutputExtent(layer, layer.extent())
        except (AttributeError, RuntimeError):
            return None

    def _pick_located(self):
        rec = self._picked_scan()
        if rec is not None:
            self._pick_for(rec)

    def _pick_for(self, rec):
        """Pick a scan's transform points: a recording that is built, or a point cloud file."""
        name = assess.scan_name(rec)
        if rec in self.inputs["recordings"]:
            source, local, frame = engine.own_file(self._scan_work(), name), True, "local"
            if not source:
                self._with_own_file(rec, lambda _path: self._pick_for(rec))
                return
        else:
            from .points_core.lasheader import read_header

            source, frame = rec, ""
            try:
                local = not read_header(rec).wkt
            except (OSError, ValueError) as e:
                self.say(f"{Path(rec).name} can't be read ({e}).", True)
                return
        whole = "The merged scan" if rec == self._off_map() else Path(rec).name

        def done(path):
            self._set_ties(rec, path, "", frame)
            self._show_points(path, name)
            self._fill_located()
            nxt = "press Preview to see where they put it" if frame else "the run moves a copy of it by them"
            self.say(f"The transform points for {Path(rec).name} are saved ({Path(path).name}): {nxt}.")

        self._start_picking(whole, source, local, self._map_clouds(), name, done)

    def _with_own_file(self, rec, then):
        """A scan in the merge has no file of its own until it is moved: write it (seconds, in the background), then
        carry on with then(path). Said, when it can't be."""
        from .tasks import OwnFileTask

        name, why = assess.scan_name(rec), self._cant_move(rec)
        if why:
            self.say(why, True)
            return
        if self._busy():
            self.say("Wait for what is running to finish first.", True)
            return
        task = OwnFileTask(self._scan_work(), name)
        self.locate_task = task

        def finished():
            self.locate_task = None
            self._refresh_buttons()
            if task.path:
                then(task.path)
            else:
                self.say(task.error or f"{Path(rec).name} couldn't be written by itself.", True)

        task.taskCompleted.connect(finished)
        task.taskTerminated.connect(finished)
        QgsApplication.taskManager().addTask(task)
        self._refresh_buttons()
        self.say(f"Writing {Path(rec).name} by itself, in its own local feet, to pick on (some seconds)…")

    def _cant_move(self, rec) -> str:
        """Why a recording can't be moved by itself under A ("" when it can)."""
        built = {
            P.key_of(n)
            for n, s in (engine.site_progress(self._scan_work()).get("scans") or {}).items()
            if s.get("state") == "built"
        }
        if P.key_of(rec) not in built:
            return (
                f"{Path(rec).name} can't be picked on yet: Run builds it first; then give its points under "
                "Step 6 › A."
            )
        if self._off_map():
            first = Path(self._off_map()).name
            return f"{Path(rec).name} is merged onto {first}: it moves with the merged scan, so place that."
        if rec == self._anchor():
            return (
                f"The other scans were merged onto {Path(rec).name}: to move it, move the whole merged scan "
                "(Step 6 › B, Transform points… › Pick on the map)."
            )
        return ""

    def _pick_adjust(self):
        """Pick the points that move the merged ground scan (B)."""
        if self._busy():
            self.say("Wait for the run in hand to finish (or stop it) before adjusting the scan.", True)
            return
        outs = self._scan_outputs()
        source = outs.get("classify")
        if not source or not os.path.isfile(source) or not outs.get("on_map"):
            self.say("There is no merged ground scan on the map to adjust yet: run first.", True)
            return

        def done(path):
            self._show_points(path, "merged")
            self._adjust_points(path)

        onto = [c for c in self._map_clouds() if c != source]
        self._start_picking("The merged ground scan", source, False, onto or [source], "merged", done)

    def _show_points(self, path, scan):
        """Picked points in the map, each with its name; the layer can be edited and used again."""
        from qgis.core import QgsPalLayerSettings, QgsVectorLayer, QgsVectorLayerSimpleLabeling

        layer = QgsVectorLayer(str(path), f"Transform points: {scan}", "ogr")
        if not layer.isValid():
            return
        label = QgsPalLayerSettings()
        label.fieldName = "Type"
        layer.setLabeling(QgsVectorLayerSimpleLabeling(label))
        layer.setLabelsEnabled(True)
        QgsProject.instance().addMapLayer(layer)

    TO_PLACE = "Scans to place (local feet)"

    def _show_to_place(self):
        """The scans that need transform points, in the map in their own local feet near 0, 0 (Fen 261220: "make sure
        all the scans that need transform points are visible temporarily"). Taken out again once they are merged."""
        from . import picking

        self._drop_to_place()
        proj, root, n = QgsProject.instance(), QgsProject.instance().layerTreeRoot(), 0
        keys = self._to_place()
        for rec in [r for r in self.inputs["recordings"] if P.key_of(r) in keys]:
            path = engine.not_placed_file(self._scan_work(), assess.scan_name(rec))
            layer = picking.open_cloud(path, f"{Path(rec).name} (local feet)", True) if path else None
            if layer is None:
                continue
            proj.addMapLayer(layer, False)
            (root.findGroup(self.TO_PLACE) or root.insertGroup(0, self.TO_PLACE)).addLayer(layer)
            n += 1
        return n

    def _drop_to_place(self):
        proj, root = QgsProject.instance(), QgsProject.instance().layerTreeRoot()
        group = root.findGroup(self.TO_PLACE)
        if group is not None:
            ids = [x.layerId() for x in group.findLayers()]
            root.removeChildNode(group)
            proj.removeMapLayers(ids)

    def _locatable(self) -> list:
        """The built recordings a person can locate: those left out first, then every other (Fen 261221: "they should
        probably be there no matter what so I can make minor adjustments at any time"). With no place on the map yet,
        only the merged scan: the others move with it."""
        work = self._scan_work()
        if not work or not os.path.isdir(work):
            return []
        p = engine.site_progress(work)
        built = {P.key_of(n) for n, s in (p.get("scans") or {}).items() if s.get("state") == "built"}
        left, first = self._to_place(), self._off_map()
        ties = self.inputs.get("ties") or {}
        recs = [r for r in self.inputs["recordings"] if P.key_of(r) in built]
        recs.sort(key=lambda r: r != first)  # (what places the others is first)
        if first:
            return [r for r in recs if P.key_of(r) in left] + [
                r for r in recs if P.key_of(r) not in left and ties.get(r)
            ]
        anchor = self._anchor()
        recs.sort(key=lambda r: (P.key_of(r) not in left, r == anchor))  # (left out first; the anchor last)
        return recs

    def _anchor(self) -> str:
        """The recording every other scan was merged onto ("" when none is known)."""
        work = self._scan_work()
        if not work or not os.path.isdir(work):
            return ""
        name = P.key_of((engine.site_progress(work).get("anchor") or {}).get("scan") or "")
        return next((r for r in self.inputs["recordings"] if name and P.key_of(r) == name), "")

    def _located_key(self, rec) -> list:
        """What a preview was made from: another answer, and it has to be looked at again."""
        ties, frames = self.inputs.get("ties") or {}, self.inputs.get("tie_frames") or {}
        floors = self.inputs.get("tie_floors") or {}
        built = engine.site_progress(self._scan_work()).get("finished") or ""
        return [engine.points_key(ties.get(rec)), frames.get(rec) or "", floors.get(rec), built]

    def _located(self, rec) -> dict:
        """The scan's preview, while it still holds ({} when its points or floor changed since)."""
        got = (self.inputs.get("located") or {}).get(rec) or {}
        return got.get("got") or {} if got.get("key") == self._located_key(rec) else {}

    def _fill_located(self):
        if not hasattr(self, "locate_list"):
            return
        at = self.locate_list.currentRow()
        self.locatable = self._locatable()
        left, first, anchor = self._to_place(), self._off_map(), self._anchor()
        self.locate_list.clear()
        for rec in self.locatable:
            got, tie = self._located(rec), (self.inputs.get("ties") or {}).get(rec)
            state = (
                f"{P.DONE} previewed, ready to merge"
                if got.get("ok")
                else "points given, preview it"
                if tie
                else "needs transform points"
            )
            out = P.key_of(rec) in left
            if not out and not got:
                state = (
                    "the others were merged onto it (move it with them under B)"
                    if rec == anchor and not tie
                    else "in the merged scan, by its points"
                    if tie
                    else "in the merged scan"
                )
            name = f"The merged scan (on {Path(rec).name})" if rec == first else Path(rec).name
            self.locate_list.addItem(f"{P.CAUTION + ' ' if out else ''}{name}: {state}")
        if self.locatable:
            self.locate_list.setCurrentRow(at if isinstance(at, int) and 0 <= at < len(self.locatable) else 0)
        self._show_located()
        self._fill_doubled()

    def _picked_scan(self):
        """The scan selected under Locate individual scans (None, and said, when there is none)."""
        row, recs = self.locate_list.currentRow(), getattr(self, "locatable", [])
        if isinstance(row, int) and 0 <= row < len(recs):
            return recs[row]
        self.say(
            "Select a scan in the list first."
            if recs
            else "There is no scan to locate: once the scans are built, each is listed here.",
            True,
        )
        return None

    def _show_located(self):
        row, recs = self.locate_list.currentRow(), getattr(self, "locatable", [])
        rec = recs[row] if isinstance(row, int) and 0 <= row < len(recs) else None
        if rec is None:
            self.floor_edit.setText("")
            self.locate_line.setText("Once the scans are built, each is listed here." if not recs else "")
            return
        floor = (self.inputs.get("tie_floors") or {}).get(rec)
        self.floor_edit.setText("" if floor is None else f"{floor:g}")
        got = self._located(rec)
        tie = (self.inputs.get("ties") or {}).get(rec)
        why = {P.key_of(n): w for n, w in self._left_out()}.get(P.key_of(rec))
        if rec == self._off_map() and not got and not tie:
            self.locate_line.setText(
                "No scan has a place on the map yet. Place this one, and every scan merged onto it goes with it: "
                "Transform points… › Pick on the map."
            )
            return
        self.locate_line.setText(
            P.located_text(Path(rec).name, got)
            if got
            else f"Transform points: {Path(tie).name}. Press Preview."
            if tie
            else f"Left out: {why}."
            if why
            else "The others were merged onto this one: to move it, move the whole merged scan under B."
            if rec == self._anchor()
            else "In the merged scan. If it sits off, give it transform points (Transform points… › Pick on the map),"
            " Preview, then Remerge: only it moves."
        )

    def _locate_points(self, given):
        """Transform points for the selected scan: from a file (None), a layer, or none ("")."""
        rec = self._picked_scan()
        if rec is None:
            return
        layer_id = ""
        if given is None:
            path, _ = QFileDialog.getOpenFileName(self, f"Transform points for {Path(rec).name}", "", POINT_FILTER)
            if not path:
                return
        elif given == "":
            path = ""
        else:
            path, layer_id = self._export_layer(given), given.id()
            if not path:
                return
        frame = self._picked_on(rec, "local") if path else ""
        if frame is None:
            return
        self._set_ties(rec, path, layer_id, frame)
        self._fill_located()
        if path:
            self.say(f"{Path(rec).name} has its transform points: press Preview to see where they put it.")

    def _set_floor(self):
        row, recs = self.locate_list.currentRow(), getattr(self, "locatable", [])
        if not (isinstance(row, int) and 0 <= row < len(recs)):
            return
        text = str(self.floor_edit.text()).replace(",", "").strip()
        floors = self.inputs.setdefault("tie_floors", {})
        was = floors.get(recs[row])
        try:
            now = float(text) if text else None
        except ValueError:
            self.say(f"The floor's elevation is a number, such as 948.5 ({text} isn't).", True)
            return
        if now == was:
            return
        floors.pop(recs[row], None)
        if now is not None:
            floors[recs[row]] = now
        self._save()
        self._fill_located()

    def _busy(self) -> bool:
        tasks = (self.task, getattr(self, "adjust_task", None), getattr(self, "locate_task", None))
        tasks += (self.__dict__.get("photo_task"),)
        return bool(self.building) or any(t is not None for t in tasks)

    def show_unplaced(self):
        """The selected scan by itself, in its own local feet, to pick the S points on."""
        rec = self._picked_scan()
        if rec is None:
            return
        path = engine.own_file(self._scan_work(), assess.scan_name(rec))
        if not path:
            self._with_own_file(rec, lambda _path: self.show_unplaced())
            return
        from . import picking

        layer = picking.open_cloud(path, f"{Path(rec).name} (local feet: pick S points here)", no_crs=True)
        if layer is None:
            self.say(f"QGIS couldn't open {path}.", True)
            return
        QgsProject.instance().addMapLayer(layer)
        self.say(
            f"{Path(rec).name} is in the Layers panel, in its own local feet near 0, 0 (right-click it, Zoom to "
            "Layer). Pick S1, S2 on it, then D1, D2 on the merged or airborne scan, in one point layer."
        )

    def preview_located(self):
        rec = self._picked_scan()
        if rec is None:
            return
        if self._busy():
            self.say("Wait for what is running to finish first.", True)
            return
        self._set_floor()  # (typed and not yet left)
        self._refresh_layer_exports()  # (points taken from a layer, with any edits)
        points = (self.inputs.get("ties") or {}).get(rec)
        if not points or not os.path.isfile(points):
            self.say(f"Give {Path(rec).name} its transform points first.", True)
            return
        try:
            epsg = self._scan_epsg()
        except ValueError as e:
            self.say(str(e), True)
            return
        frame = (self.inputs.get("tie_frames") or {}).get(rec) or self.values.get("s_frame") or "raystudio"
        floor = (self.inputs.get("tie_floors") or {}).get(rec)
        key = self._located_key(rec)
        task = LocateTask(rec, self._scan_work(), assess.scan_name(rec), rec, points, frame, epsg, floor)
        self.locate_task = task
        task.taskCompleted.connect(lambda: self._previewed(task, key))
        task.taskTerminated.connect(lambda: self._previewed(task, key))
        QgsApplication.taskManager().addTask(task)
        self._refresh_buttons()
        self.locate_line.setText(f"Working out where {Path(rec).name} goes…")

    def _previewed(self, task, key):
        self.locate_task = None
        self._refresh_buttons()
        got = task.got or {"ok": False, "problem": "the preview was stopped"}
        self.inputs.setdefault("located", {})[task.rec] = {"key": key, "got": got}
        self._save()
        self._fill_located()
        path = got.get("preview")
        if path and os.path.isfile(path):
            self._drop_previews(task.rec)
            layer = QgsPointCloudLayer(path, f"{PREVIEW}{Path(task.rec).name}", "pdal")
            if layer.isValid():
                if layer.renderer() is not None:
                    _small_circles(layer.renderer())
                QgsProject.instance().addMapLayer(layer)  # (on top, in pink)
        self.say(P.located_text(Path(task.rec).name, got), not got.get("ok"))

    def _drop_previews(self, rec=None):
        """Take the preview layers out of the project (one scan's, or all)."""
        proj = QgsProject.instance()
        names = PREVIEW + (Path(rec).name if rec else "")
        ids = [k for k, v in proj.mapLayers().items() if (v.name() == names if rec else v.name().startswith(names))]
        if ids:
            proj.removeMapLayers(ids)

    def remerge(self):
        """Merge again with the scans that were previewed (the engine's --remerge; nothing is built again)."""
        if self._busy():
            self.say("Wait for what is running to finish first.", True)
            return
        self._refresh_layer_exports()
        recs = self._locatable()
        ready = [r for r in recs if self._located(r).get("ok")]
        ties = self.inputs.get("ties") or {}
        left = self._to_place()
        waiting = [r for r in recs if r not in ready and ties.get(r) and P.key_of(r) in left]
        if waiting:
            self.say(
                f"Preview {', '.join(Path(r).name for r in waiting)} first (or clear its transform points): only "
                "scans you have looked at are merged.",
                True,
            )
            return
        if not ready:
            self.say("Give a scan its transform points and preview it first.", True)
            return
        names = ", ".join(Path(r).name for r in ready)
        ask = (
            f"Merge again with {names} where you previewed {'it' if len(ready) == 1 else 'them'}?\n\nThe scans "
            "already merged stay where they are. The merged files are written anew; press Run afterwards to find the "
            "ground, buildings and trees again."
        )
        if QMessageBox.question(self, "Ridge Points: remerge", ask) != QMessageBox.StandardButton.Yes:
            return
        self._drop_previews()
        self.build_scans(remerge=ready)

    def shear_to_airborne(self):
        """Work out the shear to the airborne ground from the last run's grids, show it, and on Yes apply it."""
        from .points_core import adjust
        from .points_core.lasheader import read_header
        from .points_core.units import crs_units

        if self._busy():
            self.say("Wait for the run in hand to finish (or stop it) before shearing the scan.", True)
            return
        folder, work, name = self.inputs.get("scan_out") or "", self._scan_work(), self.inputs.get("name") or ""
        found = adjust.files(folder, name) if folder else []
        if not found:
            self.say("There is no finished ground scan to shear yet: build the scans and run first.", True)
            return
        if self.inputs.get("rerun"):
            self.say(
                "The scan was adjusted since the last run: press Run first, so the shear is worked out from it.", True
            )
            return
        spacing = float(self.shear_spin.value())
        self.inputs["shear_fix_spacing"] = spacing
        try:
            h = read_header(str(found[0]))
            u = crs_units(h.wkt, h.name)
            unit = u.vertical.short
            if not u.horizontal.is_feet:
                spacing *= 0.3048
            tol = u.z_to_crs(0.3048)
            from .points_core import tidy

            os.makedirs(work, exist_ok=True)
            fit = adjust.height_fit(
                tidy.grounds(self.inputs.get("out") or ""),
                os.path.join(work, "heights_new.tif"),
                spacing,
                tol,
                unit,
            )
        except (adjust.AdjustFailed, OSError, ValueError, ImportError) as e:
            self.say(str(e), True)
            return
        text = fit.describe()
        if fit.warnings:
            text += "\n\nCheck first:\n" + "\n".join("• " + w for w in fit.warnings)
        text += (
            f"\n\nSheared: {', '.join(p.name for p in found)}. Each point keeps how far it moved (HeightShift). "
            "The engine's own copies are kept, so this can be undone.\n\nAfterwards, press Run to find the ground, "
            "buildings and trees again.\n\nShear the scan?"
        )
        if QMessageBox.question(self, "Ridge Points: shear to the airborne ground", text) != (
            QMessageBox.StandardButton.Yes
        ):
            return
        self._start_adjust(AdjustTask(folder, work, name, fit, "the airborne ground"))

    def _left_out(self) -> list:
        """[(recording, why)]: those still in the list that the built ground scan doesn't hold."""
        work = self._scan_work()
        if not self.inputs["recordings"] or not work or not os.path.isdir(work):
            return []
        mine = {P.key_of(r) for r in self.inputs["recordings"]}
        return [(n, why) for n, why in engine.site_progress(work).get("left_out") or [] if P.key_of(n) in mine]

    def _built_from(self) -> dict:
        """What the ground scans' build is made from: each recording and its transform points (by content)."""
        ties = self.inputs.get("ties") or {}
        return {P.key_of(r): engine.points_key(ties.get(r)) for r in self.inputs["recordings"]}

    def _doubled(self) -> list:
        work = self._scan_work()
        return (engine.site_progress(work).get("doubled") or []) if work and os.path.isdir(work) else []

    def _heights_off(self) -> str:
        """The last run's height check, when the scan's ground disagrees with the airborne's ("" when it agrees)."""
        rec = (self._outputs() or {}).get("ground_record")
        try:
            h = json.loads(Path(rec).read_text()).get("heights") if rec else None
        except (OSError, ValueError):
            return ""
        if not h or h.get("median") is None:
            return ""
        tol = float(h.get("tolerance") or 1.0)
        if abs(h["median"]) <= tol / 2 and h.get("off", 0) <= 0.4:
            return ""
        off = 100 * h.get("off", 0)
        return f"{h['median']:+.1f} ft in the middle, {off:.0f}% of the ground more than {tol:g} ft off"

    def draw_buildings(self):
        """A polygon layer for the buildings the person draws, kept in the project folder (Fen 261213: the
        fallback under Post processing), added to the map and ready to draw in."""
        from qgis.core import QgsCoordinateReferenceSystem, QgsFields, QgsVectorFileWriter, QgsWkbTypes

        project = self.inputs.get("project") or ""
        if not project:
            self.say("Choose the project folder first: the drawn buildings are saved in it.", True)
            return
        path = os.path.join(project, f"Drawn Buildings_{self.inputs.get('name') or 'Site'}.gpkg")
        if not os.path.isfile(path):
            crs = self.scan_crs.crs() if self.scan_crs.crs().isValid() else QgsProject.instance().crs()
            opts = QgsVectorFileWriter.SaveVectorOptions()
            opts.driverName = "GPKG"
            opts.layerName = "drawn_buildings"
            w = QgsVectorFileWriter.create(
                path,
                QgsFields(),
                QgsWkbTypes.Type.Polygon,
                QgsCoordinateReferenceSystem(crs),
                QgsProject.instance().transformContext(),
                opts,
            )
            if w.hasError() != QgsVectorFileWriter.WriterError.NoError:
                self.say(f"The drawn buildings file couldn't be made ({w.errorMessage()}).", True)
                return
            del w
        layer = next(
            (lyr for lyr in QgsProject.instance().mapLayers().values() if lyr.source().split("|")[0] == path), None
        )
        if layer is None:
            layer = QgsVectorLayer(path, "Drawn buildings", "ogr")
            QgsProject.instance().addMapLayer(layer)
        self.drawn_box.setLayer(layer)
        if self.iface is not None:
            self.iface.setActiveLayer(layer)
            layer.startEditing()
            self.iface.actionAddFeature().trigger()
        self.say(
            "Draw each building on the map (click its corners, right-click to finish), save the layer's edits, "
            "then press Run."
        )

    def _drawn_file(self) -> str:
        """The drawn buildings, written to the results' working folder for the run ("" when there are none)."""
        layer = QgsProject.instance().mapLayer(self.inputs.get("drawn") or "")
        if layer is None or layer.featureCount() == 0:
            return ""
        return self._export_layer(layer, os.path.join(self.inputs.get("out") or "", WORKING, "inputs"))

    def _show_adjustments(self):
        from .points_core import adjust

        work = self._scan_work()
        said = adjust.adjusted(work) if work else []
        self.adjust_line.setText(
            ("Adjusted: " + " Then: ".join(said)) if said else "Not adjusted (as the scan engine placed it)."
        )

    def _adjust_from_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Transform points for the merged ground scan", "", POINT_FILTER)
        if path:
            self._adjust_points(path)

    def _adjust_points(self, points):
        """Work out the move from the transform points, show it, and on Yes move the finished scans."""
        from .points_core import adjust
        from .points_core.lasheader import read_header
        from .points_core.units import crs_units

        if not points:
            return
        if self._busy():
            self.say("Wait for the run in hand to finish (or stop it) before adjusting the scan.", True)
            return
        folder, work, name = self.inputs.get("scan_out") or "", self._scan_work(), self.inputs.get("name") or ""
        found = adjust.files(folder, name) if folder else []
        if not found:
            self.say("There is no finished ground scan to adjust yet: run first.", True)
            return
        try:
            h = read_header(str(found[0]))
            fit = adjust.fit(points, h.wkt, crs_units(h.wkt, h.name).horizontal.short)
        except (adjust.AdjustFailed, OSError, ValueError) as e:
            self.say(str(e), True)
            return
        text = fit.describe()
        if fit.warnings:
            text += "\n\nCheck first:\n" + "\n".join("• " + w for w in fit.warnings)
        text += (
            f"\n\nMoved: {', '.join(p.name for p in found)}. The quality maps are not moved (they describe the "
            "scans as built). The engine's own copies are kept, so this can be undone.\n\nAfterwards, press "
            "Run to find the ground, buildings and trees again on the adjusted scan.\n\nMove the scan?"
        )
        if QMessageBox.question(self, "Ridge Points: adjust the merged ground scan", text) != (
            QMessageBox.StandardButton.Yes
        ):
            return
        self._start_adjust(AdjustTask(folder, work, name, fit, points))

    def _start_adjust(self, task, then=None):
        if not self._let_go():
            return
        self.adjust_task = task
        self.adjust_then = then
        task.taskCompleted.connect(lambda: self._adjusted(True))
        task.taskTerminated.connect(lambda: self._adjusted(False))
        QgsApplication.taskManager().addTask(task)
        self._refresh_buttons()
        self.say("Adjusting the merged ground scan… (QGIS stays usable)")

    def _adjusted(self, ok):
        task, self.adjust_task = self.adjust_task, None
        then, self.adjust_then = getattr(self, "adjust_then", None), None
        self._refresh_buttons()
        self._show_adjustments()
        self._show_photo_state()  # (one made before is out of date now)
        if not ok:
            self._take_back()
            self.say(task.error or "The adjustment was stopped; the scans are as they were.", True)
            return
        self.inputs["rerun"] = True  # the labelled clouds and what was found came from the scan as it was
        self._save()
        if then is not None:  # a rebuild's files had the recorded adjustments made again: carry on
            self.say(f"The scans were built again, and the {task.moved[0]} recorded adjustment(s) made again.")
            then()
            return
        self._take_back()
        self._show_merged()  # (Fen 261220: see it at once; C's Run again finds things on it)
        self._refresh_status()
        self.say(
            "The merged ground scan is adjusted, and shown as it is now. When it sits right, Post Processing › "
            "C › Run again finds the ground, buildings and trees on it."
        )

    MERGED = "Merged ground scan (not yet classified)"
    AIR_FINAL = "FINAL airborne scan: "

    def _show_merged(self):
        """The merged ground scan as it is now, at once, in the site's group, with the clouds labelled from the scans
        as they were hidden (Fen 261220: after a Remerge, and after adjusting, it showed the last run's labelled
        clouds, so the scan just located couldn't be seen)."""
        cloud = self._scan_outputs().get("classify")
        if not cloud or not os.path.isfile(cloud):
            return
        from .points_core import names

        proj, root = QgsProject.instance(), QgsProject.instance().layerTreeRoot()
        name = self.inputs.get("name") or names.site_of(cloud)
        group = root.findGroup(f"RidgePoints: {name}") or root.insertGroup(0, f"RidgePoints: {name}")
        for node in group.findLayers():
            layer = node.layer()
            if isinstance(layer, QgsPointCloudLayer):
                if layer.name() == self.MERGED:
                    proj.removeMapLayer(layer.id())
                else:
                    node.setItemVisibilityChecked(False)
        layer = QgsPointCloudLayer(cloud, self.MERGED, "pdal")
        if not layer.isValid():
            self.say(f"QGIS couldn't open {cloud}.", True)
            return
        if layer.renderer() is not None:
            _small_circles(layer.renderer())
        proj.addMapLayer(layer, False)
        group.insertLayer(0, layer)

    def undo_adjust(self):
        from .points_core import adjust

        work = self._scan_work()
        if not work or not adjust.adjusted(work):
            self.say("The merged ground scan isn't adjusted: nothing to undo.")
            return
        if (
            QMessageBox.question(
                self, "Ridge Points", "Put the finished ground scans back as the scan engine placed them?"
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if not self._let_go():
            return
        try:
            n = adjust.undo(self.inputs["scan_out"], work)
        except (adjust.AdjustFailed, RuntimeError, OSError) as e:
            self._take_back()
            self.say(str(e), True)
            return
        self.inputs["rerun"] = True
        self._save()
        self._show_adjustments()
        self._show_photo_state()
        self.__dict__.pop("let_go", None)
        self.load_results()
        self.say(f"Undone: {n} files are as the scan engine made them. Press Run to find things on them again.")

    def _set_follow(self, on):
        self.follow_trees = bool(on)
        self._trees_selected()

    def _trees_selected(self, *_a):
        """Show only the selected trees' points in the labelled clouds (Fen 261212: "when you select
        one tree, it selects all points, so that it's easy to merge trees"). QGIS can't select points
        in a cloud on the map, so the clouds are filtered to the trees selected in the Trees or Crowns
        layer; nothing selected, or the box unticked, shows every point again."""
        layers = list(self._result_layers())
        ids = set()
        if self.follow_trees:
            for lyr in layers:
                if isinstance(lyr, QgsVectorLayer) and "tree_id" in lyr.fields().names():
                    ids |= {int(f["tree_id"]) for f in lyr.selectedFeatures() if f["tree_id"] is not None}
        want = f"TreeID IN ({', '.join(str(i) for i in sorted(ids))})" if ids else ""
        n = 0
        for lyr in layers:
            if not isinstance(lyr, QgsPointCloudLayer):
                continue
            if "TreeID" not in {a.name() for a in lyr.attributes().attributes()}:
                continue
            if lyr.subsetString() != want:
                lyr.setSubsetString(want)
                lyr.triggerRepaint()
            n += 1
        if not self.follow_trees:
            return
        if ids and n:
            many = f"trees {', '.join(str(i) for i in sorted(ids))}" if len(ids) > 1 else f"tree {next(iter(ids))}"
            self.status.setText(f"Showing only the points of {many}. Select nothing to see every point again.")
        elif ids:
            self.status.setText("No labelled cloud is loaded to show those trees in: Load the results first.")
        else:
            self.status.setText("Every point is shown. Select trees on the map to see only theirs.")

    def edit_trees(self, kind):
        from .points_core.edits import EditRefused, record

        gp = self._outputs().get("gpkg")
        layer = self.iface.activeLayer() if self.iface else None
        if not gp or not isinstance(layer, QgsVectorLayer) or "tree_id" not in layer.fields().names():
            self.say(
                "Tick and click the Trees, DBH or Crowns layer in the Layers panel, and select the trees on the map.",
                True,
            )
            return
        ids = [f["tree_id"] for f in layer.selectedFeatures()]
        try:
            record(gp, kind, ids)
        except EditRefused as e:
            self.say(str(e), True)
            return
        self.say("Edit kept. Running again to apply it (only the trees and what follows are redone)…")
        self.classify()
