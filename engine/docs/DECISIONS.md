# Scan pipeline: decision log

Every decision that shapes the pipeline, newest last, in the same form as the maintainers' other decision logs
`docs/decisions.md`: the question, what was decided and by whom, the reasoning, and **what
evidence would change it**. Compiled on 2026-12-03 from the work of 2026-12-01 to 03; the
measurements behind each entry are in [PIPELINE.md](PIPELINE.md).

**Who decides:** decisions marked *Fen* were Fen's. Those marked *measured* are technical
defaults chosen by measurement during the work; Fen can overturn any of them.

Status values: **Decided** · **Open** · **Superseded** (kept, with a pointer).

---

## Foundations

### D1. Read RayStudio's files only; no decompiling or reverse engineering (2026-12-01)
**Decided (Fen).** The pipeline reads only the open files RayStudio writes (ROS 1 bags,
`calib.json`, GNSS logs, its exports). Bags are read-only; nothing is written into project
folders. RayStudio's programs are never opened, decompiled or modified.
**Why.** RayStudio's licence may forbid it, and anything learned from its internals could taint
an open-source release. Comparing exported outputs (what we do) is legitimate and has been
enough: it showed, for example, that RayStudio's filter moves points rather than deleting them.
Reaffirmed by Fen on 2026-12-03.
**Would change it.** Nothing technical; only a written permission from the vendor.

### D2. Runs on an ordinary computer; NVIDIA optional; Mac down to 16 GB (2026-12-01/02)
**Decided (Fen).** Every stage must work on a processor alone; a GPU only speeds things up.
Laptop target: Apple Silicon, 16 GB.
**Why.** Fen wants it to "plug away slowly but surely" on a laptop.
**Would change it.** A stage that cannot reach acceptable quality without a GPU; then it becomes
an optional stage, not a requirement.

### D3. Open-source release, permissive licences, own repository; name on hold (2026-12-01/02)
**Decided (Fen); name Open.** Dependencies MIT/BSD/Apache. Before any release the code moves to
its own repository so nothing private goes public. Naming is on hold.
**Would change it.** A clearly better GPL tool (see D24).

### D4. Every stage writes numbers and a picture to check (2026-12-01)
**Decided (house rule).** A passing number is not success; renders are looked at.

### D5. The lidar provides geometry and camera positions; photogrammetry optional (2026-12-01)
**Decided (design).** Camera positions come from the lidar path and calibration, so the
expensive photo-only reconstruction is not needed to get started.
**Would change it.** Measured splat sharpness, see D27: the lidar camera positions cost about
3 dB. They remain the starting point; COLMAP refines them.

### D6. Resumable stages, one runner, per-project settings (2026-12-02)
**Decided (Fen asked for one consolidated system).** `scan.pipeline.run` runs every stage,
skips finished ones, saves settings in `config.json` (presets `desktop` and `laptop`) and
writes `report.html` at the end.

---

## Placement in the world

### D7. Output coordinate system EPSG:3586 (2026-12-02)
**Decided (Fen).** NAD83(NSRS2007) / Massachusetts Mainland (US survey feet). Configurable per
project.
*2026-12-06 (Fen):* feet generally, beyond the georeferenced exports: deliverables Fen opens
(mesh, texture, splats, Blender) and the numbers in reports go to feet; the computation stays in
metres. Open point for Fen: the US survey foot was retired by NGS on 2023-01-01 in favour of the
international foot (2 parts per million apart, which is about 1 m in a Massachusetts state-plane
coordinate); EPSG:3586 stays the US survey foot unless Fen changes it.

### D8. Drop junk GNSS fixes; place with all good fixes at once (2026-12-02)
**Decided (measured).** 44% of fixes had no satellites and were metres off; RayStudio used them.
The lidar path carries the shape; GNSS only places it (gravity levelling plus a 4-number fit).

### D9. GNSS antenna lever arm (0, 0.071, −0.008) m (2026-12-02)
**Decided (Fen measured: 2-5/8" behind, 1" above the lidar).** To be applied at the next full
rebuild. Matters only where GNSS sets the placement (D11 makes it irrelevant elsewhere).

### D10. GNSS post-processing is accepted only if it beats DGPS against the lidar path (2026-12-02)
**Decided (measured).** On Courtyard, 43 "fixed" PPK epochs were 3.6 m off; the test rejected
them. PPK stays in the pipeline as a tested option.
**Would change it.** A scan with a good base (multi-constellation, open sky) where PPK passes.

