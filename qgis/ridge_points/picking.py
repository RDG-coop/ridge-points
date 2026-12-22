"""Picking transform points on the map (Fen 261220: "can the plugin walk through the first and second source and then
the first and second destination"). A small window says which point to click next: S1, S2 … on the scan as it is, then
D1, D2 … at the same spots on the map. The clouds they are picked on are in the map while it is open. The
points are saved as a GeoPackage (points_core.ties).
"""

from __future__ import annotations

import os

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointCloudLayer,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
)
from qgis.gui import QgsMapToolEmitPoint, QgsVertexMarker
from qgis.PyQt.QtCore import QRect, Qt
from qgis.PyQt.QtGui import QColor, QPainter, QPen
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout

from . import panel_qt
from .look import _small_circles
from .parts import layer_file
from .points_core import ties

GROUP = "Picking transform points (temporary)"
SOURCE, DEST = QColor(0, 110, 200), QColor(214, 40, 120)
VIEW = 150  # the size of the small picture kept of each S spot


def open_cloud(path: str, name: str, no_crs: bool = False):
    """A point cloud layer (not yet in the project), or None. no_crs: in the scan's own local feet."""
    layer = QgsPointCloudLayer(path, name, "copc" if path.lower().endswith(".copc.laz") else "pdal")
    if not layer.isValid():
        return None
    if no_crs:
        layer.setCrs(QgsCoordinateReferenceSystem())
    if layer.renderer() is not None:
        _small_circles(layer.renderer())
    return layer


