"""Step 1, Inputs: the project folder, the scans, the airborne scan, the settings and the boundary.

A part of the panel (dock.RidgePointsDock), which holds its inputs, its values and the runs in hand.
"""

from __future__ import annotations

import os
from pathlib import Path

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsProject,
    QgsVectorLayer,
)
from qgis.gui import (
    QgsFileWidget,
    QgsMapLayerComboBox,
    QgsProjectionSelectionWidget,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from . import panel_qt
from .parts import (
    LAS_FILTER,
    POINT_FILTER,
    PointsPicker,
    layer_file,
    menu_button,
    point_menu_button,
    scan_rows,
)
from .points_core import assess, engine
from .points_core import panel as P
from .tasks import DownloadTask


class InputsStep:
    """Step 1, Inputs: the project folder, the scans, the airborne scan, the settings and the boundary."""

    # ------------------------------------------------------------------ Scans

    def _scans_section(self):
        """Ground Scan(s): Raven recordings (folders, built first) and point clouds you already have. One Add
        button with every kind in its menu, Remove selected, and several selected at once (Fen 261213)."""
        lay = self.boxes["scans"].layout()
        self.scan_list = QListWidget()
        self.scan_list.setMaximumHeight(110)
        self.scan_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.scan_list.setToolTip(
            "Recordings (RayStudio project folders) are only read, and are built into point clouds first. "
            "Point cloud files are used as they are. Shift or Ctrl (Cmd) to select several."
        )
        lay.addWidget(self.scan_list)
        row = QHBoxLayout()
        row.addWidget(
            menu_button(
                "Add…",
                [
                    (
                        "Lidar recording (its folder)…",
                        self._add_recording,
                        "A Raven recording, straight off the scanner: built into a point cloud first",
                    ),
                    ("Point cloud file(s) (LAS, LAZ, COPC)…", self._add_scan, "Used as they are"),
                    (
                        "Point cloud layer(s) selected in the Layers panel",
                        lambda: self._from_layer("ground"),
                        "The point cloud layers selected in QGIS's Layers panel",
                    ),
                ],
                "Add ground scans: recordings, point cloud files, or layers",
            )
        )
        row.addWidget(panel_qt.small_button("Remove selected", self._remove_scan, "Remove the selected scans"))
        ties = point_menu_button(
            "Transform points…",
            self._ties_from_file,
            self._ties_from_layer,
            self._ties_clear,
            "For the selected scan: your point layer of S and D pairs (Type = S1, D1, S2, D2 …), from a file or a "
            "layer; S picked on the scan as it is, D where those spots really are. A recording: used when it has no "
            "GPS and can't be placed any other way. A point cloud file: the run moves a copy of it by them (the "
            "file itself is unchanged). The list shows each scan's transform points beside it. Pick on the map walks "
            "you through them",
            self._pick_ties,
        )
        ties.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        ties.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(ties)
        lay.addLayout(row)
        self._fill_scans()

    def _selected_scan(self):
        """The one scan selected in Ground Scan(s), a recording or a point cloud file (Fen's Mac, 261218: a point
        cloud file was refused, "Select one recording in the list first")."""
        scans = list(self.inputs["recordings"]) + list(self.inputs["ground"])
        rows = sorted({i.row() for i in self.scan_list.selectedIndexes()}) or [self.scan_list.currentRow()]
        if len(rows) != 1 or not isinstance(rows[0], int) or not 0 <= rows[0] < len(scans):
            self.say("Select one scan in the Ground Scan(s) list first (transform points go with one scan).", True)
            return None
        return scans[rows[0]]

    def _pick_ties(self):
        """Pick on the map, for the scan selected in Ground Scan(s)."""
        rec = self._selected_scan()
        if rec is not None:
            self._pick_for(rec)

    def _ties_from_file(self):
        rec = self._selected_scan()
        if rec is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, f"Transform points for {Path(rec).name}", "", POINT_FILTER)
        frame = self._picked_on(rec) if path else None
        if frame is not None:
            self._set_ties(rec, path, "", frame)

    def _ties_from_layer(self, layer):
        rec = self._selected_scan()
        if rec is None:
            return
        path = self._export_layer(layer)
        frame = self._picked_on(rec) if path else None
        if frame is not None:
            self._set_ties(rec, path, layer.id(), frame)

    def _ties_local(self) -> list:
        """The recordings whose S points were picked on our own file: as said for each, else the setting."""
        frames, every = self.inputs.get("tie_frames") or {}, self.values.get("s_frame")
        return [
            assess.scan_name(r)
            for r in self.inputs["recordings"]
            if self.inputs["ties"].get(r) and (frames.get(r) or every) == "local"
        ]

    def _picked_on(self, rec, first=""):
        """What a recording's S points were picked on, asked as they are given ("" for a point cloud file: on itself;
        None: cancelled). first: what to suggest when nothing was said yet. One setting for every scan turned
        Woodland's barn 50 degrees (Fen 261219)."""
        if rec not in self.inputs["recordings"]:
            return ""
        from qgis.PyQt.QtWidgets import QInputDialog

        names = list(P.S_FRAMES.values())
        now = (self.inputs.get("tie_frames") or {}).get(rec) or first or self.values.get("s_frame") or "raystudio"
        text, ok = QInputDialog.getItem(
            self,
            "Ridge Points: transform points",
            f"{Path(rec).name}: which file did you pick the S points on?",
            names,
            names.index(P.S_FRAMES[now]),
            False,
        )
        return next(k for k, v in P.S_FRAMES.items() if v == text) if ok else None

    def _ties_clear(self):
        rec = self._selected_scan()
        if rec is not None:
            self._set_ties(rec, "", "")

    def _set_ties(self, rec, path, layer_id, frame=""):
        frames = self.inputs.setdefault("tie_frames", {})
        frames.pop(rec, None)
        if path:
            self.inputs["ties"][rec] = path
            if frame:
                frames[rec] = frame
            self._remember_layer(path, layer_id)
            self.say(
                f"Transform points for {Path(rec).name}: {Path(path).name} (shown beside it in the list)."
                + (
                    " If it was already built with other points, use Run New."
                    if rec in self.inputs["recordings"] and rec not in self._locatable()
                    else ""
                )
            )
        else:
            self.inputs["ties"].pop(rec, None)
            self.say(f"{Path(rec).name} has no transform points now.")
        self._fill_scans()
        self._save()

    def _fill_recordings(self):
        self._fill_scans()

    def _add_recording(self):
        path = QFileDialog.getExistingDirectory(self, "A Raven recording (RayStudio project folder)", "")
        if not path:
            return
        path = assess.same_path(path)
        probs = engine.recording_problems(path)
        if probs:
            self.say(" ".join(probs), True)
            return
        if path not in self.inputs["recordings"]:
            self.inputs["recordings"].append(path)
        self._fill_scans()
        self._save()
        self._refresh_status()

    # ------------------------------------------------------------------ Site

    def _inputs_top(self):
        """The project's folder and code, the boundary and the surveyed points, above the scans: labels in the
        left column, inputs lined up to their right, notes under the inputs (Fen 261213)."""
        form = panel_qt.form_layout()
        self.project_dir = QgsFileWidget()
        mode = getattr(getattr(QgsFileWidget, "StorageMode", QgsFileWidget), "GetDirectory", None)
        self.project_dir.setStorageMode(mode if mode is not None else QgsFileWidget.GetDirectory)
        self.project_dir.setFilePath(self.inputs["project"])
        self.project_dir.setToolTip("Everything Ridge Points writes goes in two folders made inside this one.")
        self.project_dir.fileChanged.connect(lambda p: self._set_project("project", p))
        self.folders_line = panel_qt.note_label("")
        panel_qt.add_row(form, "Project folder", self.project_dir, self.folders_line)
        self.code_edit = QLineEdit(self.inputs["code"])
        self.code_edit.setPlaceholderText("a short name, such as Newbuild")
        self.code_edit.setToolTip("Names the site and the two folders: Lidar Scan_<code> and Lidar_<code>.")
        self.code_edit.editingFinished.connect(lambda: self._set_project("code", self.code_edit.text().strip()))
        panel_qt.add_row(form, "Project code", self.code_edit)
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.boundary = QgsMapLayerComboBox()
        poly = getattr(getattr(Qgis, "LayerFilter", None), "PolygonLayer", None)
        if poly is None:
            from qgis.core import QgsMapLayerProxyModel

            poly = QgsMapLayerProxyModel.PolygonLayer
        self.boundary.setFilters(poly)
        self.boundary.setAllowEmptyLayer(True)
        self.boundary.setToolTip("Only the area inside this layer's shapes (its selected ones, if any) is worked on")
        # empty unless a boundary was chosen: the box otherwise picks the first polygon layer by itself
        self.boundary.setLayer(QgsProject.instance().mapLayer(self.inputs.get("boundary") or ""))
        self.boundary.layerChanged.connect(lambda layer: self._set_input("boundary", layer.id() if layer else ""))
        row.addWidget(self.boundary, 1)
        draw = QPushButton("Draw…")
        draw.setToolTip("Draw a boundary on the map")
        draw.clicked.connect(self.draw_boundary)
        row.addWidget(draw)
        panel_qt.add_row(form, "Boundary", holder, "Empty: the whole airborne scan.")
        self.survey_pick = PointsPicker(
            "Surveyed GPS points",
            self.inputs.get("survey", ""),
            lambda path, lid: self._set_points("survey", path, lid),
            self._export_layer,
            "A point layer with elevations (the geometry's Z, or a field named Elevation). Where these and the "
            "airborne scan disagree, these win: the ground scans' heights are held to them, which keeps "
            "grading newer than the airborne scan.",
        )
        panel_qt.add_row(
            form, "Surveyed GPS points", self.survey_pick, "Optional: Emlid with RTK and a FIX; a file or a layer."
        )
        self.boxes["inputs"].layout().addLayout(form)
        self._show_folders()

    def _set_points(self, key, path, layer_id):
        """Surveyed points chosen (a file, or a layer written to one)."""
        self.inputs[key] = path
        self._remember_layer(path, layer_id)
        self._save()
        self._refresh_status()

    def _remember_layer(self, path, layer_id):
        """A point layer's file, and the layer it was written from, so it is written again (with any edits)
        before each build."""
        layers = self.inputs.setdefault("point_layers", {})
        if path and layer_id:
            layers[path] = layer_id
        else:
            layers.pop(path, None)

    def _export_layer(self, layer, folder=None) -> str:
        """A layer written to a GeoPackage in the project's working folder (the engine reads files)."""
        from qgis.core import QgsVectorFileWriter

        base = self.inputs.get("scan_out")
        if not base:
            self.say("Choose the project folder first: a layer is saved into it for the scan engine.", True)
            return ""
        folder = Path(folder) if folder else Path(engine.work_folder(base)) / "inputs"
        folder.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in layer.name()) or "points"
        path = str(folder / f"{safe}.gpkg")
        opts = QgsVectorFileWriter.SaveVectorOptions()
        opts.driverName = "GPKG"
        err = QgsVectorFileWriter.writeAsVectorFormatV3(layer, path, QgsProject.instance().transformContext(), opts)
        if err[0] != QgsVectorFileWriter.WriterError.NoError:
            self.say(f"The layer {layer.name()} couldn't be saved for the scan engine ({err[1]}).", True)
            return ""
        return path

    def _refresh_layer_exports(self):
        """Before a build: points taken from layers are written again, so edits made since are used."""
        for lid in list(self.inputs.get("point_layers", {}).values()):
            layer = QgsProject.instance().mapLayer(lid)
            if layer is not None:
                self._export_layer(layer)

    def _set_project(self, key, value):
        self.inputs[key] = value
        self._derive()
        self._show_folders()
        self._fill_files()  # another project folder: its files
        self._show_adjustments()
        self._save()
        self._refresh_status()
        self._refresh_buttons()

    def _show_folders(self):
        f = P.project_folders(self.inputs.get("project", ""), self.inputs.get("code", ""))
        if not f["ground"]:
            self.folders_line.setText("Results go in it, and in two folders made inside it.")
            return
        a, b = Path(f["ground"]).name, Path(f["airborne"]).name
        self.folders_line.setText(f"Folders: {a} (built ground scans), {b} (ground and labelled airborne scan)")
        self.folders_line.setToolTip(
            f"{f['ground']}\n{f['airborne']}\nEverything categorized is in the project folder itself: "
            f"Ridge Points Categories_{f['name']}_<date>.gpkg"
        )

    def _site_section(self):
        """Airborne Scan(s): the airborne lidar of the site, one tile or several (taken together). One Add
        button: a file, a layer, or a download from USGS (Fen 261213)."""
        lay = self.boxes["site"].layout()
        self.air_list = QListWidget()
        self.air_list.setMaximumHeight(70)
        self.air_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.air_list.setToolTip("One airborne scan, or several tiles of one: they are merged into one first.")
        lay.addWidget(self.air_list)
        row = QHBoxLayout()
        row.addWidget(
            menu_button(
                "Add…",
                [
                    ("Point cloud file(s) (LAS, LAZ, COPC)…", self._add_airborne, "One tile, or several"),
                    (
                        "Point cloud layer(s) selected in the Layers panel",
                        lambda: self._from_layer("state"),
                        "The point cloud layers selected in QGIS's Layers panel",
                    ),
                    (
                        "Download from USGS for the boundary…",
                        self.download_airborne,
                        "Find the public airborne lidar (USGS 3DEP) that covers the boundary, or the map as it is "
                        "shown when there is no boundary, and download its tiles into the project folder. Only the "
                        "area's box is sent. A state's own newer lidar may not be there: the date is shown first.",
                    ),
                ],
                "Add the airborne scan: a file, a layer, or a download",
            )
        )
        row.addWidget(panel_qt.small_button("Remove selected", self._remove_airborne, "Remove the selected tiles"))
        lay.addLayout(row)
        self._fill_airborne()

    def _fill_airborne(self):
        self.assessed = None
        self.air_list.clear()
        for p in self.inputs["states"]:
            self.air_list.addItem(Path(p).name)
            self.air_list.item(self.air_list.count() - 1).setToolTip(p)
        self.inputs["state"] = self.inputs["states"][0] if self.inputs["states"] else ""

    def _add_airborne(self, paths=None):
        if not paths:
            paths, _ = QFileDialog.getOpenFileNames(self, "Airborne scan (one or more tiles)", "", LAS_FILTER)
        for p in paths:
            if p and p not in self.inputs["states"]:
                self.inputs["states"].append(p)
        self._fill_airborne()
        self._save()
        self._refresh_status()

    def _download_box(self):
        """(west, south, east, north) in degrees, and what it is the box of: the boundary when
        there is one, else the map as it is shown."""
        from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry

        layer = self.boundary.currentLayer()
        if layer is not None:
            feats = layer.selectedFeatures() or list(layer.getFeatures())
            geoms = [QgsGeometry(f.geometry()) for f in feats if f.hasGeometry()]
            if not geoms:
                raise ValueError(f"The boundary layer {layer.name()} has no shapes yet: draw one first.")
            rect, crs, what = QgsGeometry.unaryUnion(geoms).boundingBox(), layer.crs(), "the boundary"
        else:
            canvas = self.iface.mapCanvas()
            rect, crs, what = canvas.extent(), canvas.mapSettings().destinationCrs(), "the map as it is shown"
        if not crs.isValid():
            raise ValueError("The area has no coordinate system, so it can't be looked up.")
        tr = QgsCoordinateTransform(crs, QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        r = tr.transformBoundingBox(rect)
        return (r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum()), what

    def download_airborne(self):
        """Find and download public airborne lidar for the site (ARCHITECTURE §5.1)."""
        from qgis.PyQt.QtWidgets import QInputDialog

        from .points_core import airborne

        if getattr(self, "download_task", None) is not None:
            self.say("A download is already running (see QGIS's task list, bottom right).")
            return
        folder = P.project_folders(self.inputs.get("project", ""), self.inputs.get("code", ""))["downloads"]
        if not folder:
            self.say("Choose the project folder first: the tiles are downloaded into it.", True)
            return
        try:
            box, what = self._download_box()
            if max(box[2] - box[0], box[3] - box[1]) > 0.25:
                self.say(
                    f"{what.capitalize()} is too large to download lidar for (over a quarter of a degree "
                    "across). Draw a boundary around the site, or zoom in.",
                    True,
                )
                return
            self.say("Asking USGS which airborne lidar covers " + what + "…")
            QgsApplication.processEvents()
            found = airborne.search(*box)
        except (ValueError, airborne.DownloadFailed) as e:
            self.say(str(e), True)
            return
        names = [c.describe() for c in found]
        pick, ok = QInputDialog.getItem(
            self, "Ridge Points", f"Airborne lidar covering {what} (newest first):", names, 0, False
        )
        if not ok:
            self.say("Nothing downloaded.")
            return
        self.download_task = DownloadTask(found[names.index(pick)], folder)
        self.download_task.taskCompleted.connect(lambda: self._downloaded(True))
        self.download_task.taskTerminated.connect(lambda: self._downloaded(False))
        QgsApplication.taskManager().addTask(self.download_task)
        self.say(f"Downloading {pick} into {folder} (QGIS stays usable; progress is in QGIS's task list).")

    def _downloaded(self, ok):
        task, self.download_task = self.download_task, None
        if not ok:
            self.say(task.error or "The download was stopped.", True)
            return
        self._add_airborne(task.files)
        self.say(
            f"Downloaded {len(task.files)} tile(s) into {task.folder} and added them to Airborne Scan(s). "
            "They are converted into the project's coordinate system when you run."
        )

    def _remove_airborne(self):
        rows = sorted({i.row() for i in self.air_list.selectedIndexes()}, reverse=True)
        for row in rows:
            if 0 <= row < len(self.inputs["states"]):
                del self.inputs["states"][row]
        if rows:
            self._fill_airborne()
            self._save()
            self._refresh_status()

    def _settings_section(self):
        """Settings: the coordinate system the work is done in, the labelled clouds, and one Advanced caret
        with the rest (Fen 261213)."""
        from qgis.core import QgsCoordinateReferenceSystem

        form = panel_qt.form_layout()
        self.scan_crs = QgsProjectionSelectionWidget()
        self.scan_crs.setToolTip(
            "Everything is worked in this system: the finished ground scans are written in it (raw recordings "
            "have none of their own; their GPS is in latitude and longitude) and the airborne scan is converted "
            "into it. The QGIS project's coordinate system unless you choose another; a projected system (feet "
            "or metres, not degrees)."
        )
        if self.inputs.get("scan_crs") == QgsProject.instance().crs().authid():
            self.inputs["scan_crs"] = ""  # saved by 0.8.1 as the project's own: it follows the project's now
        crs = QgsCoordinateReferenceSystem(self.inputs.get("scan_crs") or "")
        self.scan_crs.setCrs(crs if crs.isValid() else QgsProject.instance().crs())
        self.scan_crs.crsChanged.connect(self._crs_chosen)
        self.crs_note = panel_qt.note_label("")
        panel_qt.add_row(form, "Target coordinate system for process (project CRS)", self.scan_crs, self.crs_note)
        self._crs_note()
        self.boxes["settings"].layout().addLayout(form)
        self.forms["run"] = panel_qt.options_form(P.options("run", self.values), self._set_value, self._act)
        self.boxes["settings"].layout().addWidget(self.forms["run"])
        self.forms["inputs_adv"] = panel_qt.options_form(
            P.options("inputs_adv", self.values), self._set_value, self._act
        )
        self.boxes["inputs_adv"].layout().addWidget(self.forms["inputs_adv"])
        self.forms["upkeep"] = panel_qt.options_form(P.options("upkeep", self.values), self._set_value, self._act)
        self.boxes["upkeep"].layout().addWidget(self.forms["upkeep"])

    def _crs_chosen(self, crs):
        """Chosen: kept with the project, unless it is the project's own (then it follows the project's)."""
        same = crs.isValid() and crs == QgsProject.instance().crs()
        self._set_input("scan_crs", "" if same or not crs.isValid() else crs.authid())
        self._crs_note()

    def _project_crs_changed(self):
        """The QGIS project's coordinate system changed: followed unless another was chosen here (Fen 261213:
        it defaults to the project coordinate system selected in QGIS)."""
        if not self.inputs.get("scan_crs") and hasattr(self, "scan_crs"):
            try:
                self.scan_crs.blockSignals(True)
                self.scan_crs.setCrs(QgsProject.instance().crs())
                self.scan_crs.blockSignals(False)
                self._crs_note()
            except RuntimeError:  # the panel is being drawn again
                pass

    def _crs_note(self):
        self.crs_note.setText(
            "Chosen here: not the QGIS project's."
            if self.inputs.get("scan_crs")
            else "The QGIS project's coordinate system (follows it)."
        )

    def draw_boundary(self):
        """A new polygon layer in the airborne scan's coordinate system, ready to draw the boundary in."""
        from qgis.core import QgsCoordinateReferenceSystem

        from .points_core.lasheader import read_header

        crs = ""
        if self.inputs["state"] and os.path.isfile(self.inputs["state"]):
            try:
                crs = QgsCoordinateReferenceSystem.fromWkt(read_header(self.inputs["state"]).wkt).authid()
            except (OSError, ValueError) as e:
                panel_qt.ridge_log.caught(e, "the airborne scan's coordinate system for the boundary")
        layer = QgsVectorLayer(f"Polygon?crs={crs}" if crs else "Polygon", "RidgePoints boundary", "memory")
        QgsProject.instance().addMapLayer(layer)
        self.boundary.setLayer(layer)
        if self.iface is not None:
            self.iface.setActiveLayer(layer)
            layer.startEditing()
            self.iface.actionAddFeature().trigger()
        self.say(
            "Draw the boundary on the map (click its corners, right-click to finish), then save the layer's edits."
        )

    def _boundary_wkt(self, epsg=None) -> str | None:
        """The boundary (WKT) in the coordinate system the run works in: the project's (epsg) when the scans
        are converted into it first, otherwise the airborne scan's own. None for the whole scan.
        (0.8.0 and 0.8.1 always used the airborne file's own, so after conversion the boundary lay elsewhere.)"""
        from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry

        from .points_core.lasheader import read_header

        layer = self.boundary.currentLayer()
        if layer is None:
            return None
        feats = layer.selectedFeatures() or list(layer.getFeatures())
        geoms = [QgsGeometry(f.geometry()) for f in feats if f.hasGeometry()]
        if not geoms:
            raise ValueError(f"The boundary layer {layer.name()} has no shapes yet: draw one, or clear the boundary.")
        g = QgsGeometry.unaryUnion(geoms)
        if epsg:
            dest = QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
        else:
            first = self.inputs["state"] or next(iter(self.inputs["ground"]), "")
            dest = QgsCoordinateReferenceSystem.fromWkt(read_header(first).wkt)
        if not layer.crs().isValid():
            raise ValueError(
                f"The boundary layer {layer.name()} has no coordinate system set: set it in its Layer Properties."
            )
        if layer.crs().isValid() and dest.isValid() and layer.crs() != dest:
            g.transform(QgsCoordinateTransform(layer.crs(), dest, QgsProject.instance()))
        return g.asWkt()

    def _set_input(self, key, value):
        self.inputs[key] = value
        self._save()
        self._refresh_status()

    def _fill_scans(self):
        """The one list of ground scans: recordings first (to be built), then point cloud files."""
        if getattr(self, "assessed", None):  # the inputs changed: what it said may not hold any more
            self.assess_line.setText("The scans or their transform points changed: press Assess again.")
            self.assess_box.setText("")
        self.assessed = None
        self.scan_list.clear()
        for p, label in scan_rows(self.inputs, self._left_out()):
            self.scan_list.addItem(label)
            tie = self.inputs.get("ties", {}).get(p)
            self.scan_list.item(self.scan_list.count() - 1).setToolTip(
                p + (f"\nTransform points: {tie}" if tie else "")
            )

    def _add_scan(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Ground-based scans", "", LAS_FILTER)
        for p in paths:
            if p not in self.inputs["ground"]:
                self.inputs["ground"].append(p)
        self._fill_scans()
        self._save()
        self._refresh_status()

    def _remove_scan(self):
        rows = sorted({i.row() for i in self.scan_list.selectedIndexes()}, reverse=True)
        if not rows:
            return
        n = len(self.inputs["recordings"])
        for row in rows:  # from the bottom up, so the rows above keep their places
            if 0 <= row < n:
                self.inputs.get("ties", {}).pop(self.inputs["recordings"][row], None)
                del self.inputs["recordings"][row]
            elif n <= row < n + len(self.inputs["ground"]):
                self.inputs.get("ties", {}).pop(self.inputs["ground"][row - n], None)
                del self.inputs["ground"][row - n]
        self._fill_scans()
        self._save()
        self._refresh_status()

    def _from_layer(self, which):
        layers = []
        if self.iface is not None:
            try:
                layers = list(self.iface.layerTreeView().selectedLayers())
            except AttributeError:
                layers = []
            if not layers and self.iface.activeLayer() is not None:
                layers = [self.iface.activeLayer()]
        paths = [p for p in (layer_file(lyr) for lyr in layers) if p]
        if not paths:
            self.say("Select point cloud layers (local LAS, LAZ or COPC files) in the Layers panel first.", True)
            return
        if which == "state":
            self._add_airborne(paths)
        else:
            for path in paths:
                if path not in self.inputs["ground"]:
                    self.inputs["ground"].append(path)
            self._fill_scans()
            self._save()
        self._refresh_status()
