# Testing Ridge Points 0.8 on a Mac or a PC for the first time

Everything below was run on Ubuntu (the maintainers' workstation), with real scans and with the panel drawn by real
QGIS off screen. **None of it has run on a Mac or on Windows**, so expect something to need
fixing. When a step fails, stop there, click *General › Advanced › Copy diagnostics*, and send
that with a screenshot.

## 1. Install the plugin (2 minutes)

*Plugins › Manage and Install Plugins › Install from ZIP*, choose `ridge_points-0.8.0.zip`,
*Install Plugin*. Open the panel (the Ridge Points button on the toolbar).

**Expect** these carets: General, Inputs, Buildings, Trees, Mesh, Gaussian splat, Results.

## 2. Dependencies (General › Dependencies)

**Expect** on a computer that ran 0.7: only "Scan engine" missing (and roofer, if you never
installed it). **Tell me** exactly what it lists. PDAL or scipy listed as missing is a finding.

## 3. Check that nothing old broke (10 minutes)

*Inputs*: choose a project folder and type a project code. Add your airborne scan and the two
ground scans you already have as files (*Add LAS/LAZ/COPC (file)*). *General › Run*.

**Expect** the same trees and buildings as 0.7.8. New: if a scan is not in the project's
coordinate system, a converted copy is made first and the report says so. Results are in
`Lidar_<code>` inside the project folder.

## 4. Install the scan engine (5 to 15 minutes, 1 to 2 GB)

*General › Dependencies › Install scan engine*, Yes.

**Expect** a progress bar through "Downloading the installer", "Making the engine's Python",
"Adding the scan libraries", "Checking the engine". QGIS stays usable.

**This is the step most likely to fail.** If it does, hover over the line under the progress bar:
the hover text is the installer's own log. Send that. If it says `gtsam` could not be installed,
that is not a failure (only path correction uses it).

## 5. Assess (seconds)

Add a recording: *Inputs › Ground Scan(s) › Add Lidar Scan (folder)*, the RayStudio project
folder (it has a `calibration` folder inside). Then *Assess the scans*.

**Expect** plain lines: whether the recording has GPS and how good, how it can be placed, and,
at the top, anything needed from you. A recording without GPS asks for transform points: select
it in the list, *Transform points for the selected recording…*.

## 6. Run a small recording (about 5 minutes of computing per minute recorded)

Use a short recording copied to the computer's own disk. *General › Run*.

**Expect** the status bar to name each stage ("Working out the walking path", "Building and
colouring the points" …), then to go on to finding the ground, buildings and trees.

**Try:**
- **Pause**: it should finish the stage in hand, then stop. *Resume* carries on.
- **Stop**: it stops at once. *Resume* redoes only the stage that was in hand.
- Close QGIS during a build and open it again: the panel should pick the run up.
- **Run New**: it should ask, then rename the earlier folders with the date and time.

**Check on the map:** is the scan where it should be, and at the right height against the
airborne scan? The report (Results) says which method placed it and how its height was set.

## 7. Surveyed points (optional)

*Inputs › Surveyed GPS points*: your Emlid point layer. Run again.

**Expect** the report to say the heights were held to the surveyed points, how far the airborne
ground was off at them, and whether the points shear was applied or refused itself.

## 8. Mesh and Gaussian splat (optional, slow)

Tick *Mesh* and run: a mesh of each recording is made after the points. The splat needs the Brush
program (choose it in the Gaussian splat caret) and a graphics card.

## 9. New in the second build (each can be tried on its own)

- **Download for the boundary (USGS)…** under Airborne Scan(s): choose a project folder, draw or
  choose a boundary, click it. **Expect** a list of lidar collections, newest first, then a
  download into `Lidar Airborne_<code>` and the tiles added to the list. This was **not** checked
  against the live USGS service (it was not answering on the day it was built): tell me what it says.
- **The quality map**: after a run with recordings, *Results › Load the results* adds "Quality:
  scan ground minus reference ground" (and two more, switched off) and "Scan paths".
- **Level by the walls** runs by itself. The report says how far the walls leaned and whether
  the scan was turned, or why not.
- **Wall feet**: in the labelled ground scan, coloured by class, walls should be building right
  down to the ground, and shrubs against them still vegetation.
- **Leave out doubled passes** (Inputs › Settings › Advanced (scans)): off unless you tick it.

## Not in 0.8 (Planned, in docs/ARCHITECTURE.md)

Path correction from the panel, choosing which pass to keep by the airborne scan, the Other and
understory classes, tiling for low memory, state lidar sources other than USGS.

## Memory

A recording of a few minutes needs a few GB. The largest so far (32 minutes, 30 million points)
needed 23.7 GB on the workstation and will not fit on a 16 GB laptop until tiling is built.

## 10. For 0.8.1 (from the first Mac run, 261212)

Each of these was checked on the workstation; the Mac and the PC are the real test.

1. **Install folder.** With no engine installed, *Install scan engine* asks with three buttons and
   shows a visible `ridge-points` folder. An engine 0.8.0 put in `.ridgepoints` is still found.
2. **Closed carets.** Close General while a run is going: nothing from inside shows through.
3. **The panel.** General holds Run, Assess the scans (one line under it), Information (closed),
   Results, Dependencies, Advanced. Buildings, Trees, Mesh and Gaussian splat are under Optional
   Processes.
4. **Assess.** With one scan that has GPS and one that has none: the line says nothing else is
   needed, and that transform points may be needed afterwards. With only a scan without GPS: it
   says transform points are needed, and for which scan.
5. **Scan x of y.** With two or more recordings, the status under the bar starts "Scan 1 of 2: …".
6. **Settings follow the project.** Set a project folder and code, save the QGIS project, choose
   Project › New: the panel is empty again. Open the saved project: the folder and code are back.
7. **Folders.** After a run, `Lidar Scan_<code>` holds `<code>_scans.laz`, `_scans_smoothed.laz`,
   `_scan_paths.gpkg`, `README.txt`, and the folders `scans` (with two or more scans), `quality`
   and `working`. `Lidar_<code>` holds the GeoPackage, the ground, the labelled airborne cloud,
   `README.txt`, `details` and `working`.
8. **Results.** The files are listed (hover for the path). *Load the results* works after building
   scans alone (paths and quality map load). After loading, `.qml` style files are beside each
   cloud, and the four colour buttons switch the clouds.
9. **One tree's points.** Tick *Show only the selected trees' points*, click the Trees layer, select
   a tree on the map: the labelled clouds show only that tree. Select nothing: all points return.
10. **Clear working files.** It shows the folders and how much room they free, and asks. Afterwards
    the finished files still open in QGIS.

## 11. For 0.8.2 (from the second Mac run, 261213)

Checked on the workstation (tests, and the panel drawn in QGIS off screen); the Mac is the real test.

1. **The boundary.** With the crop layer in the project's system and a USGS tile in UTM metres, Run New
   works inside the boundary (no "doesn't overlap"). A boundary somewhere else stops at once and gives
   both places. With no boundary chosen, the box is empty (it used to pick the first polygon layer).
2. **Layout.** In every caret, the labels are in a left column and the inputs start in one line all down
   the panel; notes (folders, "Empty: the whole airborne scan", the blend band) sit under their inputs.
3. **Status.** In a new QGIS project the line at the top of General says "Step 1 of 4: …"; each step
   moves it on, to "Ready: press Run." A warning is red after ⚠. While running, it says what is happening.
4. **Carets.** General: status, Run, Assess inputs, Results (with Post processing and Report). Advanced
   is at the very bottom with Dependencies inside; with something missing it opens by itself.
5. **Add….** Each scan list has one Add… button with a menu (the airborne one includes the USGS
   download), Remove selected, and Shift / Cmd select several.
6. **Points from a layer.** Surveyed GPS points … → From a layer → a point layer: its name shows; the
   build uses it (a copy is in `Lidar Scan_<code>/working/inputs`). Same for Transform points….
7. **Adjust the scan.** Post processing → Adjust with transform points… → a layer with S1/D1 (and S2/D2)
   picked on `<code>_scans.laz`: the dialog says how far it moves and turns; Yes moves the scans and
   paths; the status says to press Run. Undo adjustments puts them back.
8. **Coordinate system.** Settings shows "Target coordinate system for process (project CRS)" with the
   project's system; changing the QGIS project's system changes it too, unless another was chosen.
9. **Cleaned.** The setting is gone; the report says the built scan "isn't filtered for strays a second
   time".

## 12. For 0.8.3 (buildings from the ground scan, 261213)

1. **Newbuild's new house.** Run New on Newbuild: the house is a building (Buildings layer, `footprint_from`
   = `scan_walls`, `roof_from` = `not seen`); its points are red in By class, and have no tree colour in
   By tree.
2. **No woods as buildings.** Nothing in the woods is outlined as a building.
3. **Fences.** A fence or freestanding wall seen as a straight run shows as unclassified (class 1) in By
   class, never as a tree in By tree.
4. **Buildings you draw.** Post processing › Drawn buildings › Draw…: a layer `Drawn Buildings_<code>.gpkg`
   appears in the project folder; draw a shape over a building, save, Run: that building is the drawn
   shape (`footprint_from` = `drawn`).
5. **Round 1.** Open `Buildings_review_round_1.html` in a browser, answer, save the answers file and send it.

## 13. For 0.8.4 (heights, thin walls, file names, 261215)

1. **Run Farmhouse again** (Run New). Under Results › Diagnostics: "Running now" says the run is going, and at
   the labelling step the status says it shows no progress until it ends.
2. **The files** in `Lidar Scan_Farmhouse`: `Farmhouse_scan_final.copc.laz` (shown, "FINAL ground scan") and
   `Farmhouse_scan_classified_all_points.copc.laz` (loaded, hidden), `Farmhouse_scan_unclassified.laz`,
   `Farmhouse_scan_smoothed_unclassified.laz`. The old `Farmhouse_scans*.laz` files from 0.8.3 are left as they are:
   delete them yourself.
3. **Thinner walls**: the same cut as before through the house, 3-4 ft up, on the final cloud and on the
   every-point cloud. The final cloud's walls should be about a third thinner (Farmhouse here: 4.7 in against 6.9 in). Trees
   should look the same in both.
4. **Points** are 0.5 mm circles without setting anything.
5. **Heights**: Farmhouse's two grounds in your section are the main scan doubling itself (its walk passed that
   side twice at different heights). The status should now say so in red (⚠ … doubles itself by up to 2 ft …).
   Ticking Leave out doubled passes and Run New doesn't remove this one yet (known, next build). If the run
   also says the ground scan's heights disagree with the airborne ground, try Post processing › Shear to the
   airborne ground… (50 ft): read the numbers it shows before saying Yes, then Run.
