"""The QGIS plugin's wiring, against stand-ins for QGIS and Qt (QGIS isn't installed in CI).

Checks that the built plugin imports, its panel is drawn from points_core.panel (every section, every
field), the panel's values become the run's settings, a run in the background task finishes and its
results are listed, and tree edits are recorded (or refused, in plain words).
"""

import importlib
import json
import shutil
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from fakepdal import FakeRunner
from sites import ground_scan, state_scan

ROOT = Path(__file__).resolve().parents[2]


class Dummy:
    """Anything Qt: every attribute and call gives another Dummy; subclassable."""

    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Dummy()

    def __call__(self, *a, **k):
        return Dummy()

    def __iter__(self):
        return iter(())

    def __bool__(self):
        return False

    def __int__(self):
        return 0

    def __sub__(self, other):
        return 0

    __add__ = __mul__ = __rsub__ = __radd__ = __sub__

    def __or__(self, other):  # Qt flags combined (alignment)
        return self

    def __lt__(self, other):
        return False

    __gt__ = __le__ = __ge__ = __lt__


class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Dummy()


class QtClass(Dummy, metaclass=_Meta):
    """A Qt class stand-in: its class attributes (enums) are Dummies too."""

    def setText(self, *a, **k):  # noqa: N802 (reached through super(), which skips __getattr__)
        return None

    def resizeEvent(self, *a, **k):  # noqa: N802
        return None

    def setWordWrap(self, *a, **k):  # noqa: N802
        return None


class Task(QtClass):
    """QgsTask: progress and cancelling, run synchronously by the tests."""

    def __init__(self, *a, **k):
        self._p, self._c = 0.0, False

    def setProgress(self, p):  # noqa: N802
        self._p = p

    def progress(self):
        return self._p

    def isCanceled(self):  # noqa: N802
        return self._c

    def cancel(self):
        self._c = True


class Signal:
    """A Qt signal stand-in that really calls what is connected to it."""

    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *a):
        for slot in list(self.slots):
            slot(*a)


class Project:
    store: dict = {}
    aboutToBeCleared = Signal()  # noqa: N815 (QGIS's name)
    cleared = Signal()
    readProject = Signal()  # noqa: N815 (QGIS's name)
    crsChanged = Signal()  # noqa: N815 (QGIS's name)

    @classmethod
    def instance(cls):
        return cls()

    def readEntry(self, scope, key, default=""):  # noqa: N802
        return Project.store.get((scope, key), default), (scope, key) in Project.store

    def writeEntry(self, scope, key, value):  # noqa: N802
        Project.store[(scope, key)] = value

    def removeEntry(self, scope, key):  # noqa: N802
        return Project.store.pop((scope, key), None) is not None

    def setDirty(self, _on=True):  # noqa: N802
        pass

    def layerTreeRoot(self):  # noqa: N802
        return type("Root", (), {"findGroups": lambda self, *_a: [], "findLayer": lambda self, _i: None})()

    def removeMapLayers(self, _ids):  # noqa: N802
        pass

    def mapLayers(self):  # noqa: N802
        return {}

    def mapLayer(self, _id):  # noqa: N802
        return None

    def crs(self):
        return Dummy()


def _stub_qgis(monkeypatch):
    mods = {}
    for name in (
        "qgis",
        "qgis.core",
        "qgis.gui",
        "qgis.PyQt",
        "qgis.PyQt.QtCore",
        "qgis.PyQt.QtWidgets",
        "qgis.PyQt.QtGui",
    ):
        mods[name] = types.ModuleType(name)
    core, gui = mods["qgis.core"], mods["qgis.gui"]
    for n in (
        "Qgis",
        "QgsApplication",
        "QgsPointCloudLayer",
        "QgsRasterLayer",
        "QgsVectorLayer",
        "QgsMessageLog",
        "QgsCoordinateReferenceSystem",
    ):
        setattr(core, n, type(n, (QtClass,), {}))
    core.QgsApplication.prefixPath = staticmethod(lambda: "")
    core.QgsTask = Task
    core.QgsProject = Project

    class Settings:  # QGIS's own settings store (kept on the computer, not in the project)
        store = {}

        def value(self, key, default=None):
            return self.store.get(key, default)

        def setValue(self, key, value):
            self.store[key] = value

    core.QgsSettings = Settings
    for n in (
        "QgsCollapsibleGroupBox",
        "QgsDockWidget",
        "QgsFileWidget",
        "QgsColorButton",
        "QgsMapLayerComboBox",
        "QgsProjectionSelectionWidget",
    ):
        setattr(gui, n, type(n, (QtClass,), {}))
    for mod in ("qgis.PyQt.QtCore", "qgis.PyQt.QtWidgets", "qgis.PyQt.QtGui"):
        m = mods[mod]

        def getter(name, _m=m):
            cls = type(name, (QtClass,), {})
            setattr(_m, name, cls)
            return cls

        m.__getattr__ = getter
    for name, m in mods.items():
        monkeypatch.setitem(sys.modules, name, m)


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    """The plugin as the build makes it (core copied in), imported against the stand-ins."""
    sys.path.insert(0, str(ROOT / "tools"))
    import build

    sys.path.pop(0)
    target = tmp_path / "plugins" / "ridge_points"
    shutil.copytree(
        ROOT / "qgis" / "ridge_points",
        target,
        ignore=shutil.ignore_patterns("__pycache__", "points_core", "points_engine", *build.NOT_OURS),
    )
    build.vendor_core(target)
    _stub_qgis(monkeypatch)
    monkeypatch.syspath_prepend(str(tmp_path / "plugins"))
    for name in list(sys.modules):
        if name.startswith("ridge_points"):
            monkeypatch.delitem(sys.modules, name)
    Project.store = {}
    return importlib.import_module("ridge_points")


def _part(name):
    """The plugin's module that holds a step (patched where it is used)."""
    return importlib.import_module(f"ridge_points.{name}")


def test_the_plugin_imports_and_draws_its_panel(plugin):
    dock_mod = importlib.import_module("ridge_points.dock")
    P = importlib.import_module("ridge_points.points_core.panel")
    assert plugin.classFactory(Dummy()) is not None
    dock = dock_mod.RidgePointsDock(None)
    assert set(dock.boxes) == {s.key for s in P.SECTIONS}
    for key in ("buildings", "trees", "run"):
        view = P.options(key, dock.values, "roofer line")
        assert view.fields and all(f.label or f.type == "note" for f, _v in view.fields)
    # values become settings in the run's units (feet and inches converted)
    st = P.site_settings({"min_dbh": 3.0, "walls": "scan", "roof_join": 2.0, "trust_state_ground": False})
    assert st.trace.min_dbh_in == 3.0 and st.roofs.walls == "scan"
    assert st.roofs.join_m == pytest.approx(2 * 0.3048006, abs=1e-6)
    assert st.ground.trust_state_ground is False


def test_the_inputs_and_settings_follow_the_qgis_project(plugin):
    """Fen 261212: "The inputs and settings should stay with the QGIS file. If a new file is opened
    up, the settings should revert to defaults. Ideally if a file where settings have already been
    stored is opened up, it would have those refreshed." 0.8.0 read them once, when the panel opened."""
    dock_mod = importlib.import_module("ridge_points.dock")
    P = importlib.import_module("ridge_points.points_core.panel")
    Project.store.clear()
    Project.cleared.slots.clear()
    Project.readProject.slots.clear()
    dock = dock_mod.RidgePointsDock(None)
    dock._set_project("project", "/Sites/Newbuild site")
    dock._set_project("code", "Newbuild")
    dock._set_value("min_dbh", 7.5)
    saved = dict(Project.store)
    assert dock.inputs["scan_out"].endswith("Lidar Ground Scan_Newbuild") and saved
    # a new, empty project: back to the defaults, nothing of the last project left
    Project.store.clear()
    Project.cleared.emit()
    assert dock.inputs["project"] == "" and dock.inputs["scan_out"] == "" and dock.inputs["recordings"] == []
    assert dock.values == dict(P.DEFAULTS)
    # the first project is opened again: what was saved in it is shown
    Project.store.update(saved)
    Project.readProject.emit()
    assert dock.inputs["project"] == "/Sites/Newbuild site" and dock.inputs["code"] == "Newbuild"
    assert dock.values["min_dbh"] == 7.5 and dock.inputs["scan_out"].endswith("Lidar Ground Scan_Newbuild")
    assert set(dock.boxes) == {s.key for s in P.SECTIONS}  # and the panel is drawn again
    Project.store.clear()


