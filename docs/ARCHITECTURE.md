# Ridge Points Architecture

Regenerative Design Group | 10 Dec 2026 (261210) | covers Ridge Points 0.8.0

This document is the design as it is now, and why. It follows the form of Ridge's own
architecture document (`fenjoh/ridge`, `docs/ARCHITECTURE.md`). Each part is marked:

- **Built**: in the code, with automated tests.
- **Partial**: some of it is built; the rest is noted.
- **Planned**: agreed direction, not built yet.
- **Open**: a question still to decide.

Other documents: `docs/CHANGELOG.md` (what each version did), `docs/DECISIONS.md` (every decision),
`docs/DESIGN.md` (how ground, buildings and trees are found, in detail), `docs/CONTRACT.md` (the
files Ridge reads), `docs/SCANNING-TECHNIQUE.md` (how to make good scans in the field),
`engine/docs/` (the scan engine's own decisions D1 to D39 and its lab notebook).

---

## 1. Summary

Ridge Points takes **raw lidar** and hands Ridge **a located, aligned, coloured and classified
set of point clouds**, with the trees, buildings and ground found in them.

```
ground-based scans (Raven recordings)  ─┐
airborne scan (state or USGS lidar)    ─┼─▶ Ridge Points ─▶ ordinary files ─▶ Ridge ─▶ the IFC
other clouds (LAZ, E57, heritage sets) ─┘                                        (QGIS, Blender)
```

Until 0.8 this was two projects: the **scan pipeline** (raw recording to a placed, merged cloud;
in the `studio` repository) and **RidgePoints** (a QGIS plugin that finds ground, buildings and
trees). Fen, 261210: "I think it should be one plugin". From 0.8 they are one repository, one
panel and one workflow.

Where it stands (0.8.0): the two halves are joined and run as one chain on Ubuntu. Building
scans is the engine's work; finding objects is the core's. **The Mac and Windows installs of the
engine are unproven**: proving them is the purpose of 0.8.

## 2. Goals and principles

The goal (Fen, 261210): a perfectly located and aligned set of point clouds, perfectly
classified and coloured, with a tight mesh and a realistic splat, as a digital twin in Blender.
That level may not be reachable; **the system works toward it and makes clear where it falls
short.**

### 2.1 Principles of the design

1. **One-way handoff to Ridge.** Ridge Points writes ordinary files; Ridge reads them. Neither
   imports the other's code. Ridge Points works without Ridge installed.
2. **Source data is never changed.** Raw recordings and source clouds are only read. Outputs go
   beside them or in a chosen folder.
3. **Move and rotate only in plan; heights may be corrected along the walk.** Handheld scans
   are accurately dimensioned in plan (Fen, 261210), so in plan a scan is only ever moved and
   turned: nothing is scaled, skewed or warped. Height is different: it wanders slowly with
   distance walked (Fen: "it seems to warp a little vertically over long distances"). So the
   height may be corrected, in this order: one offset for the whole scan; then the path's own
   height along the walk (§5.3); a smooth shear last. **Walls staying plumb is the test** every
   placement and correction must pass (`plumb.py`).
4. **Tiers: the cheapest automatic method first.** Wherever something can fail (placing a scan,
   merging two), try the cheapest automatic method, then a more careful one, and **Fen's
   transform points last**. Each tier is judged strictly on its own.
5. **Refusing is a normal outcome.** A wrong placement looks right in a picture and poisons
   everything after it; a refusal costs two clicked points. Every result records which tier
   produced it and what the earlier tiers said.
6. **The ground-based scan wins where its data is good** (Fen, 261210). It is newer than the
   airborne scan: grading, cleared trees and new or removed buildings show in it first. The
   airborne scan fills in where the ground-based scan is thin or absent.
7. **The airborne scan is the site's reference for position.** Ground-based scans are moved to
   it, never the reverse, using only what still agrees between them (§5.2).
8. **Classify before smoothing.** Only stray points are removed before classification. Smoothing
   moves points, so it comes after, and only on points classed as building.
9. **Runs anywhere, without a graphics card.** Every stage of the main workflow runs on a
   processor alone, on a Mac or Windows laptop. A graphics card only speeds things up (splats are
   the exception). The same job can run on a bigger machine.
10. **Restartable.** A long run is left overnight. If it stops, the same command picks up where
    it left off (§7).
11. **Tiling leaves no trace.** Where a stage works through a scan in tiles to save memory, the
    result must equal the untiled result (§7.3).
12. **Feet in everything a person sees**; the engine computes in metres.

### 2.2 Claims to reality (RDG, 261212)

When two sources disagree about where something is or how high, the one higher in this list is
taken as true:

1. **A professional survey.**
2. **Emlid GPS with RTK and a "FIX" solution.**
3. **The state's airborne lidar.**
4. **RDG's own ground-based lidar scans.**

So where the airborne lidar and Emlid points disagree, **the Emlid points win**. This order is what
the reference ground (§5.2) is built from, and what every placement and height step is judged
against.

**Recency, and what each source is trusted for (Fen, 261212).** An older source is not a good
claim to reality where the ground has been regraded since: that is why Emlid points rank so
high, since they and the ground-based scan are both current by definition. And a ground-based
scan is trusted in two different ways: **its shape can be trusted highly; its vertical position
cannot.** So the scan supplies the shape of the ground as it is now, and the sources above it
supply where that shape sits in height. Measured at Newbuild site: the 2024 airborne ground missed
the Emlid points by up to 5 ft (the site was regraded after the flight), while the scan, given
one height offset, missed them by a typical 0.5 ft.

### 2.3 Working principles (Fen's list, from Ridge §2.1; checked before writing anything)

1. **Leverage existing components**: PDAL, GDAL, QGIS, KISS-ICP, Open3D, GTSAM, roofer and their
   defaults before new code.
2. **Verify headless before sending**: all test suites, real scans where it matters, and
   pictures of the results.
3. **Object-oriented where there is identity or state** (sites, sources, scans, stages, jobs,
   placements, reports); plain functions for calculations. Existing modules are converted as
   they are touched.
4. **Consistent naming** between the panel, the layers and the files.
5. **Never fail silently.** Say what went wrong, was skipped or was removed, in plain words,
   with how many and why. Never write a made-up value.
6. **Derived data flows one way.**
7. **Every reported bug gets a test** that reproduces it before it is fixed.
8. **Status shows actual status**: a real percentage and what is happening.
9. **Check in before any major rewrite**, with options and a recommendation.
10. **Every control has hover text.**
11. **Nothing is done again unless what it depends on changed.**
12. **Units are explicit.** The US survey foot is never confused with the international foot.

## 3. Platform and reused systems

Baseline: QGIS 3.34 to 4.x (Fen: 4.2.3 on Python 3.12), macOS on Apple silicon first, Windows
second, Ubuntu for large runs (a workstation).

| System | Used for | Where it runs | Licence |
|---|---|---|---|
| PDAL | Reading, cleaning, ground (SMRF), gridding, labelled clouds | core (QGIS's Python) | BSD |
| GDAL | Rasters, GeoPackages, CRS | core | MIT |
| numpy, scipy | All arithmetic | core and engine | BSD |
| roofer (TU Delft) | Roof faces | separate program, installed from the panel | GPL-3.0 (run as a program) |
| KISS-ICP | The walking path from lidar | engine | MIT |
| Open3D | Registration, normals | engine | MIT |
| GTSAM | Path correction (pose graph) | engine | BSD |
| PCL tools | Smoothing (moving least squares) | engine, optional | BSD |
| rosbags, laspy, pyproj, pye57, Pillow | Reading recordings and clouds, writing LAZ | engine | MIT / BSD / Apache |
| RTKLIB | GNSS post-processing | engine, optional | BSD |
| Brush, gsplat, COLMAP | Splats and camera refinement | engine add-ons (§5.6) | Apache / BSD |

**The engine's dependencies are permissive only** (MIT, BSD, Apache; engine decision D3). The
QGIS plugin is GPL, as every QGIS plugin is.

**RayStudio's files are only read** (bags, calibration, GNSS logs). Its programs are never
opened, decompiled or modified (engine decision D1).

## 4. System architecture

| Part | What it is | Where it runs | Status |
|---|---|---|---|
| `core/src/points_core/` | **The core**: finding ground, buildings and trees. Pure Python on numpy, scipy, GDAL and PDAL. No QGIS imports. | Inside QGIS, or anywhere | Built |
| `engine/src/points_engine/` | **The engine**: everything heavy about points: building a scan from a recording, placing, merging, cleaning, and the add-ons (splats, mesh). A stand-alone program with its own Python environment. No QGIS imports. | Its own environment, on a laptop or on a workstation | Built on Ubuntu; **Mac and Windows unproven** |
| `qgis/ridge_points/` | **The plugin**: the panel. Thin: inputs in, jobs started, progress shown, layers out. | QGIS | Built (Scans section: Partial) |

Rules between them:

- **The core never imports the engine.** The plugin must work for finding trees and buildings
  on clouds someone already has, with no engine installed.
- **The engine may use the core**, so a whole site can run headless in one go.
- **The plugin talks to the engine through files**: it starts the engine as a separate program
  on a job folder and reads the job's record (§7.2). This is what lets the same job run on the
  laptop or on a workstation.
- **The engine serves other projects.** Not Travel (heritage scan datasets for VR) uses the same
  engine with its own kind of source (§4.2).

### 4.1 Why the engine is separate

QGIS's own Python cannot install KISS-ICP, Open3D or GTSAM from a plugin zip. So the engine is
installed once, from the panel, into its own folder (as roofer is), and run as a program.

### 4.2 The engine's objects

| Class | What it is |
|---|---|
| `Source` | Something points come from. Kinds: `RavenRecording` (a RayStudio project folder), `PlainCloud` (LAZ, LAS, E57, PLY, text), `AirborneScan` (Planned), `HeritageDataset` (registered lidar plus posed photos; Planned, for Not Travel). A source says what it has (lidar, photos, GNSS, a path) and so which stages apply. |
| `Stage` | One step with a name, the stages it reads, the folder it writes, the numbers it reports, and what it needs (memory, optional programs). Stages are **registered in one table**; the runner runs whatever is registered, so a new stage is one class and one line. |
| `Job` | One run of a list of stages on one work folder: what would run, running it, the record of it. |
| `JobRecord` | `job.json` in the work folder: each stage's state, times, key numbers, the failure if any. What the panel reads. |
| `Scan` | One source's work folder and its results. |
| `Placement` | Where a scan sits: the transform, the method (tier) that produced it, and its evidence. Every scan keeps its own, so scans can later be adjusted together (§5.2). |
| `Site` (Partial) | Several scans, an airborne scan, the project CRS, the merge, the outputs. |
| `Product` (Planned) | An add-on made from a finished site: a splat, a mesh. |

A **source decides where it joins the workflow**. A Raven recording starts at ingest. A heritage
dataset arrives already registered, with photo positions, so it skips the path and placement and
joins at colouring, cleaning and splats.

## 5. The workflow

**The rule (Fen, 261212).** Look at the scan and its GPS first. Run the least that fixes it, from
what needs no person, and test. If it is good, stop. If not, try the next step by itself. Only
at the end ask a person. The steps fall in three classes, and that is their order:

1. **From the scan's own evidence**: the places its walk returns to, its walls being plumb.
2. **From an outside reference, automatically**: each judged on data it did not use, and each
   able to refuse itself.
3. **Imposed by a person**: transform points, the tight shear, choosing surveyed points. Asked
   for up front where it can be known up front (Assess), otherwise only at the end.

| Step | What | Class | Status |
|---|---|---|---|
| 0. Assess | Without running anything: does each recording have GPS, how good (plain, float, RTK fixed), how long was the walk; is each scan in the project's system; what will be needed from a person | - | Built 0.8 (`points_core.assess`, the panel's "Assess the scans") |
| 1. Build | The walking path, the coloured points, strays out | - | Built |
| 2. Check itself | Doubled areas; walls plumb | 1 | Built (reported) |
| 2a. Path correction from returns | When the walk doubles itself by more than 1 ft where it returns; kept only if walls and ground seen twice agree at least as well, and the rebuilt walk's returns better | 1 | On by default; a tick box (Advanced) |
| 2b. Level by the walls | When the walls agree with each other that the whole scan leans (each half of the scan leans the way the whole does), it is turned as one body until they stand plumb. Judged by surveyed points when there are any, else by the reference ground. Newbuild site: walls 0.48 to 0.27 deg, miss at 18 Emlid points RMS 0.74 to 0.66 ft; the Woodland barn refuses (its halves disagree) | 1 | Built 0.8 (`level`) |
| 3. Place in plan | Fit to airborne buildings, then GPS, then match onto a placed scan | 2 | Built |
| 4a. Height: one offset | From the reference ground. Always | 2 | Built |
| 4b. Height along the walk | When the walk's height wanders more than 1.5 ft | 2 | Built |
| 4c. Loose shear | Follows only what is wider than about 100 ft; keeps the scan's own grading | 2 | Built |
| 4d. Points shear | When surveyed points were given: the scan's ground onto them, its shape kept between (RDG's Emlid process) | 2, with a person's points | Built 0.8 |
| 5. Transform points | When nothing placed the scan in plan | 3 | Built; asked for up front by Assess |
| 5. Tight shear | Presses the scan's ground onto the reference at fine detail | 3 | Built 0.8; a check box, off |
| 5. Leave out doubled passes | Where a walk returns and its second pass disagrees by more than 1.5 ft, the second pass is left out and the points built again. Removes data; refuses above 40 % of the walk | 3 | Built 0.8 (`cut_drift`); a check box, off |
| 6. Merge, classify | Then smooth buildings | - | Built (smoothing after classifying: Planned) |