6. **Field guide (PDF)** under Advanced opens a PDF.
7. **Buildings**: the hedge and the clump of trees that were buildings in round 1 (Farmhouse 11, 13) are gone;
   round 2's page for the rest.

## 14. For 0.8.5 (261216)

1. Install 0.8.5; Advanced shows "Ridge Points 0.8.5".
2. Farmhouse: tick Inputs › Advanced › Leave out doubled passes, then Run New. The ground scan is part of the run
   (the report lists it; if it had to be added the panel says so). The section where you saw two grounds: one
   line now? The report says how many minutes of the walk were left out.
3. The airborne scan's heights: the labelled airborne scan in a profile sits on the ground scans (about 85 ft
   there), not 60 ft low. If the report says the heights were scaled, that's this computer's PROJ (fine: it was
   caught). The original USGS file still shows its own heights (metres) unless the project has a vertical
   coordinate system set.
4. The Farmhouse house comes out as a building, not trees.
5. Undo: untick Leave out doubled passes and Run New: the scan is whole again.

## 15. For 0.8.6 (261216)

1. Install 0.8.6; Advanced shows "Ridge Points 0.8.6".
2. **Start fresh…** (Advanced) on a copy of a project: the panel goes back to its defaults and the Ridge Points
   layers leave the project; the folders on disk stay.