@pytest.mark.parametrize("warned", [True, False])
def test_closing_a_project_empties_the_panel(plugin, warned):
    """Fen, 261219: "when I close a QGIS file, Ridge Points still has the last files data shown". QGIS forgets what
    the project saved, then takes its layers away; the boundary's box noticed and saved the old inputs again, and only
    then does QGIS say the project is closed. (warned: older versions of QGIS don't say that they are about to.)"""
    dock_mod = importlib.import_module("ridge_points.dock")
    P = importlib.import_module("ridge_points.points_core.panel")
    Project.store.clear()
    for s in (Project.aboutToBeCleared, Project.cleared, Project.readProject):
        s.slots.clear()
    dock = dock_mod.RidgePointsDock(None)
    dock._set_project("project", "/Sites/Newbuild site")
    dock._set_project("code", "Newbuild")
    dock._set_input("boundary", "a_layer")
    dock.assessed, dock.walked = {"scans": []}, {"/Scans/A": {"checks": []}}
    saved = dict(Project.store)
    if warned:
        Project.aboutToBeCleared.emit()
    Project.store.clear()
    dock._set_input("boundary", "")  # (the box, as its layer goes)
    Project.cleared.emit()
    assert dock.inputs["project"] == dock.inputs["scan_out"] == "" and dock.values == dict(P.DEFAULTS)
    assert not dock.assessed and not dock.walked and dock.rolling.path is None
    assert not Project.store  # an empty project stays empty
    dock._set_value("min_dbh", 5.0)  # and the panel saves again from here on
    assert Project.store
    # opening another project: its own inputs are shown, not the closed one's
    Project.aboutToBeCleared.emit()
    Project.store.clear()
    Project.cleared.emit()
    Project.store.update(saved)
    Project.readProject.emit()
    assert dock.inputs["code"] == "Newbuild"
    Project.store.clear()


def test_start_fresh_forgets_what_the_project_saved(plugin, monkeypatch):
    """Fen 261216: "If I want to run again in the same project it still has the settings and warnings from the old
    file even if I deleted the Ridge Points folder ... an option to start fresh"."""
    dock_mod = importlib.import_module("ridge_points.dock")
    P = importlib.import_module("ridge_points.points_core.panel")
    Project.store.clear()
    dock = dock_mod.RidgePointsDock(None)
    dock._set_project("project", "/Sites/Farmhouse")
    dock._set_project("code", "Farmhouse")
    dock._set_value("min_dbh", 7.5)
    dock.inputs["recordings"] = ["/Scans/Farmhouse20261208230831"]
    dock.last_report = "Check: The scans' heights disagree ..."
    dock._save()
    assert Project.store
    yes = type("B", (), {"Yes": 1})
    monkeypatch.setattr(
        dock_mod,
        "QMessageBox",
        type("M", (), {"StandardButton": yes, "question": staticmethod(lambda *_a, **_k: 1)}),
    )
    said = []
    monkeypatch.setattr(dock, "say", lambda t, *_a: said.append(t))
    dock.start_fresh()
    assert said and said[-1].startswith("Started fresh")
    assert dock.values == dict(P.DEFAULTS)
    assert dock.inputs["project"] == "" and dock.inputs["code"] == "" and dock.inputs["recordings"] == []
    assert dock.last_report == "" and not Project.store  # nothing of the old run left in the project
    assert set(dock.boxes) == {s.key for s in P.SECTIONS}  # and the panel is drawn again


def test_a_run_in_the_background_task(plugin, tmp_path, monkeypatch):
    importlib.import_module("ridge_points.dock")
    runner_mod = importlib.import_module("ridge_points.points_core.runner")
    monkeypatch.setattr(runner_mod, "PdalRunner", lambda *_a, **_k: FakeRunner())
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ROOFER", raising=False)
    state, scan = state_scan(tmp_path / "state_copc.laz"), ground_scan(tmp_path / "scan.laz")
    task = _part("tasks").RunTask({"state": state, "ground": [scan], "out": "", "name": ""}, {"clouds": False})
    assert task.run(), task.error
    out = task.job.outputs
    assert Path(out["gpkg"]).name.startswith("Ridge Points to Ridge_state_")
    assert task.progress() == pytest.approx(100.0)
    assert "roofer isn't installed" in task.report.text()
    # a tree edit: traced trees are refused in plain words; state-canopy trees are recorded
    edits = importlib.import_module("ridge_points.points_core.edits")
    gpkg = importlib.import_module("ridge_points.points_core.gpkg")
    rows = gpkg.rows(out["gpkg"], "trees")
    traced = [r["tree_id"] for r in rows if r["method"] == "traced"]
    canopy = [r["tree_id"] for r in rows if r["method"] == "canopy"]
    with pytest.raises(edits.EditRefused, match="traced from the trunk up"):
        edits.record(out["gpkg"], "merge", traced[:1] + canopy[:1])
    edits.record(out["gpkg"], "merge", canopy[:2])
    assert len(gpkg.read_edits(out["gpkg"])) == 1


def test_a_projects_run_puts_the_categories_file_in_the_project_folder(plugin, tmp_path, monkeypatch):
    """Fen 261220: in the project's own folder, not Lidar_<code>."""
    importlib.import_module("ridge_points.dock")
    runner_mod = importlib.import_module("ridge_points.points_core.runner")
    monkeypatch.setattr(runner_mod, "PdalRunner", lambda *_a, **_k: FakeRunner())
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ROOFER", raising=False)
    project = tmp_path / "Job"
    out = project / "Lidar_BiWa"
    out.mkdir(parents=True)
    inputs = {"state": state_scan(tmp_path / "s.laz"), "ground": [], "out": str(out), "name": "BiWa"}
    task = _part("tasks").RunTask({**inputs, "project": str(project)}, {"clouds": False})
    assert task.run(), task.error
    [found] = project.glob("Ridge Points to Ridge_BiWa_*.gpkg")
    assert task.job.outputs["gpkg"] == str(found) and not list(out.glob("*.gpkg"))


def test_a_run_says_why_it_stopped(plugin, tmp_path, monkeypatch):
    importlib.import_module("ridge_points.dock")
    runner_mod = importlib.import_module("ridge_points.points_core.runner")
    monkeypatch.setattr(runner_mod, "PdalRunner", lambda *_a, **_k: FakeRunner())
    bad = tmp_path / "not_a_cloud.laz"
    bad.write_bytes(b"nope")
    task = _part("tasks").RunTask({"state": str(bad), "ground": [], "out": "", "name": ""}, {})
    assert not task.run()
    assert task.error and "Something went wrong" not in task.error