"Good" means: the next step refuses itself, the walls are as plumb as they were, and the report
says what share of the ground is within 1 ft of the reference.

**What each site needed** (261210 to 261212):

| Site | In plan | Height | Result |
|---|---|---|---|
| Courtyard (5 min, GPS, airborne tile with buildings) | fitted to airborne buildings | one offset; the rest refused themselves | 93 % of ground within 1 ft |
| Newbuild site (no GPS; regraded since the 2024 flight; 26 Emlid points) | Fen's transform points (1.1 in) | one offset; everything else refused itself | typical miss 0.5 ft at the Emlid points; the airborne ground itself misses them by 1.3 ft and up to 5 ft |
| Woodland barn (13 min, no GPS) | Fen's transform points | offset, height along the walk, loose shear | 41 %, then 68 %, then 72 % within 1 ft; walls unchanged |
| Coastal (GPS, tile without buildings) | GPS | offset, height along the walk | 40 % to 46 % within 1 ft; position in plan rests on GPS |
| Longwalk (32 min, 30 million points) | GPS | DEM height refused (the walk drifts: 25 of 26 returns doubled, up to 27 ft) | needs path correction; 1 h 48 min and 23.7 GB at its largest stage |

### 5.1 Inputs and coordinates

- **Ground-based scans**: Raven recordings (lidar, motion sensor, two fisheye cameras, GNSS that
  may be absent, plain or RTK). Built.