3. **Farmhouse, default settings** (Leave out doubled passes on, path correction off), Run New. Your section left
   of the house: the second ground line should be closer and fainter than in 0.8.5 (under about 1 ft).
4. **Farmhouse with Inputs › Advanced › "Correct the walk's path where it doubles itself" ticked**, Run New: one
   ground line in that section; check the house walls in the same section (they may be thicker, about 1 ft
   doubled on the left wall). Tell me which you'd rather have, until the height-only version.
5. **Profiles**: after a run the project's vertical CRS is NAVD88 height (ftUS) if it was in metres (the panel
   says so); the labelled airborne scan sits on the ground scans.
6. **Buildings**: no wall above its roof, every wall meeting the roof over it (the report names any that don't).
7. **Copy diagnostics**: paths show `~` and `<cloud drive>`, not your user name or Drive account.
8. **Field guide (PDF)** opens in your PDF viewer without saving a file in the project folder.

## 16. For 0.8.7.4 (261219)

1. Install it and restart QGIS; Advanced shows "Ridge Points 0.8.7.4".
2. **Steps**: opening one closes the others. Step 1 gets a green check once the project folder and an airborne scan are
   in; Step 3 after Assess with nothing needed; Steps 4 to 6 after a run.
3. **Assess** (Step 3): a heading for each scan; the walk of each recording appears some seconds later. Does what it
   says match how you remember walking it?
4. **An airborne scan alone**, as USGS gives it (several tiles, metres), with a boundary: ground, buildings and trees come
   out in your state plane in feet.
5. **Any file refused before** (no coordinate system, another zone, metres): try it again.
6. **Ground scans alone**: a project with no airborne scan runs; the report says how far to trust its ground.
7. **Mesh**: on a project whose scans are built, tick Mesh and Run. `mesh/<scan>/mesh_ft.ply` appears in the scans folder
   without the scans being built again.
8. **Splat**: Advanced › Dependencies › Install Brush (does it start on the Mac?), tick Gaussian Splat at Quick look, Run.

## 17. For 0.8.7.5 (261219)

1. Install it and restart QGIS; Advanced shows "Ridge Points 0.8.7.5".
2. **Closing a project**: run or open a site, then Project › Close (or New). The panel is empty. Open the project again:
   its inputs are back.
3. **The ground DEM in Ridge**: a new Ridge file from `<code>_airborne_ground.tif` (or `_combined_`) is made without the
   "has no EPSG code" error.
4. **Names and working files**: after a run, `Lidar_<code>` holds `<code>_airborne_trees_and_buildings.gpkg`,
   `_airborne_ground.tif`, `_airborne_classified.copc.laz`, styles, `README.txt` and `details`; no `working` folder, and
   none of the old names. Tick *Keep working files* (Step 4) while trying settings.
5. **Tree detail** (Step 2 › Categorize Elements › Advanced › Trees): 1, then 1.5: more trees from the airborne scan.
6. **The boundary**: no row of trees on the line; a layer "Crowns of trees outside the boundary"; buildings that cross the
   line are whole.
7. **Buildings**: straight roof edges, few small steps; no buildings in tree canopy.
8. **Trees where you walked**: crowns reach the top of the canopy over their trunks; parked cars aren't part of them.

## 18. For 0.8.7.6 to 0.8.7.8 (261219)

1. Install it and **restart QGIS**; Advanced shows "Ridge Points 0.8.7.8", and the scan engine is updated when asked.
2. **Updating without a restart**: Run says to restart QGIS first, and nothing starts.
3. **Woodland's five recordings**, Run New: the two upstairs scans say "a scan of rooms"; the log doesn't say the levelled
   scans failed to write; Barn is merged (or the log says why not).
4. **Crowns in dense forest** (Step 2 › Categorize Elements › Advanced › Trees): by trunk size, then followed. In the trees
   layer `crown_from` says which each tree has.
5. **Roofs**: straighter seams. No power lines or poles among the trees.
- **The categories file** (0.8.7.8): after a run, `Ridge Points Categories_<code>_<YYMMDD>.gpkg` is in the project folder itself, and
  `Lidar_<code>` holds no GeoPackage.
- **Locate individual scans** (0.8.7.8), on a site whose merge left a scan out: Step 6 › Locate individual scans lists it.
  From 0.8.9.1 every built scan is listed, merged or not: pick a merged scan's points (it is written by itself first,
  some seconds), Preview, Remerge; only that scan moves.
