"""The units of a point cloud's CRS, and settings converted into them.

Heights and widths are written in the CRS's own units (working principle 5). The horizontal unit
comes from the CRS; the vertical unit from a vertical CRS when the file declares one, otherwise it
is *assumed* to equal the horizontal one, and that is said in the report and the output.

Settings are defined in metres in the code and shown and used in the CRS's units. The US survey
foot (1200/3937 m) is never confused with the international foot (0.3048 m).
"""

from __future__ import annotations

from dataclasses import dataclass

US_SURVEY_FOOT_M = 1200.0 / 3937.0
INTERNATIONAL_FOOT_M = 0.3048


@dataclass(frozen=True)
class Unit:
    """A length unit: its name and its size in metres."""

    name: str
    metres: float

    @property
    def is_feet(self) -> bool:
        """True for either foot."""
        return abs(self.metres - 0.3048) < 1e-4

    @property
    def plural(self) -> str:
        """The name for amounts ("US survey feet")."""
        return {"metre": "metres", "foot": "feet", "US survey foot": "US survey feet"}.get(self.name, self.name)

    @property
    def short(self) -> str:
        """Short label for numbers ("ft", "m")."""
        return "ft" if self.is_feet else ("m" if abs(self.metres - 1.0) < 1e-9 else self.name)


METRE = Unit("metre", 1.0)
INTERNATIONAL_FOOT = Unit("foot", INTERNATIONAL_FOOT_M)
US_SURVEY_FOOT = Unit("US survey foot", US_SURVEY_FOOT_M)
_KNOWN = (METRE, INTERNATIONAL_FOOT, US_SURVEY_FOOT)


def unit_from_metres(name: str, metres: float) -> Unit:
    """The known unit of that size, else a Unit with the given name."""
    for u in _KNOWN:
        if abs(u.metres - metres) < 1e-9:
            return u
    return Unit(name or f"{metres:g} m", metres)


@dataclass(frozen=True)
class CrsUnits:
    """A CRS's name, EPSG code, and horizontal and vertical units."""

    name: str
    epsg: int | None
    horizontal: Unit
    vertical: Unit
    vertical_declared: bool
    wkt: str
    degrees: bool = False  # positions in longitude and latitude, not lengths
    ellipsoidal: bool = False  # heights above the ellipsoid (GPS heights), not sea level

    def to_crs(self, metres: float) -> float:
        """A horizontal length given in metres, in this CRS's units."""
        return metres / self.horizontal.metres

    def z_to_crs(self, metres: float) -> float:
        """A vertical length given in metres, in this CRS's vertical units."""
        return metres / self.vertical.metres

    def describe(self) -> str:
        """One plain line about the units, for the report and the outputs."""
        crs = f"{self.name} (EPSG:{self.epsg})" if self.epsg else self.name
        if self.vertical_declared:
            v = f"heights in {self.vertical.plural} (declared in the file)"
        else:
            v = f"heights taken to be {self.vertical.plural} too (the file declares no vertical unit)"
        return f"{crs}: positions in {'degrees' if self.degrees else self.horizontal.plural}, {v}"

    def unmeasurable(self) -> str:
        """Why lengths can't be measured in this system ("" when they can): degrees, or a web map's metres."""
        if self.degrees:
            return f"{self.name} is in degrees (longitude and latitude), not feet or metres"
        if stretched(self.wkt):
            return (
                f"{self.name} is a web map's system: its metres are stretched (by over a third at New England's "
                "latitude), so nothing measured in it would be true"
            )
        return ""

    def same_crs(self, other: CrsUnits) -> bool:
        """True when two clouds are in the same horizontal CRS."""
        if self.epsg and other.epsg:
            return self.epsg == other.epsg
        from osgeo import osr

        a, b = osr.SpatialReference(), osr.SpatialReference()
        a.ImportFromWkt(self.wkt)
        b.ImportFromWkt(other.wkt)
        return bool(a.IsSameGeogCS(b)) and bool(a.IsSame(b))


def stretched(wkt: str) -> bool:
    """Is it a web or world map's projection (Web Mercator and its like), which isn't true to scale?"""
    from osgeo import osr

    srs = osr.SpatialReference()
    if not wkt or srs.ImportFromWkt(wkt) != 0:
        return False
    return str(srs.GetAttrValue("PROJECTION") or "").lower() in (
        "mercator_1sp",
        "mercator_2sp",
        "mercator_auxiliary_sphere",
        "popular_visualisation_pseudo_mercator",
        "equirectangular",
        "plate_carree",
    )