- **The airborne scan**: state or USGS lidar. It is the position reference (principle 7) and
  sees roofs and canopy, which a ground-based scan does not. Built (as a file the person
  supplies).
- **Download for the boundary** (Built 0.8, not yet checked against the live service): the box of
  the boundary (or of the map as shown) is sent to the USGS product search; the collections that
  cover it are listed newest first with their date, tiles and size; the chosen one's tiles are
  downloaded into `Lidar Airborne_<code>` (`points_core.airborne`; the engine's `fetch_3dep` does
  the same for a scan built without the panel). Only the box is sent. A state's own newer lidar
  may not be in USGS: the date is shown so a person can tell. Run converts and merges the tiles.
- **Roofs from an airborne scan without a building class** (Built 0.8): many state tiles have
  ground but no building class. `align_3dep.find_roofs` finds roofs by shape (raised, single
  returns, flat point by point, patches of 25 m2 or more) so walls can still be fitted to
  outlines. On Coastal it finds the house and barn, and the fit moves Farmhouse 1.6 m and 1.55 deg;
  the acceptance rules refuse it (walls 11 % closer; 30 % needed) and are left as they are.
- **Ground-based scans only** (Partial): allowed, with weaker placement, treetops and roofs; the
  quality map says so. Today the core needs an airborne scan.