class Picking(QDialog):
    """The walk through one scan's points. source: the cloud the S points are picked on; local: it is in the scan's
    own local feet (no place on the map). onto: the clouds the D points are picked on. done(path): called with the
    saved file; closed(): however it ends."""

    def __init__(
        self,
        dock,
        scan: str,
        source: str,
        local: bool,
        onto: list,
        epsg: int,
        save_as,
        done,
        closed=None,
        around=None,
    ):
        super().__init__(dock)
        self.setWindowTitle(f"Transform points for {scan}")
        flags = getattr(Qt, "WindowType", Qt)
        self.setWindowFlags(self.windowFlags() | flags.Tool | flags.WindowStaysOnTopHint)
        self.scan, self.source, self.local, self.epsg = scan, source, local, int(epsg)
        self.save_as, self.done_with, self.closed = save_as, done, closed
        self.picks, self.marks, self.views = ties.Picks(), [], []
        self.canvas = dock.iface.mapCanvas()
        self.was_tool, self.was_extent, self.was_shown = self.canvas.mapTool(), self.canvas.extent(), []
        self.around = around  # where the D points are looked for first (the site's boundary, in the map's CRS)
        self.mine = []  # the layers put in the map for this, taken out again at the end
        self._draw()
        self.scan_layer = self._in_map(source, f"{scan}: pick S points here", local)
        self.map_layers = [x for x in (self._in_map(p, os.path.basename(p)) for p in onto) if x is not None]
        self.tool = QgsMapToolEmitPoint(self.canvas)
        self.tool.canvasClicked.connect(self._clicked)
        self.canvas.setMapTool(self.tool)
        self.zoomed = None
        self._follow()

    # ------------------------------------------------------------------ the window

    def _draw(self):
        lay = QVBoxLayout(self)
        self.line = QLabel()
        self.line.setWordWrap(True)
        self.line.setTextFormat(Qt.TextFormat.RichText)
        self.line.setMinimumWidth(340)
        lay.addWidget(self.line)
        self.pictures = QHBoxLayout()
        lay.addLayout(self.pictures)
        row = QHBoxLayout()
        row.addWidget(QLabel("Pairs"))
        self.count = QSpinBox()
        self.count.setRange(2, 9)
        self.count.setValue(self.picks.pairs)
        self.count.setToolTip(
            "How many spots to pick on both. Two place and turn a scan; a third shows whether they agree. Choose "
            "spots far apart"
        )
        self.count.valueChanged.connect(self._pairs)
        row.addWidget(self.count)
        self.undo_button = panel_qt.small_button("Undo", self.undo, "Take the last point back")
        row.addWidget(self.undo_button)
        self.zoom_button = panel_qt.small_button(
            "Zoom there", self.zoom, "Show the cloud the next point is picked on, whole"
        )
        row.addWidget(self.zoom_button)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.save_button = panel_qt.small_button(
            "Use these points", self.save, "Save them as a GeoPackage in the project, and use them for this scan"
        )
        row.addWidget(self.save_button)
        row.addWidget(panel_qt.small_button("Cancel", self.close, "Close without saving; nothing is changed"))
        lay.addLayout(row)

    def _follow(self):
        """The window as the next point needs it, and the map on the cloud it is picked on."""
        nxt = self.picks.next
        if nxt.startswith("S"):
            said = (
                f"<b>Click {nxt} on the scan</b>: a spot you can find again on the map, such as a building's corner. "
                "Zoom in first with the mouse wheel. "
            ) + ("Choose it far from the others." if nxt != "S1" else "")
        elif nxt:
            said = f"<b>Click {nxt} on the map</b>: the same spot as S{nxt[1:]} (its picture is below)."
        else:
            said = "<b>All picked.</b> Use these points, or Undo to pick one again."
        self.line.setText(said + self._agree())
        self.save_button.setEnabled(not nxt)
        self.undo_button.setEnabled(bool(self.picks.s))
        for i, box in enumerate(self.views):
            box.setStyleSheet(
                f"border: 3px solid {DEST.name()};" if nxt == f"D{i + 1}" else "border: 3px solid transparent;"
            )
        where = "scan" if self.picks.on_scan else "map"
        if nxt and where != self.zoomed and (self.local or where == "scan"):  # (else the scan is on the map already)
            self.zoom()

    def _agree(self) -> str:
        """The pairs picked so far, checked: two spots are as far apart on the scan as on the map."""
        bad = []
        factor = self._feet_to_map()
        for i, j, a, b in self.picks.apart():
            a *= factor
            if abs(a - b) > max(1.0 * factor, 0.02 * b):
                bad.append(
                    f"S{i} and S{j} are {a:,.1f} apart on the scan, D{i} and D{j} {b:,.1f} on the map: check that "
                    "they are the same spots."
                )
        return f"<br><span style='color:#c0392b'>⚠ {' '.join(bad)}</span>" if bad else ""

    def _feet_to_map(self) -> float:
        """The scan's own feet in the map's unit (1 unless the project is in metres)."""
        if not self.local:
            return 1.0
        crs = QgsCoordinateReferenceSystem.fromEpsgId(self.epsg)
        from qgis.core import Qgis, QgsUnitTypes

        return QgsUnitTypes.fromUnitToUnitFactor(Qgis.DistanceUnit.Feet, crs.mapUnits())

    # ------------------------------------------------------------------ the map

    def _in_map(self, path: str, name: str, no_crs: bool = False):
        """The cloud shown in the map: its own layer made visible, or a temporary one."""
        proj, root = QgsProject.instance(), QgsProject.instance().layerTreeRoot()
        here = os.path.normcase(os.path.realpath(path))
        for layer in proj.mapLayers().values():
            f = layer_file(layer)
            if f and os.path.normcase(os.path.realpath(f)) == here and layer.crs().isValid() != no_crs:
                node = root.findLayer(layer.id())
                while node is not None and node.parent() is not None:  # (its groups too)
                    self.was_shown.append((node, node.itemVisibilityChecked()))
                    node.setItemVisibilityChecked(True)
                    node = node.parent()
                return layer
        layer = open_cloud(path, name, no_crs)
        if layer is None:
            return None
        proj.addMapLayer(layer, False)
        group = root.findGroup(GROUP) or root.insertGroup(0, GROUP)
        group.addLayer(layer)
        self.mine.append(layer.id())
        return layer

    def zoom(self):
        """The whole of the cloud the next point is picked on."""
        self.zoomed = "scan" if self.picks.on_scan else "map"
        layers = [self.scan_layer] if self.picks.on_scan else (self.map_layers[:1] or [])
        box = None if self.picks.on_scan or self.around is None else QgsRectangle(self.around)
        for layer in layers if box is None else ():
            if layer is None:
                continue
            e = layer.extent()
            if layer.crs().isValid():
                e = self.canvas.mapSettings().layerExtentToOutputExtent(layer, e)
            box = e
        if box is not None and not box.isEmpty():
            box.scale(1.1)
            self.canvas.setExtent(box)
            self.canvas.refresh()

    def _to_file(self, point) -> tuple:
        """A clicked spot in the coordinates the file keeps."""
        if self.picks.on_scan and self.local:
            return point.x(), point.y()
        crs = self.canvas.mapSettings().destinationCrs()
        to = QgsCoordinateReferenceSystem.fromEpsgId(self.epsg)
        if crs.isValid() and crs != to:
            point = QgsCoordinateTransform(crs, to, QgsProject.instance()).transform(QgsPointXY(point))
        return point.x(), point.y()

    def _clicked(self, point, button=None):
        if button is not None and button != Qt.MouseButton.LeftButton:
            return
        name = self.picks.next
        if not name:
            return
        if name[0] == "S":
            self._keep_view(name, point)
        self.picks.add(*self._to_file(point))
        mark = QgsVertexMarker(self.canvas)
        mark.setCenter(QgsPointXY(point))
        mark.setIconType(getattr(QgsVertexMarker, "IconType", QgsVertexMarker).ICON_CROSS)
        mark.setColor(SOURCE if name[0] == "S" else DEST)
        mark.setIconSize(18)
        mark.setPenWidth(3)
        self.marks.append(mark)
        self._follow()

    def _keep_view(self, name, point):
        """A small picture of the scan round the spot, to find it again on the map."""
        at = self.canvas.getCoordinateTransform().transform(QgsPointXY(point))
        half = VIEW // 2
        shot = self.canvas.grab(QRect(int(at.x()) - half, int(at.y()) - half, VIEW, VIEW))
        pen = QPainter(shot)  # (where exactly it was clicked)
        pen.setPen(QPen(SOURCE, 2))
        pen.drawLine(half - 12, half, half - 4, half)
        pen.drawLine(half + 4, half, half + 12, half)
        pen.drawLine(half, half - 12, half, half - 4)
        pen.drawLine(half, half + 4, half, half + 12)
        pen.end()
        box = QLabel()
        box.setPixmap(shot)
        box.setToolTip(f"{name}, as you picked it on the scan (in the middle)")
        self.views.append(box)
        self.pictures.addWidget(box)

    def _pairs(self, n):
        self.picks.set_pairs(n)
        if self.picks.pairs != n:
            self.count.setValue(self.picks.pairs)
        self._match_marks()
        self._follow()

    def undo(self):
        self.picks.undo()
        self._match_marks()
        self._follow()

    def _match_marks(self):
        while len(self.marks) > len(self.picks.s) + len(self.picks.d):
            self.canvas.scene().removeItem(self.marks.pop())
        while len(self.views) > len(self.picks.s):
            box = self.views.pop()
            self.pictures.removeWidget(box)
            box.deleteLater()

    # ------------------------------------------------------------------ the end

    def save(self):
        if self.picks.next:
            return
        try:
            path = ties.write(self.save_as, self.picks.s, self.picks.d, self.epsg, self.scan, self.source)
        except (OSError, ValueError, RuntimeError) as e:
            self.line.setText(f"<b>The points couldn't be saved</b> ({e}). They are still here.")
            return
        self.close()
        self.done_with(str(path))

    def closeEvent(self, event):  # noqa: N802 (Qt's name)
        self.take_down()
        super().closeEvent(event)

    def reject(self):  # (Escape)
        self.close()

    def take_down(self):
        """The map as it was: its tool, what it showed, and without what was put in it for this."""
        if self.tool is None:
            return
        self.canvas.unsetMapTool(self.tool)
        self.tool = None
        if self.was_tool is not None:
            self.canvas.setMapTool(self.was_tool)
        for mark in self.marks:
            self.canvas.scene().removeItem(mark)
        self.marks = []
        proj, root = QgsProject.instance(), QgsProject.instance().layerTreeRoot()
        for node, on in self.was_shown:
            try:
                node.setItemVisibilityChecked(on)
            except RuntimeError:  # its layer was taken out meanwhile
                pass
        proj.removeMapLayers([i for i in self.mine if proj.mapLayer(i) is not None])
        group = root.findGroup(GROUP)
        if group is not None and not group.children():
            root.removeChildNode(group)
        self.canvas.setExtent(self.was_extent)
        self.canvas.refresh()
        if self.closed is not None:
            self.closed()