### D11. USGS 3DEP placement is the default where 3DEP exists (2026-12-03)
**Decided (Fen).** The scan is placed by fitting its walls to USGS building outlines and its
ground to USGS ground, when the fit passes four checks; otherwise the GNSS placement stands.
**Why.** GNSS placement was 5.0 m off sideways and 4.9 m low; the fit agreed with independent
aerial photos (checked by Fen in QGIS). No base station or subscription; same method in every
state with coverage.
*Refit 2026-12-04 on the PCL-cleaned cloud (Fen adopted it):* walls within 30 cm of outlines
48 → 56 %; the scan moved 0.09 m sideways and 0.08 m up, below what the aerial check can see.
**Would change it.** An accepted fit that disagrees with aerial photos or check points; old or
sparse 3DEP; one-sided streets (roof-overhang bias); open areas with few walls (should fail the
checks and fall back; to be tested).

---

## Points and mesh

### D12. Colour correction off by default (2026-12-02)
**Decided (measured).** Grey-world correction turned white walls pink on a green scene.

### D13. Walls found by vote-based vertical-plane search, made exactly flat (2026-12-02)
**Decided (measured).** Plain RANSAC chose horizontal slices through walls.

### D14. No quadric simplification of the vertex-coloured mesh (2026-12-02)
**Decided (measured).** It threw vertices to 1e34 m and smeared colours.

### D15. Overhead cables left out of the mesh (kept in the cloud) (2026-12-02)
**Decided (measured).** The mesher turned cable bundles into hanging ribbons.

### D16. Own texture atlas and projector (2026-12-02)
**Decided (measured).** UVAtlas crashed or rejected the mesh; xatlas took 305 s for 65k
triangles; Open3D's projector used 16 GB for 10 photos. Our box atlas and projector: 5.5–7.4 GB.

### D17. Blender delivery as a Python import script (2026-12-02)
**Decided (Fen).** `scan/blender/import_scan.py` with a folder picker; never exits Python
(that crashed Blender on Windows).

### D18. Floating mesh pieces removed by default (2026-12-03)
**Decided (measured; Fen agreed to removing them).** Pieces whose lowest point is more than
1.5 m above the ground (tree canopies, roof scraps) and long slivers are dropped; pieces that
reach the ground stay. Switchable.

### D19. Mesh and points refined separately; hybrid is a separate option (2026-12-03)
**Decided (Fen).** (1) full mesh, (2) point cloud, (3) later, a hybrid with hard surfaces as mesh
and vegetation, cars and posts as points or splat, from a classifier tested against a
hand-labelled sample. A misclassification then affects only the hybrid.

### D20. Use existing open-source filters rather than our own (2026-12-03)
**Decided (Fen).** Research first; adopt a mature implementation.

### D21. Point smoothing: PCL moving least squares (2026-12-03)
**Decided (measured), pending full-scan confirmation.** On a 25 m test slice, PCL MLS at a 12 cm
radius: wall thickness 3.4 → 0.9 cm (RayStudio 0.5), points moved ~1.4 cm (within sensor noise),
corners kept, 26 s. MeshLab's RIMLS/APSS crash in pymeshlab 2025.7 here (even on a synthetic
test); CloudCompare and PDAL have no point-moving smoother.
**Would change it.** Over-smoothing seen on real detail; a working MeshLab RIMLS that keeps
edges clearly better (subject to D24).

### D21a. Outliers removed by a density-adaptive test, not the classic statistical filter (2026-12-03)
**Decided (measured).** The classic statistical outlier filter (Open3D's and CloudCompare's
"SOR", used here since day one) compares each point with the scan-wide average, so naturally
sparse distant surfaces look like outliers: on Courtyard it removed 1 % of points within 5 m of
the path, 10 % at 5-10 m and 37 % at 10-20 m. A fixed-radius spray test was as bad (18 % and
47 %). The new test drops a point only if its 4th-neighbour distance is more than 3 times its
neighbours' (local-outlier-factor style): 0.1-0.5 % at every distance. Full cloud with PCL
smoothing: 97 % of points kept, wall thickness 3.4 → 0.8 cm, 2 min, 5 GB.
**Would change it.** Visible spray left in the cleaned cloud; the old filter stays available
(`--outliers global`).

### D22. Blender shows the cleaned cloud (2026-12-03)
**Decided (measured).** It showed the raw cloud, which made our points look far worse than
RayStudio's filtered ones.