def test_a_scan_whose_file_has_no_crs_runs_with_its_layers(plugin, tmp_path, monkeypatch):
    """Fen's Mac, 261218: the CRS was set on the layer in QGIS, but the file has none, and the run stopped. The panel
    passes the layer's CRS (layer_crs) and the run converts a copy with it; with no target system it says what to
    choose instead of saying the file has none."""
    import laspy
    import pyproj

    importlib.import_module("ridge_points.dock")
    runner_mod = importlib.import_module("ridge_points.points_core.runner")

    class Runner(FakeRunner):
        def reproject(self, src, dst, out_srs, in_srs=None):
            assert in_srs == "EPSG:6590+6360"
            las = laspy.read(src)
            las.header.add_crs(pyproj.CRS.from_user_input("EPSG:6590"))
            las.write(dst)

    monkeypatch.setattr(runner_mod, "PdalRunner", lambda *_a, **_k: Runner())
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ROOFER", raising=False)
    state, scan = state_scan(tmp_path / "state_copc.laz"), ground_scan(tmp_path / "Home Raw.las", wkt=False)
    inputs = {"state": state, "ground": [scan], "out": "", "name": "", "epsg": 6590, "assigned": {scan: "EPSG:6590"}}
    task = _part("tasks").RunTask(inputs, {"clouds": False})
    assert task.run(), task.error
    assert "set on its layer in QGIS" in task.report.text()

    task = _part("tasks").RunTask(dict(inputs, ground=[scan], epsg=None), {"clouds": False})
    assert not task.run() and "choose the target coordinate system" in task.error


def test_transform_points_go_with_any_selected_scan_and_show_in_the_list(plugin, tmp_path, monkeypatch):
    """Fen's Mac, 261218: with a point cloud file selected in Ground Scan(s), Transform points… said "Select one
    recording in the list first", and the list never showed which transform points a scan has."""
    dock_mod = importlib.import_module("ridge_points.dock")
    dock = dock_mod.RidgePointsDock(None)
    scan = str(ground_scan(tmp_path / "Home Raw.las"))
    dock.inputs.update(recordings=[], ground=[scan], ties={})

    class Row:
        def row(self):
            return 0

    class List(Dummy):
        def selectedIndexes(self):
            return [Row()]

    dock.scan_list = List()
    assert dock._selected_scan() == scan
    dock._set_ties(scan, str(tmp_path / "ties.gpkg"), "")
    assert dock.inputs["ties"] == {scan: str(tmp_path / "ties.gpkg")}
    labels = [label for _p, label in _part("parts").scan_rows(dock.inputs)]
    assert labels == ["Home Raw.las  (transform points: ties.gpkg)"]


def test_a_run_moves_a_point_cloud_scan_by_its_transform_points(plugin, tmp_path, monkeypatch):
    from osgeo import ogr, osr
    from sites import X0, Y0

    importlib.import_module("ridge_points.dock")
    runner_mod = importlib.import_module("ridge_points.points_core.runner")
    monkeypatch.setattr(runner_mod, "PdalRunner", lambda *_a, **_k: FakeRunner())
    monkeypatch.setenv("RIDGEPOINTS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ROOFER", raising=False)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(6590)
    ties = str(tmp_path / "ties.gpkg")
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(ties)
    lyr = ds.CreateLayer("ties", srs, ogr.wkbPoint)
    lyr.CreateField(ogr.FieldDefn("Type", ogr.OFTString))
    for k, (x, y) in {"S1": (X0, Y0), "D1": (X0 + 0.5, Y0)}.items():
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("Type", k)
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint_2D(x, y)
        f.SetGeometry(g)
        lyr.CreateFeature(f)
    ds = None
    state, scan = state_scan(tmp_path / "state_copc.laz"), str(ground_scan(tmp_path / "scan.laz"))
    task = _part("tasks").RunTask(
        {"state": state, "ground": [scan], "out": "", "name": "", "ties": {scan: ties}}, {"clouds": False}
    )
    assert task.run(), task.error
    assert "moved by its transform points (ties.gpkg)" in task.report.text()
    assert task.job is not None and any(str(p).endswith("scan_placed.laz") for p in task.inputs["ground"])


def test_diagnostics_are_kept_in_the_project_folder_and_a_stray_scan_is_refused(plugin, tmp_path, monkeypatch):
    """Fen 261219: "keep rolling diagnostics in the Ridge Points folder assigned to a project", and the Woodland raw
    scans (near 0, 0) that ran to 72 % before anything was said."""
    import laspy

    dock_mod = importlib.import_module("ridge_points.dock")
    log = importlib.import_module("ridge_points.points_core.log")
    monkeypatch.setattr(_part("step_run"), "layer_crs", lambda _paths: {})
    Project.store.clear()
    dock = dock_mod.RidgePointsDock(None)
    dock.missing = []
    dock._set_project("project", str(tmp_path))
    dock._set_project("code", "Woodland")
    las = laspy.read(ground_scan(tmp_path / "s.laz"))
    raw = str(tmp_path / "Home Raw.laz")
    from sites import X0, Y0, write_cloud

    write_cloud(raw, las.x - X0, las.y - Y0, las.z, np.asarray(las.classification))
    dock.inputs["states"], dock.inputs["ground"] = [state_scan(tmp_path / "state_copc.laz")], [raw]
    dock.classify()
    assert dock.task is None
    monkeypatch.setattr(dock, "_diagnostics", lambda _deep: "RidgePoints diagnostics\nall of it")
    dock.copy_diagnostics()
    text = next((tmp_path / log.FOLDER).glob("*.txt")).read_text()
    assert "Attention: Home Raw.laz isn't on the site" in text and "Transform points" in text
    assert "    all of it" in text
    Project.store.clear()


def test_assigning_transform_points_clears_the_old_assessment(plugin, tmp_path):
    """Fen's Mac, 261219: what Assess said before the points were given stayed on the panel after."""
    dock_mod = importlib.import_module("ridge_points.dock")
    Project.store.clear()
    dock = dock_mod.RidgePointsDock(None)
    rec = str(tmp_path / "House")
    dock.inputs["recordings"] = [rec + "/"]
    dock.inputs["ties"] = {rec + "/": "/p/a.gpkg"}
    dock._save()
    dock._load()  # a project saved before: its folders in one form from now on
    assert dock.inputs["recordings"] == [rec] and dock.inputs["ties"] == {rec: "/p/a.gpkg"}
    said = []
    dock.assess_line = type("L", (), {"setText": lambda _s, t: said.append(t)})()
    dock.assessed = {"ask": ["House needs transform points."]}
    dock._set_ties(rec, "/p/b.gpkg", "")
    assert dock.assessed is None and said and "press Assess" in said[-1]
    Project.store.clear()


def test_each_recording_says_what_its_s_points_were_picked_on(plugin, tmp_path):
    """Fen 261219 (Woodland): House's points were picked on RayStudio's export, Barn's on Ridge Points' own file. One
    setting for both turned the barn 50 degrees."""
    dock_mod = importlib.import_module("ridge_points.dock")
    engine = importlib.import_module("ridge_points.points_core.engine")
    Project.store.clear()
    dock = dock_mod.RidgePointsDock(None)
    house, barn = str(tmp_path / "House"), str(tmp_path / "Barn")
    dock.inputs["recordings"] = [house, barn]
    dock._set_ties(house, "/p/h.gpkg", "", "raystudio")
    dock._set_ties(barn, "/p/b.gpkg", "", "local")
    assert dock._ties_local() == ["Barn"]
    rows = [label for _p, label in _part("parts").scan_rows(dock.inputs)]
    assert "picked on RayStudio's export" in rows[0] and "picked on Ridge Points' local-feet file" in rows[1]
    dock.values["s_frame"] = "local"  # the setting is only for scans nothing was said for
    assert dock._ties_local() == ["Barn"]
    dock._set_ties(house, "/p/h.gpkg", "")
    assert dock._ties_local() == ["House", "Barn"]
    cmd = engine.site_command(tmp_path, [barn], 6590, ties={"Barn": "b.gpkg"}, more={"ties_local": ["Barn"]})
    assert cmd[cmd.index("--ties-local") + 1] == "Barn"
    Project.store.clear()


