# RidgePoints design

Agreed with Fen, 2026-12-05, and rebuilt with him on 2026-12-06 (0.7.0, §0 below). Starts from Ridge's
brief ("the point cloud object finder") and the discussion that followed, including a first look at
RDG's two sample scans (below). The plugin was called Ridge-PCC until 0.7.

## 0. How it works now (0.8.9)

- **One panel** in seven steps (`docs/ARCHITECTURE.md` §8), described once in `points_core/panel.py`.
- **Inputs**: airborne scans and ground scans (Raven recordings, built by the scan engine, or any point cloud
  file), each made ready only as far as it needs (`inputs.py`): converted, placed, stood on the ground.
- **Ground** (§4): the airborne scan's ground class as it comes; the ground scans' found with SMRF and blended
  in where dense. Written: the combined ground, the airborne ground alone, and their difference (0.8.8).
- **Buildings** (§5d): roofer's roof faces from the airborne roof points, simplified as far as the points allow,
  walls straight down from the roof's edge; from the ground scans' walls where the airborne scan has no roof;
  a person's drawn buildings replace what they overlap.
- **Trees** (§5e, §5f): traced from the trunk up in the ground scans, crowns grown in 3D; in closed canopy shared
  out round the trunks by DBH; the airborne canopy everywhere else.
- **Reruns** (0.8.9): each costly step is keyed by its inputs, settings and code (`steps.py`; the engine's stages by
  content, `engine content.py`); what stood is said in the report.
- **Outputs**: contract 6.0 (`docs/CONTRACT.md`): every file listed by role in the GeoPackage.

## 1. What it is

A separate QGIS plugin that finds objects in point clouds and hands them to Ridge as ordinary files:
a labelled copy of each point cloud and a GeoPackage (`docs/CONTRACT.md`). The handoff is one way:
the plugin writes, Ridge reads. It works without Ridge installed and on any point cloud layer.

Work is done in **lifts**, each a Processing tool sharing Steps 0 and 1. A "Run everything" model
chains them into one big build.

| Lift | Finds | From |
|---|---|---|
| 1 | **Trees**: trunk, height, crown width and outline, crown base, DBH where a trunk is seen | state scan + ground-based scan |
| 2 | **Buildings**: footprints with ground, eave and roof heights; full roof shapes later (roofer) | state scan; OSM / Microsoft footprints where they exist |
| 3 | **Shrub masses**: polygons of low vegetation with a height; single shrubs where they stand alone | ground-based scan |
| 4 | **Extras**: walls, fences (ground scan); poles and wires (state scan) | shape rules |
| 5 | **AI labelling** of everything (Myria3D or similar), if ever | needs retraining for our data |

## 2. Inputs

- **The state scan, always** (USGS 3DEP / state programs). We assume no classes are reliable, not
  even ground.
