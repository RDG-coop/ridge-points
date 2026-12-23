# Decision log

Newest first. Moved here on 2026-12-16: from 0.8, the architecture doc's Appendix A (a table, now newest first,
the original order kept within a day); before 0.8, the list from `docs/STATUS.md`. The engine keeps its own log
(D1 to D39 and on) in `engine/docs/DECISIONS.md`.

## Settled: ask Fen before reopening

- **One-way handoff**: Ridge Points writes ordinary files; Ridge reads them by the contract (`docs/CONTRACT.md`);
  neither imports the other. Ridge's terrain stays Ridge's.
- **The source is never changed**: recordings and clouds are only read; outputs go beside them or in the project's
  folders.
- **The airborne scan is the position and height reference**; it is never moved or sheared, only the ground scans.
- **Laptop first**: no graphics card needed for the main work; the core runs in QGIS's own Python, the engine in
  its own environment.
- **Corrections are tiers**: the cheapest automatic fix first, each judged on its own and refused when it doesn't
  help; a person's transform points last (path correction runs only when a walk doubles itself).
- **Units are explicit**, and the US survey foot is never confused with the international foot.
- **Never a made-up value**: what can't be measured is left empty and said.
- **Dependencies permissive or GPL-compatible**; the project is GPL-3.0. RayStudio's programs are never opened.
- **Real scans are private**, and the repository uses neutral site names.
- **Only Fen merges into `main` and releases**; the maintainers' Claude merges its own build into `main` at the
  end of a build.

## From 0.8 (2026-12-10 on)