def test_one_step_is_open_at_a_time_and_titles_carry_the_signs(plugin):
    """Fen 261219: "have it so that only one of these is open at a time, like Ridge does", and a green check after a
    step's title when it is complete."""
    dock_mod = importlib.import_module("ridge_points.dock")
    P = importlib.import_module("ridge_points.points_core.panel")
    Project.store.clear()
    dock = dock_mod.RidgePointsDock(None)

    class Box:
        def __init__(self, title):
            self.shut, self.said = True, title

        def isCollapsed(self):  # noqa: N802
            return self.shut

        def setCollapsed(self, on):  # noqa: N802
            self.shut = on

        def setTitle(self, t):  # noqa: N802
            self.said = t

    dock.boxes = {x.key: Box(x.title) for x in P.SECTIONS}
    for key in ("inputs", "assess", "run"):
        dock._open(key)
        dock._only(key)
        assert [k for k in P.TOPS if not dock.boxes[k].shut] == [key]
    dock._open("scans")  # a caret inside a step opens the step round it
    assert not dock.boxes["inputs"].shut and not dock.boxes["scans"].shut
    dock._mark_steps({"project": "p", "airborne": 1, "assessed": True, "ask": ["points"]})
    assert dock.boxes["inputs"].said == f"Step 1: Inputs  {P.DONE}"
    assert dock.boxes["assess"].said == f"Step 3: Assess Inputs  {P.CAUTION}"
    assert dock.boxes["run"].said == "Step 4: Run"
    dock._mark_steps({"project": "p", "airborne": 1, "optional_needs": ["Brush"]})
    assert dock.boxes["optional"].said.endswith(P.CAUTION)
    Project.store.clear()


def test_the_walk_is_read_in_the_background_and_shown_with_the_rest(plugin, tmp_path, monkeypatch):
    dock_mod = importlib.import_module("ridge_points.dock")
    Project.store.clear()
    dock = dock_mod.RidgePointsDock(None)
    rec = tmp_path / "Barn"
    (rec / "calibration").mkdir(parents=True)
    (rec / "calibration" / "calib.json").write_text("{}")
    (rec / "LIDAR_x.bag").write_bytes(b"x")
    dock.inputs["recordings"] = [str(rec)]
    shown = []
    dock.assess_box = type("B", (), {"setText": lambda _s, t: shown.append(t)})()
    monkeypatch.setattr(_part("step_assess"), "layer_crs", lambda _p: {})
    monkeypatch.setattr(dock, "_scan_epsg", lambda: 6590)
    monkeypatch.setattr(_part("step_run").engine, "python", lambda: "/py")
    late = {"key": "end", "verdict": "differs", "text": "Ended 600 ft away.", "advice": "End where you started."}
    monkeypatch.setattr(_part("step_run").engine, "technique", lambda _r, _w: {"path_from": "GPS", "checks": [late]})
    dock.assess()
    assert "reading how it was walked" in shown[-1]
    assert dock.walk_task.run()
    dock._walked()
    assert "Ended 600 ft away. Next time: End where you started." in shown[-1] and dock.walk_task is None
    monkeypatch.setattr(_part("step_assess"), "WalkTask", None)  # known now: not read a second time
    dock.assess()
    assert "Ended 600 ft away" in shown[-1]
    Project.store.clear()


def test_with_categorize_elements_off_only_the_ground_is_found(plugin, tmp_path, monkeypatch):
    importlib.import_module("ridge_points.dock")
    runner_mod = importlib.import_module("ridge_points.points_core.runner")
    monkeypatch.setattr(runner_mod, "PdalRunner", lambda *_a, **_k: FakeRunner())
    state = state_scan(tmp_path / "state_copc.laz")
    task = _part("tasks").RunTask(
        {"state": state, "ground": [], "out": str(tmp_path / "o"), "name": "s"}, {"elements": False, "clouds": False}
    )
    assert task.run(), task.error
    assert not task.job.do_buildings and not task.job.do_trees


def test_a_newer_version_on_disk_asks_for_a_restart_instead_of_running(plugin, monkeypatch, tmp_path):
    """Fen's Woodland run (261219): QGIS had 0.8.7.2 loaded while a newer zip had replaced its files; the run took
    some of its code from each and stopped in "'CrsUnits' object has no attribute 'unmeasurable'"."""
    dock_mod = importlib.import_module("ridge_points.dock")
    assert _part("parts").newer_on_disk() == ""
    dock = dock_mod.RidgePointsDock(None)
    (tmp_path / "metadata.txt").write_text("[general]\nname=Ridge Points\nversion=9.9.9\n")
    monkeypatch.setattr(_part("parts"), "METADATA", str(tmp_path / "metadata.txt"))
    assert _part("parts").newer_on_disk() == "9.9.9"
    [first, *_] = dock._problems()
    assert "9.9.9" in first and "estart QGIS" in first
    dock.classify()
    assert dock.task is None


def test_points_given_to_a_left_out_recording_build_the_scans_again(plugin, tmp_path, monkeypatch):
    """Fen's Woodland, 261219: four of five recordings were left out and nothing said so; and points given to one
    afterwards would have changed nothing, because the build was taken as finished."""
    dock_mod = importlib.import_module("ridge_points.dock")
    dock = dock_mod.RidgePointsDock(None)
    work, cloud = tmp_path / "working", tmp_path / "merged.laz"
    work.mkdir()
    cloud.write_bytes(b"x")
    rec = {
        "state": "done",
        "scans": {"House": {"state": "built"}, "OldSecond": {"state": "built"}},
        "merge": {"placed": ["House"], "not_placed": ["OldSecond"], "why": {"OldSecond": "its walls didn't match"}},
        "outputs": {"classify": str(cloud), "on_map": True},
    }
    (work / "site.json").write_text(json.dumps(rec))
    monkeypatch.setattr(dock, "_scan_work", lambda: str(work))
    house, old = str(tmp_path / "House"), str(tmp_path / "Old Second")
    dock.inputs.update(recordings=[house, old], ground=[str(cloud)], ties={}, built_from=None)
    assert dock._left_out() == [("OldSecond", "its walls didn't match")]
    labels = [label for _p, label in _part("parts").scan_rows(dock.inputs, dock._left_out())]
    assert "NOT in the results" in labels[1] and "NOT in the results" not in labels[0]
    assert dock._scans_to_build()  # built before this was kept, with one left out
    dock.inputs["built_from"] = dock._built_from()
    assert not dock._scans_to_build()
    ties = tmp_path / "ties.csv"
    ties.write_text("Type,X,Y\nS1,1,2\n")
    dock.inputs["ties"] = {old: str(ties)}
    assert dock._scans_to_build()


def test_a_runs_report_starts_with_the_recordings_left_out(plugin, tmp_path):
    importlib.import_module("ridge_points.dock")
    task = _part("tasks").RunTask(
        {"ground": [], "states": [], "left_out": [("OldSecond", "its walls didn't match")]}, {}
    )
    task.run()
    assert "OldSecond is NOT in these results: its walls didn't match" in task.report.warnings[0]


