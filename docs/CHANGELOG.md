# Changelog

What each version did, newest first. Moved out of `docs/STATUS.md` on 2026-12-16 (unchanged, apart from
"Now (x)" headings becoming plain versions). The engine's decisions are in `engine/docs/DECISIONS.md`.


## 0.8.9.9 (2026-12-23)

- **Every run ends with the ground photo** (Fen: "Can you make it a default for a run? Keep in post also"). It is ticked
  under Step 2: Optional Processes › Ground Photo, also in projects made before; untick it to leave it out. The button in
  Step 6 › D stays. It is a layer, Ground photo, switched off until you tick it, as every layer but the clouds is.
- It is made again only when the scans, the ground or the buildings found have changed. If it can't be made, or is stopped,
  the rest of the run stands and the report says so.
- The steps and the time left count it.
- Fixed: a site built by an earlier version could end the ground photo with an error in place of a reason.

## 0.8.9.8 (2026-12-23)

- **A ground photo** (Fen: "a raster in QGIS that is just a geolocated photo of the ground, similar to an ortho image from
  satellite (but using the scanner photos)"): Post Processing › D. Ground photo › *Make the ground photo*. It lays the
  scanner's photos on the ground the last run found and saves `<code>_ground_photo.tif` (a GeoTIFF, about half an inch a
  pixel) beside the final ground scan, then shows it. The photos' brightness is evened out and their seams hidden.
- **Left empty, not blurred**: what no photo saw well (over about 25 ft from the walk, or edge-on), buildings, and where
  something stands (cars, trunks, hedges). Low plants are drawn as if they lay flat, and shadows are in it as they fell.
- It follows adjustments made to the merged scan. One made before the scans were last merged or adjusted says so.
- Runs are unchanged, and nothing needs to be run again: a site already built and run can have its photo made. When the
  photos were cleared after the run, they are taken out of the recording again (its drive must be connected).

## 0.8.9.7 (2026-12-23)

- **A building that crosses the boundary keeps all its points** (Fen: "Keep whole buildings"), up to 60 ft past the line,
  in the airborne cloud and both ground clouds. Its outline and roof already went that far. Past the line, only what
  stands on the building's footprint is kept: no ground, no trees.
- **The final ground cloud is cut at the boundary.** Until now it wasn't: it held the whole walk, and its points past the
  line took the class of the nearest point inside, which was often wrong. The other two clouds were always cut.
- Which buildings and trees are found has not changed. A site with a boundary needs *Run again*.

## 0.8.9.6 (2026-12-22)

- **A trunk only narrows going up, with no exceptions** (Fen: "13 in then up to 18 then back to 15 ... that breaks a
  rule"). A trunk with a round slice wider than one below it is now measured again as a whole: the widths that fit all
  its slices best together and never grow going up. The old rule let a quarter through and only left the bad slices out
  of the DBH. Slices showing no bark at the trunk's width are left out.
- **Red flags**: a trunk whose slices keep swelling (often a ring round several stems), or that shows too little bark to
  measure as a whole, counts as less sure (`trunk_sure` 0), and the report says how many.
- **The grounds load with bilinear resampling**, zoomed in and out (Fen), saved in their style files.
- **Doubled walls** (Fen, Farmhouse in 0.8.9.4: "I'm getting the double wall again"). 0.8.9.2's fix made every place the
  walk returns to agree, and doubled the walls between them by about a foot: the check only compared passes where the
  path itself comes back within 13 ft. Three causes: the passes were matched before the walk's tilt was taken out (it
  tipped by 7 degrees partway, which was the 6 ft of height), and those poor matches were kept; GPS readings a few feet
  off were counted one by one, hundreds of them, and bent the path; and the height correction after it kept only the
  closest returns together. Now the path is levelled first, passes up to 40 ft apart are matched, afresh each round, and
  GPS within a minute counts as one reading. Farmhouse's main walk, the same wall seen twice, 9 in 10 points within:
  **12.4 in in 0.8.9.4, 5.7 in with no correction, 4.0 in now**; the ground 15.6, 7.2 and 4.2 in.
  A wall seen while the walk was tipping can still be up to a foot thick, and walks that drift by tens of feet stay
  doubled in places. Sites built before make these corrections again on their next run.
- **A new check, surfaces seen twice**: a path or height correction is kept only if the walls and ground the walk saw
  twice then agree at least as well. The run's report says how well.
- **Colour the clouds by time** (Fen): red where the walk began, through green and blue, to magenta at its end; a button
  under Post Processing and a style file beside each ground scan. Needs the scans built by this version.
- Which trees are found has not changed; their DBH and trunk widths have. A site run before needs *Run again*.

## 0.8.9.5 (2026-12-22)

- **A new layer, DBH** (Fen): each tree's trunk as a round circle at its true size, with the same information as its
  tree point. A tree whose trunk wasn't measured has no circle, and the report says how many. It is in the categories
  file as `dbh` (contract 6.1: nothing else changed for Ridge). A site run before needs *Run again* to get it.
- **A shorter Layers panel** (Fen): the main group holds the two final clouds, the two grounds and the "Ridge Points to
  Ridge…" group. Everything else (every point, the change from the airborne ground, scan paths, quality maps) is in a
  closed group, "Advanced", at the bottom.
- **Only the point clouds are switched on when first loaded** (Fen). Tick a layer to see it; it stays on when the
  results are loaded again.
- Merging or reassessing trees works from the DBH layer too.

## 0.8.9.4 (2026-12-22)

- **No longer marked experimental**, and offered through RDG's plugin repository: add
  `https://rdg-coop.github.io/RDG-Plugins/qgis/plugins.xml` once in QGIS (*Plugins › Manage and Install Plugins ›
  Settings*), then install and update from there (`docs/INSTALLING.md`). Installing from a zip still works.
- `docs/MAINTAINING.md`: what a release must keep to for the plugin repository; the maintainers' Claude publishes
  the releases. The plugin works exactly as 0.8.9.2.

## 0.8.9.3 (2026-12-22)

- **The repository moved to RDG's organisation, `RDG-coop/ridge-points`, and is public.** Its history was not carried
  over (it starts from 0.8.9.2's files); the earlier personal repository is kept, unused, as `ridge-points-archive`.
  The plugin's links (`metadata.txt`, `NOTICE`) point to the new one. The plugin works exactly as 0.8.9.2.
- **Private details taken out before it went public**: the made-up test site sat at the same coordinates as a real
  site (Woodland); it now sits at a round, made-up place, and the shared results file Ridge's tests read
  (`core/tests/data/golden_contract6.gpkg`) was made again there. A stray roofer log with the old coordinates is
  gone (and ignored from now on). The workstation's name, a private project's name and computer paths in the docs
  and code comments became plain words.
- `AGENTS.md`: everyone, the maintainers included, works on a fork; no real places, even for made-up sites.
  `docs/MAINTAINING.md`: pull requests into the organisation's `main`; checks run on GitHub.

## 0.8.9.2 (2026-12-21)

- **A walk's two passes over one place come out as one** (Fen, Farmhouse in 0.8.9.1: a wall doubled about 1 ft
  inside one scan, after path correction). Two causes, each about half: the path correction held every fourth return
  out of its fit, to check on, and that one was never corrected (0.30 ft apart before, 0.77 after); and the height
  correction after it, which follows the airborne ground along the walk, moved the two passes over one place by
  different amounts (up to 1 ft up and down). Now every return is in the fit, and the height correction moves both
  moments of each return by the same amount. Seven ways were compared on Farmhouse's main walk (engine D41): the worst
  return after both corrections **1.05 ft → 0.29 ft**; more rounds, or the airborne ground in the fit, did no better.
  The whole run on the walk confirms it: no return doubled by more than 4 in (3 of 3 before), and the house walls one
  line from above where they were two.
  The walk's height against the airborne ground is a little looser after correction (1.18 → 1.44 ft; 6.4 before).
  Sites built before redo these two corrections on their next run.