- **The project CRS** (Partial): one per site, a pulldown in the panel that defaults to the QGIS
  project's CRS; systems in degrees are refused; the height datum is asked for (Fen, 261210).
  Everything is converted on the way in, heights included: ground-based scans arrive in metres,
  and airborne scans vary and sometimes need their heights scaled. Today the core **checks**
  units (`checks.py`); what differs is converted first, in copies (`inputs.py`: Built 0.8.7.3).
- **Dates**: every scan carries its date. Airborne lidar may be years old and flown leaf-off.

### 5.2 Placing and merging (engine)

**On the map**, cheapest first: fit to airborne lidar (walls to building outlines, ground to
ground; never a 3D fit, because airborne lidar sees roofs and the scanner sees walls), then
airborne height only, then GNSS. The scanner's own GNSS is poor (44 % of fixes are junk; heights
off by metres), so the fit to airborne lidar wins where it exists. A height from a DEM goes on
top when it agrees over the whole scan.

**Height.** The scanner's GPS heights are wrong by many feet, and Fen's transform points carry
no height at all. So the height always comes from the airborne scan's ground, as one offset,
judged on its own: at least 1,000 ground points compared, the middle half of their differences
within 0.5 m. Built for GPS-placed scans (`align3dep`) and, from 0.8, for scans placed by
transform points (`tiesheight`). Seen on the first whole-chain runs (261210): Coastal placed
by GPS alone sat 41 ft low, and the Woodland barn placed by transform points sat 945 ft low; with
the airborne ground both agree with it.

**The reference ground** (Planned; Fen, 261211). What scans are held to in height is one thing
with several sources, best first:
1. **Surveyed GPS points** (RDG's Emlid RTK receiver: accurate to about an inch in plan and
   height), taken where the scan was made, above all **on new grading**, where the airborne scan
   is out of date. Triangulated into a surface, as RDG's QGIS model "Z Correction Raster from
   Points" does.
2. **The airborne scan's ground**, everywhere else.
3. A DEM, where there is no airborne scan.
Where GPS points are given they win inside their own area, and the surface tapers into the
airborne ground at its edge (the model's taper). Every height step uses this one reference: the
single offset, the path's height along the walk, the smooth shear, and the quality map. Some
points can be held out to report the accuracy reached. To build: a `ReferenceGround` class in
the engine (sources registered like stages), and "GPS points" as an input in the panel's Site.

**An airborne scan without a building class** (Flag, 261210): the walls-to-outlines fit needs
building points (class 6). The USGS tiles for Coastal and Woodland have none (only ground,
unclassified and noise), so their horizontal placement stays GPS or transform points. Planned:
take the outlines from the roofs the core finds itself.

**Changes since the airborne scan** (Planned): the fit uses only what still agrees and reports
how much did. A shift everywhere means misalignment; a local patch means real change.

**Onto another scan**:
1. walls in top view (correlation, then a level-only fit);
2. flat walls, many starting guesses, a clear winner required;
3. shared walls only: judged only on walls both scans see;
4. Fen's transform points (S on our scan, D on the map).

**The anchor.** One scan is the anchor that others are matched to. Today a person names it.
Planned: the system chooses (how well it places on the map, and how much it overlaps the others),
and the person can override. Later, with several well-placed scans, **all are adjusted together**,
each weighted by its evidence, so none is arbitrarily the master (Fen, 261210). Each scan keeps
its own `Placement` so this can be added without a redesign. The caution: one bad scan must not
pull the good ones.

**Every point keeps its scan** in the standard LAS field Point Source ID (1 = anchor, 2 = …).

### 5.3 Checking a scan against itself (engine)

- **Doubled areas** (`revisit_check`): every place the walk returns to; how far apart the two
  passes landed. Built.
- **Surfaces seen twice** (`seen_twice`): each wall and patch of ground the walk saw at two times, from anywhere, and
  how far apart the two sightings are. What a correction is judged by (0.8.9.6).
- **Tilt**: the path's "up" against gravity. Tilt drift is the main drift on long walks. Built.
- **Path correction** (`path_correct`, a tier): only for a scan that has failed a check (doubled
  areas over 10 cm, a refused height, a refused merge). The path is levelled by gravity first, then passes are matched
  on it, afresh each round and wider once the close ones agree (0.8.9.6). Kept only if surfaces seen twice agree at
  least as well (`seen_twice`), and the walk's returns, measured again on the rebuilt points, better.
- **Height drift along the walk** (`path_height`, a tier; Built 0.8): every second of the walk,
  the scan's own ground under the scanner (the scanner's height above it is measured from the
  lidar, so kneeling makes no difference) is compared with the airborne ground. The slow part of
  the difference (a running median, then a soft average over about half a minute, so a porch, a
  floor or real change since the airborne scan is not followed) is taken out of the path:
  each pose moves straight up or down, **nothing is turned**, and by the same amount at both moments of each
  place the walk returns to (0.8.9.2), so two passes over one place stay as one. The points are built again from
  the corrected path. It runs only when the walk's height wanders by more than 1.5 ft, is judged
  on a held-out half of the walk, and is dropped if the walls end up less plumb. On the Woodland
  barn (13 min, 4,600 ft walked): ground cells within 1 ft of the airborne ground 41 % to 68 %;
  walls 0.31 to 0.29 deg off plumb.