- **Where a walk doubles itself** (0.8.9.2), under Step 6 › A: each walk's worst doubling is said; choosing 6 in and
  Leave out doubled passes… asks first, then builds again without the later pass there.
  Show scan, pick S1 and S2 on it and D1 and D2 on the merged or airborne scan, Transform points…, Preview: it shows in
  pink, and the line says how far off each pair is. For rooms upstairs it asks for the floor's elevation. Remerge, then
  Run: the scan is in the results, and the scans that were merged before haven't moved.

## 19. For the next build

1. **During a run** (Step 4): a bold line above the status says "Step 1 of …" and, under it, about how long is left and when it
   should be done. It moves through the scans, the merge, then the ground, buildings, trees and files. The bar doesn't
   go back.
2. **Note the first time it gives and when the run really ended**, and whether the computer slept meanwhile.
3. Pressing Run again: the green checks on Steps 4 to 6 go away until it has finished.
4. Close QGIS during a build and open it again: the line comes back, counting the scans' steps only (finding things is
   started by pressing Run then, as before).

## 21. For 0.8.9 (261221)

1. Install it and **restart QGIS**; Advanced shows "Ridge Points 0.8.9". On Windows, the colleague's project: Run
   again with the results loaded; it runs, and the layers come back.
2. **Smarter reruns**: press Run (or C › Run again) without changing anything. It takes a minute or two, and the report
   ends "Kept from the last run, as nothing they were made from has changed: …". Change a tree setting and run: the
   trees are found again, the roofs and trunks are kept.
