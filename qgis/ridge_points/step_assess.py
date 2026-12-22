"""Assess: looking at the inputs before anything runs.

A part of the panel (dock.RidgePointsDock), which holds its inputs, its values and the runs in hand.
"""

from __future__ import annotations

from pathlib import Path

from qgis.core import (
    QgsApplication,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QLabel,
    QSizePolicy,
)

from . import panel_qt
from .parts import (
    StatusLine,
    layer_crs,
)
from .points_core import assess, engine
from .tasks import WalkTask


class AssessStep:
    """Assess: looking at the inputs before anything runs."""

    def _assess_section(self):
        """Step 3, Assess Inputs: what is needed at the top, the button, then each ground scan and each airborne scan
        under its own name (Fen 261219). It looks at the inputs and runs nothing."""
        lay = self.boxes["assess"].layout()
        self.assess_line = StatusLine()  # at the very top: what is needed, with a caution sign (Fen 261219)
        self.assess_line.setText("Not assessed yet.")
        lay.addWidget(self.assess_line)
        lay.addWidget(
            panel_qt.small_button(
                "Assess",
                self.assess,
                "Look at the inputs without running anything: whether each scan has GPS and how good, how each "
                "can be placed, how each recording was walked, and anything needed from you (such as transform "
                "points) before you run",
            )
        )
        self.assess_box = QLabel("What each scan has, and how it will be placed, shows here.")
        self.assess_box.setWordWrap(True)
        self.assess_box.setTextFormat(Qt.TextFormat.RichText)
        self.assess_box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.assess_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.assess_box)

    def assess(self):
        """Look at the inputs: at once from their headers, then how each recording was walked as that is read."""
        work = self._scan_work()
        built = {r: str(Path(work) / assess.scan_name(r)) if work else "" for r in self.inputs["recordings"]}
        ready = bool(engine.python())
        todo = [(r, w) for r, w in built.items() if ready and not self.walked.get(r, {}).get("checks")]
        if todo and self.walk_task is None:
            for r, _w in todo:
                self.walked[r] = {"busy": True}
            self.walk_task = WalkTask(todo)
            self.walk_task.taskCompleted.connect(self._walked)
            self.walk_task.taskTerminated.connect(self._walked)
            QgsApplication.taskManager().addTask(self.walk_task)
        return self._show_assessment()

    def _walked(self):
        """How the recordings were walked has been read: shown with the rest, unless the inputs changed meanwhile."""
        task, self.walk_task = self.walk_task, None
        for r, _w in task.todo:
            self.walked[r] = task.found.get(r) or {"error": "reading it was stopped"}
        if self.assessed:
            self._show_assessment()

    def _show_assessment(self):
        epsg = None
        try:
            epsg = self._scan_epsg()
        except ValueError:
            pass  # no usable project system yet: the scans are still described
        res = assess.summary(
            self.inputs["recordings"],
            self.inputs["states"],
            self.inputs["ground"],
            epsg,
            self.inputs.get("ties"),
            assigned=layer_crs(list(self.inputs["states"]) + list(self.inputs["ground"])),
            walked=self.walked,
        )
        self.assess_box.setText(assess.as_html(res))
        self.assess_line.setText(res["headline"], "\n".join(res["ask"]) or None, bool(res["ask"]))
        self.assessed = res
        self._refresh_status()
        return res
