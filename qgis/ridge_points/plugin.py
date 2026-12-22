"""The plugin: a toolbar button and a menu item that show the RidgePoints panel (panel only: Fen
2026-12-06; the Processing tools of 0.6 and before are gone)."""

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon

try:  # Qt 6 (QGIS 4)
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt 5 (QGIS 3)
    from qgis.PyQt.QtWidgets import QAction


class RidgePointsPlugin:
    """Adds the panel and the button that shows it."""

    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None

    def initGui(self):  # noqa: N802 (QGIS's name)
        """The button (in the Plugins toolbar and menu) and the panel, docked on the right."""
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icons", "ridgepoints.svg"))
        self.action = QAction(icon, "RidgePoints", self.iface.mainWindow())
        self.action.setToolTip("RidgePoints: find trees and buildings in lidar")
        self.action.setCheckable(True)
        self.action.triggered.connect(self.toggle)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("RidgePoints", self.action)

    def toggle(self, on=None):
        """Show or hide the panel (made the first time)."""
        if self.dock is None:
            from .dock import RidgePointsDock

            self.dock = RidgePointsDock(self.iface)
            area = getattr(Qt, "DockWidgetArea", Qt).RightDockWidgetArea
            self.iface.addDockWidget(area, self.dock)
            self.dock.visibilityChanged.connect(lambda v: self.action.setChecked(v))
        self.dock.setVisible(bool(on) if on is not None else not self.dock.isVisible())

    def unload(self):
        """Remove the panel and the button."""
        if self.dock is not None:
            if self.dock.task is not None:
                self.dock.task.cancel()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        if self.action is not None:
            self.iface.removePluginMenu("RidgePoints", self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None
