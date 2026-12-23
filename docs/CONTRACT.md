# The files RidgePoints writes (the contract with Ridge)

Ridge reads these files; neither plugin imports the other. Change this only with Fen, and tell the
Ridge thread what changed.

## Version 6.1 *(Fen 261222; written from 0.8.9.5)*

Adds one layer to the GeoPackage, `dbh` (section 2): each tree's trunk as a circle. Nothing else changed, so a reader
of 6.0 reads 6.1 as it is.

## Version 6.0 *(Fen 261220; written by Ridge Points from its next build, 0.8.8)*

What a run writes now carries **two numbers**: `contract_version` (the major, an integer) and `contract_minor`
(an integer). The major goes up only when a reader must change to read the files; the minor goes up when
something is added that a reader may ignore. **A reader accepts any minor of a major it knows**, and ignores
layers, fields and roles it doesn't know. Version 5 (2026-12-06) had one number; everything added since without a
new number (the layer `crowns_outside`; the fields `crown_from` and `settings.area`; the names of 0.8.7.5 and
0.8.7.8) is part of 6.0, as written below. A reader that knows only 5 refuses 6, which is meant: its names are gone.

**What 6.0 changes, for a reader:**

1. **Find files by the list, never by their names.** `run_info.outputs` lists every file the run made: its role,
   its path relative to the GeoPackage's folder, its size and fingerprint. The names below are for people; they
   may change in any minor version without a word to Ridge. A reader that needs a file looks up its role.