---

## Splats

### D23. Brush as the splat trainer, automated headless (2026-12-02)
**Decided (Fen downloaded it; automation measured).** Apache-2.0, runs on Mac (WebGPU) and
NVIDIA. OpenSplat deferred: source only, heavy CUDA build, AGPL. gsplat preferred if a second
trainer is needed.

### D24. GPL tools: not bundled (2026-12-03)
**Open (Fen).** Fen would like to keep alternatives as options where they add something.
MeshLab (GPL) conflicts with D3. Options: leave it out; or support it as an optional,
separately installed extra. Moot while its smoothing crashes.

### D25. Person masks from a photo model (2026-12-02)
**Decided (Fen approved the install).** torchvision DeepLabV3 (ResNet50 + MobileNet), dilated
12 px. A distance rule around the scanner does not work: the operator is outside the lidar's view.

### D26. Sky not masked for splats (2026-12-02, confirmed 2026-12-03)
**Decided (measured).** Masking left the sky undefined and streaky. Fair rescoring on identical
pixels: sky 20.8 dB unmasked vs 11.4 dB masked; 0.65 dB cost elsewhere.

### D27. Refine camera positions with COLMAP (2026-12-03)
**Decided (Fen).** Brush on RayStudio's refined camera positions scored 23.1 dB vs 20.1 dB on
ours. COLMAP (BSD, Ubuntu package 3.12.6) refines ours from the photos, starting from the lidar
positions. Run plan and timing to be agreed before the first run.
*First run 2026-12-03:* converged (1.00 → 0.374 px); cameras moved 5.4 cm and turned 0.49° at the
median; dataset `splat_D`. *Run D (2026-12-04, 40 min):* on the same 143 held-out photos and
masks, **+1.35 dB median over run C (21.54 vs 20.08), better in 130/143**; sky +0.97, non-sky
+1.37, down views +1.44. Renders visibly sharper (window frames, siding, railings, cars;
`checks/splat_CD_heldout_20261204.jpg`). About half the 3 dB gap to RayStudio's cameras.
**Would change it.** If refined positions do not improve held-out quality.

---

## Runner