def test_a_scan_left_out_is_located_previewed_and_merged_again(plugin, tmp_path, monkeypatch):
    """Fen 261220: "apply transform points to specific point clouds and redo the merge ... preview the transform to
    confirm, and when they're all set select remerge"."""
    dock_mod = importlib.import_module("ridge_points.dock")
    engine = importlib.import_module("ridge_points.points_core.engine")
    dock = dock_mod.RidgePointsDock(None)
    work = tmp_path / "working"
    work.mkdir()
    rec = {
        "state": "done",
        "finished": "2026-12-20 05:15:15",
        "scans": {n: {"state": "built"} for n in ("House", "Fields", "OldSecond")},
        "merge": {"placed": ["House"], "not_placed": ["Fields", "OldSecond"], "why": {"Fields": "its walls"}},
    }
    (work / "site.json").write_text(json.dumps(rec))
    monkeypatch.setattr(dock, "_scan_work", lambda: str(work))
    house, fields, old = (str(tmp_path / n) for n in ("House", "Fields", "Old Second"))
    dock.inputs.update(recordings=[house, fields, old], ties={}, tie_frames={}, built_from={"house": "", "old": ""})
    said, started = [], []
    monkeypatch.setattr(dock, "say", lambda text, *_a: said.append(text))
    monkeypatch.setattr(dock, "_scan_epsg", lambda: 6590)
    monkeypatch.setattr(dock, "_scan_problems", lambda: [])
    monkeypatch.setattr(dock, "_set_building", lambda _on: None)
    monkeypatch.setattr(dock, "_drop_previews", lambda *_a: None)
    monkeypatch.setattr(_part("step_run").engine, "start_site", lambda *a: started.append(a))
    yes = type("B", (), {"Yes": 1})
    box = type("M", (), {"StandardButton": yes, "question": staticmethod(lambda *_a, **_k: 1)})
    monkeypatch.setattr(_part("step_post"), "QMessageBox", box)
    dock._fill_located()
    assert dock.locatable == [fields, old, house]  # (Fen 261221: every built scan; those left out first)

    def previews(rec, got):
        monkeypatch.setattr(_part("step_run").engine, "locate", lambda *_a: got)
        key = dock._located_key(rec)
        task = _part("tasks").LocateTask(rec)
        assert task.run()
        dock._previewed(task, key)

    points = tmp_path / "fields.csv"
    points.write_text("S1,1,2")
    dock.inputs["ties"][fields] = str(points)
    dock.remerge()
    assert "Preview Fields first" in said[-1] and not started
    good = {"ok": True, "pairs": [{"name": "1", "off": 0.2}], "height": "airborne", "floor": 948.2, "unit": "ft"}
    previews(fields, {**good, "ok": False, "problem": "it is a scan of rooms: type its floor's elevation"})
    assert "can't be merged yet" in said[-1] and "floor's elevation" in said[-1]
    previews(fields, {**good, "walls_apart_cm": 14.2, "walls_places": 62})
    assert "S1 lands 0.2 ft from D1" in said[-1] and "0.5 ft apart" in said[-1] and dock._located(fields)["ok"]
    points.write_text("S1,9,9")  # another point: it has to be looked at again
    assert dock._located(fields) == {}
    previews(fields, good)
    dock.remerge()
    [args] = started
    assert args[-1]["remerge"] == ["Fields"]
    assert set(dock.inputs["built_from"]) == {"house", "old", "fields"}  # Run won't build it all again for this
    cmd = engine.site_command(
        work, [fields], 6590, ties={"Fields": "p"}, more={**args[-1], "tie_floors": {"Fields": 9}}
    )
    assert cmd[cmd.index("--remerge") + 1] == "Fields" and cmd[cmd.index("--tie-floors") + 1] == "Fields=9"
    # the engine couldn't: the last merge stands, and it is said
    dock._scans_finished({"state": "done", "outputs": {}, "remerge": {"failed": "the merge failed"}})
    assert "weren't merged again" in said[-1] and not dock.inputs.get("rerun")


def test_every_built_scan_can_be_moved_even_when_the_merge_kept_them_all(plugin, tmp_path, monkeypatch):
    """Fen 261221: two scans merged, one offset by a wall's width, and neither was listed under A: "They should
    probably be there no matter what so I can make minor adjustments at any time"."""
    dock_mod = importlib.import_module("ridge_points.dock")
    dock = dock_mod.RidgePointsDock(None)
    work = tmp_path / "working"
    (work / "Porch" / "clean").mkdir(parents=True)
    (work / "Porch" / "clean" / "cloud_clean_local.ply").write_text("x")
    rec = {
        "state": "done",
        "anchor": {"scan": "House"},
        "scans": {n: {"state": "built"} for n in ("House", "Porch")},
        "merge": {"placed": ["House", "Porch"], "not_placed": []},
        "outputs": {"classify": str(work / "merged.laz"), "on_map": True},
    }
    (work / "site.json").write_text(json.dumps(rec))
    monkeypatch.setattr(dock, "_scan_work", lambda: str(work))
    house, porch = "/Scans/House", "/Scans/Porch"
    dock.inputs.update(recordings=[house, porch], ties={}, tie_frames={})
    dock._fill_located()
    assert dock.locatable == [porch, house]  # (the anchor last: the others were merged onto it)
    said, started, wrote = [], [], []
    monkeypatch.setattr(dock, "say", lambda t, *_a: said.append(t))
    monkeypatch.setattr(dock, "_start_picking", lambda *a: started.append(a))
    dock._pick_for(house)
    assert not started and "move the whole merged scan" in said[-1]

    class Done:  # the background task, run at once
        def __init__(self, work, scan):
            self.work, self.scan, self.path, self.error = work, scan, "", None
            self.taskCompleted = self.taskTerminated = type("S", (), {"connect": lambda _s, f: wrote.append(f)})()

    def write(out, scan):
        dst = Path(out) / "own" / f"{scan}_local_ft.laz"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text("x")
        return str(dst)

    monkeypatch.setattr(_part("tasks"), "OwnFileTask", Done)
    manager = type("M", (), {"addTask": lambda _s, t: (setattr(t, "path", write(t.work, t.scan)), wrote[0]())})()
    monkeypatch.setattr(_part("step_post").QgsApplication, "taskManager", staticmethod(lambda: manager))
    dock._pick_for(porch)
    scan, source, local, _onto, called, _done = started[0]
    assert scan == "Porch" and source.endswith("own/Porch_local_ft.laz") and local and called == "Porch"
    from points_core import engine

    assert engine.own_file(work, "Porch") == source and engine.own_file(work, "House") == ""


def test_a_doubled_walk_can_have_its_later_pass_left_out_from_post_processing(plugin, tmp_path, monkeypatch):
    """Fen 261221: "that last resort can be offered as an option in post processing": the walk still doubled 1 ft
    after its corrections, under the 1.5 ft a run cuts over."""
    dock_mod = importlib.import_module("ridge_points.dock")
    engine = importlib.import_module("ridge_points.points_core.engine")
    P = importlib.import_module("ridge_points.points_core.panel")
    dock = dock_mod.RidgePointsDock(None)
    work = tmp_path / "working"
    work.mkdir()
    rec = {
        "state": "done",
        "scans": {
            "Main": {"state": "built", "doubled_areas": {"flagged_over_10cm": 3, "offset_m_max": 0.305}},
            "Porch": {"state": "built", "doubled_areas": {"flagged_over_10cm": 0, "offset_m_max": 0.03}},
        },
    }
    (work / "site.json").write_text(json.dumps(rec))
    monkeypatch.setattr(dock, "_scan_work", lambda: str(work))
    walks = engine.walks(work)
    assert [(w["scan"], w["worst_ft"], w["cut"]) for w in walks] == [("Main", 1.0, ""), ("Porch", 0.1, "")]
    assert "Main: doubled up to 1 ft where the walk returns" in P.doubled_text(walks)
    said, built, asked = [], [], []
    monkeypatch.setattr(dock, "say", lambda t, *_a: said.append(t))
    monkeypatch.setattr(dock, "_open", lambda _k: None)
    monkeypatch.setattr(dock, "build_scans", lambda *a: built.append(dict(dock.values)))
    yes = type("B", (), {"Yes": 1})
    box = type("M", (), {"StandardButton": yes, "question": staticmethod(lambda *a, **_k: asked.append(a[2]) or 1)})
    monkeypatch.setattr(_part("step_post"), "QMessageBox", box)
    monkeypatch.setattr(dock.cut_box, "currentData", lambda: 1.5, raising=False)
    dock.cut_passes()  # a run's own limit: nothing is doubled by more
    assert not built and "nothing would be left out" in said[-1]
    monkeypatch.setattr(dock.cut_box, "currentData", lambda: 0.5, raising=False)
    dock.cut_passes()
    assert "Main: doubled up to 1 ft" in asked[-1] and "Porch" not in asked[-1] and "removes points" in asked[-1]
    assert built[-1]["cut_doubled"] is True and built[-1]["cut_ft"] == 0.5
    cmd = engine.site_command(work, ["/r/Main"], 26863, more={"cut_doubled": True, "cut_ft": 0.5})
    assert cmd[cmd.index("--cut-ft") + 1] == "0.5"
    cmd = engine.site_command(work, ["/r/Main"], 26863, more={"cut_doubled": True, "cut_ft": 1.5})
    assert "--cut-ft" not in cmd  # (a run's own limit: a cut made before stays valid)
    rec["scans"]["Main"]["cut"] = {"used": True, "minutes_left_out": 1.2, "walk_minutes": 14.0, "limit_ft": 0.5}
    (work / "site.json").write_text(json.dumps(rec))
    assert "the later pass left out over 0.5 ft (1.2 of 14.0 minutes)" in P.doubled_text(engine.walks(work))