- **What was tried and does not work** (261211, engine decision D40):
  - *The accelerometer as the reference for "up".* Resetting the path's tilt to it made the barn
    worse (41 % to 31 % within 1 ft), and holding the tilt to it while the path is built made
    Farmhouse's tilt worse (3.1 to 3.9 deg). The lidar's own map is a better level than this
    accelerometer.
  - *One rigid tilt of the whole scan to fit the airborne ground.* It fitted the ground (32 % to
    53 %) but would have leaned the walls from 0.3 to 0.75 deg: the buildings are level, and the
    error is drift along the walk, not a tilt.
- **A smooth shear** (`shear`, the last height tier; Built 0.8; RDG's QGIS models did this by
  hand): what still disagrees after the offset and the path's height is taken out as a smooth
  surface against the reference ground. Every point moves straight up or down; nothing moves in
  plan. In the open the surface follows what is wider than about 100 ft (a ditch, a path or new
  grading is narrower and is kept); around walls it is far smoother, so no wall is leaned by more
  than 0.2 deg. Ground cells far from their surroundings (a shrub the lidar didn't see under) are
  set aside. It is judged on a checkerboard half of the ground it never saw, and the surface is
  saved (`shear/surface.npz`, `surface.png`). On the Woodland barn it added a little: 68 % to 72 %
  within 1 ft, corrections of -0.6 to +1.0 ft. On Coastal's Farmhouse it refused itself (nothing to
  gain). Expect it to matter less than the path's height: by the time it runs, most of the warp
  is gone.
- **Leaving out doubled passes** (Built 0.8, `cut_drift`; Fen, 261210): when correction fails,
  remove the part that disagrees, not the whole scan. For every return doubled by more than
  1.5 ft, the lidar and photos of the second pass (10 s either side) are left out and the points
  built again; the first pass is kept, since which pass is right can't be told from the scan
  alone ("earlier is right" is usual but not certain: Courtyard's worst stretch was its start).
  A person's choice (a check box), because it removes data; refuses above 40 % of the walk.
  What was cut is recorded (`cut/ranges.json`). Not yet built: choosing the pass that agrees
  with the airborne scan or with another scan.
- **Length** (Planned): Garden lost about 2 % of its length on open lawn, so length is checked too.
- A scan that cannot be made consistent is **left out, with the reason said**.

### 5.4 Cleaning (engine)

- **As measured** (Built 0.8): strays removed with a density-adaptive test, nothing moved. This
  is what classification reads.
- **Smoothed** (Built): moving least squares, 12 cm; walls go from 3.4 to 0.8 cm thick. It moves
  points, so it is for the look of buildings, after classification (Planned: on building points
  only).

### 5.5 Ground, classes, buildings and trees (core)

How each is found is in `docs/DESIGN.md`. In outline:

- **Ground**: the airborne scan's own ground class is used as it comes. The ground-based scans'
  ground is found with SMRF and **blended**: scan ground where it is dense, fading into airborne
  ground over a band where it thins. Built. **Planned (Fen, 261210): find the ground-based
  scan's ground with the airborne ground as a guide**, so sparse edges cannot go wrong; and mark
  dense disagreement as "changed since the airborne scan", not as an error.
- **Buildings**: roofs from the airborne scan's roof points, faces from roofer, walls straight
  down from the roof's edge. Built.
- **Trees**: traced from the trunk up where a ground-based scan sees trunks; from the airborne
  canopy elsewhere. Built.
- **The clouds stay separate** (Fen, 261210): the merged ground-based cloud and the airborne
  cloud are each written with the same tree and building IDs, never merged into one.

Classes:

| Class | Status |
|---|---|
| Ground, building, noise | Built |
| Tree (with a TreeID per point) | Built |
| Vegetation by height (low, medium, high) | Built: the stopgap for everything not a tree |
| Understory (what is left under and between trees) | Partial |
| Shrubs as their own masses; forbs and grasses | Planned |
| **Other** (fences, cars, poles, wires) | Planned; today these are wrongly classed as vegetation |

Per point: its scan (Point Source ID), class, TreeID, BuildingID and height above ground. The
ground's elevation under a point is its elevation minus its height above ground.

### 5.6 Add-ons: smoothing, mesh, splat (engine; parked)

These branch off the merged, coloured cloud and the photos. Nothing in the main workflow waits
on them. In the panel they are check boxes added to a run (Planned). The stages exist in the
engine (`planes`, `mesh`, `texture`, `splat_dataset`, `splats`). Fen's review (261203):
buildings good; thin objects, cars and vegetation poor; the splat "ok, not amazing". Splats need
a graphics card.

**The ground photo** (0.8.9.8; `groundphoto.py` in the core, `scan/ground_photo.py` in the engine) is not parked: it is
made last in a run (ticked by default, 0.8.9.9; `RunTask._ground_photo`, only when what it depends on changed), and by a
button under Post Processing. The plugin writes the last run's ground, without its buildings, taken back through any
adjustments to where the merge put the scans. The engine looks each half-inch pixel up in the photos that saw it: near enough, not
edge-on, and with no measured point in between. One brightness factor per photo and colour makes the photos agree; the
fine detail then comes from the best photo of each spot and the broad colour from the best four, so seams don't show. The
plugin writes the GeoTIFF (empty where nothing was seen well) with, in it, a mark of the merge and adjustments it was
made from. The photos are taken out of the recording again if they were cleared, and cleared again afterwards.

### 5.7 Future (noted, not in 0.8)

- A **difference cloud**: what changed between the airborne scan and the ground-based scans.
- **Two airborne scans of different years**, overlaid for change.

## 6. Outputs

`docs/CONTRACT.md` is the list; contract **6.0** (0.8.8, Fen 261220). Names are for people: Ridge finds each file by
its role in `run_info.outputs`.

| Output | What | Role |
|---|---|---|
| `Ridge Points to Ridge_<code>_<YYMMDD>.gpkg` | Trees (a point at each trunk), crowns, trunks, buildings with walls and roof faces, run_info (with the list of every file) | `categories` |
| `<code>_combined_ground.tif` | The ground: the ground scans' where they are dense, blended into the airborne's. Ridge builds terrain from it | `ground` |
| `<code>_air_ground.tif` | The airborne ground alone, as it went into the blend | `ground_air` |
| `backend/details/<code>_ground_change.tif` | The combined ground minus the airborne: where the ground scans changed it | `ground_change` |
| `<code>_air_scan_FINAL.copc.laz` | The airborne scan, every point labelled (class, TreeID, BuildingID, height above ground) | `cloud_air` |
| `<code>_ground_scan_FINAL.copc.laz` | The merged ground scans, smoothed and labelled | `cloud_ground` |
| `backend/<code>_scan_classified_all_points.copc.laz` | The same, every point before smoothing (trunks are measured on it) | `cloud_ground_all_points` |
| `<code>_scan_paths.gpkg` | Where each scan was walked | `scan_paths` |
| Quality maps (`backend/quality/`) | Point density; the scans' ground minus the reference; how far apart the scans' grounds are. Coloured in steps (6 in, 1, 2, 5, 10 ft) | (not listed) |

### 6.1 The contract with Ridge

Version **6.0** (Fen 261220, from the outside review of 0.8.7.8, `docs/briefs/2026-12-20-fenjoh-outside-review-0.8.7.8.md`):
two numbers, `contract_version` (a reader must change) and `contract_minor` (a reader may ignore); every file in
`run_info.outputs` with its role, path relative to the GeoPackage, size and fingerprint; `sources` and the notes
without any computer's full paths. A made-up results file, written by this code (`tools/make_golden.py`,
`core/tests/data/golden_contract6.gpkg`), is read by both projects' tests; a test here fails when the code writes
something else. A change: tell Fen, update `CONTRACT.md`, write a brief for Ridge.

