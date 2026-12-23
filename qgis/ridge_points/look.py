"""How each result is drawn when it is loaded: styles saved beside the files, which a person can change."""

from __future__ import annotations

from qgis.core import (
    Qgis,
)

PREVIEW = "Preview: "  # the layers that show where a scan's transform points put it


def _small_circles(renderer):
    """Points drawn as circles 0.5 mm across (Fen 261215: the size and shape Fen sets by hand every time)."""
    try:
        from qgis.core import Qgis

        renderer.setPointSize(0.5)
        renderer.setPointSizeUnit(Qgis.RenderUnit.Millimeters)
        renderer.setPointSymbol(Qgis.PointCloudSymbol.Circle)
    except (AttributeError, TypeError):  # an older QGIS: its own defaults
        pass


def _by_time(layer):
    """A cloud coloured by when in the walk each point was seen (Fen 261222: "can you add that colors showing the
    layers timing"): red at the start, then yellow, green and blue, to magenta at the end. None where the cloud
    doesn't say (every time the same)."""
    from qgis.core import QgsColorRampShader, QgsPointCloudAttributeByRampRenderer
    from qgis.PyQt.QtGui import QColor

    from .points_core.lasheader import copc_times

    # (from the file: QGIS's own statistics are empty until it has worked them out in the background)
    lo, hi = copc_times(layer.source()) or (0.0, 0.0)
    if not (0 <= lo and 1 < hi - lo < 86400):  # (seconds since a walk began; real GPS times are far larger)
        return None
    items = []
    for i in range(11):
        c, at = QColor(), hi * i / 10
        c.setHsvF(0.83 * i / 10, 1.0, 0.95)
        items.append(QgsColorRampShader.ColorRampItem(at, c, f"{int(at // 60)}:{int(at % 60):02d} into the walk"))
    shader = QgsColorRampShader(0.0, hi)
    shader.setColorRampType(QgsColorRampShader.Type.Interpolated)
    shader.setColorRampItemList(items)
    r = QgsPointCloudAttributeByRampRenderer()
    r.setAttribute("GpsTime")
    r.setMinimum(0.0)
    r.setMaximum(hi)
    r.setColorRampShader(shader)
    return r


def _trunk_brown(layer):
    """The DBH circles filled brown with a dark edge, so a trunk a foot wide can be seen."""
    from qgis.core import QgsFillSymbol, QgsSingleSymbolRenderer

    look = {"color": "139,90,43,200", "outline_color": "70,40,15", "outline_width": "0.3"}
    layer.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(look)))


def _hillshade(layer):
    """A ground raster shown as a hillshade (Fen 261220: "can terrain always be displayed in hillshade first?"): lit
    from several directions, heights as they are (the grids' heights and positions are in the same unit)."""
    from qgis.core import QgsHillshadeRenderer

    try:
        r = QgsHillshadeRenderer(layer.dataProvider(), 1, 315.0, 45.0)
        r.setZFactor(1.0)
        r.setMultiDirectional(True)
        layer.setRenderer(r)
    except (AttributeError, TypeError):  # an older QGIS: its own default
        pass
    _smooth(layer)


def _smooth(layer):
    """Resampling set to bilinear, zoomed in and zoomed out (Fen 261222), so a ground doesn't show its squares."""
    try:
        from qgis.core import QgsBilinearRasterResampler

        f = layer.resampleFilter()
        f.setZoomedInResampler(QgsBilinearRasterResampler())
        f.setZoomedOutResampler(QgsBilinearRasterResampler())
    except (AttributeError, TypeError):  # an older QGIS: its own default
        pass


STEPS_FT = (0.5, 1.0, 2.0, 5.0, 10.0)  # (Fen 261220: "categorized by 6", 1', 2', 5' 10, greater than 10'")
LOWER = ("#eaf1fa", "#c6dbef", "#9ecae1", "#6baed6", "#3182bd", "#08519c")  # within 6 in, then darker
HIGHER = ("#eaf1fa", "#fcd3c1", "#fc9f81", "#fb6a4a", "#de2d26", "#a50f15")
DENSITY = (
    (1, "#fde0dd", "under 1"),
    (5, "#fa9fb5", "1 to 5"),
    (20, "#dd3497", "5 to 20"),
    (100, "#7a0177", "20 to 100"),
)