def test_the_file_to_pick_points_on_is_found_for_earlier_merges_too(tmp_path):
    from points_core import engine

    gis = tmp_path / "merged" / "gis"
    gis.mkdir(parents=True)
    for n in ("Fields_path", "Fields2_cut"):
        (gis / f"unplaced_{n}_local_ft.laz").write_bytes(b"x")
    assert engine.not_placed_file(tmp_path, "Fields").endswith("unplaced_Fields_path_local_ft.laz")
    assert engine.not_placed_file(tmp_path, "Barn") == ""


def test_a_run_says_its_step_and_time_left_and_drops_the_last_runs_checks(plugin, tmp_path, monkeypatch):
    """Fen 261220: "a line above that just says Step 1 of 10", and an ETA. Their picture also showed the last run's
    green checks on Run, Results and Post Processing at 90%."""
    import os
    import time

    dock_mod = importlib.import_module("ridge_points.dock")
    dock = dock_mod.RidgePointsDock(None)
    house = tmp_path / "House"
    house.mkdir()
    (house / "LIDAR_1.bag").write_bytes(b"x" * 1000)
    work = tmp_path / "working"
    work.mkdir()
    (work / "site.pid").write_text(str(os.getpid()))
    rec = {"state": "running", "started": time.strftime("%Y-%m-%d %H:%M:%S"), "scan_count": 1, "scans": {"House": {}}}
    (work / "site.json").write_text(json.dumps({**rec, "phase": {"key": "scan:House", "at": time.time()}}))
    monkeypatch.setattr(dock, "_scan_work", lambda: str(work))
    dock.inputs.update(recordings=[str(house)], project=str(tmp_path), last_outputs={"gpkg": "x"})
    marks, said = [], []
    P = importlib.import_module("ridge_points.points_core.panel")
    monkeypatch.setattr(dock, "_mark_steps", lambda st: marks.append(P.complete(st)))
    monkeypatch.setattr(dock.where, "setText", said.append, raising=False)
    dock._refresh_status()
    assert "run" in marks[-1]
    dock.chain = True
    dock._poll_scans()
    assert dock.building and "run" not in marks[-1] and "results" not in marks[-1]
    assert "Step 1 of 7: Building the ground scan House" in said[-1] and "left" in said[-1]
    (work / "site.json").write_text(json.dumps({**rec, "state": "stopped"}))
    dock._poll_scans()
    assert not dock.building and dock.overall is None


INTERACTIVE = (
    "QPushButton", "QToolButton", "QCheckBox", "QRadioButton", "QLineEdit", "QComboBox", "QSpinBox", "QDoubleSpinBox",
    "QListWidget", "QgsFileWidget", "QgsMapLayerComboBox", "QgsProjectionSelectionWidget", "QgsColorButton",
)  # fmt: skip


def test_every_control_in_the_panel_has_a_tooltip(plugin, monkeypatch):
    """Fen 261220: "have you added mouse hover tool tips for every single option throughout the plugin?" Every
    button, box, list and field the panel draws says what it does when the mouse is over it."""
    made, tips = [], {}

    def init(self, *a, **k):
        made.append((type(self).__name__, self, a[:1]))

    def set_tip(self, text):
        tips[id(self)] = str(text or "")

    monkeypatch.setattr(QtClass, "__init__", init)
    monkeypatch.setattr(QtClass, "setToolTip", set_tip, raising=False)
    dock_mod = importlib.import_module("ridge_points.dock")
    Project.store.clear()
    dock_mod.RidgePointsDock(None)
    bare = sorted({f"{kind} {label[0] if label else ''}".strip() for kind, w, label in made
                   if kind in INTERACTIVE and not tips.get(id(w))})  # fmt: skip
    assert bare == [], bare
    assert sum(kind in INTERACTIVE for kind, _w, _l in made) > 40  # (the panel was drawn)


def _off_map_site(tmp_path, dock, monkeypatch):
    """Two new scans, built and merged, with no place on the map yet."""
    work = tmp_path / "working"
    (work / "merged" / "gis").mkdir(parents=True)
    merged = work / "merged" / "gis" / "merged.laz"
    merged.write_text("x")
    rec = {
        "state": "done",
        "anchor": {"scan": "House"},
        "scans": {n: {"state": "built"} for n in ("House", "Barn")},
        "merge": {"placed": ["House", "Barn"], "not_placed": []},
        "outputs": {"classify": str(merged), "on_map": False, "not_placed": {"House": str(merged)}},
    }
    (work / "site.json").write_text(json.dumps(rec))
    monkeypatch.setattr(dock, "_scan_work", lambda: str(work))
    dock.inputs["recordings"] = ["/Scans/Barn", "/Scans/House"]
    return work, merged


def test_a_new_site_with_nothing_on_the_map_is_placed_in_step_6(plugin, tmp_path, monkeypatch):
    """Fen 261220: two new scans, never processed anywhere else: Run builds them, then the merged scan is located."""
    dock_mod = importlib.import_module("ridge_points.dock")
    P = importlib.import_module("ridge_points.points_core.panel")
    dock = dock_mod.RidgePointsDock(None)
    _off_map_site(tmp_path, dock, monkeypatch)
    assert dock._off_map() == "/Scans/House" and dock._locatable() == ["/Scans/House"]
    text, warn = P.next_step({"project": "p", "scans": 2, "airborne": 1, "off_map": True})
    assert warn and "Step 6 › A" in text and P.attention({"off_map": True}) == ["locate", "post"]
    said, started, found = [], [], []
    monkeypatch.setattr(dock, "say", lambda t, *_a: said.append(t))
    monkeypatch.setattr(dock, "_start_picking", lambda *a: started.append(a))
    monkeypatch.setattr(dock, "_scans_to_build", lambda: False)
    monkeypatch.setattr(dock, "_open", lambda _k: None)
    monkeypatch.setattr(dock, "classify", lambda: found.append(1))
    dock.inputs["project"] = str(tmp_path)
    dock.run()  # (nothing is looked for in a cloud that isn't on the map)
    assert not found
    dock._pick_for("/Scans/House")
    scan, source, local, _onto, called, done = started[0]
    assert scan == "The merged scan" and source.endswith("merged.laz") and local and called == "House"
    monkeypatch.setattr(dock, "_show_points", lambda *_a: None)
    done(str(tmp_path / "points.gpkg"))
    assert dock.inputs["ties"]["/Scans/House"].endswith("points.gpkg")
    assert dock.inputs["tie_frames"]["/Scans/House"] == "local" and "press Preview" in said[-1]
    dock._pick_for("/Scans/Barn")  # merged onto House, which has no place yet: it moves with it
    assert len(started) == 1 and "moves with the merged scan" in said[-1]


def test_an_index_is_never_written_beside_an_original_airborne_scan(plugin, tmp_path, monkeypatch):
    """QGIS writes an index beside a plain LAZ file it opens: the engine's link to it is opened instead."""
    dock_mod = importlib.import_module("ridge_points.dock")
    dock = dock_mod.RidgePointsDock(None)
    work, _merged = _off_map_site(tmp_path, dock, monkeypatch)
    raw = tmp_path / "raw"
    raw.mkdir()
    for n in ("plain.laz", "tile.copc.laz"):
        (raw / n).write_text("x")
    dock.inputs["states"] = [str(raw / "plain.laz"), str(raw / "tile.copc.laz")]
    assert dock._map_clouds() == [str(raw / "tile.copc.laz")]  # (the plain one has no link yet: not opened)
    (work / "House" / "3dep").mkdir(parents=True)
    (work / "House" / "3dep" / "plain.laz").symlink_to(raw / "plain.laz")
    assert dock._map_clouds() == [str(work / "House" / "3dep" / "plain.laz"), str(raw / "tile.copc.laz")]