def degrees_outside(header, units: CrsUnits) -> float | None:
    """How far (degrees) the middle of a cloud lies outside the area its coordinate system is made for: 0 inside it,
    None when that can't be told. Far outside, the coordinate system is the wrong one."""
    from osgeo import osr

    try:
        srs, ll = osr.SpatialReference(), osr.SpatialReference()
        srs.ImportFromWkt(units.wkt)
        if units.epsg:
            srs.ImportFromEPSG(units.epsg)
        ll.ImportFromEPSG(4326)
        for s in (srs, ll):
            s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        area = srs.GetAreaOfUse()
        x, y = ((header.mins[i] + header.maxs[i]) / 2 for i in (0, 1))
        lon, lat = osr.CoordinateTransformation(srs, ll).TransformPoint(x, y)[:2]
        if area is None or not (abs(lon) <= 360 and abs(lat) <= 90):
            return None if area is None else 180.0
        w, e = area.west_lon_degree, area.east_lon_degree
        dx = 0.0 if w > e else max(w - lon, lon - e, 0.0)  # (an area across the date line: latitude only)
        return max(dx, area.south_lat_degree - lat, lat - area.north_lat_degree, 0.0)
    except (RuntimeError, AttributeError, TypeError):
        return None


class NoCrs(ValueError):
    """The file declares no CRS; the message says what to do."""


def crs_units(wkt: str | None, file_name: str = "The point cloud") -> CrsUnits:
    """Read a CRS's units from WKT (GDAL's osr, which ships with QGIS)."""
    if not wkt:
        raise NoCrs(
            f"{file_name} doesn't say which coordinate system it is in, so its units can't be known. "
            "Set it on its layer in QGIS (Layer Properties › Source), with the layer loaded in this project, "
            "or write it into the file (QGIS's Processing tool 'Assign projection' for point clouds), "
            "then run this again."
        )
    from osgeo import osr

    srs = osr.SpatialReference()
    if srs.ImportFromWkt(wkt) != 0:
        raise NoCrs(f"{file_name} has a coordinate system that GDAL can't read.")
    if srs.IsGeocentric():
        raise NoCrs(
            f"{file_name} is in earth-centred coordinates ({srs.GetName()}), which have no up and down. Reproject it "
            "to your state plane (feet or metres) first."
        )
    horiz_srs = srs
    if srs.IsCompound():
        horiz_srs = srs.CloneGeogCS() if not srs.IsProjected() else _horizontal_part(srs)
    h_name = horiz_srs.GetLinearUnitsName() if horiz_srs.IsProjected() else "metre"
    h_m = horiz_srs.GetLinearUnits() if horiz_srs.IsProjected() else 1.0
    horizontal = unit_from_metres(_tidy(h_name), h_m)
    vertical, declared = horizontal, False
    if srs.IsCompound() or srs.IsVertical():
        v_m = srs.GetTargetLinearUnits("VERT_CS")
        if v_m and v_m > 0:
            vertical, declared = unit_from_metres(_tidy(srs.GetAttrValue("VERT_CS|UNIT") or ""), v_m), True
    epsg = None
    for s in (horiz_srs, srs):  # (the positions' own code first: a compound system may have one of its own)
        code = s.GetAuthorityCode(None)
        if epsg is None and code and (s.GetAuthorityName(None) or "").upper() == "EPSG":
            epsg = int(code)
    name = srs.GetName() or "unnamed coordinate system"
    three = not srs.IsCompound() and srs.GetAxesCount() == 3
    return CrsUnits(name, epsg, horizontal, vertical, declared, wkt, bool(horiz_srs.IsGeographic()), three)


def _horizontal_part(srs):
    """The projected part of a compound CRS."""
    from osgeo import osr

    out = osr.SpatialReference()
    out.ImportFromWkt(srs.ExportToWkt())
    if out.StripVertical() != 0:
        return srs
    return out


def positions_and_heights(wkt: str) -> tuple:
    """(the positions' system as WKT, with its EPSG code where one is known; the height system's name; its unit).
    For grids: a combined system ("... + NAVD88 height (ftUS)") has no EPSG code of its own, and programs that ask
    a DEM for its code, Ridge among them, stop there (Fen's Mac, 261219)."""
    from osgeo import osr

    srs = osr.SpatialReference()
    if not wkt or srs.ImportFromWkt(wkt) != 0:
        return wkt, "", ""
    heights = unit = ""
    if srs.IsCompound():
        heights, unit = srs.GetAttrValue("VERT_CS") or "", _tidy(srs.GetAttrValue("VERT_CS|UNIT") or "")
        srs = _horizontal_part(srs)
    if not srs.GetAuthorityCode(None):  # named without its code: PROJ's own match, only when it is certain and alone
        sure = [m for m, confidence in (srs.FindMatches() or []) if confidence >= 90]
        if len(sure) == 1 and sure[0].GetAuthorityName(None) == "EPSG":
            srs = sure[0]
    return srs.ExportToWkt(), heights, unit


def _tidy(name: str) -> str:
    """GDAL's unit names in the plugin's words."""
    n = (name or "").strip()
    low = n.lower().replace("_", " ")
    if low in ("us survey foot", "foot us", "us foot", "foot_us"):
        return "US survey foot"
    if low in ("foot", "international foot", "ft"):
        return "foot"
    if low in ("metre", "meter", "m"):
        return "metre"
    return n
