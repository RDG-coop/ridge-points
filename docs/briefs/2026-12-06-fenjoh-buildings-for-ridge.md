# Brief: buildings from the point cloud, as IFC walls, roofs, windows and doors

*Ridge-PCC, 6 Dec 2026. For the Ridge thread. Fen asked for this so Ridge can prepare while
Ridge-PCC builds the floor plans.* **Updated the same day: walls, roofs and outlines are built
(Ridge-PCC 0.6.0, contract v4, `docs/CONTRACT.md`); windows and doors are next. The tables below
are now the contract.**

## In one paragraph

Fen wants the house and barn in his scans built automatically as real, editable Bonsai building
elements: **IfcWall, IfcRoof, IfcWindow, IfcDoor**. Ridge-PCC will find the shapes (wall lines with
height and thickness, roof faces, openings) and write them into its GeoPackage as ordinary layers.
**Ridge builds the IFC elements from them**, because Ridge already has IfcOpenShell, owns the IFC and
the design states, and Bonsai edits what Ridge writes. Ridge-PCC never writes IFC. This keeps the
rule from Ridge's first brief: the plugin writes ordinary files, Ridge reads them, neither imports the
other's code.

## Why this looks doable on RDG's sample

A slice of the ground-based scan 3–8 ft above the ground comes out almost as a floor plan: every
outside wall of the house is a crisp line, with breaks where windows and doors are (glass returns
almost nothing). Some inside walls show faintly through the windows. The barn's walls are equally
clear. The state scan sees the roofs well from above. Nothing open-source does this end to end for
outside scans (Cloud2BIM is built for indoor scans storey by storey; roofer/3DBAG does roof shapes
from aerial lidar but no walls or openings, and outputs CityJSON), so Ridge-PCC fits its own walls,
roof planes and openings.

It also fixes today's `buildings` outlines: they come from the roof seen from above, which overhanging
trees distort (the barn's is visibly off). Where the walls are seen, the footprint will come from them.

## What Ridge-PCC writes (contract v4)

All in `<site>_pcc.gpkg`, the CRS of the source cloud, elevations absolute in its vertical unit (US
survey feet on RDG's scans; the GeoPackage's `run_info` says which), like every other layer.

**`buildings`** (polygons, as today, fields added)

| Field | Type | Meaning |
|---|---|---|
| `building_id` | integer | As today; kept across re-runs by location (as trees are) |
| `footprint_from` | text | `walls` (outer faces of walls seen in the ground scan) or `roof` (roof outline from above, as today) |
| `ground_z`, `eave_z`, `roof_z` | real | As today |
| `overhang` | real | How far the roof reaches past the walls |
| `confidence` | real 0–1 | |

**`building_walls`** (lines, new) — one line per straight wall, along its **outer face**, drawn with
the building on its left (counter-clockwise round the building); the wall's thickness goes inward.

| Field | Type | Meaning |
|---|---|---|
| `building_id`, `wall_id` | integer | `wall_id` unique within the building |
| `base_z`, `top_z` | real | Bottom (ground at the wall, lowest end) and top (eaves above it) |
| `peak_z` | real | Highest roof over it: above `top_z` on a gable end, whose wall should rise to the roof |
| `thickness` | real | Measured where both faces are seen, otherwise a default |
| `thickness_measured` | integer 0/1 | |
| `seen` | real 0–1 | Share of the wall's length the scan actually saw |
| `confidence` | real 0–1 | |

**`building_roofs`** (polygons with Z, new) — one planar roof face per row, vertices at their real
elevations (eaves overhang included).

| Field | Type | Meaning |
|---|---|---|
| `building_id`, `face_id` | integer | |
| `kind` | text | `pitched` or `flat` |
| `slope` | real | Degrees from horizontal |
| `aspect` | real | Degrees clockwise from north, the way the face drains |
| `confidence` | real 0–1 | |

**`building_openings`** (lines; next, contract v5) — the opening's width along
its wall's outer face.

| Field | Type | Meaning |
|---|---|---|
| `building_id`, `wall_id`, `opening_id` | integer | |
| `kind` | text | `window`, `door`, or `opening` (unsure) |
| `sill_z`, `head_z` | real | Bottom and top elevation |
| `confidence` | real 0–1 | Doors will be the least sure: a closed door looks like wall in lidar |

The labelled clouds keep `BuildingID` as today. Building edits (merge, redraw a wall, mark a door) may
follow later in the same pattern as tree edits (`edits` table, re-applied by location).

## What Ridge would build (suggested; Ridge's choice)

- **Where**: the existing site: an `IfcBuilding` per `building_id` under the `IfcSite`, one
  `IfcBuildingStorey` (ground), elements marked existing (`Pset_*Common.Status = EXISTING`), in the
  base design state like other existing conditions.
- **Walls**: `IfcWall` built the way Bonsai's own wall tool builds them (an axis, an extruded body and
  an `IfcMaterialLayerSetUsage` with the thickness), so Bonsai treats them as editable parametric walls.
  IfcOpenShell's API has what Bonsai uses (`geometry.create_2pt_wall`, material layer sets, and
  `geometry.connect_path` to join walls at the corners, consecutive `wall_id`s round a building
  meeting end to start); Ridge's assemblies (0.26, `IfcMaterialLayerSet` types) could supply a default "existing
  wall" type.
- **Roofs**: an `IfcRoof` aggregating one `IfcSlab` (ROOF) per roof face, each a planar face given a
  default thickness.
- **Openings** (second step): an `IfcOpeningElement` voiding the wall (`IfcRelVoidsElement`) and an
  `IfcWindow` / `IfcDoor` filling it (`IfcRelFillsElement`), sized from `sill_z`, `head_z` and width.
- **Units**: the GeoPackage is in the CRS's units (US survey feet); Ridge converts as for any GIS
  intake (new projects are in international feet with the 2 ppm in IfcMapConversion).
- **Re-import**: the `building_id`s are stable across runs. Suggest Ridge records the source id and
  run on each IfcBuilding (a `Ridge_*` property, declared in `profile.py`) so a re-import updates
  buildings nobody changed and leaves alone (and flags) any Fen has edited in Bonsai.
- **Confidence**: worth showing (or a "check this" mark) on low-confidence walls, roof faces and
  especially doors.

## What Ridge can prepare now

1. Read the existing layers if not done yet: contract v3 (`docs/CONTRACT.md` in ridge-pcc) has
   `trees`, `crowns`, `stems`, `buildings`, `edits`, `run_info`, and the labelled clouds with
   `TreeID` / `BuildingID`.
2. The IFC side of buildings with made-up input: a function that takes a footprint, wall lines (outer
   face, height, thickness), roof faces and openings and writes the IfcBuilding, walls, roof and
   openings above, checked by `tools/validate_ifc.py` and opened in Bonsai (walls editable with
   Bonsai's tools).
3. Where these land in both apps' panels and layer/collection trees (`naming.py`, `panel.py`), and
   how existing buildings sit with design states.

## Open points (for Fen and the Ridge thread)

- Existing buildings in the base state only, or also something a design can change (demolish, add)?
- A default wall type and roof thickness: RDG's office library, or plain defaults?
- Inside walls: only where seen through windows, so partial. Suggest leaving them out at first.
- Sample output from RDG's house and barn: `home_pcc_0.6.0_sample.gpkg` (Fen has it). The house:
  14 walls, 8 roof faces; the barn: 4 walls, a gable; a third building is left as its roof outline.
- Gable ends: `peak_z` above `top_z` means the wall should be extended to the roof (Bonsai can do this).