def test_on_windows_the_last_runs_layers_leave_the_map_before_their_files_are_written(plugin, tmp_path, monkeypatch):
    """A colleague of Fen's, 261221: the last run's ground, still a layer, stopped the next one."""
    dock_mod = importlib.import_module("ridge_points.dock")
    inuse = importlib.import_module("ridge_points.points_core.inuse")
    dock = dock_mod.RidgePointsDock(None)
    air = tmp_path / "Lidar Air Scan_Newbuild"
    air.mkdir()
    ground = air / "Newbuild_combined_ground.tif"
    ground.write_text("x")
    points = tmp_path / "Lidar Ground Scan_Newbuild" / "Transform Points" / "Transform Points_House.gpkg"
    layer = lambda p: type("Layer", (), {"source": lambda _s: str(p)})()  # noqa: E731
    shown = {"g": layer(ground), "p": layer(points), "o": layer(f"{tmp_path}/mine.gpkg|layername=x")}
    monkeypatch.setattr(Project, "mapLayers", lambda _s: dict(shown))
    monkeypatch.setattr(Project, "removeMapLayers", lambda _s, ids: [shown.pop(i) for i in ids])
    dock.inputs.update(out=str(air), scan_out=str(tmp_path / "Lidar Ground Scan_Newbuild"))
    monkeypatch.setattr(dock, "_outputs", lambda: {"ground": str(ground)})
    monkeypatch.setattr(dock, "_scan_outputs", lambda: {})
    monkeypatch.setattr(inuse, "HELD", False)
    assert dock._let_go() and len(shown) == 3  # a Mac: nothing is taken out
    monkeypatch.setattr(inuse, "HELD", True)
    assert dock._let_go() and set(shown) == {"p", "o"}
    loaded, said = [], []
    monkeypatch.setattr(dock, "load_results", lambda: loaded.append(1))
    monkeypatch.setattr(dock, "say", lambda t, *_a: said.append(t))
    dock._take_back()
    dock._take_back()
    assert loaded == [1]  # (once)
    monkeypatch.setattr(inuse, "held", lambda _p: [str(ground)])
    monkeypatch.setattr(_part("step_run").time, "sleep", lambda _s: None)
    assert not dock._let_go() and "Newbuild_combined_ground.tif can't be replaced" in said[-1]


class Node:
    """A layer or a group in the Layers panel."""

    def __init__(self, name, layer=None):
        self.title, self.lyr, self.kids, self.shown, self.open = name, layer, [], True, True

    def name(self):
        return self.title

    def layer(self):
        return self.lyr

    def children(self):
        return list(self.kids)

    def itemVisibilityChecked(self):  # noqa: N802
        return self.shown

    def setItemVisibilityChecked(self, on):  # noqa: N802
        self.shown = on

    def setExpanded(self, on):  # noqa: N802
        self.open = on

    def addLayer(self, layer):  # noqa: N802
        self.kids.append(Node(layer.name(), layer))
        return self.kids[-1]

    def insertLayer(self, i, layer):  # noqa: N802
        self.kids.insert(i, Node(layer.name(), layer))
        return self.kids[i]

    def addGroup(self, name):  # noqa: N802
        self.kids.append(Node(name))
        return self.kids[-1]

    def insertGroup(self, i, name):  # noqa: N802
        self.kids.insert(i, Node(name))
        return self.kids[i]

    def addChildNode(self, node):  # noqa: N802
        self.kids.append(node)

    def removeChildNode(self, node):  # noqa: N802
        self.kids.remove(node)

    def findGroup(self, name):  # noqa: N802
        return next((k for k in self.kids if k.lyr is None and k.title == name), None)

    def findGroups(self, _deep=False):  # noqa: N802
        return [g for k in self.kids if k.lyr is None for g in [k, *k.findGroups()]]

    def findLayers(self):  # noqa: N802
        return [n for k in self.kids for n in ([k] if k.lyr is not None else k.findLayers())]


def test_only_the_clouds_are_on_and_the_checking_layers_go_under_advanced(plugin, tmp_path, monkeypatch):
    """Fen 261222: everything but the two final clouds and the two grounds in a group "Advanced" at the bottom (the
    categories file keeps its own), and only the point clouds switched on when first loaded."""
    dock = importlib.import_module("ridge_points.dock").RidgePointsDock(None)
    res = _part("step_results")

    class Layer:
        def __init__(self, _path, name, *_a):
            self.title, self.selectionChanged = name, Signal()

        def name(self):
            return self.title

        def isValid(self):  # noqa: N802
            return True

        def featureCount(self):  # noqa: N802
            return 3

    root = Node("root")
    for kind in ("QgsPointCloudLayer", "QgsRasterLayer", "QgsVectorLayer"):
        monkeypatch.setattr(res, kind, type(kind, (Layer,), {}))
    for look in ("_hillshade", "_in_steps", "_keep_look", "_trunk_brown"):
        monkeypatch.setattr(res, look, lambda *_a: None)
    monkeypatch.setattr(Project, "layerTreeRoot", lambda _s: root)
    monkeypatch.setattr(Project, "addMapLayer", lambda *_a: None, raising=False)
    monkeypatch.setattr(dock, "_style_clouds", lambda *_a: 0)

    def made(name):
        (tmp_path / name).write_text("x")
        return str(tmp_path / name)

    keys = dict(gpkg="Ridge Points to Ridge_New_261222.gpkg", state_cloud="air.copc.laz", scan1_final="g.copc.laz")
    keys.update(scan1_cloud="all.copc.laz", ground="c.tif", ground_air="a.tif", ground_change="d.tif")
    out = {k: made(v) for k, v in keys.items()}
    quality = {"ground_vs_reference": made("q.tif"), "density": made("n.tif")}
    monkeypatch.setattr(dock, "_outputs", lambda: out)
    monkeypatch.setattr(dock, "_scan_outputs", lambda: {"paths": made("p.gpkg"), "quality": quality})
    dock.inputs["name"] = "New"
    dock.load_results()

    group = root.findGroup("RidgePoints: New")
    clouds = ["FINAL airborne scan: air.copc.laz", "FINAL ground scan: g.copc.laz"]
    grounds = ["Ground (combined: build terrain from this)", "Ground: airborne alone"]
    assert [k.name() for k in group.children()] == [Path(out["gpkg"]).stem, *clouds, *grounds, "Advanced"]
    own, advanced = group.children()[0], group.children()[-1]
    assert [n.name() for n in own.findLayers()][:3] == ["Trees", "DBH", "Trunks"]
    assert {n.name() for n in advanced.findLayers()} == {
        "Labelled, every point: all.copc.laz", "Ground: change from the airborne ground", "Scan paths",
        "Quality: scan ground minus reference ground", "Quality: point density",
    }  # fmt: skip
    assert [n.name() for n in group.findLayers() if n.shown] == clouds
    assert own.shown and advanced.shown and not own.open and not advanced.open  # (one tick shows a layer)

    # Loaded again (after a tree edit): what a person switched on stays on, and a hidden final cloud comes back.
    own.findLayers()[1].shown, group.children()[2].shown = True, False
    dock.load_results()
    assert [n.name() for n in root.findGroup("RidgePoints: New").findLayers() if n.shown] == ["DBH", *clouds]