### D28. Out-of-date stages are redone automatically (2026-12-03)
**Decided (design; Fen asked for the fix, can overturn).** A stage is out of date when one of its
inputs finished after it did (comparing done-marker times; inputs listed in `run.py`'s `DEPS`).
The runner redoes it and everything after it that uses it; `--dry-run` previews, `--keep-old`
opts out, `--status` shows `OLD`.
**Why.** On Courtyard the texture (12-02) sat on the old mesh and the 3DEP fit (16:24) on the old
cleaned cloud (20:21) while `--status` called both done: stale results with no warning.
**Would change it.** Reruns triggered by changes that do not matter (then record what each stage
was built from, by content, instead of comparing times); config edits are not yet counted.

## Trajectory

### D29. The gyro leads the rotation; ICP keeps 30 % of its rotation correction (2026-12-06)
**Decided (measured; Fen asked for the fix, can overturn).** In the trajectory stage, each sweep's
rotation is the gyro's prediction plus 30 % of ICP's correction; translation stays ICP's.
**Why.** Plain KISS-ICP (with the gyro only as a starting guess) lost 4-6° per turn when Fen
turned on the spot at the start of Courtyard; the first 30 s of the path were 20-40° and 1.5 m off
(~300 photos), and our cloud did not line up with its photos there. With the gyro leading: start
error 1.6°, 10 s accuracy 1.55 → 1.02°, worst point vs RayStudio's path 1.56 → 0.47 m.
**Would change it.** A scan where it does worse than plain KISS-ICP against an independent path
(walking fast, a scanner with a poorer gyro); `--icp-rotation-share 1` restores the old behaviour.

### D30. Height from 3DEP ground even when its horizontal fit fails (2026-12-08)
**Decided (Fen left the thresholds to Claude's judgement, 2026-12-07).** `align3dep` now judges
the height separately: at the GNSS east/north/heading, our ground against 3DEP ground; accepted
with 1,000+ ground points and the middle half of the differences within 0.5 m. The exports then
use GNSS horizontally and 3DEP for height (`placement` source `gnss_3dep_height`). The strict
horizontal checks (walls 30 % closer, runner-up 1.30x) stay: on Garden the outline fit moved 0.5 m
and turned 1.6°, which GNSS at ±1.7 m can neither confirm nor rule out, and the eave bias is of
that size, so loosening them would trade one unknown error for another.
**Why.** GNSS heights are the scanner's worst number (Courtyard 6.2 m low, Garden 1.1 m low);
3DEP ground is good to ~10 cm, and ground-to-ground needs no walls. Garden: 325k points, spread
0.31 m, up 1.08 m. Courtyard: the height-only check gives 6.19 m, the same as its full fit.
**Would change it.** Steep or wooded ground (spread fails, GNSS stays); a scan with an RTK
fix (then GNSS heights may be good to a few cm: compare before overriding).

### D31. Feet copies of the local deliverables (2026-12-08)
**Decided (Fen 2026-12-06: "we'll always want to be going to feet from meters").** New last stage
`feet` (`to_feet.py`) writes `feet/`: cleaned cloud, mesh, textured mesh and the chosen splat with
lengths x 3.28084 (international foot). The metre files stay: every stage and trainer works in
metres. Blender displays feet (scene units) on the metre data, so its imports do not change.
The georeferenced LAZ stays in US survey feet (D7). Which splat: `<work>/splat_choice.txt`
(path, optionally a 4x4 for a splat trained on an older path), shared with the Blender importer.
**Would change it.** Fen wanting the US survey foot locally too (2 ppm, invisible at this scale).

### D32. Scans without GNSS run in a levelled local frame (2026-12-09)
**Decided (needed: 9 of the 11 scans Fen brought on 2026-12-09 have no GNSS).** `ingest` accepts
a scan without `RTK_*.bin`; `georeference` with fewer than 10 usable fixes only levels the path
(gravity), keeps its own heading, puts the origin at its middle and writes `utm_epsg: null`,
`placed: false`; the runner skips `ppk`, `align3dep` and `export` for it; `colorize` writes no
map LAS. Points, splats and Blender work as before in local metres. Such a scan gets a map
position only by merging onto a placed scan (D33).
**Would change it.** A way to place a single scan without GNSS (control points, 3DEP search
over a wide area given a rough location).

### D33. Several scans of one site: merge onto an anchor scan by overlap (2026-12-09)
**Decided (Fen's request; approach agreed in conversation 2026-12-09).** `merge_scans`: the
scan with GNSS is the anchor; every other scan is placed by its overlap (heading and shift from
wall top views, height from ground, then ICP), greedily, each against everything placed so far;
each placement is judged (unambiguous coarse match, overlap, closeness, still level) and a scan
that fails is left out and reported. Merging keeps, per 3 cm cell, the scan with the most points
there; colours are not averaged across scans.
**Limits, said up front.** A rigid placement moves whole scans; drift inside a scan stays and
shows in the per-tile wall check. The fuller version adjusts all paths together (multi-session
pose graph, the same machinery as loop closure) and is next if the tile check shows it is
needed. Unattended use later (the plugin) relies on these checks refusing, not on a person.
**Would change it.** Scans with too little overlap (doorways): add manual or photo-based ties.

### D34. Map exports carry elevations, not ellipsoidal heights (2026-12-09)
**Decided (a correction, found while making Coastal's GIS files).** Every map export until
now held ellipsoidal heights (GNSS heights are ellipsoidal; the 3DEP fit converted 3DEP's NAVD88
ground to ellipsoidal too): 88-97 ft below the elevations GIS data use (Coastal N = -27.15 m,
Courtyard -28.87, Garden -29.41). `export` (now given `--raw` by the runner) and `gis_export`
subtract the geoid separation the scanner's GGA reports, so Z is about NAVD88 (to the
difference between the receiver's geoid model and GEOID18, a few tenths of a foot; exact for a
3DEP placement). The report says which; a scan without gga.txt stays ellipsoidal and says so.
Courtyard's, Garden's and Farmhouse's exports were redone the same day.
**Would change it.** GEOID18 grids (pyproj, needs a download by Fen) for exact NAVD88.

### D35. GIS files per merged site (2026-12-09)
**Decided (Fen: "GIS files for each, with the consolidated scan, as well as each individual
scan").** `gis_export` writes `<merge>/gis/`: `merged.laz` (point_source_id = scan number),
one LAZ per placed scan (all its points, same position), unplaced scans in their own local feet,
`paths.geojson` (WGS84), README. Map CRS from the anchor's placement; local feet when the anchor
has no GNSS.

### D36. Height from Fen's DEM when it agrees over the whole scan (2026-12-09)
**Decided.** Stage `dem` (`dem_height`, `--dem <GeoTIFF>`, saved in config.json): per 1 m cell
the lowest upward-facing point of our cleaned cloud, at the current horizontal placement,
against the DEM (orthometric, its own vertical unit; our heights minus the scanner's geoid
separation, D34). The most common difference, refined by the median near it, is a height-only
correction, used by `common.placement` on top of the horizontal source (`*_dem_height`).
Accepted only with 1,000+ cells, the middle half within 0.5 m AND p10-p90 within 2 m: a wide
spread means the height drifts along the walk and one shift would be wrong almost everywhere.
Longwalk: refused on the rerun (p10-p90 2.3 m), accepted after the path correction (1.0 m, up
5.35 ft). **Would change it:** a better height source per point (the path correction with the
DEM inside it already gives most of this).

### D37. ICP's rotation share adapts to the walk (2026-12-09)
**Decided (Fen: "as long as it's hard coded into the plugin and based on the scan's raw data").**
Replaces D29's fixed 0.3. `trajectory --icp-rotation-share speed` (the default): 0.3 for the
first 45 s, ramping to 1.0 over the next 45 s, and low again when the walk is slow (0.3 below
0.3 m/s, ramping to 1.0 at 0.6 m/s): the gyro leads where ICP loses rotation (turning on the
spot, the start), ICP leads while walking (where the gyro's slow tilt drift arched Longwalk).
Measured: Longwalk GNSS mismatch 3.52 m (0.3) / 1.71 m (1.0) / 1.87 m (adaptive), height
against the DEM -18.7..+3.7 ft (0.3) against about +-3 ft (adaptive); Courtyard against
RayStudio's path median 0.082 m, max 0.42 m (0.3: 0.12 / 0.47; 1.0: max 1.56 m at the start).
A float still works for tests. **Would change it:** the path correction (D39) fixing what
remains makes this less critical; a scan where the adaptive rule is clearly worse.

### D38. Tiered placement: cheapest automatic method first, Fen's transform points last (2026-12-09)
**Decided (Fen: "by default it just runs phase one, if it works, great, if it fails it can come
to this next round of alignment ... It's the same we were doing for the geolocating").** The
preferred approach, wherever a scan has to be put somewhere (on the map, or onto another scan):
try the cheapest automatic method first; if its checks refuse, a more careful automatic one; and
Fen's S/D transform points as the backup. Every tier is judged strictly on its own and refusing
is a normal outcome, never forced: a wrong placement looks right in a picture and poisons
everything after it, a refusal costs Fen two clicked points. Each answer records which tier
placed it and what the earlier tiers said.
- **On the map** (`common.placement`): USGS 3DEP full fit → 3DEP height only → GNSS; Fen's DEM
  height on top when it passes (D36); a scan without GNSS: Fen's transform points (`place_ties`).
- **Onto another scan** (`merge_scans.place_one`):
  1. walls top view: FFT correlation of all vertical surfaces, then level-only ICP; judged on
     the whole common region (Coastal's method).
  2. flat walls, many starting guesses (12 headings x 4 shifts), screened on walls, the best
     fitted; clear winner required.
  2b. **shared walls** (`merge_walls`, Fen 2026-12-09: "only judge the fit based on what is
     shared"): wall segments in each scan; every pair of non-parallel walls matched to a pair
     at the same angle in the other (corner onto corner) is a hypothesis, scored by how much
     wall then agrees minus how much wall stands on the other scan's open ground (it would have
     seen it); the best fitted with level-only ICP on the points near the shared walls only;
     judged on the shared walls only: their median distance and share within 10 cm, at least
     15 m2 of shared wall in two directions 30 deg or more apart (else the shift along a single
     wall is free), little wall on the other's open ground, and a clear winner. Tried on the
     whole scan, then on the part near the first 90 and 180 s of the walk (Fen starts indoor
     scans outside, at the building corners, for this; a stand-in by distance until the points
     keep their times). First trials on Woodland (PIPELINE.md, 2026-12-09/10): every scan refused,
     correctly; the scans' own drift (0.6-3.5 m at their path returns) leaves no rigid fit
     closer than about 20 cm, so the path correction comes before this tier can help there.
  3. Fen's S/D transform points (`--ties`), checked by the fine fit.
**Would change it.** A tier that never places anything on real data costs time for nothing:
drop it. A tier found placing wrongly: tighten its checks before anything else.

### D39. Path correction: tilt from gravity, then a pose graph (2026-12-10)
**Decided, as an option for now (Fen: path correction "as an option", default after testing).**
`path_correct --work <src> --out <new work>` writes a corrected `trajectory/poses.tum` into a
new work folder (ingest and masks linked), and the normal runner rebuilds from georeference on.
1. Each keyframe's (1 s) tilt is reset to the accelerometer averaged over +-10 s. The path's own
   tilt had drifted: Longwalk 1.2 deg median against gravity, Farmhouse/FarmhouseSec about 3 deg, the Woodland
   indoor scans 9-27 deg; Courtyard 0.3 deg. Walls stay vertical by construction; the solve only
   moves position and heading (4 degrees of freedom per keyframe).
2. Odometry: the path's body-frame steps re-expressed with the corrected tilt.
3. Returns (revisit_check fits) as ties; a quarter held out to judge the result; after each
   solve, returns are searched again on the corrected path (3 rounds).
4. GNSS fixes (loose: 1.5 m horizontal, 4 m vertical) and Fen's DEM (ground under each
   keyframe plus the scanner's own height above its ground) where present.
5. Solved robustly with GTSAM (scipy as a check: same answer within noise on Longwalk; GTSAM
   converged where scipy hit its step limit).
Longwalk, rebuilt in full: path returns median 1.23 -> 0.087 m (max 8.3 -> 0.47 m; 25 -> 10 of
26 over 10 cm); held-out ties 1.15 -> 0.05 m median; height against the DEM p10-p90 7.6 ->
3.3 ft and the DEM height accepted; GNSS 1.87 -> 1.36 m. Caveat: the return check is not fully
independent of the ties.
Coastal and Woodland (2026-12-10, `derived/pathfix-20261210/NOTE.md`):
- Most scans' returns now agree to 1–2 cm, and Coastal's merged walls tighten slightly
  (5.1–5.9 → 4.5–4.8 cm).
- Farmhouse's one held-out tie got worse (0.09 → 0.31 m).
- FarmhouseSec still doesn't merge (shared walls 15–20 cm).
- HouseNewSecond improved but isn't fixed (0.39 m).
- **HouseOldSecond got worse**: its path flipped (tilt up to 110°), which is beyond a correction.
- No Woodland scan merged.

**Decided (Fen, 2026-12-10): a tier, not a default.** "We would only do this path correction if
it was failing earlier checks ... it wouldn't be used out of the gate on good, well formed scans."
It runs only when a scan has already failed its earlier checks:
- a doubled area found by `revisit_check` (returns over 10 cm);
- a refused DEM height (D36);
- a refused merge (D38).

Afterwards it is **checked**, and the corrected scan is kept only if it did not get worse:
- held-out ties;
- returns;
- DEM agreement;
- the merge that had failed, where there was one.

Otherwise the uncorrected scan stays, and the result says why. This is the same tiered rule as
D38. **Still to build:** the after-check, and the runner wiring (trigger → correct → check →
keep or discard).

---

## Open

- **Release:** name, repository, licence; RayStudio/scanner licence terms; sample data. (Fen)
- **D24** GPL options. (Fen)
- **Integration with the "digital twins" project (to be renamed Not Travel).** (Fen)
- **Placement fallback** where 3DEP is missing: NOAA CORS download, state networks.

### D40. Height drift is taken out of the path against the airborne ground; the accelerometer is not a reference for "up" (2026-12-11)

**Decided (Fen, 2026-12-11: "try to fix the height along the path, see how that goes, and then use the
shear worst case").** `path_height.py`: per second of the walk, the scan's own ground under the scanner
(scanner height from the lidar) minus the airborne ground (class 2); its slow part (running median
+-15 s, then a Gaussian of 15 s) is subtracted from the path's height. Poses are moved along the
levelled frame's up only; no pose is turned. A tier: only when the 10-90 % spread exceeds 0.45 m; judged
on alternate 30 s blocks held out (their spread must fall to 80 % or less); the walls' plumb
(`plumb.wall_tilt`) must not get worse by more than 0.15 deg.

**Measured on the Woodland barn** (WoodlandBarnField, 13.2 min, 1,408 m walked, placed by Fen's transform
points, height from the airborne ground; airborne: USGS Vermont statewide tile N413E4865; 121,000 to
132,000 shared 1 ft ground cells):

| Version | Cells within 1 ft | Middle half, ft | 5-95 %, ft | Walls off plumb |
|---|---|---|---|---|
| Baseline (one height offset) | 41 % | -0.30 to +3.48 | -2.43 to +5.13 | 0.31 deg |
| Tilt reset to the accelerometer (path_correct, no ties, no GNSS, no DEM) | 31 % | -0.59 to +6.30 | -2.03 to +8.76 | 0.37 deg |
| One rigid tilt of the scan fitted to the ground (not built; computed) | 53 % | -1.05 to +0.86 | -4.78 to +2.48 | would be about 0.75 deg |
| **Path height against the airborne ground** | **68 %** | **-0.56 to +0.73** | **-1.58 to +2.12** | **0.29 deg** |

Along the walk the error spread (10-90 %) went from 7.6 to 2.5 ft; on the held-out half 7.5 to 4.1 ft.
Corrections ranged from -4.8 to +5.6 ft. Coastal's Farmhouse (GPS placed): 6.1 to 2.3 ft along the walk.

**Tried and rejected:**
- *Holding the tilt to the accelerometer while the path is built* (a complementary filter nudging each
  new pose): Farmhouse's tilt against the accelerometer went from 3.1 to 3.9-4.4 deg, because the nudged pose
  and the lidar's local map (still tilted the old way) disagree. Removed from the code.
- *The tilt reset afterwards* made the barn worse (table). Where the scan was 4 ft high the reset raised
  it another 2.5 ft. So the accelerometer's "down" disagrees with the airborne ground by about half a
  degree over this walk; cause not established (its bias is not calibrated here, and walking is not
  zero-mean acceleration). The lidar's own map is the better level. **This weakens D39's step 2** (tilt
  from gravity) as a general tool: it helped Longwalk together with returns and a DEM; on its own it is
  not to be trusted. Check D39 again on Longwalk with the tilt step off.
- *A rigid tilt of the whole scan*: fits the ground, leans the walls. The error is drift, not tilt.

**What would change it:** RTK "fixed" (drift removed at the source; nothing to correct); a calibrated
accelerometer; an airborne scan much older than real changes on the site (the smoothing only follows
changes that last about half a minute of walking, but a regraded field would be pulled back to the old
ground: watch for it).

**Addendum, the smooth shear (2026-12-11, `shear.py`).** Built as the last tier after the path's height.
Woodland barn, on the height-corrected scan, measured independently by the core's ground step
(121,855 shared 1 ft cells): within 1 ft 68 % to 72 %; middle half -0.56..+0.73 to -0.42..+0.70 ft;
5-95 % -1.58..+2.12 to -1.49..+2.09 ft. Its own held-out half: 67 % to 71 % within 1 ft, spread down 9 %.
Corrections -0.6 to +1.0 ft; steepest at walls 0.11 deg. Coastal Farmhouse: refused (58 % before and after
on held-out ground; with walls everywhere the surface must stay very smooth). Three things were learned
building it: (1) the engine's own ground estimate must reject shrubs (low side of each 1 m cell, smooth
against its neighbours, and within 0.4 m of the lowest ground two cells around), or the check is noise;
(2) one steepness cap everywhere forced a 500 ft smoothing that did nothing, so the cap applies around
walls only; (3) the held-out threshold was first 10 % and the barn missed it by a hair at 9 %: it is now
5 %, set after seeing this one scan, so treat it as provisional until more scans are run. The barn figure
above was measured with rule (1) one step looser than the final one; the final rule gives almost the
same surface (-0.57 to +0.89 ft).

### D42. The path is levelled before its returns are matched, and corrections are judged by surfaces seen twice (2026-12-22)
**Decided (Fen's 0.8.9.4 run on Farmhouse: "I'm getting the double wall again").** The Mac's numbers were this
machine's (returns 6.1 to 0.3 ft); the claim in D41 that the walls came out single was wrong. `revisit_check` compares
passes only where the path returns within 4 m, so nothing measured the walls between. `seen_twice` does: walls and level
ground of each 10 s of the walk against every other 10 s, along their normals. "Agree" is points within 3 in of their
other sighting (a count: a wall more than 0.7 m apart finds nothing, and would drop out of an average).

| Points that agree, walls + ground | As recorded | D41 | This |
|---|---|---|---|
| Farmhouse, main walk (after the height step) | 93,336 | 44,309 | 114,172 |
| Farmhouse, second walk | 43,066 | 33,483 | 48,253 |
| Woodland house, new | 39,255 | 81,561 | 85,759 |
| Woodland house, old | 3,494 | 17,593 | 20,482 |

What was wrong: ties measured on the uncorrected path (Farmhouse tipped 7 deg between 225 and 250 s, 1.8 m of height at
the returns) were kept through every round; 379 GPS fixes at 1.5 m each, whose errors drift together, outweighed the
odometry; `path_height.keep_returns` held only passes within 4 m together. Now: ties are measured afresh each round on
the levelled path, within 4 m and, once those agree to 0.5 m, 12 m; up to 5 rounds, stopping at 3 cm; GPS weighted as one
reading a minute; the height step holds passes within 12 m. Either correction is refused, before anything is built from
it, if under 95 % of the points that agreed still do. The Woodland house walks never settle (up to 10 m of drift) and
stay doubled in places: better than before, not good.
**Would change it:** a walk whose gravity is poor (D40 of 12-11 found the accelerometer no reference for the barn): the
check above refuses such a correction.

### D41. Path correction fits every return; the height correction keeps returns together (2026-12-21)
**Decided (Fen: "find the best path, and build without checking in").** Fen's 0.8.9.1 run on Farmhouse's main walk
left one wall doubled about 1 ft, inside the one scan. Scored with the return check on the corrected path alone (16 s
a variant, no rebuild; the scan's own placement borrowed, which moves both passes alike):

| Variant | After path correction, worst return | After height correction |
|---|---|---|
| As 0.8.9.1 (2 rounds, every 4th return held out) | 0.77 ft (the held-out return, uncorrected: 0.30 ft before) | 1.05 ft |
| Every return in the fit | 0.29 ft | 1.00 ft (up to 1.00 ft vertical) |
| Every return, 3 or 4 rounds | 0.29 ft (no new returns found) | 1.00 ft |
| Every return, the airborne ground in the fit | 0.26 ft | 1.07 ft |
| 3 rounds, held out as before | 0.77 ft | 1.05 ft |
| **Every return, and the height correction kept equal at each return (±4 s)** | **0.29 ft** | **0.29 ft** |

Two causes, one each: the held-out return was never corrected (sideways, 0.76 ft), and the height correction,
smoothed along time, moved the two passes over one place by different amounts (up and down, up to 1.0 ft). So
`path_correct --hold-out 0` (the check is the walk measured again on the rebuilt points, not the fit's own numbers),
and `path_height.keep_returns`: least squares close to the smoothed correction, smooth, and equal at both moments of
each return. Cost: the walk's height spread against the airborne ground 1.18 → 1.44 ft after correction (6.4 before);
its own held-out check passes as before. Corrections made by the earlier rules are made again (`made_from` rule).
**Would change it:** a return place where the two passes really are at different heights (a stair, a ramp), which
the check can't tell from drift.

### D40. Path correction wired (a person's choice); height smoothing chosen per scan (2026-12-16)
**Decided (Fen: the Farmhouse doubling "is a fundamental problem that we need to get to the root of"; "do both").**
D39's tier, now in `site.Site._path_fix`: when a scan's returns disagree by more than 1 ft (`DOUBLED_M`), its path
is corrected (`path_correct`, SciPy solver, 2 rounds), the scan rebuilt and checked again; kept only if the
returns' median and largest disagreement both fall and the held-out ties get no worse (within 25 %, or 5 cm).
It runs before the height correction, whose smoothing (`path_height`) is now chosen per scan among 15, 8, 5 and
3 s on held-out 6 s blocks (Farmhouse: 15 s left 2.33 ft of wander, 5 s 1.12 ft). Leave out doubled passes
(`cut_drift`) is decided after both, on the scan as it then is. Each correction records which version of the scan
it was made from (`made_from.json`), and is made again when that changes.
Measured on Farmhouse, the path correction fixed the doubled ground (returns 6.1 → 0.8 ft; main-walk ground cells
with two layers 27 → 11 of about 3,000; scan ground within 1 ft of the airborne 61 → 74 %), but moved the walk
sideways between its few returns, so walls the walk saw twice came out doubled (the main walk's walls 3-4 ft up
5.8 → 8.8 in). So it runs only when asked (`--path-correct`, the panel's tick box), and the kept-if rule is: the
returns agree better and none is left doubled by more than 1 ft (DOUBLED_M), held-out ones included. Next: a
height-only correction from the same returns, so walls aren't moved.