| Date | Decision | Why |
|---|---|---|
| 261223 | **The ground photo is made by default, last in a run**, before the photos are cleared; skipped when nothing it is made from changed; it never fails a run. The button in Post Processing stays. | Fen: "Can you make it a default for a run? Keep in post also jic". |
| 261223 | **The ground photo is our own, from what the scan already knows** (each camera's place and lens, and the ground), as an optional step after a run (Post Processing › D). OpenDroneMap isn't used, though its idea of evening the light and hiding seams is. What wasn't seen well stays empty. It isn't in the contract: Ridge doesn't read it. | Fen: "would it be possible to use the lidar ground scan and its photos to make a raster in QGIS". OpenDroneMap works out again, by matching photos, the camera places and surface that the lidar already gives, and is a large separate install under the AGPL. |
| 261223 | **A building that crosses the boundary keeps its points past the line**, up to 60 ft, in every labelled cloud: what stands on its footprint (building, and the low and medium points at its walls), not the ground or trees. All other points stop at the line, in the final ground cloud too. | Fen: "Keep whole buildings". The final cloud had never been cut. |
| 261222 | **No trunk ring is wider than one below it, without allowance**; a trunk that breaks this is measured again as a whole (`taper.py`), and one that swells or can't be measured is less sure. Replaces the quarter allowed since 0.7.8 for measuring widths; finding trees still uses it. | Fen: "that breaks a rule ... should immediately throw a red flag and be reassessed automatically." 929 of 1,005 stems on three sites broke it. |
| 261222 | **A layer `dbh`: one circle per tree with a measured trunk, at true size, with the tree point's fields** (contract 6.1). Several stems: one circle, the equivalent DBH. | Fen: "a layer 'DBH' which is just round circles representing the DBH of trees, with the same information that the tree points has". No circle where nothing was measured: never a made-up value. |
| 261222 | **Loaded results: the two final clouds, the two grounds and the categories group on top; the rest in "Advanced" at the bottom; only the clouds switched on.** The groups stay ticked and their layers unticked, so one tick shows a layer. | Fen: "So that all those test layers and the route etc dont take up too much space … So only the point clouds are visible". |
| 261222 | **Ridge Points is no longer marked experimental, and releases reach people through RDG's plugin repository** (`RDG-coop/RDG-Plugins`, read daily from the newest release); installing from a zip stays. | Fen: "Both can be stable" (brief `2026-12-22-fenjoh-plugin-repository.md`, pull request 14). |
| 261222 | **The maintainers' Claude publishes the releases**, once a build has results, unless Fen says otherwise. | Fen, 2026-12-21: "build all the way thru to the zips and release." |
| 261222 | **The maintainers' Claude merges its own builds' pull requests** into `RDG-coop/ridge-points` `main`, once the full tests pass; contributors' pull requests stay Fen's to merge. | Fen: "You merge them." |
| 261222 | **The repository is `RDG-coop/ridge-points`, public; history not carried over.** The personal one is kept, unused, as `ridge-points-archive`. Everyone works on a fork and opens a pull request. | Fen: "We're moving the repository over to our organizational github repository… We're ok with losing the git history." |
| 261221 | **Path correction fits every return, and the height correction keeps each return's two passes together** (engine D41). Lowering the cut limit stays a last resort, offered in Post Processing › A (Fen). | Fen's Farmhouse wall doubled 1 ft inside one scan; of seven variants this one left 0.29 ft at worst (was 1.05). |
| 261221 | **Step 6 › A lists every built scan**, merged or not; the anchor is moved with the others under B. | Fen: a merged scan sat a wall's width off, and there was no way to nudge it. |
| 261221 | **Smarter reruns in this build** (it was to be a build of its own), and a step's code is part of what it is made from: a new version redoes only what its changes touch. | Fen: "Could you also do smarter reruns now too?" Every update did everything again. |
| 261221 | **Transform points are no longer asked for before the first run** when no scan has GPS: the scans are built, then placed in Step 6 › A, the merged scan first. | Fen 261220: they can't be picked on scans that aren't built yet. |
| 261221 | **Airborne COPC files are read on one thread**, a tenth slower. | 15 threads gave another point order each run, and 4 of Newbuild's 222 trees changed from run to run; with one, a rerun gives the same results and keeps what it can. |
| 261221 | **On Windows the run takes its own layers out of the map before writing**, and loads them again after. | A colleague's run stopped on a ground file open in QGIS; Windows can't replace an open file. |
| 261220 | **Locating stays before adjusting**: scans left out are located on the merged scan as it is and merged again, then the merged scan is adjusted, all together. Locating doesn't allow for an adjustment made before it. | Fen: "the other scans will align to the merged, then the merge will align altogether last … no change needed". Adjusting first, then locating, would move the located scan twice. |
| 261220 | **Contract 6, and the rest of the outside review (P1 to P6), approved; started when Fen says go.** Reopens 261219 ("contract version stays 5"): with a two-part version Ridge reads any 6.x, so an addition no longer forces a refused file or a silent change. The three files copied from Ridge are left to differ on purpose. | Fen: "I approve all the suggested changes". The review found the version no longer says what the files hold, and Ridge guessing file names. |
| 261220 | **Tree rules from round 9**: no-trunk-seen removal only under 50 ft; short thick "trunks" with nothing over them, short unsure ones, unsure ones in buildings and poles carrying wires aren't trees; narrow airborne trees join their neighbour. Not made: tall crowns giving way only to thick trunks. | Fen's marks; each rule checked against every tree judged in rounds 7 to 9. The last one would have moved 54 of 134 forest trees on one example. |
| 261220 | **A run says its step ("Step 3 of 10") and an estimate of the time left**, always "about", and "First estimate" until this computer's pace is known. Average time is allowed for corrections until a scan is built. | Fen asked for both. Building follows a recording's length closely; corrections (none to two rebuilds) and the merge (17 minutes a scan) are most of the doubt. |
| 261220 | **A person can locate one scan by transform points after a build, see it, and merge again** (Step 6); the scans already merged keep their place. A scan of rooms takes its height from its floor's elevation, as typed: the exception to heights coming from the airborne ground. | Fen asked for the locating. Rooms see no ground, and Woodland's upstairs was matched to the ground outside. |
| 261219 | **In closed canopy, crowns are shared out round the trunks by DBH** (circles), by default, with crowns followed through the points as the option. Trees standing free are always followed. Marked as estimates (`crown_from`). | Fen's idea and "yes, maybe by default but include an option for the other": whose branch is whose can't be told there, the trunks can. |
| 261219 | **Trunks and canopies are two skills, judged apart**: trunks (place, DBH) found and scored on their own, then crowns with their own confidence, so a doubtful crown never lowers a good trunk. *(Next tree rules; not built yet.)* | Fen: trunks and DBH are getting good; canopies merge and are much harder, "they are to some degree independent (though of course the trunk ID helps ID the canopy)". |
| 261219 | **A traced trunk carries on up to its crown** where the points thin out, for its own tree only. Paths aren't weighed by trunk size. | Fen's round 7: 12 of 18 traced trees had lost crown. Weighing by size (Tao 2015) was measured on three sites and left more trees short. |
| 261219 | **An airborne tree with no trunk, where the ground scan saw the ground round it, isn't counted.** | Fen's round 7: four of five such trees weren't trees; the fifth was part of a neighbour. |
| 261219 | **A high, solid patch whose points lie on no flat or sloping surface isn't a building**, and is dropped (it used to stay as a plain outline). | Fen's rounds 1 to 3: none of these was ever judged a building. |
| 261219 | **A building that crosses the boundary is found whole**, up to 60 ft past the line, when 50 sq ft or more of it stands inside. | Fen's round 3: buildings cut at the edge "a common error in this round". |
| 261219 | **Trees outside the boundary aren't counted; the part of their crowns that reaches in is drawn**, in its own layer. | Fen: "keep their crown". Cutting the canopy at the line made 12 to 30% of the trees on test areas false, nearly all within 3 ft of it. |
| 261219 | **Result names say what and from which scans**; contract version stays 5 (Ridge refuses versions it doesn't know). | Fen: "only half the files specify that the points are airborne". |
| 261219 | **Working files go after a run that finishes**; the ground scans' build is kept, since it takes the longest and adding a mesh or splat needs it. | Fen: "the working files should also be deleted upon successful run". |
| 261219 | **Ground scans can be run alone**, their ground limited to what joins the walked area, with the download offered, not required. The walking path isn't used to correct it. | Fen: yes, "though I wonder if that would mess up its ability to find a ground scans ground?" The finder is as good alone near the walk; what is lost is gaps, heights and drift (Woodland's House sank 15 ft along the drive). Path correction removed under 2% of the errors. |
| 261219 | **Brush is installed by the panel from its releases**, fingerprint checked, never bundled. | Fen asked for it in Dependencies; D23. |
| 261219 | **Each input gets only what it still needs, in a copy** (`inputs.py`): found, checked, converted, merged, placed, stood on the ground. An airborne scan's height unit is taken from its laser beams when they contradict the file. | Fen: anything "from raw to processed". Five real tiles' beams gave 1.03 (or one 20 degree cone); a wrong unit gives 3.4. |
| 261219 | **A ground scan file more than 20 ft off the airborne ground in height is converted (metres) or moved as one piece**, not refused, and said as a warning; within 20 ft it is left. | The same rule as for recordings and placed files. |
| 261219 | **The panel is seven steps, one open at a time**, Fen's order and names; signs in the titles are characters, not drawn. | Fen's layout; QGIS draws the titles itself. |
| 261219 | **In a merge, a scan's own transform points are its last tier**: matching walls first, then where its points put it (both heights known), nudged onto the others only when that fit passes every check within 1 m. What S points were picked on is said per scan. | Woodland: House and Barn each had points; only the anchor's were used, and walls never matched them. |
| 261219 | **A point cloud file placed by transform points from its own coordinates gets its height from the airborne ground too**, as one offset (261210 did this for recordings). One already on the site keeps its heights. | Woodland: raw scans 946 ft under the site; the same 946.27 ft the engine found. |
| 261219 | **Diagnostics roll in the project folder** (`Ridge Points Diagnostics`, a file for each computer, a week kept), and their buttons are under the progress bar. | Fen: "like ridge, can we keep rolling diagnostics in the Ridge Points folder assigned to a project". |
| 261216 | **The repository is ready for shared development**: neutral site names (the history rewritten), GPL-3.0, `AGENTS.md` and the brief contract, `build/<version>` branches merged into `main` at the end of a build, only Fen merges others' work and releases. | Fen: colleagues are joining; "no one's email or private information in the repository". |
| 261216 | **The path correction is a tick box, off by default** (Inputs › Advanced): for a walk whose passes disagree by more than 1 ft where it returns, kept only if no return is then left doubled by more than 1 ft. Next: a height-only version. | Farmhouse: it fixed the doubled ground (returns 6.1 → 0.8 ft, one ground line) but moved the walk sideways near the house (the main walk's walls 5.8 → 8.8 in thick). |
| 261216 | **The height correction's smoothing is chosen per scan** (15, 8, 5 or 3 s) on held-out seconds. | Farmhouse: 15 s left 2.3 ft of wander, 5 s 1.1 ft. |
| 261216 | **Leave out doubled passes is on by default**, and decided after the height correction. Untick it to keep every pass. | Fen. |
| 261216 | **Two basic rules for buildings**: no wall above the highest roof; every wall's top meets the roof over it. Checked, tested, and made to hold before the GeoPackage is written. | Fen, from review round 2. |
| 261216 | **The final ground-scan cloud is the engine's smoothed copy**, labelled from the nearest point of the every-point cloud. | One scan per patch measured no thinner (7.0 in against 6.7); the smoothed copy's walls 4.7 in. Fen: "make the final cloud the smoothed". |
| 261216 | **After a run, the QGIS project's vertical system is set to the run's height unit** when it differs. | The airborne scan drew 60 ft low in profiles. |
| 261216 | **Start fresh** forgets what Ridge Points saved in the QGIS project; files on disk are untouched. | Fen. |
| 261216 | **Review pages show the airborne scan by default, coloured by class.** | Fen hadn't seen it needed ticking on. |
| 261212 | **Claims to reality**: professional survey, then Emlid RTK FIX, then the state's airborne lidar, then RDG's own ground-based scans. Where airborne lidar and Emlid disagree, Emlid wins. | RDG's internal decision, given by Fen. |
| 261212 | **Loose shear and tight shear are two things.** Loose: follows only broad warp, keeps the scan's own grading, automatic, refuses itself. Tight: presses the scan's ground onto a reference; imposed, so a person decides, and only with a reference to be trusted. | Fen. Measured at Newbuild site against Emlid points: a shear to the 2024 airborne ground is neutral at 100 ft or looser and does harm at 25 ft or tighter (RMS 0.87 ft with no shear; 1.15 at 25 ft; 2.15 at 10 ft), because the site was regraded after the flight. |
| 261212 | **The order of work**: assess; build; fix from the scan's own evidence; place and set heights automatically, each step judged and able to refuse itself; a person's input only at the end, or asked for up front by Assess (§5). | Fen: "check the quality of the scan and GPS first, run the minimal number of non human imposed processes on it and then test … and only at the end ask for the human input". |
| 261212 | **Three shears**: loose (automatic), to surveyed points (RDG's Emlid process; when points are given), tight (imposed; a check box). | Fen. Newbuild site: the points shear refused itself (left-out points not predicted better), since that scan is within half a foot already. |
| 261212 | **The panel's layout**: General (Run, Pause, Stop, the status bar; Dependencies; Advanced), Inputs (project folder and code, boundary, surveyed points, Ground Scan(s), Airborne Scan(s), Settings, Assess), Buildings, Trees, Mesh, Gaussian splat (each with a check box), Results. One Run; Resume and Run New when a run was left part way. | Fen. |
| 261212 | **The blend band is 36 ft by default** (was 15), a setting. | Fen: the ground scan is least sure at its edge. Newbuild site: 0.43 acres at full weight (0.86 at 15 ft); blended ground's typical miss at the Emlid points 0.35 ft. |
| 261212 | **What the plugin installs goes in `ridge-points` in the home folder, or a folder the person chooses** (was the hidden `.ridgepoints`). Things 0.8.0 installed are still found where they are. | Fen, testing on the Mac: a visible name, and the person picks the place. |
| 261212 | **Folders a person can read** (§6.2): finished files in the folder itself, each scan under `scans/`, everything made on the way under `working/`, cleared only when the person asks. | Fen, after the first run on the Mac: "It's really unclear when a human browses into there what we should actually be using". Working files are kept by default because clearing them costs a full rebuild (Newbuild site: 38 min). |
| 261212 | **The panel, second layout** (§8): Assess and Results in General above Dependencies; Optional Processes; settings follow the QGIS project; one tree's points shown by selecting its crown. | Fen, same test. |
| 261212 | **The second build of 0.8**: level by the walls, the foot of a wall as building, the quality map, download for the boundary, roofs from a tile without a building class, leaving out doubled passes. Automatic only where a step can judge itself; the rest are check boxes. | Fen: "run another build to wrap up the items that aren't in the build". |
| 261211 | **Height: one offset, then the path's height along the walk against the airborne ground, then a smooth shear (worst case).** Walls staying plumb is the test. The accelerometer is not used as a reference for "up", and a scan is never tilted as a whole to fit the ground. | Fen: "try to fix the height along the path, see how that goes, and then use the shear worst case". Measured on the Woodland barn (§5.3). |
| 261211 | **Surveyed GPS points (Emlid RTK) are a reference ground**, ahead of the airborne scan where given: for new grading, and wherever tight height accuracy is wanted. An option through the whole workflow. | Fen: "GPS points that are very accurate, triangulated to form the base topography to reference to, rather than the airborne scan". |
| 261211 | **The smooth shear is built as the last height tier**: smooth in the open, smoother around walls, judged on held-out ground, its surface saved. | Fen: "Build the shear." Measured: a modest gain on the barn, none on Farmhouse. |
| 261210 | **One plugin.** The scan pipeline moves into `fenjoh/ridge-points` as the engine; Ridge Points stays separate from Ridge, joined by files. | Fen: one clear workflow from raw point clouds to classified clouds. |
| 261210 | **The engine is a stand-alone, object-oriented package** the plugin calls, usable by Not Travel too. Sources and stages are registered classes. | Fen: heavy point work, splats and so on overlap with the heritage VR work. |
| 261210 | **Laptop first, no graphics card for the main workflow; the same job can run on a workstation.** | Fen: a plugin that works on a Mac or PC laptop with low resources. |
| 261210 | **Restartable, saved bit by bit**; tiling only if it leaves no trace, proven by running the same test files both ways. | Fen: left processing overnight; "no destructive effect … no seams". |
| 261210 | **Move and rotate only**; bending only for path correction. | Fen: the scans are very accurately dimensioned in plan. |
| 261210 | **The airborne scan is the position reference from the start; the ground-based scan wins where its data is good.** | The scanner's GNSS is poor; the ground-based scan is the newer survey. |
| 261210 | **The system chooses the anchor**; later all well-placed scans adjust together. Transform points stay the last resort. | Fen. |
| 261210 | **Strays out before classification; smoothing after, buildings only.** | Trunk tracing needs every point, unmoved. |
| 261210 | **The airborne and ground-based clouds stay separate files**, with matching IDs. | Fen. |
| 261210 | **Classes**: trees, with the rest "understory" as a stopgap; an **Other** class for fences, cars, poles, wires. | Fen. |
| 261210 | **A quality map and the scan paths are outputs.** Dates on every scan. | Make clear where the result falls short. |
| 261210 | **The project CRS is a pulldown defaulting to the QGIS project's.** | Fen. |
| 261210 | **Ridge may take the blended ground DEM as its terrain.** Contract changes are allowed with a brief for the Ridge instance. | Fen. |
| 261210 | **Splats and mesh are add-ons** (check boxes later), parked for 0.8. | Fen: points first. |
| 261210 | **A notice at the top of the panel lists what is missing, with install buttons.** | Fen. |
| 261210 | **The height always comes from the airborne ground**, as one offset: for GPS-placed scans and, new, for scans placed by transform points (stage `tiesheight`). A site run is given the airborne scan (`--airborne`; the panel passes the Site's). | First whole-chain runs: Coastal 41 ft low on GPS alone; the Woodland barn 945 ft low on transform points. |
| 261210 | **Work on a branch; merge into `main` on Fen's word.** | Fen. |
| 261210 | **Claude Code may work unattended on this project** for long stretches, until a point that needs Fen's physical test. No pushes or deletes without Fen. | Fen, lifting the shared "attended" rule for this project. |

## To 0.7.8 (2026-12-09 and before)


- 2026-12-09 (0.7.8): Fen's review rounds 4 to 6 → small stems seen briefly kept as less sure trees;
  rings wider than the trunk below set aside (a trunk only narrows going up). Handoff brief written for
  the next instance; the review pages, answers and scorecards kept privately, not in the repository.

- 2026-12-06 (0.7.1): The airborne scan's ground and noise classes are used as they come. Whole scan
  by default, with an optional boundary layer (Fen). "State scan" renamed "airborne scan" for people.

- 2026-12-06 (0.7.0): Renamed RidgePoints; panel only, like Ridge's; contract v5 with new file names.
- 2026-12-06: Buildings from the roof (Fen: "just use the state roof dots and draw walls straight down");
  roofer for the faces (Fen chose it after comparing with our own fitting); walls from the ground-based
  scan kept as an experimental option. No overhang in this option; low roofs under 6 ft left out.
- 2026-12-06: Trees traced from the trunk up where the scans cover them confidently, the state canopy
  elsewhere, even inside the scans; stems join only over a shared trunk no wider than the stems above
  it (Fen's rule); smallest DBH 2 in, a setting.
- 2026-12-06: The state scan's ground class is trusted; ground-based scans keep SMRF. Several
  ground-based scans are combined as more data; alignment is measured and reported, never corrected.

- 2026-12-05: Separate plugin, one-way handoff through ordinary files (Ridge's brief).
- 2026-12-05: Classes and HAG in input files are not trusted; ground found per scan with SMRF.
- 2026-12-05: Blended ground: scan ground where dense, blended into state ground over a band where it
  thins, disagreements flagged (Fen's idea).
- 2026-12-05: Units: converted before the plugin; the plugin checks.
- 2026-12-05: Trees from both scans: state for height and crown, ground scan for trunk and DBH.
- 2026-12-05: Tree IDs kept across re-runs by location.
- 2026-12-05: Lifts in order: trees, buildings, shrub masses, extras, AI.
- 2026-12-05: Shrubs as masses (polygons with a height).
- 2026-12-05: Fen: a big freestanding tree split in four. Cause: every trunk under a crown, even a
  thin stem, took a share of it. Now only trunks thick enough for the canopy (height/DBH ≤ 120) split
  crowns; trunks within 6 ft are one multi-stem tree. Regression test added.
- 2026-12-05: Fen asked to merge trees by hand and to reassess trees: two edit tools; edits kept in
  the GeoPackage (`edits`) and re-applied by location on every run; edited trees marked, confidence 1.
- 2026-12-05: Contract v2: trees `trunk_count`, `edited`; stems `role`; `edits` table.
- 2026-12-06: Fen: the big tree NE of the house still split in four (by four high points, not trunks:
  the 0.3.0 fix didn't touch it). Bottom-up rules: bases at ~2 ft, robust and hollow fits, trunkless
  pieces join the crown they grow from where the scan sees clearly; splits only by trunks at least a
  third as thick as the crown's thickest; the canopy test uses DBH (a base alone = 0.8 of it).
- 2026-12-06: Buildings found by single returns first (two-level threshold), flatness loosened;
  roof heights from clear roof only (Fen's barn).
- 2026-12-06: Contract v3: trees `base_diameter`, `base_height`; stems `kind`, `measured_at`, and
  `dbh`/`dbh_fit` renamed `diameter`/`fit` (stems isn't read by Ridge).
- 2026-12-06: Building shells in Ridge-PCC, IFC in Ridge (Fen: "yes" to shapes in the GeoPackage and Ridge
  building the IFC). Roofs as gable wings in our own code, not roofer (Fen chose option 1). Walls found
  by direction families, not a random search (the outline changed from run to run). Contract v4.
- 2026-12-09: Fen's review round 2 → traced trees kept by their own trunk (5 good slices), not by the
  ground's share under them.
- 2026-12-07: Fen's review round 1 → stack trunk pieces seen between leaves; a tree is one connected
  body. Review rounds continue (round 2 on correct data); his answers kept privately as a scorecard.
- 2026-12-06: Fen asked for more reliable tree isolation ("scan up and down"). Kept: trace up from the
  trunk; added a low-dividing trunk rule and a walk-down from the tops (Wang et al. 2021) that gives a
  top to the trunk it lands on. Not taken: TLS2trees / treeiso / 3DFin as dependencies (each needs
  packages QGIS doesn't ship); their ideas are what the walk-down borrows.
- 2026-12-06: Fen compared five methods: B best for woods, E (treeX) best on the big tree. B is the
  default with A and C as options; E can't ship (PyTorch); D maybe later. Trunk bases off by default.
  Splits grow over the canopy from trunks. Files written atomically so runs resume.
- 2026-12-05: Fen asked for all lifts at once to test together: trees and buildings built, with a
  "Run everything" tool.
- 2026-12-05: A crown over two or more trunks is split between them; trunks at buildings left out;
  canopy ignored 3 ft around buildings (all from looking at RDG's sample).
- 2026-12-05: Contract: `stems` layer and buildings `area` added (Ridge may ignore both).
- 2026-12-05: Labelled clouds: everything not ground/building/noise is vegetation by height for now.
- 2026-12-05: Gaps the ground scan surrounds up to 20 ft across are filled from the scan (3 ft left
  dozens of faded patches on RDG's sample; 20 ft fades only around buildings).