def test_a_project_loaded_by_an_earlier_version_starts_with_only_the_clouds_on(plugin, tmp_path, monkeypatch):
    """Its layers were all on because that was the default then, not because a person chose them."""
    dock = importlib.import_module("ridge_points.dock").RidgePointsDock(None)
    old = Node("RidgePoints: New")
    old.addGroup("Ridge Points to Ridge_New_261222").addLayer(type("L", (), {"name": lambda _s: "Trees"})())
    root = Node("root")
    root.addChildNode(old)
    res = _part("step_results")

    class Trees(QtClass):
        def name(self):
            return "Trees"

        def isValid(self):  # noqa: N802
            return True

        def featureCount(self):  # noqa: N802
            return 1

    monkeypatch.setattr(res, "QgsVectorLayer", Trees)
    monkeypatch.setattr(res, "_trunk_brown", lambda *_a: None)
    monkeypatch.setattr(Project, "layerTreeRoot", lambda _s: root)
    monkeypatch.setattr(Project, "addMapLayer", lambda *_a: None, raising=False)
    monkeypatch.setattr(dock, "_style_clouds", lambda *_a: 0)
    gp = tmp_path / "Ridge Points to Ridge_New_261222.gpkg"
    gp.write_text("x")
    monkeypatch.setattr(dock, "_outputs", lambda: {"gpkg": str(gp)})
    monkeypatch.setattr(dock, "_scan_outputs", lambda: {})
    dock.inputs["name"] = "New"
    dock.load_results()
    assert not any(n.shown for n in root.findGroup("RidgePoints: New").findLayers())
    assert root.findGroup("RidgePoints: New").findGroup("Advanced") is None  # (nothing to put in it)


def test_the_grounds_come_in_with_bilinear_resampling(monkeypatch):
    """Fen 261222: "for the ground DEMS, could they always come in styles such that the resampling is all set to
    bilinear?" Zoomed in and zoomed out."""
    _stub_qgis(monkeypatch)
    import qgis.core as core

    from ridge_points import look

    class Bilinear:
        pass

    class Renderer:
        def __init__(self, *_a):
            pass

        def setZFactor(self, _v):
            pass

        setMultiDirectional = setZFactor

    core.QgsBilinearRasterResampler, core.QgsHillshadeRenderer = Bilinear, Renderer
    got = {}

    class Filter:
        def setZoomedInResampler(self, r):
            got["in"] = type(r)

        def setZoomedOutResampler(self, r):
            got["out"] = type(r)

    class Ground:
        def dataProvider(self):
            return None

        def setRenderer(self, r):
            got["look"] = type(r)

        def resampleFilter(self):
            return Filter()

    look._hillshade(Ground())
    assert got == {"look": Renderer, "in": Bilinear, "out": Bilinear}


def test_the_ground_photo_is_made_shown_and_refused_when_the_scans_have_moved(plugin, tmp_path, monkeypatch):
    """Fen 261223: a picture of the ground from the scanner's photos, from a button under Post Processing."""
    dock = importlib.import_module("ridge_points.dock").RidgePointsDock(None)
    post = _part("step_post")
    groundphoto = importlib.import_module("ridge_points.points_core.groundphoto")
    said, begun, root, removed = [], [], Node("root"), []

    class Raster:
        def __init__(self, path, name):
            self.path, self.title = path, name

        def isValid(self):  # noqa: N802
            return True

        def name(self):
            return self.title

        def id(self):
            return self.title

    cloud = post.QgsPointCloudLayer()
    group = root.addGroup("RidgePoints: New")
    group.addLayer(cloud)
    group.addLayer(Raster("old.tif", "Ground photo"))
    group.addLayer(Raster("g.tif", "Ground (combined: build terrain from this)"))
    monkeypatch.setattr(post, "QgsRasterLayer", Raster)
    monkeypatch.setattr(post, "_smooth", lambda _l: None)
    monkeypatch.setattr(Project, "layerTreeRoot", lambda _s: root)
    monkeypatch.setattr(Project, "addMapLayer", lambda *_a: None, raising=False)
    monkeypatch.setattr(Project, "removeMapLayer", lambda _s, i: removed.append(i), raising=False)
    manager = type("Manager", (), {"addTask": lambda _s, t: begun.append(t)})()
    monkeypatch.setattr(post.QgsApplication, "taskManager", lambda: manager, raising=False)
    monkeypatch.setattr(dock, "say", lambda t, *_a: said.append(t))
    monkeypatch.setattr(dock, "_fill_files", lambda: None)
    (tmp_path / "g.tif").write_text("x")
    dock.inputs.update(name="New", scan_out=str(tmp_path))
    monkeypatch.setattr(dock, "_scan_outputs", lambda: {"classify": "c.laz"})
    monkeypatch.setattr(dock, "_outputs", lambda: {})
    dock.make_photo()
    assert "Run first" in said[-1] and not begun
    monkeypatch.setattr(dock, "_outputs", lambda: {"ground": str(tmp_path / "g.tif"), "gpkg": "b.gpkg"})
    dock.inputs["rerun"] = True
    dock.make_photo()
    assert "Run again" in said[-1] and not begun
    dock.inputs["rerun"] = False
    dock.make_photo()
    task = begun[0]
    assert (task.folder, task.name, task.ground) == (str(tmp_path), "New", str(tmp_path / "g.tif"))
    assert dock._busy()
    dock.make_photo()
    assert len(begun) == 1  # (one at a time)

    made = {
        "path": str(tmp_path / "New_ground_photo.tif"),
        "acres": 0.66,
        "pixel_in": 0.5,
        "without_photos": ["Tripod"],
    }
    monkeypatch.setattr(groundphoto, "make", lambda *_a: made)
    monkeypatch.setattr(groundphoto, "out_of_date", lambda *_a: False)
    assert task.run()
    dock._photo_done(task, True)
    assert not dock._busy() and removed == ["Ground photo"]
    assert "0.66 acres" in said[-1] and "Tripod" in said[-1]
    new = [n for n in group.findLayers() if getattr(n.layer(), "path", "") == made["path"]]
    assert len(new) == 1 and new[0].shown
    assert not next(n for n in group.findLayers() if n.layer() is cloud).shown  # (it would cover the picture)

    def fails(*_a):
        raise groundphoto.PhotoFailed("Its recording isn't there")

    monkeypatch.setattr(groundphoto, "make", fails)
    dock.make_photo()
    assert not begun[1].run()
    dock._photo_done(begun[1], False)
    assert said[-1] == "Its recording isn't there" and not dock._busy()


def test_a_run_ends_with_the_ground_photo_and_stands_without_it(plugin, tmp_path, monkeypatch):
    """Fen 261223: "Can you make it a default for a run?" A photo that can't be made never spoils a finished run."""
    P = importlib.import_module("ridge_points.points_core.panel")
    groundphoto = importlib.import_module("ridge_points.points_core.groundphoto")
    tasks = _part("tasks")
    assert P.DEFAULTS["ground_photo"] is True
    scans = tmp_path / "Lidar Ground Scan_New"
    scans.mkdir()
    asked = []

    def make(*a, again=True):
        asked.append((a[1], a[2], again))
        a[5](50, "Drawing the ground")
        return {"path": "New_ground_photo.tif", "acres": 0.66, "pixel_in": 0.5, "without_photos": []}

    monkeypatch.setattr(groundphoto, "make", make)

    def run():
        task = tasks.RunTask({"name": "New"}, {})
        task.job = type("Job", (), {"outputs": {"ground": "g.tif", "gpkg": "b.gpkg"}})()
        task._ground_photo(str(scans))
        return task

    assert "none are in this run" in run().report.text() and not asked  # only plain clouds
    merged = Path(tasks.engine.work_folder(str(scans))) / "merged"
    merged.mkdir(parents=True)
    (merged / "DONE.json").write_text("{}")
    task = run()
    assert asked == [(str(scans), "New", False)] and task.photo and task.photo_done == 50
    assert "0.66 acres" in task.report.text() and task.text == "The ground photo: drawing the ground"

    def fails(*_a, **_k):
        raise groundphoto.PhotoFailed("Connect the drive.")

    monkeypatch.setattr(groundphoto, "make", fails)
    task = run()
    assert task.photo is None and "Connect the drive." in task.report.warnings[0]
    assert "The rest of the run is complete" in task.report.warnings[0]
