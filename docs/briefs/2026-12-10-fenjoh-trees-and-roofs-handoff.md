# Handoff: finding trees and roofs in RidgePoints, and how to carry on

*RidgePoints 0.7.8, 10 Dec 2026. Written for the next Claude instance that takes RidgePoints over on
Fen's Mac, and for Fen. It covers what was tried for roofs and trees, what worked and why, how the
review rounds with Fen worked, what is still wrong, and how to continue. Read `CLAUDE.md`,
`docs/DESIGN.md` and `docs/STATUS.md` too; this brief doesn't repeat them.*

## 1. Where things are

- **Code**: github `fenjoh/ridge-points`, branch `ridgepoints-0.7.1` (PR #4, open; **merge only when
  Fen says so**). 0.7.8 is the last commit on it. The plugin zip is `dist/ridge_points-0.7.8.zip`
  (`python tools/build.py`).
- **Private review material** (Fen keeps it in his scans folder; **never put it on GitHub**): the zip
  `RidgePoints_review_rounds_1-6.zip`. It holds every review page, Fen's answers as JSON, the scripts
  that built the pages and scored the runs, and a README. Coordinates in it are on his site.
- **His scans** (private, never committed): two ground-based scans (the house scan and the barn scan,
  LAZ/COPC) and the state's airborne scan, EPSG:6590 (US survey feet). Tests use made-up clouds.
- **Another instance** wrote `docs/briefs/2026-12-09-fenjoh-scan-pipeline-for-ridgepoints.md` (on `main`):
  the scan pipeline that registers and merges his raw scans. §9 below says how it joins RidgePoints.

## 2. What the plugin does, in one paragraph

From one airborne scan and one or more ground-based scans it finds the ground (a blend: the
ground-based scan's ground where it is dense, the airborne scan's elsewhere), then buildings from
their roofs, then trees: traced from the trunk up wherever a ground-based scan sees the trunks, and
from the airborne canopy everywhere else. It writes a labelled point cloud (class, TreeID, BuildingID)
and a GeoPackage (`docs/CONTRACT.md`) that Ridge reads. All logic is in `core/src/points_core/`,
pure Python on numpy + GDAL + PDAL, so it is tested with plain pytest.

## 3. Roofs and buildings: what was tried

| Version | Approach | Result | Kept? |
|---|---|---|---|
| 0.4 | Roof cells from the airborne scan seen from above: high, solid (about one return per pulse), flat; two-level threshold (clear roof, then probable roof at the edges under branches) | Good outlines and eave/ridge heights; the barn's outline was bent by overhanging trees | The roof-cell test is still the first step |
| 0.6 "option 1" | Our own building shells: walls from a 3 to 8 ft slice of the ground-based scan (it reads like a floor plan), roofs as fitted gable wings | The house came out well (14 walls, 8 faces); decks and porches were picked up as walls; outlines changed from run to run until walls were found by direction families | Kept only as an experimental option |
| 0.6 | roofer (TU Delft, 3DBAG) compared with our gable fitting | Fen first chose our gables, then, seeing both on his roofs, roofer | roofer for the faces |
| **0.7 (now)** | Fen: "just use the state roof dots and draw walls straight down from them". Roof points (last returns on planes) → outline squared to the roof's slope → **roofer** faces → our check-and-fix (trim, merge faces the points don't support, steps rebuilt exactly) → walls from the roof edge to the ground | Accurate on the house and barn; no overhang; porches under 6 ft left out on purpose | **Yes** |

**Why it works**: the airborne scan's roof points are accurate; every step that moved away from them
(our own wall fitting, guessing where walls stand under the eaves) made things worse. roofer is good at
faces but trusts its input too much, so its faces are checked against the points afterwards.
roofer is installed from the panel (`roofer.py`); without it, buildings are their outlines.