### 6.2 The folders (Fen, 261212 and 261220)

In each folder the files on top are the ones a person opens; everything else is in `backend/` (`layout.py`).

| Folder | On top | `backend/` |
|---|---|---|
| The project's own | `Ridge Points to Ridge_<code>_<YYMMDD>.gpkg`, `Drawn Buildings_<code>.gpkg` (a person's) | |
| `Lidar Air Scan_<code>` | `<code>_air_scan_FINAL.copc.laz`, the two grounds, style files, `README.txt` | `details/` (change map, flags, weight, the run's record), `working/` |
| `Lidar Ground Scan_<code>` | `<code>_ground_scan_FINAL.copc.laz`, `<code>_scan_paths.gpkg`, `<code>_ground_photo.tif` (when made), style files, `README.txt`, `mesh/`, `splat/`, `Transform Points/` (points picked in the panel) | the every-point cloud, the merged scans unclassified and smoothed, `scans/`, `not placed/`, `quality/`, `working/` |

- **`backend/working/` is what lets a run resume and skip finished steps** (principle 8). After a run that
  finishes, the results' working files are deleted, and from the ground scans' build the photos taken out of
  the recordings (two thirds of it); the engine takes them out again before a stage that needs them. What
  locating and merging again read is kept. *Keep working files* (Advanced) keeps all of it.
- The engine builds in `backend/working/` and **delivers** the finished files at the end (`Site._deliver`, with
  `--backend`): links where the disk allows, so nothing is stored twice.
- **A project made by 0.8.7 or before is moved when it is opened** (`layout.migrate`): `Lidar_<code>` and
  `Lidar Scan_<code>` renamed, what a person doesn't open moved into `backend/`, and every full path in the
  engine's records and links, and in what the panel saved, made to follow, so a built site carries on (locating,
  merging again, adding a mesh) without building again. Never while the engine is working in it.
- **Style files**: each cloud and ground opens with its look (`<file>.qml`, which QGIS applies whenever the file is
  opened): clouds as 0.5 mm circles, grounds as a hillshade, the change and quality maps in steps. The named styles
  (`- by class.qml` …) stay beside the ground scan's cloud.

## 7. Running: jobs, restart, memory

### 7.1 Stages and restart (Built)

Each stage runs in **its own process** (memory is returned between stages), writes into its own
folder in the work folder, and writes `DONE.json` with its numbers when it finishes. The runner
skips finished stages and **redoes a stage when what it was made from changed** (0.8.9, `content.py`):
beside each done marker a record of what the stage wrote and what it read, by content, and the
settings it was given; a stage's `needs` names the files no stage makes (the airborne tiles,
transform points). A stage made again with the same result makes nothing after it run again. A
stage with no record (made before 0.8.9, or by a correction tool) is judged by time, as before.

The core keys each costly step by what it was made from, **its code included** (`steps.code`: its
modules and what they import, without comments; a new version redoes only what it changed). A step
whose result is its record (roofs, trunks) or a finished file (the labelled clouds) keeps the record
in `backend/details/steps/`, so it stands after the working files are deleted. Files are written
under a temporary name and swapped in when complete, so a crash never leaves a half-written file
that looks finished; on Windows, one held open is named (`inuse.py`).