3. **Pick transform points** (any scan with points, as a try): Step 6 › A (or Step 1 for a point cloud file), select
   the scan, Transform points… › Pick on the map. The window says which point to click; the scan is shown and zoomed
   to; after S2 the map goes to the airborne scan (to your boundary, if you have one) and the window shows a picture of
   S1. Undo once. Use these points: `Transform Points/Transform Points_<scan>_<date>.gpkg` appears in the Ground Scan
   folder and on the map with S1, D1 … labels. Preview, then Remerge as before.
4. **B › Adjust with transform points… › Pick on the map**: S on the merged scan, D on the airborne; then the usual
   question before it moves.
5. **A new site, no GPS** (the two scans you mentioned): Assess says Run builds them first. Run: when it ends, the
   scans are shown in their local feet, Step 6 › A lists "The merged scan (on …)": pick, Preview, Remerge, then C ›
   Run again.

## 20. For 0.8.8 (261220)

1. Install it and **restart QGIS**; Advanced shows "Ridge Points 0.8.8".
2. **Open the Woodland project as it is.** The status line says the folders have their new names; in Finder:
   `Lidar Ground Scan_FeJo` and `Lidar Air Scan_FeJo`, each with only its finished files on top and a `backend`
   folder. Step 5 › Load the results.
3. **Post Processing** shows A, B and C, one open at a time. In A, locate a scan and Remerge: the new merged scan
   appears as "Merged ground scan (not yet classified)". In B, adjust it: it appears adjusted. C › Run again.
4. **During the run**: the step line and the time left; at the end, while the clouds are written, "an estimate:
   PDAL shows no progress while it writes".
5. **The results**: a group named "Ridge Points to Ridge_FeJo_…" holds trees, crowns, buildings and the rest;
   "FINAL airborne scan: …"; three grounds (combined, airborne alone, change from the airborne ground); the quality
   maps in colour steps with a legend; clouds as 0.5 mm circles; the ground as a hillshade.
6. **After the run**: `Lidar Ground Scan_FeJo/backend/working` is much smaller (its photos are gone); tick
   Advanced › Working files › Keep working files to keep them.
7. Hover over any control: each says what it does.

## 21. For 0.8.9.8 (261223)

1. Install it and **restart QGIS**. Open a project that was built and run; nothing needs to be run again.
2. **Post Processing › D. Ground photo › Make the ground photo.** The line under it says how far it is. Afterwards the
   picture is on the map, the clouds switched off, and `<code>_ground_photo.tif` is beside the final ground scan.
3. Zoom in on paving: joints should be sharp. Check it against the final ground scan (coloured by *Colour*) at a corner.
4. Try **Stop** part way: the last picture, if there was one, stays.

## 22. For 0.8.9.9 (261223)

1. **Step 2** has Ground Photo, ticked. Press Run on a site: the last step is "Making the ground photo", and afterwards
   Ground photo is among the layers, not ticked.
2. Run again with nothing changed: it says the ground photo is as it was, and takes no time over it.
3. Press Stop during that step: the rest of the results load as usual.