- **Leave out doubled passes, from Post Processing** (Fen: "that last resort can be offered as an option in post
  processing"). Step 6 › A now says how far each walk still doubles itself where it returns, and offers to leave out
  the later pass wherever it is doubled by more than an amount chosen (1.5 ft, what a run does; 1 ft; 9 in; 6 in).
  It asks first, saying what is lost (everything the later pass saw around those places), then builds the scans again
  from that step and finds the ground, buildings and trees again. The engine's `--cut-ft`; a cut made at another
  limit is made again.
- A line too long in the panel's text (0.8.9.1) fixed; no change to how it works.

## 0.8.9.1 (2026-12-21)

- **Every built scan is listed in Step 6 › A, merged or not** (Fen, on a site of two scans where one sat a wall's
  width off and neither was listed: "They should probably be there no matter what so I can make minor adjustments at
  any time"). Those the merge left out come first, then the others; the scan the others were merged onto comes last
  and is moved with them under B. Picking a merged scan's points first writes it by itself in its own local feet
  (some seconds; `own/<scan>_local_ft.laz` in the ground scans' working folder); Preview and Remerge then move
  only that scan (the engine's remerge already could). With no place on the map yet, only the merged scan is listed,
  as before.

## 0.8.9 (2026-12-21)

- **New sites with no place on the map yet** (Fen: "if there are none yet run builds the scans first; give transform
  points afterwards in Step 6 › A"). Assess no longer asks for transform points before running when no scan has GPS:
  it says to give them, or to Run, which builds the scans first. When no scan has a place on the map, Step 6 › A lists
  **the merged scan itself** (the scans merged onto the largest, in its local feet): its points, Preview and Remerge
  place it, and every scan merged onto it. A site of one scan works the same way. The scans that need points are
  shown in the map in their local feet after the build, and taken out again once they are merged. Tried on three of
  Farmhouse's porch scans, which have no GPS: merged, picked, previewed and remerged in real QGIS; each pair landed
  within 0.11 to 0.17 ft (0.2 ft of hand error was added to the clicks), and the walls 0.1 ft from the other scans'.
- **Transform points picked in the panel** (Fen: "walk through the first and second source and then the first and
  second destination"): Transform points… › Pick on the map, in Step 1 (a point cloud file, or a recording once it is
  built), Step 6 › A and Step 6 › B. A small window says which point to click next (S1, S2 … on the scan, then D1,
  D2 … on the map), keeps a picture of each S spot to find it again, takes how many pairs (two or more), Undo, and
  checks that two spots are as far apart on the scan as on the map. **The clouds needed are put in the map while it is
  open** (the scan in its local feet, then the merged and airborne scans; never an index written beside an original
  airborne file) and taken out again after. The points are saved as a GeoPackage (Fen: "it should still save a
  geopackage of them linked to the point cloud"): `Lidar Ground Scan_<code>/Transform Points/Transform Points_<scan>_<YYMMDD>.gpkg`
  (`…_merged_…` for B), set as that scan's points, shown with their names, and never written over. Choosing a file or
  a layer stays.
- **Smarter reruns** (Fen: "could you also do smarter reruns now too?"). A step is done again only when what it was
  made from changed: its inputs, its settings, or **its own code** (until now every new version did everything again).
  - The run: the costly results (roofs, trunks, the scan's buildings) and the labelled clouds keep their record in
    `backend/details/steps/` (a few MB), so they stand after the working files are cleared. **Farmhouse run again
    with nothing changed: 1.3 minutes, was 5.6**; the clouds, 3 minutes of the run, are written only when a point in
    them would get another class, tree or building, and again when one was changed outside a run. The report says what
    was kept.
  - The scan engine: each stage records what it wrote and what it read, by content (`content.py`), so a stage made
    again with the same result makes nothing after it run again; a newer airborne scan, or other settings, make the
    stages that use them run again (by the markers' times, neither could be told). A merge is made again only when a
    scan's cleaned points, its place or the merging code changed; a merge of 0.8.8 is used as it is.
  - **The same run gives the same trees.** PDAL read an airborne COPC file on 15 threads, in another order each time,
    and where two crowns meet that could decide whose a point is: Newbuild came out with 4 of 222 trees a little wider
    or narrower from one run to the next. It is read on one thread now (a tenth longer), and gives the same order.
- **Windows: a run no longer stops on a file open in QGIS** (a colleague of Fen's: "Deleting …_combined_ground.tif
  failed: Permission denied"). On Windows a file open in a program can't be replaced: the last run's layers are taken
  out of the map first and loaded again after. Every finished file is written beside its place and swapped in; one
  still held (another program, a shared drive syncing) is named, with what to do, before the run starts. Why the
  quality map couldn't be drawn is now said in the line, not only the log.
- **The code in parts** (the outside review's P6): the run (`SiteJob`) is ground, buildings, trees and clouds, each in
  its own module with its steps' keys beside it; the panel is one module per step. Proven on Farmhouse and Newbuild:
  every tree, trunk, crown, building, wall and roof, both grounds and every point's class, tree and building the same
  before and after.

## 0.8.8 (released 2026-12-20)

- **Contract 6.0** (Fen, from the outside review of 0.8.7.8; `docs/CONTRACT.md`, brief for Ridge
  `docs/briefs/2026-12-20-fenjoh-contract-6-for-ridge.md`). Two version numbers (6.0: a reader takes any 6.x); every
  file a run made in `run_info.outputs` with its role, a path relative to the GeoPackage, size and fingerprint, so
  Ridge finds files by role, not by name; `sources` and the notes without any computer's full paths. Farmhouse's
  real scans run through it: all ten files listed, each found at its path, no full path left.
- **New names and folders** (Fen): `Ridge Points to Ridge_<code>_<YYMMDD>.gpkg`; `Lidar Air Scan_<code>` (was
  `Lidar_<code>`) with `<code>_air_scan_FINAL.copc.laz`, `<code>_combined_ground.tif` and, new, `<code>_air_ground.tif`;
  `Lidar Ground Scan_<code>` (was `Lidar Scan_<code>`) with `<code>_ground_scan_FINAL.copc.laz`, the scan paths, the
  style files and the README. Everything a person doesn't open is in each folder's `backend/`. **A project made by
  an earlier version is moved when it is opened**: its folders renamed, the rest into `backend/`, and every full
  path in the scan engine's records and links, and in what the panel saved, made to follow, so a built site carries
  on (locating, merging again) without building again.
- **A map of the final ground minus the airborne ground** (Fen): where the ground scans changed the terrain Ridge gets.
- **The quality maps in steps** (Fen: "categorized by 6", 1', 2', 5' 10, greater than 10'"): blue lower, red higher,
  pale within 6 in; one colour for how far apart the scans are; points per square foot for density; each with a
  legend that says what the colour means, kept beside the file.
- **Post Processing in the order of the work** (Fen): A. Locate individual scans; B. Adjust merged ground scan;
  C. Adjust categories, with **Run again**. **After a Remerge, and after adjusting, the new merged scan is shown at
  once** (it showed the last run's labelled clouds, so the scan just located couldn't be seen); nothing more runs
  until C's Run again.
- **Loading the results**: the Categories file's layers in a group of their own, named as the file; the airborne
  layer is "FINAL airborne scan: …" like the ground scan's; the two grounds and the change map.
- **After a run, everything not needed later is deleted by default**, the ground scans' build too: its photos taken
  out of the recordings (two thirds of it: 55 of Woodland's 82 GB). The scan engine takes them out again before a
  stage that needs them. *Keep working files* moved to Advanced › Working files.
- **While PDAL writes the labelled clouds** (the long wait at 95%): about how long is left, from the points and this
  computer's own rate, said to be an estimate; "taking longer than expected" when it runs over.
- **A tooltip on every control**; a test draws the panel and fails on any without one (two were missing).
- Checks on every pull request on GitHub (the core's tests, the docs and private-words checks, the lint); a made-up
  results file both projects' tests read; the docs check asks for each build's changelog entry. The files started
  from Ridge's may differ, and say so.
- `docs/ARCHITECTURE.md` and `docs/DESIGN.md` brought up to date (the design described 0.7).

Also in 0.8.8, made earlier on 261220:

- **The field guide holds only the rules** (Fen: "make the field guide more concise"). The examples from our scans behind
  them are in `docs/SCANNING-TECHNIQUE.md` as of commit `38e7051`. It says when it was
  created and last amended.
- **During a run, a line above the status says the step of the whole run and the time left** (Fen: "a line above that just says
  Step 1 of 10", and "an eta by how many hours left"): "Step 3 of 10: Building the ground scan … (3 of 5)", "About 2½ hours
  left (done around 4:30 PM)". The steps are each recording, the merge, any mesh or splat, then the ground, buildings,
  trees and files. The time comes from past runs' stage times, the recordings' sizes and this computer's own pace,
  which is kept for the next run. Replayed on Woodland's five recordings, the run's length was foreseen within about 20%
  from a sixth of the way in; at the very start it is as wrong as the computer is faster or slower than ours. A splat's time isn't
  known yet, and is said to be on top.
- **The bar covers the whole run.** It went back to 0 when the scans were built, and stood at 90% through corrections and the merge.
- **The last run's green checks go when a new run starts** (Fen's picture: Run, Results and Post Processing checked at 90%).
- **Trees, from Fen's ninth review** (five "not a tree" spots at Woodland and the missed trees at Farmhouse were where round
  8 had marked them). Rerun on the three review sites, with every place Fen marked or judged in rounds 7 to 9:
  - **Tall airborne trees are no longer taken away where no trunk was seen.** The rule (round 7) now holds only under
    50 ft: at Farmhouse it had taken 45 trees, among them seven of 60 to 79 ft that Fen marked missed; under them the
    ground scan sees the ground and still misses trunks in the brush. It took 26 this time.
  - **A traced "trunk" short for its thickness, with nothing over it in the airborne scan, isn't a tree** (a "36 in trunk"
    in brush 6 ft high, its 27 ft "crown" shared to it from the trees round it). The check used the crown's height, not
    the trunk's. So isn't a traced tree under 20 ft with confidence under 0.3, nor a less sure trunk standing in a
    building.
  - **A pole with its wires isn't a tree**: half its "crown" lay along lines (no other traced tree over 0.28).
  - **Airborne trees much narrower than they are tall join the tree beside them** (one tree cut into five, 59 ft tall
    and 9 to 11 ft wide).
  - Result: "not a tree" marks with a tree still on them, Woodland 5 to 2, Farmhouse 5 to 1; of the 12 trees Fen judged
    "no" in three rounds, 9 are gone; of the trees judged one, part or joined, one is no longer where
    it was (a "part" that now stands with its neighbour). **Still missed**: three of Farmhouse's big trees, the huge one
    by the street among them. Its 73 ft crown gives way to 12 trunks traced under it (3 to 14 in, mostly less sure). A
    rule that tall crowns give way only to trunks thick enough to carry them was measured and not made: it would also
    undo 54 of 134 trees in Woodland's forest, where tall slim trunks are real. Fen's trunk slice marks are to decide it.

- **Point clouds open as 0.5 mm circles, and the ground as a hillshade** (Fen: "the default view settings for all point
  clouds", "terrain always displayed in hillshade first", "not things the plugin forces onto QGIS, just something in the
  layers"). The look is saved beside each file Ridge Points makes (`<file>.qml`), which QGIS uses whenever the file is
  opened, by the panel or by hand; QGIS's own settings are untouched. Tried in QGIS 4.2. *Show scan* and *Preview*
  clouds are 0.5 mm circles too. A replaced result's `.qml` goes with it.

## 0.8.7.8 (released 2026-12-20)

The first build of 0.8.7 to be released, after eight test builds.

Ninth test build, 0.8.7.8 (261220):

- **The file of everything categorized is `Ridge Points Categories_<code>_<YYMMDD>.gpkg`, in the project's own folder** (Fen). It was
  `Lidar_<code>/<code>_<from>_trees_and_buildings.gpkg`, which read as the airborne scan's alone. The report and
  `README.txt` say which scans it was made from. A run starts from the latest one's tree numbers, edits and run history;
  one of the same day is written over, earlier days' are kept, and the earlier names are taken away.
- A run that stops no longer leaves the last results under the new run's name.
- **Locate individual scans** (*Step 6 › Locate individual scans*; Fen: "apply transform points to specific point clouds
  and redo the merge"). For each scan the merge left out: Show scan (its own local-feet file, now in
  `Lidar Scan_<code>/not placed/`), Transform points…, Preview (the scan in pink where its points put it, how far each S
  lands from its D, how far its walls are from the merged scan's) and Remerge. Nothing is built again, the scans already
  merged stay where they are, and only previewed scans are added.
- **A scan of rooms no longer takes its height from the ground outside.** Woodland's upstairs was "matched" to it and
  accepted. Its floor's elevation is asked for instead.
- A scan placed by points beside one placed by GPS gets heights of the same kind (elevations against heights above the
  ellipsoid, some 28 m apart in New England). Found in the code; no site of ours has had both.
- **The boundary a run kept to is recorded** in `run_info.settings` (`area`), as Ridge asked. The rest of Ridge's brief of
  261220 was there already: the *Boundary* is its "area to process", and `run_info.crs` starts with the map projection's
  code.
- Scans numbered by an earlier merge are taken out of `scans/`; they stayed beside the new ones.

Eighth test build, 0.8.7.7 (261220), from rebuilding all five of Woodland's recordings:

- **A corrected scan left out of the merge is named too.** 0.8.7.6 looked for it by its recording's name while the merge
  gave its folder's (`..._path`, `..._cut`), so the new warning would have missed it. Results made by 0.8.7.6 are read right.
- **Transform points that were given but couldn't be used are said to be that, with why**; the results said the scan had
  none.

Seventh test build, 0.8.7.6 (261219):

- **Crowns in dense forest are shared out round the trunks by DBH** (Fen's circles), by default; *Step 2 › Categorize
  Elements › Advanced › Trees › Crowns in dense forest* has crowns followed through the points as before. A trunk's
  circle is 3 ft and 0.6 ft an inch of DBH (35 ft at most), reaches up to twice that for canopy no one else claims, and no
  higher than a tree of its size grows. Dense is where others touch 70% or more of a crown's edge; other trees keep the crown their points show. A new field, `crown_from`, says which it was.
- **Recordings left out of the merge are said wherever the results are shown** (Fen's Woodland: one scan of five came
  back, every step had its green check, and only a line in the log said so). The status line, the list of ground scans, the
  files and the report's first lines name each one and why, and Step 5 gets a caution sign in place of its check.
- **Transform points given after a build are used**: Run builds again what changed (a finished build was taken as final).
- **A scan placed by transform points keeps its path correction**: the corrected scan is placed again by its points. It
  was built, then left out, because it had no map files.
- **Roofs are as simple as their points allow** (Fen's round 4: 11 of 21 buildings right, 7 of 26 before; what is left is
  mostly "jumbled and jagged" roofs). Seams are drawn straight by up to 8 ft while no more than 2% of the roof points
  leave their faces: Farmhouse's steps between roof levels 127 to 70, points on their faces 92.5 to 91.9%.
- A building found from the ground scan's walls alone is at least 250 sq ft (100 before).
- **Power lines and poles aren't trees** (Fen's round 8, "feel like I id this last time"): an airborne tree at least eight
  times as long as wide with nothing under it, and a traced "trunk" less than 8.5 times as tall as it is thick, aren't
  counted.
- **Scans of rooms get a finer path** (Woodland's house upstairs, whose walk came out doubled by up to 33 ft): where nearly
  all points lie within 8 m, the path is followed on a 0.2 m map from 0.5 m out. It no longer slips (it jumped at up to
  6.7 m/s), and the same points fill 27 and 19% fewer 10 cm cubes on the two scans.
- **After an update, a run asks for a restart of QGIS first** (Fen's Woodland run stopped in "'CrsUnits' object has no
  attribute 'unmeasurable'": QGIS had 0.8.7.2 loaded while a newer version's files were on disk, and took some code from
  each). An update is refused while a run is going.
- **A merge is made again when transform points, the choice of scans or the engine's version changed**; it was used again
  unless a scan had been rebuilt, so points given later changed nothing.
- **Corrections count for scans without GPS** (all five of Woodland's). Each was said to have "failed" and was left out,
  because map files were looked for and such a scan has none; path correction was skipped without a word. Their cleaned
  points are looked for now, and path correction runs.
- **A scan is levelled only if its walls then stand at least twice as straight** (Woodland's second house scan: 2.18
  degrees before, 2.38 after, accepted).
- An anchor with no GPS is said to be placed by transform points, not to agree with its GPS "to 1000000000.0 m".

Sixth test build, 0.8.7.5 (261219):

- **Ridge opens the ground DEM again** (Fen's Mac: "CRS NAD83(NSRS2007) / Massachusetts Mainland (ftUS) + NAVD88 height
  (ftUS) has no EPSG code"). Grids were written with the positions' and heights' systems combined, which has no code of
  its own. They now carry the positions' system with its code; the height system's name is in the file's metadata
  (HEIGHT_SYSTEM) and the height unit stays on the band. The heights themselves are unchanged.
- **Trees, from Fen's seventh review** (23 trees answered: 12 of 18 traced ones had lost crown, 4 of 5 airborne ones weren't
  trees).
  - A traced trunk carries on up to its crown where the points thin out, and gaps of 2 to 3 ft can be crossed. Traced
    trees under 60% of the height their trunk and the canopy suggest: Woodland 48 to 13%, Newbuild 22 to 9%.
  - An airborne tree that stands where the ground scan saw the ground all round and no trunk isn't counted (45 at
    Farmhouse, 47 at Woodland, 16 at Newbuild). A real tree whose trunk was never traced can be lost this way.
  - Below 8 ft a tree is its trunk and what is within 3 ft of it: parked cars and shrubs are no longer in it.
  - A "trunk" too thick for its height (a power pole: 54 in and 35 ft) gets confidence 0.2 at most.
- **Buildings, from Fen's third review** (20 at Farmhouse, 4 at Woodland, 2 at Newbuild). Of 21 places marked as missed,
  17 are now on a building (4 before); the six false ones taken from tree canopy are gone; none of the eight "not a
  building" marks at Farmhouse is on one.
  - Every piece of a building's roof is kept, not the largest alone, and how far a point's plane is judged follows how
    dense the scan is (Farmhouse's airborne scan has 0.4 points a square foot, Woodland's 2.6).
  - A high, solid patch whose points lie on no flat or sloping surface is dropped.
  - A building that crosses the boundary is found whole, up to 60 ft past the line.
  - Roof edges are drawn straight: 6 to 9 corners a face (about 170 before), and Farmhouse's false steps between roof
    levels 265 to 121.
  - Points more than 2 ft above a roof are trees over it; walls and gutters up to 2 ft outside an outline are building.
- **Closing a QGIS project empties the panel** (Fen: "Ridge Points still has the last files data shown"). As QGIS took the
  layers away, the boundary's box saved the old inputs into the emptied project, and the panel read them back. What
  Assess found, the scans' walks and the diagnostics file are let go of too.
- **Tree detail in the panel** (Step 2, Categorize Elements, Advanced, Trees; Fen: "I was actually thinking too few").
  Higher: more, smaller airborne trees (a narrower search window round each treetop). The default, 1, is unchanged until
  Fen's review answers are in. Against trunks traced by ground scans (6 in thick and 25 ft tall or more), in the walked
  areas: Woodland 145 treetops for 512 trunks at 1, 329 at 1.5, 547 at 2; Newbuild 35 for 69, then 66 and 99;
  Farmhouse 24 for 23, then 53 and 74. At 2, about half the trunks have a treetop within 12 ft (18 to 35% at 1), and
  about half to four fifths of the treetops have no trunk that near.
- **No more trees made by the boundary's line** (Fen's picture: a row of trees on it). The canopy is looked at 60 ft past
  the line. A tree standing outside isn't counted; the part of its crown that reaches in is drawn, in its own layer
  (`crowns_outside`; Fen: "keep their crown"). A 10-acre Massachusetts site: 283 trees before, 263 now and 32 such crowns.
- **Canopy trees' outlines match their points** (Fen's review page: an outline beside its tree). Where ground scans reach,
  crowns are grown again in 3D, but the outline, height and widths stayed as first seen from above. They are now drawn
  from the points as labelled in the finished clouds. Points inside the outline, the middle tree, before and after:
  Farmhouse 58 and 99%, Newbuild 86 and 100%, Woodland 77 and 100%; trees under 80%: 46 to 67% before, 1 to 8% after.
  Crown widths there grow by 6 to 10 ft in the middle (Ridge takes them as mature spread). Trees left with under 20
  points (29 of 116 at Farmhouse, 2 of 92, 11 of 473) keep their first outline, with confidence 0.2 at most.
- **Result files say what is in them and which scans they came from** (Fen): `<code>_airborne_trees_and_buildings.gpkg`,
  `<code>_airborne_ground.tif`, `<code>_airborne_classified.copc.laz`; `combined` where ground scans were used too,
  `scan` for ground scans alone. A project's earlier files are carried over (tree numbers, edits) and replaced.
- **Working files are deleted after a run that finishes** (Fen), unless *Keep working files* (Step 4) is ticked. A
  stopped run keeps them, to carry on. The ground scans' own build is kept. The two grounds that *Shear to the airborne
  ground* reads move to `details/ground_compared`.

Fifth test build, 0.8.7.4 (261219):

- **Runs on ground scans alone** (Fen). Their own ground is used, kept only where it joins the walked area; buildings only
  where walls were seen; tree heights as far as seen. The report says what nothing could check, and Assess and the
  status line point to the free USGS download. Measured against airborne ground at Woodland, Courtyard and Garden:
  within 6 ft of the path 0.4 to 5% of cells over a foot too high, beyond 30 ft 13 to 33%; using the walking path's
  height to correct it gained almost nothing, so it isn't done.
- **Mesh and Gaussian splat have settings in the panel** (Step 2): the mesh's detail, a photo-textured copy, floating
  pieces; the splat's quality and COLMAP camera refinement. Made in feet into `mesh/<scan>` and `splat/<scan>` in the
  scans folder and listed under Results. **Ticked after the scans were built, they are now made** (they never were),
  from the finished scans, without building or merging again.
- **Brush under Advanced › Dependencies**, with an Install button (its official build, kept only when its fingerprint is
  the published one). It counts as missing only while a splat is ticked.
- **Points over gaps in the ground no longer get heights of thousands of feet** (PDAL mixed the raster's empty cells in
  as -9999: 1,612 points in a 10-acre airborne run; trees 10,900 ft tall in a ground-only one).

Fourth test build, 0.8.7.3 (261219):

- **Anything from raw to finished can be put in** (Fen: "work on it from where it's at"). One piece of a USGS tile and
  one ground scan were saved in 51 forms and run; what was refused, crashed or came out wrong is fixed:
  - a coordinate system is read from all three places a LAS file may keep it (USGS's Massachusetts tiles and older
    state tiles were said to have none);
  - moving a file to another zone no longer ends the program (and QGIS with it);
  - an airborne scan whose heights are in metres though it says, or implies, feet is found out from the slant of its
    laser beams, and converted;
  - a ground scan in the scanner's own metres is placed by its transform points at its true size (it was placed at a
    third of it, with a warning), and needs no coordinate system of its own;
  - a ground scan with heights in metres, or GPS heights, is stood on the airborne ground instead of stopping the run;
  - degrees, web map systems (EPSG:3857) and a wrong coordinate system are refused in plain words; tiles whose heights
    are in different units are no longer merged as they are; a conversion PROJ can only do roughly is said.
- **The panel in steps**, one open at a time: Inputs, Optional Processes, Assess Inputs, Run, Results, Post Processing,
  then Advanced (with Diagnostics). A green check follows the title of each complete step; a caution sign marks where
  something needs attention. Buildings and Trees are under Categorize Elements, with one Advanced for both.
- **Assess Inputs, scan by scan**: ground scans, then airborne scans, each in bold with its own information; what is
  needed at the very top. For recordings, **how it was walked against the field guide** (standing still at the start,
  length, spinning, turning, pace, ending where it began, coming back), read from the motion sensor and the path, with
  what to do next time; what can't be told is said.

Third test build, 0.8.7.2 (261219), from Fen's Woodland recordings:

- **Assess no longer asks for transform points already given**: a recording's folder was compared in two forms (with and
  without a slash at its end). When the scans or their points change, what Assess said before is cleared. Several
  things needed show as one short line. A scan without GPS is matched to one placed by transform points too.
- **A scan with its own transform points is never left out of the merge**: the points were used only for the scan the
  others are merged onto; now, when a scan's walls can't be matched, its own points place it.
- **What the S points were picked on is asked for each recording** (RayStudio's export, or Ridge Points' local-feet
  file); one setting for all turned the barn 50 degrees. Where RayStudio's path is unusable the points are refused, with why.

Second test build, 0.8.7.1 (261219), from Fen's run on Woodland:

- **"Zero-size array to reduction operation" at 72 % fixed.** The raw scans were in the scanner's own coordinates (near
  0, 0): assigning a coordinate system labelled them, it didn't move them, so no point fell inside the boundary and
  the run went on with an empty scan. Assess and Run now say at once which scan isn't on the site and to give it
  transform points; a scan with no points inside the boundary, or none a foot above the ground, no longer crashes.
- **A point cloud placed by transform points from its own coordinates also gets its height**, from the airborne ground,
  as one offset (as recordings do, decision 261210): the D points carry none, so it stood 946 ft under the site. A
  scan whose height drifts along the walk is said, and one that doesn't fit the ground stops the run.
- **Rolling diagnostics** in the project folder's `Ridge Points Diagnostics`, one file for each computer, a week kept:
  each run's start, steps, messages and end, with the full diagnostics. **Copy diagnostics** and **Open diagnostics
  folder** are now under the progress bar.

First test build:

- **Correct the walk's path is on by default** (it acts only where a walk doubles itself by over 1 ft).
- **A cloud with no coordinate system in its file uses the one set on its layer in QGIS** (Fen's Mac, 261218: "Lidar
  Scan Home Raw … doesn't say which coordinate system it is in", though its CRS was set under the layer's
  properties; QGIS keeps that in the project, not in the file). The panel passes the layer's CRS for files that
  declare none; the run writes a copy with it (the original is unchanged) and the inputs check and the report say
  so. A file with none anywhere is asked for before the run, naming both ways to give it one.
- **Transform points for a point cloud file** (Fen's Mac, 261218: with one selected in Ground Scan(s), Transform
  points… said "Select one recording in the list first", and nothing showed which transform points a scan had).
  They now go with any selected scan; the list shows each scan's beside it (and in its tooltip), and the panel says
  when they are set or cleared. A point cloud file is moved by its S/D pairs in a copy
  (`working/placed/<name>_placed.laz`, made once; the original is unchanged), after any conversion into the
  project's system; the report says how far it moved, and pairs that can't be used stop the run, said plainly. A
  removed scan's transform points are forgotten with it.
- **docs/TOOLS-TRIED.md**: every outside tool tried, and what came of it.

## 0.8.6: the doubled walk, building rules, shared development (261216)

- **Leave out doubled passes is on by default** (Fen 261216). A project that saved it off keeps it off.
- **Field guide (PDF)** opens in the computer's PDF viewer; nothing is saved in the project folder.
- **Review pages (buildings and trees, Fen 261216)**: the airborne scan shown by default, coloured by class like
  the ground scan (a shade darker). Fen hadn't seen it needed ticking on, so airborne-only buildings looked empty.
- **Fen's two basic rules for buildings** (261216): a wall never goes above the highest roof, and every wall's top
  meets the underside of the roof over it (stepping straight up or down where roof levels meet). Checked
  (`shells.rules_broken`, tests in `test_building_rules.py`) and made to hold before the GeoPackage is written
  (`shells.fit_walls_to_roof`); a building still breaking one is named in the report. Farmhouse: 13 of 14 buildings'
  walls moved; 1 left with one wall 2.5 ft short (said). The review page's red box was one eaves height per
  building, wrong on multi-level roofs (11 of 14 at Farmhouse): next round draws the real wall faces.
- **The project's vertical system follows the run** (Fen 261216): the project was NAVD88 in metres, so QGIS drew
  the airborne scan (stored in US survey feet, declared) 60 ft low in profiles while the scans (no vertical system
  declared) were drawn as stored. After a run, a project vertical system in another unit is set to the run's, and
  the panel says so.
- **Start fresh…** (Advanced): forgets everything Ridge Points saved in the QGIS project (inputs, settings, last
  run, warnings) and takes its layer groups out; files on disk are not touched.
- **Farmhouse's doubled ground (issue #5)**:
  - the height correction follows the drift more closely (smoothing chosen per scan on held-out seconds:
    Farmhouse's wander 6.1 → 1.1 ft); Leave out doubled passes is decided after it;
  - **Correct the walk's path where it doubles itself** (Inputs › Advanced, off by default): the path correction
    (D39/D40), kept if no return is left doubled by more than 1 ft. On Farmhouse: one ground line in Fen's
    section, returns 6.1 → 0.8 ft, scan ground within 1 ft of the airborne 61 → 74 % (more than 2 ft off: 18 →
    4 %); but the main walk's walls 5.8 → 8.8 in thick, the left house wall doubled about 1 ft sideways. Hence
    off by default; a height-only version is next.
  - each correction records which version of the scan it was made from, and is made again when that changes.
- **Copy diagnostics shortens paths** (the home folder becomes ~, a cloud drive <cloud drive>), for issues.
- **The repository is ready for shared development** (brief `2026-12-16-fenjoh-shared-development.md`).

## 0.8.5: from Fen's first 0.8.4 runs (261216)

- **Leave out doubled passes now works on Farmhouse's doubling**: decided on the scan after its height correction
  (before, it was decided on the uncorrected scan and missed the 2 ft doubling the correction left). Untick it
  and Run New to have the scan whole again. Not yet checked end to end on Farmhouse (Fen asked for the build first).
- **Heights left in metres by a conversion are caught**: on Fen's Mac, PROJ converted the airborne scan's
  positions into US survey feet but not its heights, and the file said feet; the plugin now compares the heights
  before and after, scales them itself if they weren't (×3.2808 from metres) and says so. Copies made by 0.8.4
  are made again.
- **Run always includes the built ground scan**: a run went ahead with the airborne scan only, saying nothing
  (so no scan buildings: the Farmhouse house came out as trees); now the built merged scan is added and the panel says
  so.
- The version number under Advanced.

## 0.8.4: heights, thin walls, clearer files (Fen's Farmhouse run and round 1, 261215)

- **The ground scan's heights are checked against the airborne ground, and acted on.** Until now the
  disagreement was measured and only said as figures (Farmhouse: "median -0.84 ft, half within -1.91 to
  +0.04"; Woodland round 1: a house scan 945 ft low was warned about and blended in, giving buildings a
  ground of 155 ft and -7 ft). Now: more than 20 ft off stops the run before anything is blended, saying
  what to do; half a foot off in the middle, or 40% of the ground over a foot off, is a red ⚠ at the
  top of General after the run, naming the fix.
- Leave out doubled passes used to be undone by a correction made before it (each correction now records what
  it was made from).
- **A walk that doubles itself is a red ⚠** naming the fix (Leave out doubled passes, then Run New). Fen's
  Farmhouse section showed two grounds about 2 ft apart; both were the main scan's own, from passing the same
  side of the house twice at different heights (the engine had said "4 of 4 places the walk returns to are
  doubled ... up to 2.3 ft" in one line). The scans agreed with each other there within half a foot. Neither
  the shear nor the thin-wall choice between scans can take this out.
- **Shear to the airborne ground** (Post processing): every point of the finished ground scans moves
  straight up or down by a smooth surface (airborne ground minus the scan's, from the last run), so the
  heights agree; nothing moves sideways; it follows what is wider than a spacing you choose (50 ft by
  default). Before you say yes it shows how much it helps on ground it wasn't worked out from. Undo, and
  made again after a rebuild, like the transform-point adjustment. Each point keeps how far it moved
  (`HeightShift`).
- **Thinner walls: the final cloud** (`pipelines.final`, Fen 261215). First tried: one scan kept per block 1 ft
  across where several saw a wall; measured on Farmhouse it didn't help (7.0 in against 6.7 in), because most of the
  thickness is inside each scan (its own noise, and a walk passing twice). Now the final cloud is the scan
  engine's smoothed copy (each scan's points moved onto a small fitted surface; one scan per 3 cm spot; points at
  least half an inch apart, so a spot measured again and again counts once), each point given the class, tree and
  building of the nearest point of the labelled cloud (PDAL's filters.neighborclassifier). Farmhouse: walls 3-4 ft up
  4.7 in against 6.9 in (median), 9.9 against 16.5 million points, 93 of 96 trees. The every-point cloud stays
  for measuring.
- **Clearer file names** in `Lidar Scan_<code>/`: `<code>_scan_final.copc.laz` (THE ONE TO USE),
  `<code>_scan_classified_all_points.copc.laz`, `<code>_scan_unclassified.laz`,
  `<code>_scan_smoothed_unclassified.laz` (was `_scans`, `_scans_points`, `_scans_smoothed`). The final
  cloud is loaded and shown; the every-point one is loaded hidden. Contract and Ridge brief updated
  (`docs/briefs/2026-12-15-...-final-scan-cloud-for-ridge.md`).
- **Clouds drawn as 0.5 mm circles** in every style the plugin makes (and the .qml files).
- **One Diagnostics section** (was Report, and Copy diagnostics under Advanced): versions, inputs,
  settings, **what is running now**, the status line, and the last run's report; Copy inside it.
- **Long steps with no progress say so** (writing a labelled cloud: "one PDAL step that shows no progress
  until it ends").
- **Field guide (PDF)** under Advanced: `SCANNING-TECHNIQUE.md` written as a PDF by Qt (nothing to
  install), in the project folder, and opened.
- **Buildings, from round 1**: an airborne "roof" the ground scan saw all round with no wall under it (a
  hedge, a clump of trees) is no longer a building. A house found from its walls takes its eaves from
  the lower walls' top (Newbuild's new house: the gable ends had made its walls too high), and where two
  opposite walls rise to a peak it gets a gabled roof with the ridge there (`roof_from` = `walls`), instead
  of a flat top. Buildings review round 2.

## 0.8.3: buildings from the ground scan

From Fen's Newbuild run (261213): a house built after the airborne scan had no roof there, so it was never
found, and its walls came out as trees (352,000 points under 6 tree IDs).
- **Buildings from the ground scan's walls** (`points_core/scanbuildings.py`), where the airborne scan
  has no roof: full-height columns of points (6 of the 7 one-foot slices from 1 to 8 ft), grouped;
  straight wall runs in each group (`shells.wall_lines`, a looser thinness: a house going up shows its
  framing from both sides); a group whose walls meet at a corner and add up to 30 ft is a building.
  Outline: the walls and the space they enclose, squared, at the walls' outer face. Eaves: the walls'
  top. Roof: the scan's own points above the eaves when it saw enough of the roof, else "not seen" (no
  roof made up). Newbuild: the new house found (796 sq ft, walls 11 ft, 100 % of the outline on seen
  walls); its scan's building points 78,000 → 567,000. The woods gave no buildings.
- **Upright structures that aren't buildings** (a lone thin wall run: a fence, a freestanding wall):
  class 1, never part of a tree.
- **Buildings you draw** (Post processing): a polygon layer kept in the project folder; each shape is a
  building and replaces a found one it overlaps.
- Contract: `footprint_from` gains `scan_walls` and `drawn`; new `roof_from`; class 1 used for
  structures (brief `docs/briefs/2026-12-13-...-buildings-from-scans-for-ridge.md`).
- Fixed on the way: roofer with relative paths (since 0.8.1 it runs inside its output folder); a roof
  face collapsed to a point crashed the run (Farmhouse, 19 buildings).
- **Buildings review round 1** with Fen (a private page, as for trees): Newbuild, Woodland, Coastal.

## 0.8.2: from the second run on the Mac

- **The boundary was in the wrong coordinate system** whenever the scans were converted into the
  project's (new in 0.8.0): the panel put it into the airborne file's own system (Farmhouse: UTM metres)
  while the run used the converted file (Maine East, US feet), so it lay far off, every scan was
  cropped to nothing and the run stopped at the grids. It now goes into the system the run uses.
- A boundary that misses the scans now stops the run before anything is read, and says where each is.
- The boundary box opened on the first polygon layer in the project when none was chosen (QGIS's
  default); it now opens empty.
- "Target coordinate system for process (project CRS)": follows the QGIS project's unless another is
  chosen; raw recordings have none of their own (their GPS is in degrees), and the tip says so.
- The panel, from Fen's second round of comments (261213):
  - every form laid out the same way: labels in a left column, inputs lined up to their right, notes
    under the inputs;
  - one status at the top of General, above Run: the next step, step by step ("Step 1 of 4: …"), what a
    run is doing, and anything needing attention in red after ⚠;
  - Assess inputs in its own caret; Post processing (colour the clouds, fix trees, adjust the scan) and the Report inside
    Results; Advanced at the bottom with Dependencies inside it, opened by itself when something is missing;
  - one Add… button per scan list, its kinds in a menu (USGS download among the airborne ones); Remove
    selected; several selected with Shift or Ctrl;
  - surveyed points and transform points from a file or a layer;
  - the inputs' advanced settings in one Advanced caret; a note under Blend band; Mesh and Gaussian
    splat say "Under construction".
- **Adjust the merged ground scan with transform points** (Post processing): one pair moves it, two or
  more also turn it; heights kept; Undo; made again after a rebuild (`points_core/adjust.py`).
- **"Ground-based scans are already cleaned" is gone**: decided per scan (built by the engine: not
  filtered again; any other file: filtered).

## 0.8.1: from the first run on the Mac

From Fen's first run on the Mac (261212: the engine installed and Farmhouse built):

- **Folders a person can read** (ARCHITECTURE §6.2): finished files in `Lidar Scan_<code>` and
  `Lidar_<code>` themselves, each scan under `scans/`, the rest under `working/`, `details/`,
  `quality/`; a README in each; **Clear working files** in the panel.
- **The panel** (§8): Assess (one plain line; detail in a closed caret) and Results in General;
  Buildings, Trees, Mesh and Splat under Optional Processes; "Scan 2 of 5" in the status.
- **Assess** asks for transform points up front only when no scan has GPS.
- **Settings follow the QGIS project**: defaults in a new project, the saved ones when one is opened.
- **Results** lists the files written, loads the scans' paths and quality map even when nothing was
  classified (0.8.0 said "Nothing to load"), writes QGIS style files beside the clouds (by class, by
  tree, by scan, colour) and can show only the selected trees' points.
- **Install folder** is visible (`ridge-points`) and can be chosen; a closed caret hides its contents.
- Fixes: roofer's log no longer lands in the folder QGIS was started in.
- Where files are changed for Ridge: `docs/briefs/2026-12-12-ridge-points-0.8.1-folders-for-ridge.md`.

## 0.8.0: one plugin

Fen, 2026-12-10: the scan pipeline and RidgePoints become one plugin, Ridge Points. The design is in
`docs/ARCHITECTURE.md` (new; its Appendix A is the decision log from here on).

- **The scan pipeline is in this repository as the engine** (`engine/`): a stand-alone package the plugin
  runs as a separate program. Stages are registered once (`points_engine.stages`); sources are classes
  (`RavenRecording`, `PlainCloud`); a run is a restartable `Job` with a record (`job.json`); several scans
  are a `Site` (build each, check for doubled areas, choose the anchor, merge, write the map files).
- **The cloud "as measured"** (new stage `asmeasured`): stray points removed, nothing moved or smoothed.
  The merged one (`merged_asmeasured.laz`, each point carrying its scan) is what the core classifies.
- **Fix: the engine's LAZ files carry their coordinate system as WKT.** It was stored in an older form
  that the core could not read: none of 23 exported files showed one, so every one would have been
  refused. Test added.
- **Fix: NumPy 2.** `ndarray.ptp()` is gone in NumPy 2; three calls replaced (`trunks.py`, `stems.py`).
  A run would have stopped where two low trunks stand close. The three tests that failed now pass.
- **The panel**: "What's needed" at the top (PDAL, scipy, roofer, the scan engine: anything missing, with
  a button or what to do); a **Scans** section (recordings, the coordinate system, defaulting to the
  project's, Build scans, real progress from the engine's records, Stop). A build keeps going if QGIS is
  closed, and the panel picks it up again. The result is added to the Site's ground-based scans.
- **Install scan engine**: its own Python 3.12 (micromamba, conda-forge) and libraries (pip) into
  the `ridge-points` folder in your home folder (or the folder you choose). **Not yet run on a Mac or on Windows**: that is the test of this version.
- Tested on Ubuntu (the maintainers' workstation) with real PDAL 2.10.2, roofer 1.1.0-beta.2 and QGIS 4.2.3 (the panel drawn off
  screen): core 95 tests, engine 51.
- **Heights** (first whole-chain runs, 261210 to 261212): the height always comes from the reference ground
  as one offset; a walk whose height wanders is corrected along its path (`path_height`: the Woodland barn 41 %
  to 68 % of ground within 1 ft, walls unchanged); a **loose shear** last (`shear`); with surveyed points, a
  **points shear** (RDG's Emlid process); a **tight shear** only as a person's choice. Each judges itself on
  data it did not use and refuses when it does not help. Tried and removed: tilt from the accelerometer.
- **The reference ground** (`reference.py`): the airborne ground corrected by surveyed GPS points (Emlid RTK
  FIX) wherever they are. RDG's claims to reality are in ARCHITECTURE §2.2.
- **Scans are converted into the project's coordinate system**, heights too (`convert.py`); several airborne
  tiles are merged; **Assess the scans** says what each has and what is needed before running.
- **The panel is rebuilt to Fen's layout** (ARCHITECTURE §8): one Run, Pause, Stop; Inputs with a project
  folder and code; check boxes on Buildings, Trees, Mesh, Gaussian splat.
- Run on real scans: Coastal, Woodland barn, Courtyard, Newbuild site, Longwalk (ARCHITECTURE §5).
- **Second build of 0.8** (261212): a scan is levelled by its walls when they agree (`level`); the foot of a
  wall is classed as building; the quality map (`quality`); airborne lidar downloaded for the boundary
  (`points_core.airborne`; not yet checked against the live service); roofs found in airborne tiles that
  have no building class; doubled passes can be left out (`cut_drift`, a check box). Core 97 tests, engine 59.
- `docs/SCANNING-TECHNIQUE.md`: the field notes, condensed.
- Not in this version (Planned in ARCHITECTURE): ground found with the airborne scan as a guide, change
  since the airborne scan, cutting out a drifted part, the anchor chosen by overlap, the Other and
  understory classes, download by polygon, tiling, saving inside long stages, the quality map.

## 0.7.8

From Fen's review rounds 3 to 6 (2026-12-09; the full write-up, methods and how to carry on are in
`docs/briefs/2026-12-10-trees-and-roofs-handoff.md`):
- **Small stems seen briefly are trees.** Round 4 asked about 72 short traced pieces: of those 3 to
  12 in thick, seen as 3 or more slices starting within 8 ft of the ground, 8 of 9 were real trunks.
  Kept as less sure trees (about 400 on his site). Round 5 checked their rings: 7 right, 2 not a trunk,
  3 unsure.
- **A trunk only narrows going up.** Rounds 5 and 6: ring sizes were mostly right (2 of 66 too big),
  but on 9 of 59 stems Fen saw rings get wider and narrower again; those wide rings had taken in brush
  or a neighbour. They no longer count toward the trunk's width (the root flare may be wider). On his
  site, 1,395 rings on 525 of 1,215 stems; the report says how many.
- 1,144 traced trees kept on his site (was 736). Scores against his earlier answers: round 2 trunks with a kept tree 17 of 28 (was 14);
  his several-tree cases 20 trees from 26 trunks (was 16); round 3 trunk marks found 24 of 37 (was 19).
- Round 6 (16 trees from the ground up): stems given to other trees were right 15 of 20; stems put in
  a tree were right 22 of 39, with 5 that are their own trees, 8 not wood. Next: one trunk traced
  twice side by side (two "main trunks" in one tree), huge rings round a clump of small trees,
  fallen and leaning trees, saplings. See the brief.

## 0.7.7

From Fen's review round 2 (15 trees, 2026-12-09):
- **A traced tree is judged by its own trunk.** It was kept only where the ground-based scan had shaped
  the ground under it (its share of the blended ground 0.95 or more). Under thick forest the scan sees
  little ground but the trunks plainly: 9 of the 14 traced trunks Fen marked had been dropped (23 to 35
  round slices each) and their area given to airborne-scan trees that lump several trees together. Now
  kept with 5 good slices or more (or as a less sure stem); the ground's share only lowers the confidence.
  On his site: 736 traced trees kept (was 440); his round 2 trunks with a kept tree 14 of 28 (was 5);
  his several-tree cases now 16 trees from 26 trunks (was 9). Round 1's checks unchanged.
- Still to do: saplings 2 to 3 in thick (too few points a slice to fit a circle); fallen and leaning
  trees; airborne-scan trees that take in two crowns.

## 0.7.6

From Fen's first tree review (21 trees, 2026-12-07):
- **Trunks seen in pieces are stacked.** Small understory trunks he could plainly see had been found as
  one to three round slices at a time between leaves, each turned down as "too few rings", and the
  neighbour's crown grew over them. Pieces are now stacked into columns across gaps of up to 6 ft (each
  about the size of the one below and above it, near enough across); a stack with 5 rings or more is
  judged like any trunk and kept as a less sure stem. On his site: 136 stacks kept, 67 more traced trees.
- **A tree is one body.** Trees that came out as a crown plus a blob 20 ft away: each tree keeps its
  largest connected piece (2 ft cubes); stray pieces go to the tree they touch most (1.4% of points on
  his site). The report says how many.
- Not yet: saplings 2 to 3 in thick show too few points per slice to fit a circle (his tree 1054); and
  airborne-scan trees that take in two crowns (350, 193). Next round.
- Test runs here: the stand-in for PDAL merged two scans stored from different offsets wrongly (the barn
  scan landed 396 ft south). Real PDAL, which the plugin uses, was never affected. Fixed, with a test;
  six of round 1's trees had been judged on that wrong data and are in round 2 again.

## 0.7.5

- **The big tree between the house and the barn is one tree** (Fen, 0.7.4: four trunk dots and two
  crowns). Looked at on his own points: its trunk is plainly round from 1 to 5 ft (32 in), then divides
  into stems too broken up by leaves to follow. Two fixes:
  - A short, wide, round trunk from the ground that carries wood and leaves above it is a tree (it was
    turned down as "shorter than 8 ft"); stems standing on it are its forks. The same ring with nothing
    above it (a boulder, a stump, a post) is not.
  - **Walking down from the tops** (Wang et al. 2021's graph pathing, Fen's "scan up and down"): each
    airborne tree's top near a traced trunk is walked down through the points, each step to the lowest
    point near it, which follows the wood. Where it lands on a traced trunk (or within 12 ft of one along
    the points), that airborne tree is the traced tree's top and steps aside. On Fen's site it joins the
    big tree's two leaders to its trunk, and one other top; every other top walks down to its own trunk.
- Joining broken trunk pieces is worked out all at once (two scans together had made it very slow).
- Tests added for all three.

## 0.7.4

- **TreeID was 0 on Fen's labelled clouds.** Two causes, both found by running real PDAL (2.10) and
  real QGIS here: PDAL's colorization reads only the first band of a multi-band raster, whatever band
  it is asked for, so the 3D tree labels are now one single-band file per height slab; and the crowns
  were grown on a quarter of the points, so most cells held no sampled point: gaps are now filled from
  the nearest labelled cell and point, then from the airborne crown. On the house scan, every
  high-vegetation point now has its tree (was 3%). Tests added.
- **Class counts**: PDAL 2.10 lists the classes with `enumerate` but counts them only with `count`; both
  are asked for now (the report's "0 found to be ground").
- The whole run checked end to end with real PDAL and real roofer (two ground-based scans), and the
  By class / By tree styles checked in real QGIS.

## 0.7.3

- From Fen's first real run (both ground-based scans, a 103-acre boundary): it worked end to end.
- **Stems traced down** (Fen: the big tree between the house and barn came out as four trunks): stems
  that each sit on the same trunk below them are one tree, when that trunk is no wider than the stems
  on it together (Fen's rule). Test added.
- **The labelled clouds are coloured** on loading: *By class* (ground, low / medium / high vegetation,
  building, noise) and *By tree* (each TreeID its own colour); buttons in Results switch them. (QGIS
  had drawn only the classes it knew from the airborne file, so vegetation looked missing.)
- PDAL's class counts are read in the form MacPorts' PDAL writes too; when they can't be, the report
  shows what PDAL wrote. Test added.

## 0.7.2

- With a boundary, a COPC airborne scan is read only inside it (COPC is indexed by area), not the whole
  tile. The first step's label says what it does: reading the airborne scan, keeping its own ground
  and noise (it said "finding ground", which it no longer does).

## 0.7.1

- Fen's first run on a whole airborne tile (88.6 million points) was slow at "finding ground in the
  state scan": it was the noise filters, run again over every point. The airborne scan's own ground
  and noise classes are now used as they come (one pass); only ground-based scans are cleaned and
  have their ground found.
- **Boundary** (optional): a polygon layer, or one drawn from the panel (*Draw…*); without one, the
  whole airborne scan. Points outside it are left out from the start.
- Big tiles: the points around buildings are read building by building, and the 3D tree labels cover
  only the ground-based scans' area (elsewhere TreeID comes from the airborne crowns).
- "State scan" is called the **airborne scan** everywhere people read it (Fen). The file roles stay `state`.
- The RidgePoints logo (two chevrons of points, after Ridge's) on the toolbar button and in the plugin list.

## 0.7.0: RidgePoints

- **Renamed RidgePoints** (repository fenjoh/ridge-points). Output files `<site>_points.gpkg`,
  `<source>_points.copc.laz`; contract v5 (brief to Ridge: `docs/briefs/2026-12-06-ridgepoints-0.7-for-ridge.md`).
- **A panel like Ridge's** (panel only; the Processing tools are gone): Site (state scan, any number of
  ground-based scans, output folder), Buildings, Trees, Run, Results; Copy diagnostics; Update from zip.
- **Install roofer** from the panel (macOS Apple silicon, Windows, Linux builds of roofer 1.1.0-beta.2);
  checked before each run, with a plain warning when missing (buildings are then their outlines).
- **The state scan's own ground** is used as it comes (it was found again with SMRF before: the slow
  first step Fen noticed). SMRF only when a state scan has no ground class.
- **Several ground-based scans** are taken together; how well they line up is measured and reported.
- **Buildings**: roofs from roofer on the state scan's roof points, checked and fixed against them;
  walls straight down from the roof's edge (scan walls experimental). New layers
  `building_wall_faces`, `building_roof_steps`.
- **Trees**: traced from the trunk up where the scans cover them well, crowns grown in 3D, TreeID per
  point in 3D; the state canopy elsewhere. New layer `trunks`; tree fields `method`, `forks`,
  `dbh_estimated`, `trunk_sure`. Smallest DBH 2 in (a setting).
- On RDG's sample (5½ minutes headless): the house 15 roof faces fitting 95% of its roof points, 40
  steps, 18 walls; the barn a plain gable on 4 walls; a third flat-roofed building east of the barn.
  1,004 trees: 188 traced (39 less sure), 816 from the state canopy; the big tree NE of the house one tree.
- Tree edits now record the edit and re-run (trees and what follows only); traced trees can't be
  merged or split yet (the panel says so).

## 0.6.0

- **Building shells** (Fen, 2026-12-06: build the buildings as Bonsai walls, roofs, windows and doors):
  walls seen in the ground-based scan, roofs fitted as gable wings to both scans (the state scan's
  last returns reach roofs under trees), the outline from where the scan sees no ground inside seen
  walls together with the roof less its overhang. New layers `building_walls` and `building_roofs`
  (contract v4); Ridge builds the IFC (brief sent). Windows and doors are next.
- On RDG's sample: the house 3,634 sq ft from its walls, 14 walls (13 seen), 8 roof faces; the barn a
  gable 1,621 sq ft on 4 walls (2 seen); the third building (state scan only, under trees) stays its
  roof outline.
- *Run everything* has "Work out buildings' walls and roof faces" (on); the layers load as Walls and
  Roof faces.

## 0.5.0

- **Tree method choice** (Fen, 2026-12-06: "B as the default but give the option"): Run everything has
  a *Tree method* (B default, A, C). Splits between trunks now grow over the canopy instead of
  straight lines.
- **Trunk bases off by default** (Fen: the 1–3 ft trunks "work poorly in so many cases … DBH is
  safer"); still an Advanced option. Without them the big tree NE of the house comes out in pieces
  again: Merge selected trees, kept for re-runs.
- **Resume after a failure**: every step was already saved and reused; labelled clouds and the
  GeoPackage are now written under a temporary name and renamed when complete, so a failed run
  restarts from the last good step (test added).
- On RDG's sample: 964 trees, 192 with a trunk, 72 multi-stem, 39 crowns split between trunks; the
  dense stand south of the house in about half as many pieces as 0.4.
- A 3D file with all five methods' tree IDs on the points is with Fen (not in the plugin).

## 0.4.1

- **Barn fix** (Fen, 2026-12-06: the barn came out as trees). The state scan sees its roof clearly as
  one return per pulse, but the strict 1-ft flatness test failed on sparse, noisy state points, so only
  a strip was found. Roofs are now found by the single-return signal in two levels (clear roof grown
  into probable roof under overhanging branches), with a looser flatness test on a smoothed surface.
  Peak and eaves are the 95th and 10th percentiles of the clear roof's elevation (overhanging tree
  tops aren't the roof). On RDG's sample: the barn ~1,460 sq ft (was ~470), eaves 18 ft; no tree
  became a building.
- A side-by-side comparison of five tree methods at five spots is with Fen (not in the plugin).

## 0.4.0

- **Bottom-up trees** (Fen: the big tree NE of the house was still in four pieces; "if a tree starts as
  one trunk at the ground, its whole canopy is one tree"): trunk bases fitted ~2 ft up; stems at DBH
  rising from a base are one tree; robust, hollow trunk fits; trunkless crown pieces over clearly
  seen, empty ground join the crown whose trunk they grow from. That tree is now one (58 ft wide,
  28-inch base), with no special case for it.
- Reassess splits by the trunks under a crown first, treetops second (and a bug where it was handed
  the raw trunk circles is fixed, with a test).
- On RDG's sample: 1,156 trees (916 in 0.3.0): many more trunks are recognised (401 with a trunk,
  275 with a base, 94 multi-stem; 0.3.0: 120). The woods are split into more, smaller trees where the
  scan sees many trunks (a dense young stand south of the house especially): worth Fen's eye.

## Before (0.3.0)

- **Fix** (Fen's report: one big tree came out as four): only trunks thick enough for the canopy
  split a crown; trunks within 6 ft are one multi-stem tree (equivalent DBH, `trunk_count`).
- **Tree edits**: *Merge selected trees* and *Reassess selected trees* (auto, a number of trees, or
  at points), on a toolbar and in the Toolbox; kept in the GeoPackage and re-applied by every run.
- On RDG's sample: 21 crowns split between trunks (was 41); 83 thin stems no longer cut crowns;
  916 trees (was 996), 120 with a trunk, 7 multi-stem. A merge or reassess takes about a second
  (plus updating the labelled clouds).

## Before (0.2.0)

- **Run everything**: ground, buildings, trees (with trunks and DBH from the ground-based scan), the
  GeoPackage (trees, crowns, stems, buildings, run_info) and the labelled clouds (classes, TreeID,
  BuildingID), in one Processing tool. Re-runs reuse what didn't change; trees keep their numbers.
- On RDG's paired sample (with the PDAL stand-in): 3 buildings; 996 trees, 214 with a trunk and DBH,
  31 understory; ~35 s for everything including 18 million labelled points.

## Before (0.1.0)

- Design, contract and working principles written (docs/DESIGN.md, docs/CONTRACT.md, CLAUDE.md).
- Plugin skeleton: Processing provider "Ridge-PCC" with
  - **Environment check**: what QGIS's Python has, and a PDAL self-test;
  - **Ground (Steps 0–1)**: unit checks, outlier cleaning, the blended ground surface.
