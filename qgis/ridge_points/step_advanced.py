"""Advanced: what is needed and installing it, clearing working files, diagnostics, the field guide, updating.

A part of the panel (dock.RidgePointsDock), which holds its inputs, its values and the runs in hand.
"""

from __future__ import annotations

import os
from pathlib import Path

from qgis.core import (
    Qgis,
    QgsApplication,
)
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from . import panel_qt
from .points_core import __version__, brush, engine, needs, roofer
from .points_core import panel as P
from .points_core.layout import WORKING
from .tasks import InstallTask


class AdvancedStep:
    """Advanced: what is needed and installing it, clearing working files, diagnostics, the field guide, updating."""

    # ------------------------------------------------------------------ What's needed

    def _needs_section(self):
        """The notice at the top: anything missing, each with a button that installs it or what to do
        (Fen 2026-12-10)."""
        box = self.boxes["needs"]
        lay = box.layout()
        self.needs_host = QWidget()
        QVBoxLayout(self.needs_host).setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.needs_host)
        self.install_progress = QProgressBar()
        self.install_progress.setRange(0, 100)
        self.install_progress.setVisible(False)
        lay.addWidget(self.install_progress)
        self.install_step = panel_qt.OneLine("")
        lay.addWidget(self.install_step)
        self._fill_needs()

    def _fill_needs(self):
        host = self.needs_host.layout()
        while host.count():
            item = host.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()  # (it goes a moment later: until then it was drawn under the new rows)
                w.deleteLater()
        prefix = QgsApplication.prefixPath()
        all_ = needs.all_needs(
            prefix if isinstance(prefix, str) else "", self.inputs.get("brush") or "", bool(self.values.get("splat"))
        )
        gone = [n for n in all_ if not n.ok and not n.extra]
        self.missing = gone
        host.addWidget(panel_qt.OneLine(needs.headline(all_), "\n".join(n.line for n in all_)))
        for n in [n for n in all_ if not n.ok]:  # (with what only an add-on uses, which isn't counted as missing)
            row = QWidget()
            r = QHBoxLayout(row)
            r.setContentsMargins(0, 0, 0, 0)
            r.addWidget(panel_qt.OneLine(n.line, n.line + ("\n" + n.how if n.how else "")), 1)
            if n.action:
                r.addWidget(panel_qt.small_button(n.button, lambda _=False, a=n.action: self._act(a), n.line))
            else:
                r.addWidget(
                    panel_qt.small_button(
                        "How…",
                        lambda _=False, n=n: QMessageBox.information(self, f"Ridge Points: {n.title}", n.how),
                        n.how,
                    )
                )
            host.addWidget(row)
        self.boxes["needs"].setCollapsed(not gone)
        self.titles["needs"] = "Dependencies" + (f" ({len(gone)} missing)" if gone else "")
        self.titles["advanced"] = "Advanced" + (f" ({len(gone)} missing)" if gone else "")
        if any(n.essential for n in gone):  # nothing runs without it: Advanced opens by itself (Fen 261213)
            self._open("needs")
        self._refresh_status()

    HOME_KEY = "ridge_points/install_folder"

    def _ask_install(self, what: str, where) -> bool:
        """Ask before installing, saying where it goes, with a button to choose another folder
        (Fen 261212). The folder chosen is remembered on this computer and used for everything
        Ridge Points installs. where() gives the folder as it now stands."""
        from qgis.core import QgsSettings

        from .points_core import home

        while True:
            box = QMessageBox(self)
            box.setWindowTitle("Ridge Points")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText(f"{what}\n\nIt goes into:\n{where()}")
            yes = box.addButton("Install", QMessageBox.ButtonRole.AcceptRole)
            other = box.addButton("Choose another folder…", QMessageBox.ButtonRole.ActionRole)
            box.addButton("No", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is yes:
                return True
            if box.clickedButton() is not other:
                return False
            folder = QFileDialog.getExistingDirectory(
                self, "Folder for what Ridge Points installs (a ridge-points folder is made in it)"
            )
            if folder:
                folder = folder if Path(folder).name == home.DEFAULT else str(Path(folder) / home.DEFAULT)
                home.choose(folder)
                QgsSettings().setValue(self.HOME_KEY, folder)

    def install_engine(self):
        if self.install_task is not None:
            return
        name, url = engine.release()
        if name is None:
            self.say(f"The scan engine can't be installed here: {url}", True)
            return
        if not self._ask_install(
            "Install the scan engine? It builds scans from Raven recordings.\n\n"
            "It downloads its own Python and libraries (about 1 to 2 GB) and takes a few minutes. "
            "Nothing else on this computer is changed, and deleting the folder removes it.",
            engine.home,
        ):
            return
        self.install_task = InstallTask()
        self.install_task.taskCompleted.connect(lambda: self._installed(True))
        self.install_task.taskTerminated.connect(lambda: self._installed(False))
        self.install_progress.setVisible(True)
        self.install_progress.setValue(0)
        QgsApplication.taskManager().addTask(self.install_task)
        self.timer.start()
        self.say("Installing the scan engine… (QGIS stays usable)")

    def _installed(self, ok):
        task, self.install_task = self.install_task, None
        if self.task is None:
            self.timer.stop()
        self.install_progress.setVisible(False)
        self.install_log = "\n".join(task.log)
        if ok:
            notes = engine.install_notes()
            self.install_step.setText("The scan engine is installed.", "\n".join(notes))
            self.say("The scan engine is installed." + (" " + " ".join(notes) if notes else ""))
        else:
            self.install_step.setText(task.error or "The install was stopped.", self.install_log)
            self.say(task.error or "The install was stopped.", True)
        self._fill_needs()
        self._refresh_status()

    def install_brush(self):
        """Brush, from its official releases, checked against the published fingerprint (Fen 261219)."""
        name, url = brush.release()
        if name is None:
            self.say(url, True)
            return
        size = brush.SIZES_MB[name]
        if not self._ask_install(
            f"Download Brush ({brush.VERSION}, the Gaussian splat trainer, about {size} MB) from\n{url}?", brush.home
        ):
            return
        self.say("Downloading Brush…")
        QApplication.processEvents()
        try:
            exe = brush.install(lambda f, t: (self.progress.setValue(int(100 * f)), QApplication.processEvents()))
        except RuntimeError as e:
            self.say(str(e), True)
            return
        self.progress.setValue(0)
        self.say(f"Brush is installed ({exe}).")
        self._fill_needs()

    def install_roofer(self):
        name, url = roofer.release()
        if name is None:
            self.say(url, True)
            return
        if roofer.find():
            self.say(roofer.status()[1])
            return
        if not self._ask_install(
            f"Download roofer ({roofer.VERSION}, TU Delft's roof finder, about 20 MB) from\n{url}?", roofer.home
        ):
            return
        self.say("Downloading roofer…")
        QApplication.processEvents()
        try:
            exe = roofer.install(lambda f, t: (self.progress.setValue(int(100 * f)), QApplication.processEvents()))
        except RuntimeError as e:
            self.say(str(e), True)
            return
        self.progress.setValue(0)
        self.say(f"roofer is installed ({exe}).")
        self._form("buildings")
        self._fill_needs()

    def clear_working(self):
        """Remove the working folders of this project, once the person agrees (Fen 261212)."""
        from .points_core import tidy

        if self.building or self.task is not None:
            self.say("A run is going: stop it, or wait for it, before clearing its working files.", True)
            return
        found = []  # (folder, what to keep in it)
        work = self._scan_work()
        if work and os.path.isdir(work):
            if Path(work).name == engine.WORKING:
                found.append((work, ("site.json", "site.log")))
            else:
                self.say(
                    f"{Path(work).name} was built by 0.8.0, which kept its working files among the results, so "
                    "they can't be told apart safely. Run New makes a tidy folder.",
                    True,
                )
        res = os.path.join(self.inputs.get("out") or "", WORKING)
        if self.inputs.get("out") and os.path.isdir(res):
            found.append((res, ()))
        sizes = [(f, keep, tidy.size(f)) for f, keep in found]
        if not sum(n for _f, _k, n in sizes):
            self.say("There are no working files to clear.")
            return
        listed = "\n".join(f"{f}  ({tidy.words(n)})" for f, _k, n in sizes)
        ask = (
            f"Clear the working files?\n\n{listed}\n\nThe finished files stay where they are. What goes is "
            "what was made on the way, which lets a run carry on where it stopped and skip finished steps. "
            "After this, Run New builds everything again from the recordings."
        )
        if QMessageBox.question(self, "Ridge Points", ask) != QMessageBox.StandardButton.Yes:
            return
        freed, failed = 0, []
        for f, keep, _n in sizes:
            n, bad = tidy.clear(f, keep)
            freed += n
            failed += bad
        self._refresh_buttons()
        if failed:
            self.say(f"Cleared {tidy.words(freed)}, but these couldn't be removed: {'; '.join(failed)}.", True)
        else:
            self.say(f"Cleared {tidy.words(freed)} of working files. The finished files are untouched.")

    # ------------------------------------------------------------------ footer

    def _diagnostics(self, deep: bool) -> str:
        from .points_core.pdaltools import PdalTools

        versions = {
            "RidgePoints": __version__,
            "QGIS": Qgis.version(),
            "PDAL": PdalTools(app_prefix=QgsApplication.prefixPath()).describe(),
            "roofer": roofer.status()[1],
            "Scan engine": engine.status(deep=deep)[1],
            "Running now": self._run_state(),  # (Fen 261215: "do the diagnostics say if it's still running?")
            "Status line": self.status.text() if hasattr(self, "status") else "",
        }
        return P.shorten_paths(P.diagnostics(self.values, self.inputs, self.last_report, versions))

    def _show_diagnostics(self):
        if hasattr(self, "report_box"):
            try:
                self.report_box.setPlainText(self._diagnostics(False))
            except Exception:  # noqa: BLE001 (the box only shows; the run's report is still there)
                self.report_box.setPlainText(self.last_report)

    def _run_state(self) -> str:
        """In words: what is running right now (the scan engine, the run in QGIS, an adjustment) or nothing."""
        said = []
        work = self._scan_work()
        if work and os.path.isdir(work):
            pr = engine.site_progress(work)
            if pr.get("state") in ("running", "paused", "stopped"):
                said.append(
                    f"the scan engine is {pr['state']} ({100 * pr.get('fraction', 0):.0f}%: {pr.get('text', '')})"
                )
        if self.task is not None:
            said.append(
                f"the run is going ({self.task.progress():.0f}%: {self.task.text}; started {self.task_started})"
            )
        if getattr(self, "adjust_task", None) is not None:
            said.append("the merged ground scan is being adjusted")
        return "; ".join(said) or "nothing (no run is going in this QGIS)"

    def copy_diagnostics(self):
        text = self._diagnostics(True)
        self.report_box.setPlainText(text)
        QApplication.clipboard().setText(text)
        self.rolling.block("Copy diagnostics", text)
        if self.rolling.failed:
            self.say(
                f"Diagnostics copied, but their file in the project folder can't be written ({self.rolling.failed}).",
                True,
            )
        else:
            self.say("Diagnostics copied: paste them into your message.")

    def open_diagnostics(self):
        """The diagnostics folder of this project, in the computer's file browser."""
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices

        path = self.rolling.path
        if path is None:
            self.say("Choose the project folder first (Inputs): the diagnostics are kept in it.", True)
            return
        self.rolling.block("Diagnostics opened", self._diagnostics(False))
        if self.rolling.failed or not path.parent.is_dir():
            why = self.rolling.failed or "the project folder isn't there"
            self.say(f"The diagnostics file can't be written ({why}). Copy diagnostics still works.", True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def open_field_guide(self):
        """docs/SCANNING-TECHNIQUE.md as a PDF, opened in the computer's PDF viewer (Fen 261216: open it, don't
        save it): written to a temporary folder, not the project's."""
        import tempfile

        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices

        from .guide import write_pdf

        try:
            pdf = write_pdf(os.path.join(tempfile.gettempdir(), f"Ridge Points field guide {__version__}.pdf"))
        except (OSError, ValueError) as e:
            self.say(f"The field guide couldn't be made: {e}", True)
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(pdf)):
            self.say(f"No PDF viewer opened it; the field guide is at {pdf}", True)

    def update_plugin(self):
        if self.building or self.task is not None or getattr(self, "adjust_task", None) is not None:
            self.say("A run is going: stop it, or wait for it, before updating Ridge Points.", True)
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose the new ridge_points zip", "", "Zip files (*.zip)")
        if path:
            QTimer.singleShot(0, lambda: install_plugin_zip(path))


def install_plugin_zip(path):
    """Install a RidgePoints zip over the running plugin with QGIS's own installer (as Ridge does)."""
    try:
        import pyplugin_installer

        pyplugin_installer.instance().installFromZipFile(path)
    except Exception as e:
        import shutil
        import zipfile

        target = os.path.join(QgsApplication.qgisSettingsDirPath(), "python", "plugins")
        try:
            shutil.rmtree(os.path.join(target, "ridge_points"), ignore_errors=True)
            zipfile.ZipFile(path).extractall(target)
            QMessageBox.information(None, "RidgePoints", "RidgePoints was updated. Please restart QGIS to finish.")
        except Exception as e2:
            QMessageBox.critical(None, "RidgePoints", f"Could not install {path}: {e} / {e2}")
