# Scan pipeline and RidgePoints: how they could fit together

Written 2026-12-09 by the studio session (scan pipeline), after a read-only look at
`fenjoh/ridge-points` (0.7.0, contract v5), for Fen to share with the RidgePoints session.
Nothing was changed in RidgePoints. A proposal, not a decision.

## What each one does

- **RidgePoints** (QGIS plugin, RDG): takes one state scan plus any number of **ground-based
  scans** and finds ground, buildings and trees; writes `<site>_points.gpkg`,
  `<source>_points.copc.laz` and a ground raster for Ridge. It expects the ground-based scans
  already placed and in US survey feet (DESIGN §2: "converted to US survey feet before this
  plugin, EPSG:6590 for RDG's sites"); it moves nothing, but measures how well each scan's ground
  agrees with the state scan and flags cells that differ by more than 1 ft.
- **The scan pipeline** (then in its own folder, outside this repository): turns the Raven's raw recording into exactly
  that kind of input: a coloured, cleaned, placed point cloud in state plane feet with elevations,
  plus the walking path, quality checks and (optionally) splats and a mesh. It also merges several
  scans of one site, places scans without GNSS (overlap with another scan, or Fen's S/D transform
  points), and flags doubled areas where a walk drifted.

So the pipeline sits **upstream**: it produces the ground-based scans RidgePoints consumes. Today
Fen makes those by hand (RayStudio export, then S/D transform points in QGIS).

## Proposal: two stages

**Stage A, now: a file handoff (no shared code).** The pipeline writes, per site, a folder that
RidgePoints can be pointed at as its ground-based scans:
- `<site>_<scan>.copc.laz` per scan, and `<site>_merged.copc.laz` (point source id = scan), in the
  site's state plane CRS (US survey feet), heights NAVD88 feet;
- `<site>_scans.gpkg`: walking paths (one line per minute), the doubled-area flags, the merge
  report per scan (how it was placed: GNSS, overlap step 1/2, or transform points; how well it
  matched), the placement accuracy;
- a plain-text run log per scan (already written: `logs/run_*.log`).
This fits both projects' principles (one-way handoff, ordinary files, never change the source).

**Stage B, later: one panel.** A "Scans" section in RidgePoints' panel (or a sibling plugin) that
starts the pipeline on a RayStudio folder and loads the results. The pipeline cannot run inside
QGIS's own Python: it needs KISS-ICP, Open3D, SciPy, rosbags, PCL tools, RTKLIB (and COLMAP,
PyTorch, Brush for splats), which do not ship with QGIS and are not zip-installable. So the panel
would run it as a separate program (its own Python environment, installed once, like RidgePoints'
"Install roofer"), with real progress and the run log shown. Fen's target is a Mac (Apple
silicon); the pipeline is tested on Ubuntu so far, and its Mac install still has to be proven.

## Things to agree between the two

1. **CRS realisation.** RidgePoints uses NAD83(2011) codes (EPSG:6590 Vermont); Fen's DEM and
   transform points are NAD83(2011) too (EPSG:6492 Massachusetts, 6590 Vermont). The pipeline has
   used NAD83(NSRS2007) codes (3586 Massachusetts, 26864 Maine). Proposal: the pipeline switches to
   NAD83(2011) everywhere (6492 MA, 6590 VT, 6486 Maine West), to match RDG. Centimetre-level
   difference, but one name for everything.
2. **Heights.** The pipeline writes NAVD88 elevations (since 2026-12-09, D34; before that,
   ellipsoidal heights 88-97 ft too low). RidgePoints assumes the vertical unit equals the
   horizontal one when the file has no vertical CRS: the pipeline could also write a compound CRS
   (state plane + NAVD88 height, feet) so RidgePoints does not have to assume.
3. **Placement accuracy matters to RidgePoints' 1 ft ground check.** Before its height fix, Longwalk
   sat 14 ft low against the state DEM; that would be flagged everywhere. The pipeline now has a
   height check against USGS/state ground (align3dep, D30) and will hold heights to a DEM in its
   path correction; RidgePoints' ground-agreement report is a useful independent check of it.
4. **Classes.** RidgePoints recomputes everything and trusts no classes; the pipeline writes none
   (or marks noise only). Fine as is.
5. **Outliers.** RidgePoints notes stray points ±1,000 ft away in RDG's ground scan (RayStudio's
   export); the pipeline's cleaning removes such points, and the run log says how many.
6. **Several scans of one site.** RidgePoints takes them "together as more of the same data" and
   measures how they line up; the pipeline aligns them first (D33) and reports how. Proposal: the
   pipeline does the aligning, RidgePoints keeps measuring as a check.
7. **Who owns what.** The pipeline: raw recording to placed, merged, cleaned clouds and their
   quality. RidgePoints: objects (ground, buildings, trees) from those clouds and the state scan.
   Splats and meshes stay in the pipeline (not RidgePoints' business).

## Open questions for Fen

- Stage A first (recommended), then B once the pipeline installs on a Mac?
- Which repository would the pipeline's release live in (studio's `scan/`, or its own)?
- Should the pipeline write RidgePoints' file names directly, or its own names with RidgePoints
  reading a folder?
