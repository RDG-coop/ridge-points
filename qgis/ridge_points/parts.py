"""The panel's own form parts, and reading QGIS's layers."""

from __future__ import annotations

import os
from pathlib import Path

from qgis.core import (
    Qgis,
    QgsPointCloudLayer,
    QgsProject,
    QgsVectorLayer,
)
from qgis.gui import (
    QgsCollapsibleGroupBox,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .points_core import __version__
from .points_core import panel as P

KEY = "RidgePoints"
LAS_FILTER = "Point clouds (*.laz *.las *.copc.laz)"
POINT_FILTER = "Point layers (*.shp *.gpkg *.geojson);;All files (*)"


def layer_file(layer) -> str | None:
    """The local LAS/LAZ/COPC file behind a point cloud layer, or None."""
    if not isinstance(layer, QgsPointCloudLayer):
        return None
    src = layer.source()
    for prefix in ("pdal:", "copc:"):
        if src.lower().startswith(prefix):
            src = src[len(prefix) :]
    src = src.split("|")[0]
    return src if os.path.isfile(src) and src.lower().endswith((".las", ".laz")) else None


def scan_rows(inputs, left=()) -> list:
    """[(path, its line in Ground Scan(s))]: recordings first (to be built), then point cloud files, each with its
    transform points named (Fen's Mac, 261218: selecting a scan didn't show which it had)."""
    ties = inputs.get("ties") or {}
    rows = []
    frames = inputs.get("tie_frames") or {}
    for p in inputs.get("recordings") or []:
        extra = f"; transform points: {Path(ties[p]).name}" if ties.get(p) else ""
        if extra and frames.get(p):
            extra += f", picked on {P.S_FRAMES[frames[p]]}"
        out = f"{P.CAUTION} NOT in the results: " if P.key_of(p) in {P.key_of(n) for n, _why in left} else ""
        rows.append((p, f"{out}{Path(p).name}  (recording: built first{extra})"))
    for p in inputs.get("ground") or []:
        rows.append((p, Path(p).name + (f"  (transform points: {Path(ties[p]).name})" if ties.get(p) else "")))
    return rows


def layer_crs(paths) -> dict:
    """{path: the coordinate system set on its layer in QGIS} for the files among paths that declare none of their
    own and are loaded as a point cloud layer with a valid one (Fen's Mac, 261218: QGIS keeps a layer's CRS in the
    project, not in the file, so the run said the file had none). An EPSG code where there is one, else WKT."""
    from .points_core.lasheader import read_header

    bare = []
    for p in paths:
        try:
            if p and os.path.isfile(p) and not read_header(p).wkt:
                bare.append(p)
        except (OSError, ValueError):
            pass
    if not bare:
        return {}
    loaded = {}
    for lyr in QgsProject.instance().mapLayers().values():
        f = layer_file(lyr)
        if f and lyr.crs().isValid():
            loaded.setdefault(os.path.normcase(os.path.realpath(f)), lyr.crs())
    out = {}
    for p in bare:
        crs = loaded.get(os.path.normcase(os.path.realpath(p)))
        if crs is not None:
            auth = str(crs.authid())
            out[p] = auth if auth.upper().startswith("EPSG:") else crs.toWkt()
    return out


class Caret(QgsCollapsibleGroupBox):
    """A caret whose contents sit in one inner widget. When the caret is closed that widget is
    hidden, so nothing inside can show through, whatever is shown or hidden inside it meanwhile
    (seen on the Mac, 261212: the Run button and the status bar drawn over a closed General)."""

    def __init__(self, title):
        super().__init__(title)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.body = QWidget()
        outer.addWidget(self.body)
        self._inner = QVBoxLayout(self.body)
        self.collapsedStateChanged.connect(self._follow)

    def layout(self):  # what the panel fills: the inner widget's layout
        return self._inner

    def _follow(self, *_a):
        self.body.setVisible(not self.isCollapsed())


class StatusLine(QLabel):
    """The one status at the top of Step 4: Run (Fen 261213): what to do next, or what is happening; anything
    needing attention in red after a caution sign. Wraps, so nothing is cut off; detail on hover."""

    WARN = "#c0392b"

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(10)
        self._plain, self.warning = "", False

    def setText(self, text, detail=None, warn=False):  # noqa: N802 (Qt's name; OneLine's signature)
        import html

        self._plain, self.warning = str(text or ""), bool(warn)
        body = html.escape(self._plain)
        if warn:
            body = f'<span style="color:{self.WARN};">&#9888;&nbsp;{body}</span>'
        super().setText(body)
        if detail is not None:
            self.setToolTip("\n\n".join(t for t in (self._plain, detail) if t))
        else:
            self.setToolTip(self._plain)

    def text(self):
        return self._plain


class PointsPicker(QWidget):
    """A point layer, from a file or from a layer in the project (Fen 261213: "option to take from a layer
    too"): its name, and a button whose menu offers both. picked(path, layer_id) is called with the file to use
    (a layer is written to a file first, by export) or ("", "") when cleared."""

    def __init__(self, title, path, picked, export, tip=""):
        super().__init__()
        self.title, self.picked, self.export = title, picked, export
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.line = QLineEdit(Path(path).name if path else "")
        self.line.setReadOnly(True)
        self.line.setPlaceholderText("none")
        self.line.setToolTip(path or tip)
        row.addWidget(self.line, 1)
        self.button = point_menu_button("…", self._file, self._layer, self._clear, tip)
        row.addWidget(self.button)

    def _file(self):
        path, _ = QFileDialog.getOpenFileName(self, self.title, "", POINT_FILTER)
        if path:
            self._set(path, "")

    def _layer(self, layer):
        path = self.export(layer)
        if path:
            self._set(path, layer.id())

    def _clear(self):
        self._set("", "")

    def _set(self, path, layer_id):
        self.line.setText(Path(path).name if path else "")
        self.line.setToolTip(path)
        self.picked(path, layer_id)


def point_layers() -> list:
    """The project's point vector layers, by name."""
    out = []
    for layer in QgsProject.instance().mapLayers().values():
        if isinstance(layer, QgsVectorLayer) and layer.geometryType() == Qgis.GeometryType.Point:
            out.append(layer)
    return sorted(out, key=lambda lyr: lyr.name().lower())


def point_menu_button(text, from_file, from_layer, clear=None, tip="", pick=None):
    """A button with a menu: pick on the map…, from a file…, from a layer (the project's point layers), and clear."""
    from qgis.PyQt.QtWidgets import QMenu, QToolButton

    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QMenu(b)

    def fill():
        menu.clear()
        if pick is not None:
            menu.addAction("Pick on the map…", pick)
        menu.addAction("From a file…", from_file)
        sub = menu.addMenu("From a layer")
        layers = point_layers()
        for layer in layers:
            sub.addAction(layer.name(), lambda lyr=layer: from_layer(lyr))
        if not layers:
            sub.addAction("(no point layers in the project)").setEnabled(False)
        if clear is not None:
            menu.addSeparator()
            menu.addAction("Clear", clear)

    menu.aboutToShow.connect(fill)
    b.setMenu(menu)
    return b


def menu_button(text, items, tip=""):
    """One button that opens a menu of choices right over it (Fen 261213: one Add button, its options in a
    pop-up). items: [(label, slot, tip)]."""
    from qgis.PyQt.QtWidgets import QMenu, QToolButton

    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    menu = QMenu(b)
    for label, slot, hint in items:
        a = menu.addAction(label, slot)
        a.setToolTip(hint)
    menu.setToolTipsVisible(True)
    b.setMenu(menu)
    return b


METADATA = os.path.join(os.path.dirname(__file__), "metadata.txt")


def newer_on_disk() -> str:
    """The version of the plugin's files when it isn't the one QGIS has loaded ("" when they match). QGIS reads some
    of a plugin's files only when they are first needed, so after an update it would run part of each."""
    try:
        with open(METADATA, encoding="utf-8") as f:
            on_disk = next((ln.split("=", 1)[1].strip() for ln in f if ln.startswith("version=")), "")
    except OSError:
        return ""
    return on_disk if on_disk and on_disk != __version__ else ""


def restart_first() -> list:
    """What to say before anything runs, when QGIS has to be restarted first ([] when it needn't be)."""
    new = newer_on_disk()
    if not new:
        return []
    return [f"Ridge Points was updated to {new}, but QGIS still has {__version__} loaded: save, then restart QGIS."]