**Inside a long stage** (Planned): the path, building the cloud and cleaning save their work in
pieces, so a restart loses minutes, not hours.

### 7.2 The job record (Built 0.8)

`job.json` in the work folder: every stage's state (waiting, running, done, skipped with its
reason, failed with the message), times, key numbers, peak memory. Written after every change.
The panel reads it; so does a person in the morning.

### 7.3 Memory and tiles

- Each stage declares roughly how much memory it needs for a scan's size; the engine checks
  before starting and says plainly when there is not enough (Planned).
- The heaviest stage today is cleaning: a 32-million-point scan used most of 27 GB.
- **Tiling** (Planned): cleaning works through the scan in tiles, each read with a margin wider
  than the distance any decision looks (12 cm for smoothing), keeping only the tile's own points.
  Any number worked out from the whole scan is computed once, first, and handed to every tile.
- **The rule (Fen, 261210): no destructive effect and no seams.** The test: the same test files
  run tiled and untiled must give the same points. If they differ, tiling does not ship.
- The path is saved in pieces by time, and the merge works on thinned copies, so neither tiles
  by area.

### 7.4 Where it runs

The same engine and the same job folder on a laptop or on a workstation. 0.8: files are copied across.
Planned: the panel sends a job to another machine and follows it.

Speed today (a 24-core workstation): about 5 to 6 minutes of computing per recorded minute.

## 8. The panel

Described once in `points_core/panel.py` (`SECTIONS`: each caret, the caret it sits in, the check
box in its title) and drawn by `qgis/ridge_points/dock.py` with the form renderer started from Ridge's.
Seven steps, one open at a time (Fen 261219), a green check after a step once it is complete, a caution sign
where something needs attention; the checks of the last run go when a new one starts.