- **A ground-based scan, sometimes** (RDG's own terrestrial/handheld scans), covering part of the
  site. Dense near the ground, sees trunks very well, misses most treetops, thins out at its edges.
- Units: both arrive in metres and are converted to US survey feet before this plugin (EPSG:6590 for
  RDG's sites). The plugin **checks** this (Step 0) rather than assuming it.

The plugin never trusts classes or `HeightAboveGround` already in a file: it works them out again.

## 3. Step 0: check and clean

**Units.**
1. Horizontal units from the CRS in the file.
2. Vertical units: from a vertical CRS if the file declares one. If not (RDG's files don't), the
   vertical unit is assumed to equal the horizontal one, and the report says it was assumed.
3. With two scans: their ground surfaces must agree. A ratio near 3.28 (or 0.305) between them
   means one was left in metres: the run stops and says so.
4. With one scan in feet: if the tallest vegetation looks like metres (99.9th percentile of height
   above ground under 50 ft), it warns (an open field can look the same, so it is a warning only).

**Outliers.** Stray points (RDG's ground scan has some ±1,000 ft away) are marked noise (class 7)
by PDAL's `filters.elm` and `filters.outlier`, left out of everything after, and counted in the
report.

## 4. Step 1: the blended ground

The ground is found in **each scan separately** with PDAL's SMRF, using two presets:

| Preset | cell | window | threshold | slope | scalar | Source |
|---|---|---|---|---|---|---|
| State (airborne) | 1 m | 18 m | 0.5 m | 0.15 | 1.25 | PDAL's defaults |
| Ground-based scan | 1 ft | 18 ft | 0.5 ft | 0.15 | 1.25 | RDG's lidar models (Ridge `lidar.SMRF`) |

Lengths are converted into the CRS's units.

Each scan's ground points become a **grid** (shared origin and cell size, default 1 ft or 0.3 m):
the mean ground height in each cell and how many ground points support it (PDAL `writers.gdal`).

Then:

1. **State ground surface**: its cells, with gaps filled from their neighbours (GDAL's fill).
2. **Where the ground scan is dense** (enough ground points per cell), its ground is used. Gaps
   it surrounds up to 20 ft across (under shrubs, at trunks) are filled from the scan around them,
   so they aren't treated as edges; larger gaps (a house) are.
3. **Where it thins**, a weight falls smoothly from 1 to 0 across a **transition band** (default
   15 ft / 5 m) measured inward from the edge of the dense area, blending scan ground into state
   ground. Elsewhere the state ground is used.
4. **Disagreements**: where both are dense and differ by more than a tolerance (default 1 ft /
   0.3 m), the cell is flagged, not averaged away. The report gives how much of the overlap
   disagrees; a flag raster shows where.

The blended ground is used to measure heights above ground. It can also be written as a GeoTIFF;
whether Ridge uses it is Ridge's decision (Ridge's DEM is its terrain truth).

First look at RDG's sample (2026-12-05): over 2,088 shared 10 ft cells the two scans' ground
(their own class 2) agreed to a median of 0.01 ft (half within 0.2 ft).

## 5. Lift 1: trees

- **State scan**: canopy height model (highest point above ground per cell, pits filled), treetops
  as its high points with a search window that grows with height, crowns grown outward until they
  meet (watershed / Dalponte). Gives height, crown width, crown outline and crown base.
- **Ground-based scan**: stems found in a band near the ground and circles fitted at 4.5 ft
  (dendromatics / 3DFin's library if it installs cleanly in QGIS's Python, otherwise our own fit).
  Gives the trunk position and DBH.
- **Matching**: a crown with a stem under it takes the stem's position and DBH
  (`trunk_found = stem`); a crown with none is placed under its highest point (`under_top`); a stem
  with no state crown (likely understory) is still recorded and flagged.
- **Bottom-up, from the ground** (Fen, 2026-12-05: "if a tree starts as one trunk at the ground, its
  whole canopy is one tree"). Where the ground-based scan sees the ground:
  - Trunks are fitted at DBH (4.5 ft). Stems closer than 6 ft are one tree (several = a multi-stem
    tree, with the equivalent DBH). *Bases fitted about 2 ft up (0.4) worked poorly in many places on
    RDG's sample (Fen, 2026-12-06: "DBH is safer"); they are off by default, an Advanced option.*
  - Fits are **robust** (points off the circle, such as root flare or a low branch, are set aside and
    the circle fitted again; 60% must lie on it) and must be **hollow** (a trunk is solid: almost no
    points inside its circle; a shrub clump is full of points).
  - A crown piece **grows from** a tree at the ground that stands in it, is thick enough for the canopy
    (height ÷ DBH ≤ 120), and is within
    reach of the piece's top. A piece that grows from none, where the scan sees the ground and
    nothing 1–3 ft high stands near its top (trunks already found don't count), **joins** the touching
    crown whose tree is nearest its top.
  - A crown over two or more trees at the ground is **split** between them, counting only trunks at
    least a third as thick as its thickest (saplings under a big tree don't reach its canopy). Each
    trunk's share **grows** over the canopy from the trunk, highest first, so pieces meet in the low
    gaps between crowns, not along straight lines (Fen, 2026-12-06).
  - *A big tree whose crown has several high points and whose trunk is hidden at DBH height (the vase
    tree north-east of the house on RDG's sample) can come out in pieces; Merge selected trees fixes
    it, and the merge is kept for every re-run.*
- **Method** (Run everything, "Tree method"): **B** (default) as above; **A** treetops only (no
  trunks join or split crowns); **C** every trunk grows its own crown over the canopy. Two more were
  compared on RDG's sample but can't ship in the plugin: a 3D path from each trunk through the points
  (D, possible later) and pointtree's treeX (E, needs PyTorch, which QGIS's Python can't install from a
  zip). Fen, 2026-12-06: B best for woods, E best on the big tree.
- Trunk-like shapes within 2 ft of a building are left out (posts, columns, downspouts), and the
  canopy is ignored for 3 ft around buildings (roof edges looked like treetops).
- Height comes from the state scan (the ground scan misses tops); width from both.
- Every point of a tree carries its `TreeID`, in both labelled clouds.
- **IDs stay the same on a re-run**: a tree found within a few feet of a tree in the previous run's
  output keeps that tree's number.

Methods sit behind one small interface (points in, trees out), so they can be swapped or compared.
A **comparison tool** for development scores each method against a reference (the ground scan's
trunks are the reference positions for the state-only method).

What was looked at and why: PDAL's `filters.litree` exists but is far too slow for a preview (days
on millions of points); PyCrown is archived (2020) and needs Numba/Cython, which don't install from
a zip. Our canopy-model method follows PyCrown/Dalponte in numpy.

## 5a. Editing trees (Fen's request, 2026-12-05)

Two tools, on the toolbar and in the Processing Toolbox, work on the trees (or crowns) selected on
the map:

- **Merge selected trees into one**: their crowns become one crown, measured again; the lowest tree
  number is kept.
- **Reassess selected trees**: look for more trees inside each crown (first the separate trunks at
  the ground under it, then treetops with finer and finer windows), optionally for a given number of
  trees; or split one tree **at points** the person places (one per tree).

An edited tree is marked (`edited`) with confidence 1. The GeoPackage, the ID rasters and (if
ticked) the labelled clouds are updated. Each edit is stored in the GeoPackage's `edits` table by
where its trees stood, and **every later run re-applies it** after finding the trees again (saying
how many applied and which couldn't). Trees are always measured by the same code from a grid of
crowns, so edited and found trees are measured alike.

## 5b. Lift 2: buildings (how)

Roof cells are high (at least 8 ft above the ground) and solid: the laser can't pass through a roof,
so state lidar gives about one return per pulse there and two or three on branches. *Clear* roof
(≤ 1.4 returns, smooth on a lightly smoothed surface, in patches of at least 100 sq ft) is grown up to
10 ft into *probable* roof (≤ 1.9 returns: roof edges under overhanging branches). Scans with one
return per pulse fall back to a strict flatness test (3×3 cells within 0.5 ft of a plane). Areas
under 200 sq ft are dropped and each area is polygonized. Peak and eaves are the 95th and 10th
percentiles of the clear roof's elevation, so overhanging tree tops don't count. *(Fen's barn: the
strict flatness test caught only a strip of it.)* Parts of a roof hidden under branches can't be seen
from above; the ground-based scan's walls complete them (5c).

## 5c. Building shells: walls, roof faces, outline (0.6.0; Fen, 2026-12-06)

Fen asked for the buildings as real Bonsai walls, roofs, windows and doors. Ridge-PCC finds the
shapes and writes them as ordinary layers (contract v4); **Ridge builds the IFC** (brief:
`docs/briefs/2026-12-06-fenjoh-buildings-for-ridge.md`). Nothing open-source did this for outside scans
(Cloud2BIM is for indoor scans; roofer/3DBAG does roofs from aerial lidar only, in CityJSON, and
needs installing), so it is our own, in `pcc_core/shells.py`, around each building found above:

1. **Walls seen** (ground-based scan, 3–8 ft above the ground, gridded at 0.25 ft): the building's
   sharpest direction (where the points stack up when projected across it) and every straight run
   across it and at right angles, then the next family of directions (a wing turned another way).
   A run is a wall if it is thin and stands the full height (hedges and shrubs aren't). This is the
   same every time for the same points (a random line search wasn't, and the outline followed it).
2. **Roof as gable wings** (Fen chose this over roofer, 2026-12-06): ridges are lines higher than the
   roof 4 ft to either side; each is fitted as a gable (the sides may differ) first to the top
   surface, then to every point near it from both scans: the state scan's **last returns** reach
   roofs under trees (Fen: "use the state data to augment"), and points well above the fit (branches)
   are set aside. A wing must be smooth (most of the surface in its box lies on it): a tree crown
   isn't. Each wing is trimmed to where it matches the measured roof, and roof left unexplained gets
   its own gable or a single plane (flat or one slope). With no walls, the direction comes from the
   roof (the angle whose gable explains the most of it).
3. **Outline**: inside a building the ground-based scan sees no ground; the empty area that seen
   walls surround on most sides (rays in 16 directions; openings under 8 ft bridged) is the walls'
   outline, if there is roof over it. Together with the roof (the trimmed wings' boxes) less the
   overhang, pushed out to any seen wall just beyond: each covers what the other misses (the house's
   far end where few walls were seen; the barn's two unseen sides). Every edge is squared to the
   building's directions and small jogs removed.
4. **Roof faces**: each wing's two sides and each plane, where it is the highest roof within the
   outline plus the overhang; gaps take the nearest face, so the roof has no holes.
5. **Walls**: the outline's edges, counter-clockwise, from the ground to the roof over them
   (`top_z` eaves, `peak_z` a gable end's peak), each with the share the scan saw (pink = inferred
   in the pictures). Thickness is a default (6 in) for now.

Where neither walls nor a roof shape can be found (a building only the state scan sees, under trees),
it stays its roof outline and the report says so. On RDG's sample: the house from its walls (3,634
sq ft, 14 walls, 13 seen; 8 roof faces of 23–37°), the barn from its roof (1,621 sq ft, 4 walls, its
two seen; a steep gable, ridge about 35 ft up), the third building left as its roof outline.
*Not yet*: windows and doors (step 2: gaps in each wall's face), inside walls, measured wall
thickness, edits for buildings.

## 5d. Buildings from their roofs (0.7.0; Fen, 2026-12-06)

Fen, looking at the shells of 0.6: the state scan's roof points are accurate; the trouble was wherever
we moved away from them. And: "Just use the state roof dots and draw walls straight down from them",
with the scan walls as an experimental option. So (`roofs.py`):

1. **Roof points**: the state scan's last returns over 6 ft that lie on a plane with at least six
   neighbours within 3 ft (branches over the roof left out of each fit).
2. **Outline**: where those points are, gaps closed, thin bits dropped, squared to the way the roof
   slopes (each wing to its own roof's direction; a flat roof to its tightest rectangle). Jogs under
   3 ft and edges under 6 ft are removed (the points don't show them). Low roofs (under 6 ft, a porch)
   are left out: buildings are driven by their roofs (Fen).
3. **Faces**: roofer, on the roof points inside the outline.
4. **Check and fix**: trim to the outline and fill notches; merge faces the points don't support, and
   small or thin faces unless the points are on them and on no neighbour; move the edges between roof
   levels to where the points change level; rebuild the steps exactly where faces meet.
5. **Walls**: one per outline edge, from the ground up to the roof's underside along it.

Experimental: walls where the ground-based scan saw them (§5c), the roof reaching past them by the
measured overhang. Not yet good enough to be the default (it picked up decks and porches as walls).

## 5e. Trees traced from the trunk up (0.7.0; Fen, 2026-12-06)

Fen: in elevation it's obvious what is a tree. Trees lean, vines hide trunks, a tree starts as one
trunk at the ground and may branch going up; a trunk going down is never wider than the stems above it
added together. So (`trunks.py`, `crowns3d.py`):

1. Round slices every foot from 1 to 40 ft; each trunk followed upward along its lean (up to 40°),
   never jumping sideways onto a neighbour; where it is hidden, a circle of its own size is looked for
   where it is heading; pieces broken by foliage are joined.
2. A trunk reaches the ground, rises 8 ft, doesn't wander or widen, and is at least 2 in DBH. Plain
   stems that are short or widen going up (vines) are kept as their own, less sure trees, so a
   neighbour can't swallow them.
3. Stems are one tree only where a ring below them holds both and is no wider than the two together;
   brush between two trees doesn't join them. Stems starting higher up at a trunk are forks. A short,
   wide, round trunk from the ground (3 ft or more, 8 in or wider) that divides low is a tree when there
   is wood and leaves above it; stems standing on it are its forks (0.7.5). A trunk seen only in
   pieces between leaves (one to three rings at a time) is stacked from its pieces across gaps and kept
   as a less sure stem (0.7.6). A small stem (3 to 12 in) seen as 3 or more round slices starting
   within 8 ft of the ground, steady in size and clear of any kept trunk, is kept as a less sure tree
   (0.7.8, Fen's review round 4: 8 of 9 such stems he judged were real).
   While trees are being found, a ring more than a quarter wider than the narrowest ring below it (plus an inch)
   doesn't count toward the trunk's width, the first 3 ft excepted (0.7.8).
   Once they are, **no ring is wider than one below it** (Fen; 0.8.9.6, `taper.py`): a trunk that breaks this is
   measured again as a whole. Circles of many widths are tried at each height, and the widths taken are those that fit
   best together and never grow going up, each centre held to the trunk's line. Heights with no bark at that width are
   left out. A trunk whose rings go on swelling, or that shows too little to be measured so, is less sure.
4. A traced tree is kept when its own trunk shows 5 good round slices or more, or passed as a less sure
   stem, wherever it stands (0.7.7; until then only where the scan also saw the ground fully, which
   under thick forest it doesn't); otherwise the airborne scan's tree stands. An airborne tree
   steps aside where a kept trunk stands in its crown, or where its top, walked down through the points
   (each step to the lowest point near it: down the wood), lands on a kept trunk (0.7.5). Every tree
   is one connected body: stray pieces go to the tree they touch (0.7.6).
5. Crowns grow through the points in 3D from the trunks (and from the state trees' tops), each point
   to its nearest seed along the points; no crown reaches further than 8 ft + 1.1 ft per inch of DBH,
   and low down a crown keeps close to its trunk.

## 5f. Trees after Fen's reviews 5 to 9 (0.8.7.5 to 0.8.8)

Each rule is checked against every tree Fen judged before it is made (the review rounds' answers):

- **A traced trunk carries on up to its crown** where the points thin out (gaps of 2 to 3 ft crossed).
- **Below 8 ft a tree is its trunk and what is within 3 ft of it** (cars and shrubs by a tree aren't it).
- **Closed canopy is shared out round the trunks by DBH** (circles of 3 ft and 0.6 ft an inch, at most 35 ft),
  by default; free-standing trees keep the crown their points show (`crown_from`).
- **An airborne tree with no trunk, where the ground scan saw the ground all round, isn't a tree**, under 50 ft
  only: under taller ones trunks hide in the brush (round 9: seven big trees at Farmhouse had been lost).
- **Not trees**: a stretch of power line (eight times as long as wide, nothing under it); a pole with its wires
  (half its crown's cubes are lines); a "trunk" traced less than 8.5 times as high as it is thick with nothing over
  it in the airborne scan (stubs, boulders, brush); a traced tree under 20 ft and under 0.3 sure; a less sure
  trunk standing in a building.
- **Airborne trees much narrower than they are tall** (under 0.22 of their height) join the tree beside them.
- **Not made yet**: a tall crown giving way only to a trunk thick enough to carry it (round 9's huge tree at
  Farmhouse); it would undo 54 of 134 forest trees at Woodland. Fen's trunk slice marks are to decide it.

## 6. How it runs in QGIS

- **The RidgePoints panel** (§0): inputs, settings with their units, Run with real progress and
  Cancel, the report, Load the results, tree fixes (merge, reassess: recorded and re-applied by a
  re-run), Install roofer, Copy diagnostics, Update from zip. Settings are kept with the QGIS project.
- The run happens in a QGIS background task; QGIS stays usable.
- Long steps are cached in a work folder keyed by their inputs; a stopped run picks up where it left
  off, and a changed setting redoes only what depends on it.

## 7. Not done (and why)

- **Species**: can't be read from lidar alone.
- **DBH from height and crown size**: needs species-specific formulas; left empty instead.
- **Running several methods and picking the best automatically**: without ground truth no judge is
  reliable, and it would be several times slower. The method is chosen by a rule (ground point
  density) and can be overridden.

## Resuming after a failure

Every costly step (cleaning each scan, the ground, the grids, trunk fits, trees, buildings, each
labelled cloud) is saved in the `_pcc_work` folder as soon as it's done, keyed by its inputs. A run
that fails or is cancelled starts again from the last finished step. Files are written under a
temporary name and renamed when complete, so a crash never leaves a half-written cloud or
GeoPackage that looks finished (0.5.0).
