"""RidgePoints for QGIS: a panel over points_core (copied into this folder by the build)."""


def classFactory(iface):  # noqa: N802 (QGIS's name)
    """QGIS's entry point."""
    from .plugin import RidgePointsPlugin

    return RidgePointsPlugin(iface)