**Open**: overhangs (the walls stand under the roof's edge, not at it), porches and decks, windows and
doors (the contract has room; nothing finds them yet), building IDs kept across re-runs, a building
review round with Fen (offered, not started).

## 4. Trees: what was tried

### 4.1 From the airborne canopy only (0.1 to 0.6)

Canopy height model → tops → crowns grown from the tops (watershed-style). Five variants (A to E) were
compared with Fen in December: B (our own, with split rules) was best in the woods; E (treeX, a deep
learning method) best on the big tree but needs PyTorch, which a QGIS zip can't ship. Main failure:
**the canopy alone can't tell one wide tree from several close ones**. Fen's big tree split in four
(by four high points), and close trees were lumped. This is still how trees are found where no
ground-based scan reaches.

### 4.2 Traced from the trunk up (0.7 onwards): the approach that works

In `trunks.py` (finding trunks) and `crowns3d.py` (crowns). Fen's insight: "in elevation it's
obvious what is a tree: a tree starts as one trunk at the ground and may branch going up".

1. **Rings**: round slices every foot from 1 to 40 ft above the ground; a circle is fitted where the
   points form an arc (robust and hollow-tolerant fits, a fit score 0 to 1).
2. **Chains**: each ring followed upward along the trunk's lean, looking for a circle of its own size
   where it is heading when leaves hide it; pieces broken by leaves are joined.
3. **Judging** (`judge`): a trunk reaches the ground, rises 8 ft, doesn't lean too much, wander or get
   wider, and is at least 2 in DBH. Plain stems that fail only on length or widening are kept as
   *less sure* trees, so a neighbour's crown can't swallow them.
4. **Grouping** (`group`): stems are one tree only where a ring below holds both and is no wider than
   the two together (Fen's rule); stems that start higher up on a trunk are forks.
5. Special cases, each from a review: a short, wide trunk that divides low (the big tree, 0.7.5);
   trunk pieces stacked across leafy gaps (0.7.6); small stems seen briefly (0.7.8); rings wider than
   the trunk below don't count toward its width (0.7.8).
6. **Crowns** (`crowns3d.py`): grown through the points in 3D from the kept trunks, and from the
   airborne trees' tops; an airborne tree steps aside where a kept trunk stands in its crown, or where
   its top, walked down through the points (Wang et al. 2021's idea: each step to the lowest point
   near it follows the wood), lands on a kept trunk. Every tree is one connected body (2 ft cubes).

**Why it works**: trunks are the most reliable thing in a ground-based scan: round, vertical-ish,
and they come one per tree. The canopy is where trees mix. So: identity from the trunk, extent from the
canopy, and the canopy only decides where no trunk was seen.

### 4.3 Published methods run on Fen's site for comparison

All four were installed and run here on the same patch of the house scan (130 trunks). The numbers
below are from that run (`cmp/stats.json` in the private package):

| Method | What it is | Trees taller than 16 ft | Trunks that ended up sharing a tree | The big tree kept in one piece |
|---|---|---|---|---|
| **Ours (0.7.5)** | Traced from the trunk up | 133 | 17 | 100% in one piece |
| Wang et al. 2021, graph pathing | Shortest paths from each point down to a trunk base (our own implementation; no code published) | 714 (164 with settings matched to ours) | 29 (99 matched) | 20% (33%) in its largest piece |
| treeiso (Xi & Degenhardt) | Cut-pursuit segmentation in 3 stages | 255 | 85 | 17% |
| TLS2trees (Wilkes et al.) with FSCT | Deep-learning wood/leaf classes, then a graph from stems | 64 (20 thinned) | 86 (120 thinned) | 69% (51%) |
| Lidar AI Classifier (Kharroubi), QGIS plugin | SegFormer classes (ground, vegetation, building) | n/a: classes only, no tree IDs | n/a | n/a |

Fen looked at all of them in a viewer and judged ours clearly best. They are not dependencies: each
needs packages QGIS doesn't ship (PyTorch, torch-geometric, cut-pursuit). Ideas borrowed: the walk-down
from tops (Wang), the ring stacking (an answer to what treeiso and TLS2trees do badly in leaves).
Getting them to run took patching (TLS2trees: PointConv → PointNetConv, local `knn_interpolate`,
chunked labelling; treeiso: memory). All ran one at a time in 7 GB of memory, in small tiles.

## 5. The review rounds with Fen (the "training system")

This is what moved the tree finding forward most. **Keep doing it.**

### 5.1 How a round works

1. Pick a question the program can't answer for itself, and a sample that tests one rule at a time
   (stratified: by which rule found the stem, by size, by height).
2. Build one self-contained HTML page (three.js r128 from cdnjs/jsdelivr; the points embedded as
   base64 int16 at 0.005 ft): one case per screen, his own points, a few big buttons, keys 1 to 5,
   Back/Next, an optional comment, answers kept in the browser (localStorage) and saved or copied as
   JSON. Check it headlessly first (Playwright with three.js routed to a local copy, screenshots,
   click through, read back the answers) before sending.
3. Fen answers (a session takes him 10 to 20 minutes) and sends the JSON.
4. Tally the answers against what the program measured (rule, size, fit, height) and find where right
   and wrong separate. That split is the rule's setting.
5. Change the rules, add a test per finding, rerun the whole site headless, and **score the new run
   against every earlier round's answers** (scorecards), so a fix in one place doesn't break another.
6. Write the numbers into `docs/STATUS.md` and the decision log.

What made pages work for him (from his comments): click only on the ground grid, never into space;
the case in bright red and neighbours dim in their own colours; terrain for context; arrows on each
trunk to move it, drag like Blender, undo; several answers allowed; never switch an answer kind on
its own; say plainly what each colour and letter is; one question at a time; thin lines for rings,
point sizes that don't change with zoom. When a question confused him (round 4's "its own tree" with
no tree shown), reword it at once and send a fixed page.

### 5.2 The rounds

| Round | Question | Sample | What it showed | What changed |
|---|---|---|---|---|
| 1 | Rate each tree 1 to 5, mark what's wrong, mark missed trunks | 21 trees (a third done) | Understory trunks seen only between leaves were missed; trees came out as a crown plus a stray blob | 0.7.6: trunk pieces stacked; a tree is one body |
| 2 | Same, on corrected data | 15 trees | 9 of the 14 traced trunks he marked had been dropped: kept only where the scan also saw the ground | 0.7.7: a traced tree kept by its own trunk (5 good slices). Marked trunks with a tree 5 → 14 of 28 |
| 3 | Check 19 trunks I placed; move, delete, add | 19 trees | 11 right, 6 off by 1 to 3 ft, 2 wrong; he added 19, **all** next to a short traced piece turned down for "too few rings" | Round 4's question |
| 4 | Is this short traced piece a trunk? | 72 pieces | High-starting 2-slice pieces: 0 of 8. Pieces 3 to 12 in, 3+ slices, base under 8 ft: 8 of 9 yes. "Rings too big" in many comments | 0.7.8: small stems seen briefly kept as less sure trees |
| 5 | Is this ring the right size? | 66 rings | Only 2 too big: sizes are fine where the ring is on a trunk; 8 of 12 rings I'd turned down were not trunks; two 36 in rings at 10 ft were not trunks | The taper rule (round 6 confirmed it) |
| 6 | One tree from the ground up: what is each stem? | 16 trees, 59 stems | See 5.3 | 0.7.8: rings wider than the trunk below set aside |

### 5.3 Round 6 in detail (the latest; not yet acted on beyond the taper rule)

- Stems I gave to **other** trees: 15 of 20 were right (their own tree), 3 not wood.
- Stems I put **in** the tree: main trunk 14, fork 8, its own tree 5 (wrongly joined), not wood 8,
  can't tell 4.
- Pieces I had turned down but joined to a tree as forks: 10 of 15 were real (main trunk or fork).
- **9 stems "rings get wider going up"**; his comments: "the rings get bigger and smaller as they go
  up the trunk ... they would only get smaller as they go higher or split", "the rule should not
  allow this".
- In three trees he answered *main trunk* for two stems and said "B is the same tree as A": **one trunk
  traced twice, side by side**. Merge parallel chains of one trunk.
- "Huge rings surrounding a number of small trees": a ring round a clump. Taper and a ring-to-points
  check (a real trunk ring has points on its circle, not inside it) should catch it.
- "A bunch of 45 degree downed trees": fallen and leaning trunks are not handled.

### 5.4 Scores now (his answers, scored on the whole site)

| Check | 0.7.6 | 0.7.7 | 0.7.8 |
|---|---|---|---|
| Round 2 trunks with a kept tree within 2.5 ft (of 28) | 5 | 14 | 17 |
| Round 2 several-tree cases: their 26 trunks come out as | 9 trees | 16 | 20 |
| Round 3 trunk marks with a trunk within 2.5 ft (of 37) | – | 19 | 24 |
| Round 1 marks found (of 12) | 7 | 7 | 7 |
| Traced trees kept on his site | 440 | 736 | 1,144 |

The taper rule set aside 1,395 rings on 525 of the 1,215 kept stems when measuring their width; it
doesn't change which stems are kept, so the scores above are the same with and without it.

## 6. Tree shape rules (Fen's idea: bring in tree morphology)

What botany says, and where each stands:

1. **Taper**: a trunk narrows going up; it never widens except at a fork. *Done (0.7.8) for measuring
   width; not yet used to split a chain where it suddenly widens (that is a fork or a merge).*
2. **Root flare**: the first 2 to 3 ft can be much wider. *Allowed for (3 ft).*
3. **The pipe model / da Vinci's rule**: at a fork, the stems' cross-sections add up to about the
   trunk's below (d² ≈ d₁² + d₂²). *Not yet.* Use it to judge forks and to reject "two trunks" that
   are one trunk traced twice.
4. **Branches** leave at an angle and are thinner than the trunk they leave. *Not yet.* Helps tell a
   branch from a neighbouring tree's trunk.
5. **Size allometry**: height and crown width go with DBH (by species group). *Partly: crowns can't
   reach more than 8 ft + 1.1 ft per inch of DBH; the canopy split uses height/DBH ≤ 120.*

## 7. Open problems, most valuable first

1. **One trunk traced twice side by side** (round 6). Merge chains whose rings overlap at the same
   heights; pipe model as the check.
2. **Taper as a splitter**: where a chain suddenly widens, it has met brush, a branch or a neighbour:
   cut it there.
3. **Rings round a clump of small trees** (round 6): a trunk ring has its points on the circle; a clump
   ring has them inside.
4. **Stems wrongly joined** (5 of 39 in round 6) and turned-down pieces that are real forks.
5. **Fallen and leaning trees** (45° and lower): need chains that follow a trunk sideways.
6. **Saplings 2 to 3 in thick**: too few points per slice to fit a circle.
7. **Airborne-scan trees that take in two crowns** where no ground-based scan reaches.
8. **Incomplete crowns**: which tree does a piece of canopy belong to? A possible round 7: crown pieces
   shown with two candidate trees, red, blue or neither.
9. Buildings: overhangs, porches, windows and doors; a building review round.

## 8. How to run and check things (and the traps)

- **Tests**: `python tools/test.py` (pytest + ruff). PDAL isn't installable in Claude's cloud
  workspace; `core/tests/fakepdal.py` stands in for it, `fakeroofer.py` for roofer. On Fen's Mac, real
  PDAL and roofer are available through QGIS: prefer them.
- **Whole-site runs without QGIS**: a short script makes a `SiteJob` with the scans' paths and a
  runner (the private package has `run_two.py` as an example) and writes the GeoPackage and the
  work folder. A full run of both scans takes about 9 minutes here. Long runs: start them detached so
  they survive (`setsid nohup … & disown`).
- **Trap 1, caching**: costly steps are skipped when their key (inputs + settings + `RULES`) matches.
  Bump `RULES` in `trunks.py` / `crowns3d.py` whenever a rule changes. Two runs that patch code in
  memory but share a work folder write the same key: delete `trunks*` and `crowns*` in the work folder
  before comparing runs.
- **Trap 2, the stand-in merge**: `fakepdal.py` once merged two scans stored at different offsets
  wrongly (the barn scan landed 396 ft south). Fixed, with a test. If a scan looks shifted, suspect the
  stand-in first, never real PDAL.
- **Memory**: the cloud workspace has 7 GB; the comparison methods only ran one at a time, tiled.
- **Scorecards**: `round1/scorecard.py`, `round2/scorecard2.py` take run folders as arguments and
  print the checks in §5.4. Add one per new round.
- **Pictures**: look at every result (CLAUDE.md principle 2). The point previews and review pages
  render headlessly in Playwright with three.js served from a local copy.

## 9. Joining the scan pipeline (from the other instance's brief)

Agreed with Fen: **one consolidated, high-quality data set**. Merge first, classify, then clean.

- **Stage A, a file handoff (first)**: the pipeline writes one merged, registered point cloud, and a
  GeoPackage of the walking paths, the doubled-area flags and its placement report. RidgePoints takes
  the merged cloud as its ground-based scan. **Every point keeps the ID of the scan it came from** in
  the LAS *Point Source ID* field (a standard field, 1 = first scan, 2 = second, …; the pipeline's
  report lists which number is which file), so any result can be traced back, scans compared where they
  overlap, and one bad scan left out later without re-merging.
- **Stage B, later**: a button in the RidgePoints panel runs the pipeline as a separate program and
  then the plugin on its output, with real progress from both. Split from A so the handoff can be
  tested on Fen's real scans before anything is wired into the panel, and so either side can change
  without breaking the other (the same one-way rule as Ridge).
- **Cleaning order**: the pipeline removes gross outliers only (points far from anything, below the
  ground) and reports how many and why; classify at full density; thin afterwards only if wanted
  (thinning before tracing loses the trunk rings, which need every point).

## 10. Working with Fen

He is a landscape designer, not a programmer: plain words, pictures, numbers he can check. He thinks
in elevation and in how trees grow, and his rules ("a trunk only gets smaller or splits", "draw walls
straight down from the roof dots") have been right every time: turn them into code and test them
against his answers. Ask before big design changes, with options and a recommendation. Send review
pages that take 10 to 20 minutes. He values seeing the program's reasoning ("rings too big",
"a small stem seen briefly") as much as the result.