def _feet_words(ft: float) -> str:
    return '6"' if ft == 0.5 else f"{ft:g}'"


def _in_steps(layer, kind: str):
    """A quality map coloured in steps, with a legend that says what each colour means (Fen 261220: "the layer styling
    be a little more descriptive … categorized by 6", 1', 2', 5' 10, greater than 10'"). kind: "signed" (blue lower,
    red higher), "apart" (one colour, darker the further apart) or "density" (points per square foot). The steps are
    in feet whatever the project's unit."""
    from qgis.core import QgsColorRampShader, QgsRasterShader, QgsSingleBandPseudoColorRenderer
    from qgis.PyQt.QtGui import QColor

    try:
        from qgis.core import QgsUnitTypes

        # map units in a foot: 1 for international feet, 1.000002 for US survey feet, 0.3048 for metres (QGIS gives
        # the unit as a number, so it is converted, not read as a word)
        per_ft = QgsUnitTypes.fromUnitToUnitFactor(Qgis.DistanceUnit.Feet, layer.crs().mapUnits())
        items = []

        def add(upper, colour, label):
            items.append(QgsColorRampShader.ColorRampItem(upper, QColor(colour), label))

        def between(i, word):
            lo, hi = STEPS_FT[i - 1], STEPS_FT[i] if i < len(STEPS_FT) else None
            said = (
                f"{_feet_words(lo)} or more {word}"
                if hi is None
                else f"{_feet_words(lo)} to {_feet_words(hi)} {word}"
            )
            return lo, hi, said

        n = len(STEPS_FT)
        if kind == "signed":
            for i in range(n, 0, -1):  # lower: 10 ft or more, 5 to 10, … 6 in to 1 ft
                lo, _hi, said = between(i, "lower")
                add(-lo * per_ft, LOWER[i], said)
            add(STEPS_FT[0] * per_ft, LOWER[0], f"within {_feet_words(STEPS_FT[0])}")
            for i in range(1, n + 1):
                _lo, hi, said = between(i, "higher")
                add(hi * per_ft if hi else float("inf"), HIGHER[i], said)
        elif kind == "apart":
            add(STEPS_FT[0] * per_ft, HIGHER[0], f"within {_feet_words(STEPS_FT[0])}")
            for i in range(1, n + 1):
                _lo, hi, said = between(i, "apart")
                add(hi * per_ft if hi else float("inf"), HIGHER[i], said)
        else:
            per_sqft = 1.0 / (per_ft * per_ft)
            for upper, colour, label in DENSITY:
                add(upper * per_sqft, colour, f"{label} points per sq ft")
            add(float("inf"), "#49006a", "100 or more points per sq ft")
        ramp = QgsColorRampShader()
        ramp.setColorRampType(QgsColorRampShader.Type.Discrete)
        ramp.setColorRampItemList(items)
        shader = QgsRasterShader()
        shader.setRasterShaderFunction(ramp)
        layer.setRenderer(QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, shader))
    except (AttributeError, TypeError):  # an older QGIS: its own grey
        return


def _keep_look(layer) -> bool:
    """The layer's look saved as the default style beside its file (<file>.qml), which QGIS applies whenever the
    file is opened, by the panel or by hand (Fen 261220: "not things the plugin forces onto QGIS, just something in
    the layers"). Tried in QGIS 4.2: 0.5 mm circles and a hillshade came back on opening the file again."""
    try:
        from qgis.core import QgsMapLayer

        got = layer.saveDefaultStyle(QgsMapLayer.StyleCategory.AllStyleCategories)
    except (AttributeError, TypeError):
        try:
            got = layer.saveDefaultStyle()
        except (AttributeError, TypeError, OSError):
            return False
    return bool(got[1]) if isinstance(got, tuple) and len(got) > 1 else False
