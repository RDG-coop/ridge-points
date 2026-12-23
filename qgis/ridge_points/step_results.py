"""Results: the files a run made, loaded as styled layers.

A part of the panel (dock.RidgePointsDock), which holds its inputs, its values and the runs in hand.
"""

from __future__ import annotations

import os
from pathlib import Path

from qgis.core import (
    QgsPointCloudLayer,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
)

from . import panel_qt
from .look import (
    _by_time,
    _hillshade,
    _in_steps,
    _keep_look,
    _small_circles,
    _trunk_brown,
)
from .points_core import engine, log
from .points_core import panel as P


class ResultsStep:
    """Results: the files a run made, loaded as styled layers."""

    # ------------------------------------------------------------------ Results

    def _results_section(self):
        lay = self.boxes["results"].layout()
        lay.addWidget(QLabel("The files (hover for where each is)"))
        self.files_box = QListWidget()
        self.files_box.setMaximumHeight(120)
        self.files_box.setToolTip(
            "What the last run wrote, and what each file is. The folders' README says the same."
        )
        lay.addWidget(self.files_box)
        row = QHBoxLayout()
        row.addWidget(
            panel_qt.small_button(
                "Load the results",
                self.load_results,
                "Add what was made to the map: the scans, their walking paths and quality map, and (once they "
                "are found) the trees, buildings, ground and labelled clouds. Only the point clouds are switched on",
            )
        )
        row.addWidget(
            panel_qt.small_button(
                "Clear working files…",
                self.clear_working,
                "Remove what was made on the way (the working folders), after showing how much room it frees. "
                "The finished files stay. The next run then starts from the beginning.",
            )
        )
        lay.addLayout(row)
        self.report_box = QPlainTextEdit()  # (Fen 261215: the report and the diagnostics are one thing)
        self.report_box.setReadOnly(True)
        self.report_box.setMinimumHeight(180)
        self.boxes["report"].layout().addWidget(self.report_box)
        # (Fen 261219: with the diagnostics themselves, under Advanced)
        row = QHBoxLayout()
        row.addWidget(
            panel_qt.small_button(
                "Copy diagnostics",
                self.copy_diagnostics,
                "Versions, inputs, settings, what is running and the last run's report, ready to paste",
            )
        )
        row.addWidget(
            panel_qt.small_button(
                "Open diagnostics folder",
                self.open_diagnostics,
                f'The project folder\'s "{log.FOLDER}": what Ridge Points did here in the last week, written as it '
                "happens (there even if QGIS closed by itself)",
            )
        )
        self.boxes["report"].layout().addLayout(row)
        self._show_diagnostics()
        self.boxes["report"].collapsedStateChanged.connect(lambda *_a: self._show_diagnostics())

    def _outputs(self) -> dict:
        return getattr(self, "outputs", None) or self.inputs.get("last_outputs") or {}

    def _scan_outputs(self) -> dict:
        """What the scan engine wrote for this project's ground scans ({} when nothing is built)."""
        work = self._scan_work()
        if not work or not os.path.isdir(work):
            return {}
        return engine.site_progress(work).get("outputs") or {}

    FILES = (  # (where it is listed, its key, what it is)
        ("scan", "classify", "The ground scans, placed and merged, not classified"),
        ("scan", "smoothed", "The ground scans, smoothed, not classified (for looking at)"),
        ("scan", "paths", "Where each scan was walked"),
        ("photo", "photo", "The ground from above, from the scanner's photos (a map picture)"),
        ("found", "gpkg", "Everything categorized: trees, buildings, roofs and walls (the file Ridge reads)"),
        ("found", "ground", "The ground the heights are measured from"),
        ("found", "state_cloud", "The airborne scan, labelled"),
    )

    def _files(self) -> list:
        """[(what it is, path)] of the files that are there now, the ones to use first."""
        scan, found = self._scan_outputs(), self._outputs()
        where = {"scan": scan, "found": found, "photo": {"photo": self._photo_file()}}
        rows = [(what, where[src].get(key)) for src, key, what in self.FILES]
        rows = [
            ("THE FINAL ground scan: labelled, thin walls", v)
            for k, v in sorted(found.items())
            if k.startswith("scan") and k.endswith("_final")
        ] + rows
        rows += [
            ("A ground scan, labelled, every point", v)
            for k, v in sorted(found.items())
            if k.startswith("scan") and "_cloud" in k
        ]
        for key, label in self.QUALITY:
            rows.append((label, (scan.get("quality") or {}).get(key)))
        for product, what in (
            ("mesh", "Mesh of {}, in feet (for Blender)"),
            ("splat", "Gaussian splat of {}, in feet"),
        ):
            for name, folder in sorted(((scan.get("products") or {}).get(product) or {}).items()):
                for f in ("mesh_ft.ply", "mesh_textured_ft.obj", "splat_ft.ply"):
                    rows.append((what.format(name), os.path.join(folder, f)))
        return [(what, path) for what, path in rows if path and os.path.isfile(path)]

    def _fill_files(self):
        if not hasattr(self, "files_box"):
            return
        self.files_box.clear()
        rows = self._files()
        for name, why in self._left_out() if rows else []:
            self.files_box.addItem(f"{P.CAUTION} NOT in these files: {name}")
            self.files_box.item(self.files_box.count() - 1).setToolTip(why)
        for what, path in rows:
            self.files_box.addItem(f"{Path(path).name}: {what}")
            self.files_box.item(self.files_box.count() - 1).setToolTip(path)
        if not rows:
            self.files_box.addItem("Nothing yet: run first.")

    ADVANCED = "Advanced"  # (Fen 261222: everything but the final clouds, the two grounds and the categories file)

    def load_results(self):
        out, scan = self._outputs(), self._scan_outputs()
        if not out and not scan.get("classify"):
            self.say("Nothing to load yet: run first.", True)
            return
        proj = QgsProject.instance()
        from .points_core import names

        name = self.inputs.get("name") or names.site_of(out.get("gpkg", "site"))
        root = proj.layerTreeRoot()
        group = root.findGroup(f"RidgePoints: {name}") or root.insertGroup(0, f"RidgePoints: {name}")
        # (Fen 261222: only the clouds shown when first loaded; what a person switched on since stays on)
        on = set()
        if group.findGroup(self.ADVANCED):
            on = {n.name() for n in group.findLayers() if n.itemVisibilityChecked()}
        for child in list(group.children()):
            group.removeChildNode(child)
        added = 0

        def put(lyr, where, shown=False):
            proj.addMapLayer(lyr, False)
            node = where.addLayer(lyr) if where is not group else group.insertLayer(len(group.children()) - 1, lyr)
            node.setItemVisibilityChecked(shown or lyr.name() in on)
            node.setExpanded(shown)  # (a legend open only for what is shown)

        gp = out.get("gpkg")
        if gp and os.path.isfile(gp):  # (Fen 261220: its layers in a group of their own, named as the file)
            own = group.addGroup(Path(gp).stem)
            own.setExpanded(False)
            for layer_name, label in (
                ("trees", "Trees"),
                ("dbh", "DBH"),  # (Fen 261222: round circles as wide as the trunks)
                ("trunks", "Trunks"),
                ("crowns", "Crowns"),
                ("crowns_outside", "Crowns of trees outside the boundary"),
                ("building_roofs", "Roof faces"),
                ("building_roof_steps", "Roof steps"),
                ("building_wall_faces", "Wall faces"),
                ("building_walls", "Walls"),
                ("buildings", "Buildings"),
            ):
                lyr = QgsVectorLayer(f"{gp}|layername={layer_name}", label, "ogr")
                if lyr.isValid() and lyr.featureCount() > 0:
                    if layer_name == "dbh":
                        _trunk_brown(lyr)
                    put(lyr, own)
                    added += 1
                    if layer_name in ("trees", "dbh", "crowns"):
                        lyr.selectionChanged.connect(self._trees_selected)
        advanced = group.addGroup(self.ADVANCED)  # (put() keeps it at the bottom)
        advanced.setExpanded(False)
        for key in ("state_cloud",):  # (Fen 261220: FINAL, as the ground scan's)
            if out.get(key) and os.path.isfile(out[key]):
                lyr = QgsPointCloudLayer(out[key], f"{self.AIR_FINAL}{Path(out[key]).name}", "copc")
                if lyr.isValid():
                    put(lyr, group, True)
                    added += 1
        labelled = 0
        finals = {k[: -len("_final")] for k in out if k.startswith("scan") and k.endswith("_final")}
        for key, path in sorted(out.items(), key=lambda kv: (not kv[0].endswith("_final"), kv[0])):
            if not (key.startswith("scan") and key.endswith(("_cloud", "_final")) and os.path.isfile(path)):
                continue
            final = key.endswith("_final")
            label = f"FINAL ground scan: {Path(path).name}" if final else f"Labelled, every point: {Path(path).name}"
            lyr = QgsPointCloudLayer(path, label, "copc")
            if lyr.isValid():
                spare = not final and key[: -len("_cloud")] in finals  # (there to compare with the final one)
                put(lyr, advanced if spare else group, not spare)
                added += 1
                labelled += 1
        cloud = scan.get("classify")
        if not labelled and cloud and os.path.isfile(cloud):  # built, and not labelled yet: the scans themselves
            lyr = QgsPointCloudLayer(cloud, f"Ground scans: {Path(cloud).name}", "pdal")
            if lyr.isValid():
                put(lyr, group, True)
                added += 1
        photo = self._photo_file()
        if photo and os.path.isfile(photo):
            lyr = self._photo_layer(photo)
            if lyr is not None:
                put(lyr, group)
                added += 1
        grounds = (  # (Fen 261220: the combined ground and the airborne ground alone, and what the scans changed)
            ("ground", "Ground (combined: build terrain from this)", "hillshade", group),
            ("ground_air", "Ground: airborne alone", "hillshade", group),
            ("ground_change", "Ground: change from the airborne ground", "signed", advanced),
        )
        for key, label, look, where in grounds:
            tif = out.get(key)
            if not tif or not os.path.isfile(tif) or (key == "ground_air" and tif == out.get("ground")):
                continue
            lyr = QgsRasterLayer(tif, label)
            if lyr.isValid():
                _hillshade(lyr) if look == "hillshade" else _in_steps(lyr, look)
                _keep_look(lyr)
                put(lyr, where)
                added += 1
        added += self._load_scan_layers(advanced, put)
        if not advanced.findLayers():
            group.removeChildNode(advanced)
        styles = self._style_clouds(group, gp)
        self._fill_files()
        self._open("results")
        self._refresh_status()
        self.say(
            f"Loaded {added} layers into the group RidgePoints: {name}. Only the point clouds are switched on: tick "
            "any other layer to see it."
            + (f" {styles} style files (.qml) were written beside the clouds." if styles else "")
        )

    QUALITY = (
        ("ground_vs_reference", "Quality: scan ground minus reference ground"),
        ("scans_disagree", "Quality: how far apart the scans are"),
        ("density", "Quality: point density"),
    )

    def _load_scan_layers(self, group, put) -> int:
        """What the scan engine wrote beside the points: the walking paths and the quality map. put(layer, group)
        adds each."""
        outs = self._scan_outputs()
        added = 0
        paths = outs.get("paths")
        if paths and os.path.isfile(paths):
            lyr = QgsVectorLayer(paths, "Scan paths", "ogr")
            if lyr.isValid():
                put(lyr, group)
                added += 1
        for key, label in self.QUALITY:
            tif = (outs.get("quality") or {}).get(key)
            if tif and os.path.isfile(tif):
                lyr = QgsRasterLayer(tif, label)
                if lyr.isValid():
                    _in_steps(lyr, {"ground_vs_reference": "signed", "scans_disagree": "apart"}.get(key, "density"))
                    _keep_look(lyr)
                    put(lyr, group)
                    added += 1
        return added

    CLASSES = (
        (2, "Ground", "#a0522d"),
        (3, "Low vegetation", "#b7d98b"),
        (4, "Medium vegetation", "#6fa84f"),
        (5, "High vegetation", "#2f6b2f"),
        (6, "Building", "#d64f6b"),
        (7, "Noise", "#ff0000"),
        (1, "Unclassified", "#aaaaaa"),
    )
    STYLES = (  # (name, what it shows); a cloud gets the ones it has the attributes for
        ("By class", "Ground, vegetation by height, building, noise"),
        ("By tree", "Each tree its own colour (grey: not a tree)"),
        ("By scan", "Each ground scan its own colour"),
        (
            "By time",
            "When in the walk each point was seen: red at the start, through green and blue, to magenta at the end. "
            "A wall in two colours side by side was seen twice, in two places",
        ),
        ("Colour", "The colours the scanner's camera saw"),
    )

    def _style_clouds(self, group, gp) -> int:
        """Each cloud of the results gets the styles it has the attributes for: "By class", "By tree"
        (each TreeID its own colour, grey for no tree), "By scan" (which scan each point came from),
        "By time" (when in the walk it was seen)
        and "Colour" (the camera's). Each is also written beside the cloud as a QGIS style file
        (<cloud> - by class.qml and so on: Fen 261212), so the cloud can be shown the same way in any
        project. Returns how many style files were written. Switch with the panel's buttons or the
        layer's Styles menu."""
        from qgis.core import QgsPointCloudCategory, QgsPointCloudClassifiedRenderer, QgsPointCloudRgbRenderer
        from qgis.PyQt.QtGui import QColor

        ids = []
        if gp and os.path.isfile(gp):
            trees = QgsVectorLayer(f"{gp}|layername=trees", "t", "ogr")
            if trees.isValid():
                ids = sorted({int(f["tree_id"]) for f in trees.getFeatures() if f["tree_id"] is not None})

        def hue(i):
            c = QColor()
            c.setHslF((i * 0.618034) % 1.0, 0.7, 0.45)
            return c

        def cats(rows):
            return [QgsPointCloudCategory(v, col, label, True) for v, col, label in rows]

        tree_rows = [(0, QColor("#d9d9d9"), "Not a tree")] + [(i, hue(i), f"Tree {i}") for i in ids]
        class_rows = [(v, QColor(col), label) for v, label, col in self.CLASSES]
        scans = engine.site_progress(self._scan_work()) if self._scan_work() else {}
        names = (scans.get("merge") or {}).get("placed") or list((scans.get("scans") or {}).keys())
        scan_rows = [(i, hue(i + 3), n) for i, n in enumerate(names, start=1)] or [(1, hue(4), "Scan 1")]
        written = 0
        for node in group.findLayers():
            layer = node.layer()
            if not isinstance(layer, QgsPointCloudLayer):
                continue
            have = {a.name() for a in layer.attributes().attributes()}
            made = []  # (style name, renderer), the one shown first last
            if {"Red", "Green", "Blue"} <= have:
                first = layer.renderer().clone() if layer.renderer().type() == "rgb" else QgsPointCloudRgbRenderer()
                made.append(("Colour", first))
            if "PointSourceId" in have and not layer.name().startswith(self.AIR_FINAL):  # (its are flight lines)
                made.append(("By scan", QgsPointCloudClassifiedRenderer("PointSourceId", cats(scan_rows))))
            if "GpsTime" in have and not layer.name().startswith(self.AIR_FINAL):
                timed = _by_time(layer)
                if timed is not None:
                    made.append(("By time", timed))
            if "TreeID" in have:
                made.append(("By tree", QgsPointCloudClassifiedRenderer("TreeID", cats(tree_rows))))
                made.append(("By class", QgsPointCloudClassifiedRenderer("Classification", cats(class_rows))))
            if not made:
                if layer.renderer() is not None:
                    _small_circles(layer.renderer())
                    _keep_look(layer)
                    layer.triggerRepaint()
                continue
            sm = layer.styleManager()
            stem = Path(layer.source()).name
            for ext in (".copc.laz", ".laz", ".las"):
                if stem.lower().endswith(ext):
                    stem = stem[: -len(ext)]
                    break
            for i, (style, renderer) in enumerate(made):
                _small_circles(renderer)
                layer.setRenderer(renderer)
                if i < len(made) - 1:
                    sm.addStyleFromLayer(style)
                else:
                    sm.renameStyle(sm.currentStyle(), style)
                qml = Path(layer.source()).parent / f"{stem} - {style.lower()}.qml"
                try:
                    _msg, ok = layer.saveNamedStyle(str(qml))
                    written += bool(ok)
                except (OSError, TypeError, ValueError):
                    pass  # the styles are still on the layer; only the file beside the cloud is missing
            _keep_look(layer)  # (the style shown first, whenever the file is opened)
            layer.triggerRepaint()
        return written

    def colour_clouds(self, style):
        """Show every cloud of the results that has this style in it."""
        root = QgsProject.instance().layerTreeRoot()
        n = 0
        for g in root.findGroups(True):
            if not g.name().startswith("RidgePoints: "):
                continue
            for node in g.findLayers():
                layer = node.layer()
                if isinstance(layer, QgsPointCloudLayer) and style in layer.styleManager().styles():
                    layer.styleManager().setCurrentStyle(style)
                    layer.triggerRepaint()
                    n += 1
        words = "in the camera's colours" if style == "Colour" else style.lower()
        self.say(
            f"{n} cloud{'s' if n != 1 else ''} shown {words}." if n else f"No loaded cloud can be shown {words}.",
            not n,
        )

    # ------------------------------------------------------------------ one tree's points

    def _result_layers(self):
        root = QgsProject.instance().layerTreeRoot()
        for g in root.findGroups(True):
            if g.name().startswith("RidgePoints: "):
                for node in g.findLayers():
                    if node.layer() is not None:
                        yield node.layer()