2. **No computer's full paths.** `run_info.sources` gives each input's role and file name, and its path relative to
   the project folder when it is inside it (`null` when it isn't).
3. **New names and folders** (section 4): `Ridge Points to Ridge_<code>_<YYMMDD>.gpkg` in the project folder;
   `Lidar Air Scan_<code>/` (was `Lidar_<code>/`) and `Lidar Ground Scan_<code>/` (was `Lidar Scan_<code>/`), each
   with only its finished files on top and everything else in `backend/`.
4. **Two grounds**: the combined ground (airborne and ground scans blended: the one to build terrain from, as
   before) and the airborne ground alone; and in `backend/`, the combined minus the airborne (where the ground scans
   changed it).

### The roles in `run_info.outputs`

| Role | The file | Where (with a project folder) |
|---|---|---|
| `categories` | this GeoPackage | project folder |
| `ground` | the combined ground: airborne and ground scans blended (section 3) | `Lidar Air Scan_<code>/<code>_combined_ground.tif` |
| `ground_air` | the airborne scan's ground alone | `Lidar Air Scan_<code>/<code>_air_ground.tif` |
| `ground_change` | the combined ground minus the airborne ground (+: the ground scans raised it) | `Lidar Air Scan_<code>/backend/` |
| `cloud_air` | the airborne scan, labelled (section 1) | `Lidar Air Scan_<code>/<code>_air_scan_FINAL.copc.laz` |
| `cloud_ground` | the ground scans, merged, smoothed and labelled: **the one to read** (section 1) | `Lidar Ground Scan_<code>/<code>_ground_scan_FINAL.copc.laz` |
| `cloud_ground_all_points` | the same, every point before smoothing (trunks are measured on it) | `Lidar Ground Scan_<code>/backend/` |
| `scan_paths` | where each ground scan was walked (lines) | `Lidar Ground Scan_<code>/<code>_scan_paths.gpkg` |
| `ground_flags`, `ground_weight` | where the grounds disagreed; how much each counted | `Lidar Air Scan_<code>/backend/` |

Each entry: `{"role", "path", "bytes", "sha256"}`; `path` uses `/`. A role may be missing (no ground scans: no
`cloud_ground`; no airborne scan: no `cloud_air`, `ground_air` or `ground_change`). Without a project folder the
files are beside their sources, as before; the list still says where.

---

*Version 5 and its history, for files written before 6.0:*

**v5 in short** *(v5)*: files are `<site>_points.gpkg`, `<source>_points.copc.laz` and
`<site>_points_ground.tif` (were `_pcc`); a site may have several ground-based scans; trees have a
`method` (`traced` from the trunk up, or `canopy` from the state scan) and their TreeID is worked out
in 3D where the ground-based scans cover them; a `trunks` layer; buildings' roofs come from roofer
and their walls straight down from the roof's edge by default, with `building_wall_faces` and
`building_roof_steps` layers.

**Names since 0.8.7.5** *(261219; the version is still 5, as everything in the files is as it was)*. `<from>` is `airborne`,
`combined` (ground scans used too) or `scan` (ground scans alone):

| Was | Now |
|---|---|
| `<site>_points.gpkg` | `Ridge Points Categories_<site>_<YYMMDD>.gpkg`, in the project's own folder *(0.8.7.8, Fen 261220; 0.8.7.5 to 0.8.7.7: `Lidar_<code>/<site>_<from>_trees_and_buildings.gpkg`)* |
| `<site>_points_ground.tif` | `<site>_<from>_ground.tif` |
| `<source>_points.copc.laz` (a project's airborne scan) | `<site>_airborne_classified.copc.laz` |
| `<source>_points.copc.laz` (any other) | `<source>_classified.copc.laz` |
| `details/<site>_points_ground_flags.tif`, `_weight.tif`, `.json` | `details/<site>_ground_flags.tif`, `_weight.tif`, `_record.json` |

Below, the old names stand for the new ones. Ridge finds the file by itself under each of its names
since Ridge 0.100.0, the newest naming first and the latest date in it; earlier Ridge versions know `*_points.gpkg` only. Also new: the layer `crowns_outside`, and rasters carry the positions' system alone
(with its EPSG code), the height system's name in their metadata as `HEIGHT_SYSTEM`.

## Units and coordinates

- Every layer and raster uses **the same CRS as the scan**, written into the file.
- Heights and widths are in **the CRS's own units**. The unit is written in each GeoPackage layer's
  description (e.g. "Heights and widths in US survey feet") and in `run_info.units`.
- When a file declares no vertical CRS, the vertical unit is taken to be the horizontal one, and
  `run_info.vertical_unit_source` says `assumed`.
- A value that couldn't be measured is **empty (NULL)**, never a guess. The reason is in
  `run_info.notes` or the field's companion field.

## 1. Labelled point clouds

One per input cloud (the state scan and each ground-based scan), named
`<source name>_points.copc.laz` *(v5; was `_pcc`)*. The source is never changed.

**Where they are** *(0.8.1, 261212)*: when the panel has a project folder, the airborne scan's
labelled cloud is in `Lidar_<code>/` and the ground scans' in `Lidar Scan_<code>/`.

**The merged ground scans' names** *(0.8.4, 261215, Fen: "more descriptive names, making it clear which
the final one is")*: the scan engine's merged scans are `<code>_scan_unclassified.laz`; their labelled
cloud is `<code>_scan_classified_all_points.copc.laz` (every point of every scan), and beside it
**`<code>_scan_final.copc.laz`, the one to read**: the scan engine's smoothed copy of the merged scans (each
scan's noise taken out, one scan kept per 3 cm spot, no two points closer than half an inch), each point given
the class, TreeID, BuildingID and height above ground of the nearest point of the labelled cloud. Its walls are
about a third thinner (Farmhouse, 3-4 ft up: 4.7 in median against 6.9 in) and it has about 40% fewer points; points
moved about half an inch, so trunks and heights are measured on the every-point cloud. A ground scan that isn't the engine's keeps `<source>_points.copc.laz`, and gets
`<source>_final.copc.laz` only when the scan engine made a smoothed copy of it.
Until 0.8.3 the names were `<code>_scans.laz` and `<code>_scans_points.copc.laz` (no final cloud).
The labelled clouds' points and dimensions are as before; the final cloud has fewer points.
*(0.8.9.7)* With a boundary, every labelled cloud stops at it, except at buildings that cross it: their points go on up to
60 ft past the line. (Before, the final ground cloud wasn't cut at the boundary.) Names and dimensions are unchanged.
Without a project folder they are beside their sources, as before (or in the chosen output folder
when the source's folder can't be written). `run_info.sources` and the report give the paths.

- `HeightAboveGround` (extra dimension, float): the point's height above the blended ground, in the
  CRS's vertical unit. *(Written since v1; listed here from 0.8.1.)*

- `Classification` (ASPRS): 1 unclassified, 2 ground, 3/4/5 low/medium/high vegetation,
  6 building, 7 noise. *(From 0.8.3)* 1 is used for **upright structures that aren't buildings**
  (a fence, a freestanding wall: a thin, straight run of points standing from the ground to 8 ft in
  a ground-based scan); such points are never part of a tree (`TreeID` 0).
- `TreeID` (extra dimension, uint32): the tree each point belongs to; 0 = not a tree. The same tree
  has the same `TreeID` in every scan's labelled cloud. *(v5)* Where the ground-based scans cover the
  trees, it is worked out in 3D (each 1 ft × 1 ft × 3 ft cube of points takes the tree most of its
  points were grown into), so two crowns that interleave keep their own points, and every point of a
  tree, trunk to top, has its number (select one, select the tree). Elsewhere it is the state
  scan's crown outline, top to bottom as before. Low growth near a trunk that belongs to no tree is 0.
- `BuildingID` (extra dimension, uint32): the building a point belongs to; 0 = none.
- Classes: ground and noise as found in Step 1; points of a footprint at least half the minimum
  building height up are building (6); everything else above ground is vegetation by height above
  ground: low (3) under 0.5 m, medium (4) under 2 m, high (5) above. Cars and wires fall in the
  vegetation classes until a later lift sorts them; fences and walls tall and solid enough to be seen
  as upright runs are class 1 *(0.8.3)*.
- Later lifts add `ShrubID` the same way.

## 2. GeoPackage `<site>_points.gpkg` *(v5; was `_pcc`)*

### Layer `trees` (points, at the trunk)

| Field | Type | Meaning |
|---|---|---|
| `tree_id` | integer | Same number as `TreeID` in the clouds; kept from the previous run when the same tree is found again |
| (point) | | At the trunk's base when one was found, else at the thickest trunk at DBH, else under the crown's highest point |
| `ground_z` | real | Ground elevation at the trunk |
| `height` | real | Ground to the highest point |
| `canopy_width` | real | Average crown spread (diameter) |
| `canopy_width_max`, `canopy_width_min` | real | Longest and shortest spread; NULL if not measurable |
| `crown_base` | real | Height above ground where the crown starts; NULL if not measurable |
| `dbh` | real | Trunk diameter at `dbh_height`, in the CRS's units (feet for RDG: 1.5 = 18 in); NULL when no trunk was fitted |
| `dbh_height` | real | Height above ground the DBH was measured at (4.5 ft by default) |
| `dbh_fit` | real 0–1 | How well the circle fitted the trunk points (the thickest trunk's, for several) |
| `base_diameter` | real | Trunk diameter near the ground, at `base_height` (where a multi-stem tree is still one trunk); NULL when no base was fitted *(v3)* |
| `base_height` | real | Height above ground the base was measured at (2 ft by default) *(v3)* |
| `trunk_count` | integer | How many trunks the tree has (0 = none seen; 2+ = a multi-stem tree, whose `dbh` is then the equivalent DBH, √(Σ DBH²), at the thickest stem's position) *(v2)* |
| `confidence` | real 0–1 | How sure the plugin is that this is one whole tree: 0.35 × isolation (share of the crown's edge not touching another crown) + 0.25 × shape (how round) + 0.25 × support (share of the crown with state-scan points) + 0.15 × size (crown area against what its height suggests); × 0.7 when a crown keeps several trunks. Understory trees: 0.5 × `dbh_fit`. A documented score, not a probability |
| `trunk_found` | text | `traced` *(v5)* (followed from the trunk up), `stem` (canopy tree whose trunk was seen) or `under_top` (placed under the crown's highest point) |
| `understory` | integer 0/1 | 1 for a stem found with no crown of its own in the state scan |
| `edited` | text | NULL, or `merged` / `split` when a person merged or reassessed it in the plugin (its `confidence` is then 1) *(v2)* |
| `source` | text | The point cloud file(s) it came from |
| `method` | text | *(v5)* `traced`: followed from the trunk up in the ground-based scan(s), its crown grown in 3D from its trunk (kept only where the scans cover it well and the trunk traced cleanly); `canopy`: from the state scan's canopy (everywhere else, even inside the scans) |
| `forks` | integer | *(v5)* traced: stems starting higher up, at a trunk; NULL for canopy |
| `dbh_estimated` | integer 0/1 | *(v5)* traced: 1 when the DBH was read from the rings above and below `dbh_height` (vines or branches hid the trunk there) |
| `crown_from` | text | *(0.8.7.6)* `points`: the crown its points show; `trunk size`: closed canopy shared out round the trunks by DBH, an estimate |
| `trunk_sure` | integer 0/1 | *(v5)* traced: 0 for a short or partly hidden stem, or *(0.8.9.6)* one whose measured widths swell going up as no trunk's do (kept as its own tree so a neighbour's crown can't take it); NULL for canopy |

A traced tree's `confidence` *(v5)* is the scan's coverage at the trunk × how cleanly it traced (good
rings, out of 8); its `height` and widths are from its own points; `crown_base` is NULL for now. Several
stems are one tree only where the scan shows the trunk they grow from below them; its `dbh` is then
√(Σ DBH²) as before.

### Layer `dbh` (polygons) *(6.1)*

The same trees as round circles, as wide as their trunks: centred on the tree's point in `trees`, `dbh` across, with
the same fields and values as that point. A tree with several stems has one circle, of its equivalent DBH. **A tree
whose `dbh` is NULL has no circle**, so there are usually fewer circles than trees. (72-sided polygons, within 0.1 %
of the radius: read `dbh`, not the polygon's width.)

### Layer `trunks` (3D lines) *(v5)*

Each traced tree's trunks, up their centres, at real elevations: `tree_id`, `kind` (`ground`: a stem
from the ground; `fork`: a stem starting higher up, at a trunk), `dbh` (the tree's). For drawing the
trunks in Ridge and Blender.

### Layer `crowns` (polygons, same `tree_id`)

### Layer `crowns_outside` (polygons) *(0.8.7.5)*

Parts of crowns that reach in from trees standing outside the boundary. No `tree_id`: they aren't counted as trees.

### Layer `stems` (points)

*(v5)* Now each traced tree's stems at breast height (`kind` dbh, `role` trunk). The fields below are
as before; the other roles aren't written any more.

`tree_id` (0 when it isn't part of a recorded tree); `kind` *(v3)*: `base` (near the ground) or `dbh`
(at breast height); `measured_at` *(v3)*: height above ground of the fit; `diameter`, `fit` *(v3; were
`dbh`, `dbh_fit` in v2)*; `points` (how many points lie on the circle); `role`: `base` or `trunk` (of
tree_id), `under crown` (a thin stem under tree_id's crown: sapling, low branch or shrub stem, not
counted as a tree), `understory tree`, `too short`, `at building`, `not under a tree`. For checking the
trees; Ridge needn't read it.

### Layer `edits` (table) *(v2)*

The tree edits a person made in the plugin (merge, reassess), oldest first: `kind` (`merge` /
`split`), `points` (JSON: where each tree stood when edited, so a re-run finds them again), `parts`,
`seeds` (JSON: points to split at), `made_at`, `note`. Every run re-applies them after finding the
trees. Ridge needn't read it.

### Layer `run_info` (table, one row per run)

| Field | Meaning |
|---|---|
| `contract_version` | The contract's major version: 6 *(it said "this document's version (1)" here until 6.0; it was 5)* |
| `contract_minor` | *(6.0)* The minor version: 1 since 0.8.9.5 (0 before) |
| `outputs` | *(6.0)* JSON: every file the run made, `[{"role", "path", "bytes", "sha256"}]`, paths relative to the GeoPackage's folder (the roles: section "Version 6.0") |
| `plugin_version` | RidgePoints version |
| `run_at` | Date and time (ISO 8601) |
| `sources` | Each input file with its role: `state`, and `scan1`, `scan2` … for the ground-based scans *(v5)*. *(6.0)* `[{"role", "name", "path"}]`: the file's name, and its path relative to the project folder or `null`; no full paths |
| `crs` | The CRS: the map projection's EPSG code first, then the name (which may go on to a height system) |
| `units` | e.g. "US survey foot" |
| `vertical_unit_source` | `declared` or `assumed` |
| `settings` | The settings used (JSON). *(0.8.7.8)* `area`: the boundary the run kept to, `{"wkt", "acres"}` in the results' CRS, or null when the whole scan was looked at |
| `notes` | What was skipped, removed or assumed, in plain words |

### Layer `buildings` (polygons)

Footprints with `building_id`, `ground_z` (ground just outside the footprint), `roof_z` (highest
point), `eave_z` (typical roof edge): elevations, not heights. Also `area` (square CRS units).
*(`area` added 2026-12-05.)*

*(v4)* Where the building's shell was found, the footprint is the **walls' outer faces**, not the
roof's outline, and:

| Field | Type | Meaning |
|---|---|---|
| `footprint_from` | text | `roof_edge` *(v5, the default)*: walls straight down from the roof's edge, so the footprint is the roof's outline (from the state scan's roof points) and `overhang` is 0; `walls` (experimental): the walls the ground-based scan saw, the roof reaching past them; `roof`: no roof faces could be made (roofer not installed, or too few roof points): the roof's outline as before; `scan_walls` *(0.8.3)*: found from the ground-based scan's walls where the airborne scan has no roof (a building newer than the airborne scan): the footprint is the walls' outer faces; `drawn` *(0.8.3)*: drawn by the person; it replaces any found building it overlaps |
| `roof_from` | text | *(0.8.3)* Where `roof_z` comes from: `airborne` (the airborne scan's roof points), `scan` (the ground-based scan's own points on the roof), `not seen` (no roof points: the building has no roof faces, and `roof_z` = `eave_z` = the walls' top, never a guess), *(0.8.4)* `walls` (the roof wasn't seen, but two opposite walls rise to a peak: two pitched faces from the eaves to a ridge at the gables' peak; `eave_z` is the lower walls' top) |
| `overhang` | real | How far the roof reaches past the walls (measured where a wall was seen, else 1.5 ft); NULL with no shell |
| `confidence` | real 0–1 | NULL with no shell |

### Layer `building_walls` (lines) *(v4)*

One line per straight wall, along its **outer face**, drawn with the building on its left
(counter-clockwise round the building); the thickness goes inward. Consecutive `wall_id`s meet at
corners (the last meets the first).

| Field | Type | Meaning |
|---|---|---|
| `building_id`, `wall_id` | integer | `wall_id` from 1 round each building |
| `base_z` | real | Ground at the wall (its lowest point along it) |
| `top_z` | real | The roof's edge over it (eaves) |
| `peak_z` | real | The highest roof over it: above `top_z` for a gable end, whose wall rises to the roof |
| `thickness` | real | Default 0.5 ft for now |
| `thickness_measured` | integer 0/1 | 0 for now |
| `seen` | real 0–1 | Share of its length the ground-based scan saw (0 = inferred from the roof) |
| `confidence` | real 0–1 | |

### Layer `building_wall_faces` (polygons with Z) *(v5)*

Each wall's outer face in 3D, from the ground (`base_z`) up to the roof's underside along it (a gable
end rises to its peak; a wall under a lower roof stops at it): `building_id`, `wall_id` (as in
`building_walls`), `seen`. With these and the roofs a building is closed.

### Layer `building_roof_steps` (polygons with Z) *(v5)*

Vertical faces where two roof faces meet at different heights (a higher roof's edge over a lower
one): `building_id`, `step_id`.

### Layer `building_roofs` (polygons with Z) *(v4)*

*(v5)* The faces come from roofer (TU Delft) on the state scan's roof points, then are checked against
the points: trimmed to the roof's outline, faces the points don't support merged into their
neighbour, and the edges between roof levels moved to where the points change level.

One planar roof face per row, its corners at their real elevations (the eaves' overhang included).

| Field | Type | Meaning |
|---|---|---|
| `building_id`, `face_id` | integer | |
| `kind` | text | `pitched` or `flat` |
| `slope` | real | Degrees from horizontal |
| `aspect` | real | Degrees clockwise from north, the way the face drains |
| `confidence` | real 0–1 | Share of the roof the fitted faces explain |

*Later*: `building_openings` (windows and doors on each wall).

### Later: `shrubs`

Polygons with `shrub_id`, `ground_z`, `height`.

## 3. Ground (optional)

*(6.0)* Two grounds: `ground` (`<code>_combined_ground.tif`, the blend described here: build terrain from it) and
`ground_air` (`<code>_air_ground.tif`, the airborne scan's ground alone, as gridded for the blend); and
`ground_change` in `backend/` (combined minus airborne; 0 where only the airborne ground was used). Same grid, CRS
and units. Without an airborne scan there is only `ground`.

`<site>_points_ground.tif` *(v5; was `_pcc`)*: the blended ground (Step 1), same CRS and units, with
`details/<site>_points_ground_flags.tif` marking where the scans disagreed *(0.8.1: in the `details`
folder beside it, with the weight raster and the run's record; it was beside the ground)*. *(v5)* The state scan's own ground
class is used as it comes (SMRF only when it has none); the ground-based scans' ground is found with
SMRF and blended in.

## 4. The folders *(6.0, Fen 261220; 0.8.1 to 0.8.7.8 below)*

With a project folder and code chosen in the panel. In each folder, the files on top are the ones a person opens;
`backend/` is Ridge Points' own and may be emptied after a run. **Readers find files through `run_info.outputs`**;
these names are for people.

```
Ridge Points to Ridge_<code>_<YYMMDD>.gpkg   section 2 (the latest date is the latest run)
Drawn Buildings_<code>.gpkg                  a person's drawn buildings (not a result)

Lidar Air Scan_<code>/
  <code>_air_scan_FINAL.copc.laz      the airborne scan, labelled (cloud_air)
  <code>_combined_ground.tif          the combined ground (ground): build terrain from this
  <code>_air_ground.tif               the airborne ground alone (ground_air)
  *.qml                               the look QGIS opens each file with
  README.txt
  backend/                            the change map (ground_change), flags, weight, the run's record, working files

Lidar Ground Scan_<code>/
  <code>_ground_scan_FINAL.copc.laz   the ground scans, merged, smoothed, labelled (cloud_ground): THE ONE TO READ
  <code>_scan_paths.gpkg              where each scan was walked (scan_paths)
  *.qml                               QGIS style files for the clouds (the default one, and by class, tree, scan, colour)
  README.txt
  mesh/, splat/                       when asked for
  backend/                            every point (cloud_ground_all_points), the scans unclassified and smoothed,
                                      each scan on its own, scans not placed, the quality maps, working files
```

Ridge should read nothing from `backend/` but what `run_info.outputs` points to there.

### Before 6.0 *(0.8.1, 261212)*



With a project folder and code chosen in the panel, everything is in two folders inside it. The
files in each folder itself are the ones to use; the subfolders can be ignored.

```
Ridge Points Categories_<code>_<YYMMDD>.gpkg   section 2 (0.8.7.8; in Lidar_<code> before)

Lidar_<code>/
  <code>_points_ground.tif        section 3
  <airborne>_points.copc.laz      section 1
  README.txt                      what each file is
  details/                        ground flags and weight, the run's record
  working/                        made on the way; may be cleared by the person at any time

Lidar Scan_<code>/
  <code>_scan_final.copc.laz      THE ONE TO READ: the smoothed scans, labelled (section 1) (0.8.4)
  <code>_scan_classified_all_points.copc.laz   labelled, every point of every scan (0.8.4)
  <code>_scan_unclassified.laz    the ground scans, placed and merged, as measured, not classified
  <code>_scan_smoothed_unclassified.laz   for looking at (the mesh and splat are made from it)
  <code>_scan_paths.gpkg          where each scan was walked
  *.qml                           QGIS style files for the clouds
  README.txt
  scans/                          each scan on its own (when there are several)
  quality/                        the quality map's rasters
  mesh/, splat/                   when asked for
  working/                        made on the way; may be cleared
```

Ridge should read nothing from `working/`: it can be empty.