| Step | Holds |
|---|---|
| **1: Inputs** | Project folder and code; Boundary; Surveyed GPS points; Ground Scan(s) and Airborne Scan(s); the target coordinate system; Advanced |
| **2: Optional Processes** | Categorize Elements (buildings, trees, with one Advanced for both), Mesh, Gaussian splat |
| **3: Assess Inputs** | Each scan in bold with what is known of it, how each recording was walked against the field guide |
| **4: Run** | During a run, "Step 3 of 10: …" and about how long is left (`overall.py`); the status; Run (Resume, Run New), Pause, Stop; the bar over the whole run |
| **5: Results** | The files, Load the results (the final clouds and the two grounds; the Categories file's layers in a group of their own; the rest under Advanced; only the clouds switched on), Clear working files |
| **6: Post Processing** | **A. Locate individual scans** (every built scan is listed, those the merge left out first: transform points for one of them, picked on it written by itself in its local feet, or for the merged scan itself when nothing has a place on the map yet; Preview, Remerge, which moves only the scans previewed; the new merged scan is then shown; where a walk still doubles itself, its later pass left out over a chosen amount, as a last resort); **B. Adjust merged ground scan** (transform points, Undo, shear to the airborne ground; the adjusted scan is then shown); **C. Adjust categories** (Run again, colour the clouds, trees, drawn buildings); **D. Ground photo** (made in the background, saved and shown; section 5.6) |
| **Advanced** | Diagnostics, Dependencies, Working files, Field guide, updating |

- **The panel's code is one module per step** (`step_inputs.py` … `step_advanced.py`), mixed into the dock;
  `tasks.py` holds what runs in the background, `look.py` how results are drawn.
- **Picking transform points** (`picking.py`, 0.8.9): a small window over the map says which point to click next,
  S1 … on the scan, then D1 … on the map, with a picture of each S spot, Undo and a check of distances; the clouds
  needed are put in the map while it is open. Saved by `points_core/ties.py` as a GeoPackage in
  `Lidar Ground Scan_<code>/Transform Points/`, and used as that scan's points.
- **On Windows** a file open in QGIS can't be replaced: before a run, a remerge or an adjustment the panel takes
  the layers of this project's results out of the map, and loads them again after.
- **Every control has a tooltip**; a test draws the whole panel and fails on any without one (Fen 261220).
- **Every form is laid out the same way** (Fen, 261213): labels in one column on the left, the inputs to
  their right with their left edges in one line all down the panel (however deep their caret), notes on
  their own line under the input. `panel_qt.form_layout`, `add_row`, `align_columns`.
- **Points from a file or a layer**: surveyed points and transform points can be a layer in the project; it
  is written to `Lidar Scan_<code>/working/inputs/` (the engine reads files) and written again before each
  build, so edits are used.
- **Adjusting the merged ground scan** (`points_core/adjust.py`): S/D pairs, a rigid fit (one pair moves,
  two or more also turn; heights kept). The finished clouds and walking paths are written anew (their
  working copies are kept, for Undo); recorded in `working/adjust.json` and made again after a rebuild.
  The next run finds everything again on the adjusted scan (its fingerprint changed).
- **Buildings from the ground scan** (0.8.3, `points_core/scanbuildings.py`): where the airborne scan has
  no roof (a building newer than it), full-height columns are grouped and their straight wall runs
  found; a group is a building when its walls meet at a corner, add up to 30 ft, and its own outline
  stands on a wall at least 14 ft long. Outline at the walls' outer face; eaves where the walls stop
  being continuous; the roof from the scan's points just above the walls, or "not seen". Lone thin runs
  are upright structures (class 1), never trees. **Drawn buildings** (Post processing) replace what they
  overlap.
- **Stray filtering is decided per scan**: a scan the engine built has its strays out and is not filtered
  again; any other file is. The old "already cleaned" setting is gone.
- **The target coordinate system follows the QGIS project's** unless another is chosen in the panel.
- **The inputs and settings belong to the QGIS project** (Fen, 261212). They are saved in the
  project file; a new project starts from the defaults, and opening a project shows what was saved
  in it (the panel is drawn again on QGIS's `cleared` and `readProject`).
- **Assess asks up front only for what cannot be worked out**: transform points are never needed before
  running (0.8.9): with no GPS anywhere, Run builds and merges the scans, and the merged scan is placed in
  Step 6 › A. A scan without GPS beside one with GPS is matched to it first,
  and the note says points may be needed if that match is refused.
- **With several scans the status says which** ("Scan 2 of 5: …").
- **One tree's points**: QGIS cannot select points of a cloud on the map. With "Show only the
  selected trees' points" ticked, selecting trees or crowns filters the labelled clouds to them
  (`TreeID IN (…)`), so a person can see whether two are one tree, then Merge selected.
- **Run does everything in order**: converts scans into the project's system, builds the ground
  scans from their recordings (the engine, detached: it keeps going if QGIS is closed), then
  finds the ground, buildings and trees.
- **Pause** finishes the step in hand, then stops. **Stop** stops now; the step in hand is done
  again next time. **Run New** renames the earlier folders with the date and time; it never deletes.
- Drawn and checked in real QGIS off screen (`QT_QPA_PLATFORM=offscreen`); the core's tests use
  stand-ins for QGIS.

## 9. Engineering practices

- **Tests**: `python tools/test.py` runs the core's suite (pytest), the engine's (unittest) and
  ruff. PDAL and roofer have stand-ins (`core/tests/fakepdal.py`, `fakeroofer.py`) for machines
  without them; on the maintainers' workstation the real ones are in its own environment.
- **Real scans** are private and never committed. Tests use made-up clouds.
- **Secrets**: a Raven recording's `project_parameters.json` holds an NTRIP login. It is never
  printed, copied, logged or committed.
- **Review rounds with Fen** are how the tree finding improved most
  (`docs/briefs/2026-12-10-fenjoh-trees-and-roofs-handoff.md` §5). Keep doing them.
- **Branches**: work happens on a branch; it is merged into `main` when Fen says so.
- **Versions** live in `qgis/ridge_points/metadata.txt`, `core/src/points_core/__init__.py`,
  `engine/src/points_engine/__init__.py` and `pyproject.toml`, bumped together.

## 10. Flags: issues to watch

| Flag | Detail |
|---|---|
| GeoPackages over a network path | QGIS on Windows could not open a GeoPackage straight from the Ubuntu drive (`\\\\wsl.localhost\\…`): that file type needs locking the path does not give. Point clouds and GeoJSON open. Copy results to a local drive, or write GeoJSON beside them. |
| Walls outside a footprint | The foot of a wall is now building (a column of points unbroken from the ground to 8 ft, inside a footprint: `buildings.wall_cells`). A wall of a building that was not found (no footprint), and a tree trunk standing inside a footprint, are still classed by height. |
| Memory on a laptop | Longwalk (30 million points): 23.7 GB at the colouring stage, 7.9 GB lining up the cameras. It will not fit in 16 GB until the stages work in tiles. |
| Engine on Mac and Windows | Never installed there. The first laptop run is the test of 0.8. Parallels on an Apple chip runs ARM Windows, which is not what most PCs have. |
| Doubled passes and trunks | On made-up trunks, two copies offset by 0.5 to 1.3 ft merged, split or vanished. Scans that fail the doubled-area check should stay out of tree tracing. |
| The core cleans again | The core runs PDAL's statistical outlier filter on ground-based scans; the engine dropped that kind of filter because it thinned real distant surfaces. Check what it removes from an as-measured cloud. |
| Point Source ID unused by the core | The core reads and forwards it but makes no use of it (no per-scan checks). |
| Memory | Trunk tracing reads every point from 1 to 40 ft up: about 3 GB for 30 million points. |
| Known core bugs (0.7.8 review) | A hip roof's `roof_z` equals its eaves; walls' `seen` is only 0 or 1; a tree edit made during a run is not queued; trunk lines where the ground is unknown are written near elevation 0; crowns refill past their reach limit; traced tree IDs can change on a re-run. Each needs a test first (working principle 7). |
| USGS tiles without buildings | Coastal's and Woodland's airborne tiles have no building class, so no scan there can be fitted horizontally to the airborne scan; only its height. |
| Reading a whole airborne tile | The fitting stages now read only the scan's box from a COPC tile (a Vermont tile is 81 million points). A plain LAZ tile is still read whole: several GB of memory. |
| What is left after the height correction | On the Woodland barn 32 % of shared ground cells still differ from the airborne ground by more than 1 ft (bands of 1 to 2 ft). Some may be real (tall growth, change since the flight); the rest is the case for the smooth shear. |
| RTK | No scan of RDG's has reached RTK "fixed". It is the only thing that would remove height drift at its source. |
| Woodland | Not merged on the map: WoodlandHouse waits for Fen's re-picked S points. |

## Appendix A. Decision log

Moved to `docs/DECISIONS.md` (2026-12-16), newest first.
