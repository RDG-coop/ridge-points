# Scan pipeline: proposal (Step 3, draft 2026-12-01, for Fen's review)

Goal: RayStudio / 3DMakerPro (Raven) ROS 1 bags → (1) a coloured, georeferenced point cloud,
(2) Gaussian splats Blender 5.3 imports, (3) a mesh for Blender. Built only from the open bag
format, plain-text/JSON project files and open-source tools. Facts it rests on:
`discovery/courtyard-findings.md`.

## Design rules (from Fen, 2026-12-01)

1. **Runs on a laptop, ideally a MacBook.** Every stage must work on CPU on an ordinary laptop;
   a CUDA GPU (the workstation) only makes it faster. No stage may require NVIDIA.
2. **Slowly but surely.** Each stage writes its result to disk and is skipped when its result is
   already there, so a run can be stopped and resumed, and a laptop can grind overnight. Large
   inputs are streamed (one sweep / one image at a time), not loaded whole.
3. **Releasable as open source.** Permissive licences only (MIT / BSD / Apache). Nothing from
   RayStudio's binaries; no reverse engineering; no sample data unless Fen decides so.
4. **Every stage has a check you can look at** (house rule: a PASS is not success). Each writes a
   small report and a picture.

## Stages

| # | Stage | Tool (licence) | Laptop / Mac | Workstation | Check it writes |
|---|---|---|---|---|---|
| 0 | **Ingest**: bags → upright JPEGs with their timestamps, lidar sweeps (.npz), IMU (.csv), GNSS (.csv) | rosbags (Apache-2.0), Pillow (MIT-CMU), numpy | CPU, minutes | same | counts, rates, gaps (as `discover_bags.py`) |
| 1 | **Masks**: fisheye circle (from calibration) + the operator's arm/body | own code; first a fixed mask per camera drawn once. *Measured 2026-12-02: the fixed mask catches the usual arm position, but in ~1 in 4 sample frames the grip changes and face, body or legs appear elsewhere.* Fine for the coloured cloud (median over views outvotes it); **splats will need per-frame masks**, e.g. a small person-segmentation model that runs on a Mac CPU | CPU | same | masked sample frames |
| 2 | **Lidar trajectory**: de-skew each sweep with its per-point times, register sweeps, close loops | KISS-ICP + KISS-SLAM (MIT) | CPU, arm64 wheels exist | same | trajectory plot; drift vs RayStudio's `trj.txt` |
| 3 | **Georeference**: drop 0-satellite fixes; optional PPK; robust rigid fit (x, y, z, heading) of the trajectory to GNSS; lever arm; output CRS of Fen's choice | own code, pyproj (MIT), RTKLIB demo5 (BSD-2) for PPK | CPU | same | residual table and plot (`gnss_vs_trajectory.py` grown up) |
| 4 | **Coloured point cloud**: accumulate de-skewed sweeps; colour each point from the best camera view at its time, **with an occlusion test** (in view ≠ visible); colour correction | own code, numpy, laspy (BSD) | CPU, tens of minutes, chunked | same | LAS/LAZ + PLY; overlay sheets like `check_extrinsics.py` |
| 5 | **Camera poses for splats**: poses straight from trajectory × calibration (no structure-from-motion needed); optional refinement by COLMAP with poses held near the lidar's | own code → COLMAP text model; COLMAP (BSD-3) optional | CPU (COLMAP via Homebrew on Mac, slower) | COLMAP CUDA optional | reprojection error; sample overlays |
| 6 | **Gaussian splats**, initialised from the coloured lidar cloud (better than sparse SfM points) | **gsplat** (Apache-2.0, CUDA) on the workstation; **Brush** (Apache-2.0, WebGPU, runs on Mac) on a laptop | Brush: hours, on reduced-resolution images | gsplat: tens of minutes | held-out views: rendered vs photo; trimmed 3DGS PLY imports in Blender |
| 7 | **Mesh**: normals + Poisson from the lidar cloud, trimmed by density, vertex colours; texturing later | Open3D (MIT) | CPU | same | mesh renders from fixed viewpoints in Blender |

The order matters: the lidar gives the geometry and the camera poses, so the expensive
photo-only step (structure-from-motion, RayStudio's COLMAP stage) mostly disappears. That is
what makes a laptop feasible. Splat training is the one heavy stage, and it is where the two
machines differ (gsplat vs Brush).

## The GNSS problem specifically

Measured (findings §GNSS): 44% of fixes are junk (0 satellites, ~10 m and ~21 m vertical off);
the rest are DGPS, 1–3 m off; the live RTK never fixed. In order:

1. Drop the junk, and let the lidar trajectory carry the shape. GNSS only places it, using all
   good epochs at once. Expected: decimetre-level placement even from DGPS. To be measured.
2. PPK: re-process the rover's raw observations (`RTK_*.bin`, MSM4, 5 constellations) with RTKLIB
   demo5 against a base file that has Galileo and BeiDou too (MaCORS or NOAA). Measure the fix
   ratio.
3. Then the GNSS can go into the trajectory solution as soft constraints, not just a final fit.
4. Field practice (Fen): a still minute or two under open sky at the start and end; a few
   independently measured check points. Without check points we can't show absolute accuracy.

## Software environment

- **Python 3.12 via `uv`**, the same on the workstation and a Mac. The machine's Python 3.14 is too new
  for some wheels (KISS-ICP ships up to 3.13). `uv` pins the environment in a lock file so the
  laptop gets the same versions.
- Packages are installed with `--exclude-newer` set two weeks back, so no release younger than
  two weeks gets in.
- GPU extras (PyTorch CUDA 13.2, gsplat) are a separate optional group. PyTorch 2.15 + cu132 is
  already proven on this card (ComfyUI).
- Code lives in `scan/` in this repo for now (written in a private repository first), as a package with one command per stage. **Before
  any public release it moves to its own repository**, history kept, so nothing private
  goes public.

## Open source release: what it would take

Feasible. Everything above is permissive and built on public formats. Before publishing:
- **Fen reads the RayStudio and scanner licence terms** on interoperability and on naming the
  product (a project may say "reads RayStudio project folders" without using its logo or implying
  endorsement). Not a legal opinion; if in doubt, ask someone qualified.
- Separate repository (above). `git push` is Fen's: Claude Code is denied it.
- Sample data: a decision for Fen (private houses and people are visible in this scan).
- Licence-check every dependency again at release (licences change).
- Honest scope: the release would cover the four outputs and the georeferencing. RayStudio's GUI,
  panorama stitching and textured meshes would come later or not at all.

## Status (2026-12-02, Courtyard scan, all CPU on the workstation)

| Stage | Result | Time |
|---|---|---|
| 0 ingest | 2,136 upright frames, 10.5M lidar points with per-point times, IMU, GNSS | 23 s |
| 1 masks | fisheye circle + fixed operator polygons; grip changes in ~1/4 of frames escape it | 1 s |
| 2 trajectory | KISS-ICP + gyro prediction; vs RayStudio's trajectory 0.18 m median, 1.6 m max (lidar-only: 2.6 m / 11 m) | 3 min |
| 3 georeference | gravity levelling + 4-DOF fit to 169 good GNSS fixes (1.7 m median residual); last ~40% of the scan has no satellites | <1 s |
| 4 coloured cloud | 7.7M coloured points (87%), `cloud_local.ply` (Blender) and `cloud.las` (EPSG:3586) | 8 min |
| 4a refine | time offset −0.025 s (clear minimum); left camera ~−0.3…−0.9° about x (broad optimum), right ≈ 0; colour spread only −2.4%: calibration is not the main blur | 5–10 min |
| 4 v2 | normals, front-facing and edge-on test, depth-edge test, blown-out pixels refused: 7.05M points (80%); grey-world colour correction tried and switched off (turned whites pink) | 12 min |
| 7 mesh | Poisson depth 11 from 4.9M points, trimmed: 8.5M triangles, **5.2 GB peak** (fits a 16 GB Mac) | 81 s |
| 5 splat dataset | 2,136 pinhole images 1200×1600 (100° crop of the fisheye), masks, COLMAP text model from our poses, 500k seed points | 75 s |
| Blender | `scan/blender/import_scan.py` imports cloud (as points), mesh, splats; tested headless in Blender 5.3 | — |

**2026-12-02 afternoon (fixed-camera renders in `checks/view_*`, `mesh_v2_v3*`):**

| Item | Result |
|---|---|
| clean | 230k outliers (3%) removed; median point-to-plane noise 9.9 → 7.3 mm |
| planes | plain RANSAC chose level "slices" through all walls; vote-based vertical-plane search found 29 wall patches; points within 4 cm snapped flat. Ground not snapped (several planes would leave steps) but smoothed over ~0.4 m: noise 16 → 3 mm |
| mesh | wall vertices were 2.7 cm RMS off their planes before snapping. **Quadric simplification threw vertices to ~1e34 m** (a giant spike) and left long thin triangles that smeared vertex colours: simplification is now off for the vertex-coloured mesh; a final check removes any triangle whose centre or edge midpoints are >15 cm from a real point |
| splats | Brush 30k steps: 2.67M splats, 631 MB, ~35 min on the 5090 (Brush did not exit by itself after exporting; the stage now closes it). 28k splats >1 m (up to 3.6 km: sky blobs) gave a fog; `trim_splats` removes them (77k removed in all). Splat positions are Z-up in our frame despite Brush's "Vertical axis: y" comment |
| texture | Open3D's UVAtlas rejected or crashed (segfault) on this mesh even after manifold cleaning: switching to xatlas (MIT), install pending |
| operator masks from lidar | **does not work**: near-range lidar points (0.25–1.6 m) land on leaves and porch posts, not on the operator, who is outside the 16-beam lidar's view. Per-frame masks need an image model (MediaPipe, Apache-2.0, or torchvision, BSD) |
| runner | `python -m scan.pipeline.run --raw … --work …` runs all stages, resumable |
| mesh v3c (no simplification) | no spike, no shards; walls measurably flatter, but visually close to v2: with one colour per vertex the mesh is at its realism ceiling. Photo textures are the next real step |
| cables | 10 overhead cable runs (4,261 points) found (line-like, >3 m up, long, alone) and left out of the mesh; the cloud keeps them. **The white sheet by the left building remains**: ray-cast puts it at ~4.5 m beside the building, a thin flat white layer (cable end, roof edge and sky-coloured points mixed), linearity 0.4–0.6; looser cable settings catch none of it. Known issue |

**Seen in the v2 renders** (`checks/blender_mesh_*.png`): alley, car, trees, building with red
base and windows recognisable at street level. Still wrong: treetops and some roofs white (sky
bleeding on vegetation/roof edges against the sky); a white sheet bridging the overhead wires
on one building; one building blurred.

**Stage 4 (v1): what was not right** (from `check_render_*` sheets and the top view):
1. Colour bleeding at depth edges: wires, roof and tree edges, and roofs seen only from below,
   take sky colour (white streaks, white roofs). Fix: tighter occlusion test, reject colours
   from views that see a point at a grazing angle or near a depth edge, and leave points
   uncoloured rather than wrong.
2. Near surfaces render blurred against the photo. The geometry itself is crisp (walls single
   in the top view, so the passes line up), so the suspects are the pose time convention
   (assumed mid-sweep) and the factory lidar–camera calibration. Fix: measure. Scan a time
   offset and small calibration changes for photo-consistency.
3. No ground immediately around the scanner (outside the lidar's view). Splats will fill it.
4. Colours are washed out and cyan, as the photos are. Colour correction not yet done.

## Second front end: existing point clouds (2026-12-02)

`ingest_pointcloud.py` reads a tripod-lidar merge or export (.txt, .e57, .ply, .las), crops,
thins, orients normals without scanner positions (consistent tangent plane), uses intensity as
grey, and hands over to clean -> planes -> mesh. First test: Machu Picchu 2005 merge
(`MP2005_GR.txt`, 79M points), urban core crop x -70..10, y 130..230 m at 5 cm:

| Stage | Result |
|---|---|
| ingest | 1.92M points, 2 min (reading the 2.9 GB text file in chunks) |
| clean | 50k outliers; noise 9.8 -> 2.6 mm |
| planes | 82 wall patches; 18% of points snapped |
| mesh | 5.6M triangles, 5.5 GB peak. Render: terraces, stairs, house compounds with gables, crisp walls, no floating parts |

The E57 scans' own transforms are missing from the download (one of 13 matrix files), so the
registered merge is the input. Whole-site meshing (567 x 1,181 m) needs tiling.

## End-to-end reproducibility (2026-12-02)

`python -m scan.pipeline.run --raw ~/data/courtyard/raw --work …/e2e` from the raw bags:
ingest 0.4 min, trajectory 2.9, refine 12.4, cloud 14.1, clean 0.6, planes 1.4, mesh 1.6,
splat dataset 1.2 (about 35 min to the mesh, with other jobs sharing the CPU). Every stage's
numbers matched the step-by-step run exactly, except the mesh (about 20 triangles in 6 million:
Poisson's multithreading). The texture stage was stopped (it was still the old xatlas layout).

## Splats: improvements and an A/B test (2026-12-02)

- Sky: the overcast sky clips to a neutral 236-237, not 255. The old '> 245' test missed it
  (also the cause of white treetops in the cloud). `sky.py`: darkest channel >= 228 and
  saturation <= 4; used in colouring, texturing and splat masks.
- Views: each fisheye frame can give several pinhole views (`--views center,down`); 'down'
  adds the ground next to the scanner, which the lidar never sees.
- Person masks (`person_masks.py`): DeepLabV3 ResNet-50 + MobileNet (torchvision, BSD), union,
  grown 12 px. Good on 3 of 4 test frames; both miss a body at the extreme fisheye edge.
- Quality: Brush saves held-out renders; PSNR over unmasked pixels, also per view kind.
- A/B: A = centre view, fixed masks, no sky mask (as the first run); B = centre + down, person
  masks, sky masked. Held-out frames differ between A and B (every 30th image), so compare
  the centre-view medians and treat small differences as noise.
- OpenSplat (AGPL-3.0) has no prebuilt releases; building it needs the CUDA toolkit in WSL,
  LibTorch and OpenCV (~6-8 GB). Deferred until Brush has been measured; gsplat (Apache-2.0)
  is the better second trainer if one is needed.

## Photo texture, first full run (2026-12-02)

`texture.py` with the box layout and our own projector: 1M triangles, 8192 px texture,
1,068 photos, 16.5 min, 5.5 GB peak; 78.5% of texels coloured from photos (the rest from the
cloud); 2.7 cm per texel. Renders against the vertex-coloured mesh (`checks/vertex_vs_texture_*`):
real siding colour and clapboard lines, window frames, asphalt stains, greener trees, grey
roofs. Still wrong: small dark specks; smears where no photo saw the surface (porch soffit);
faceted hedge; **only ~14% of the texture is used** (hundreds of thousands of small foliage
charts with borders), so tighter packing would give a much finer texel size at the same file
size.

## GNSS post-processing: tested, not trusted (2026-12-02)

RTKLIB 2.4.3 (Ubuntu package). Rover `RTK_*.bin` and the recorded base stream `diff_data.rtcm`
(MaCORS station 21, ~10 km, GPS + GLONASS only) converted to RINEX and processed kinematic,
forward + backward. Against the lidar path: 'fixed' epochs 3.6 m off at the median (false
fixes), float 2.1 m; overall 1.79 m vs DGPS 1.69 m. `ppk.py` scores every source against the
lidar path and **only accepts a solution that beats the current placement**; here it keeps DGPS.

Satellites with real code + phase per epoch: GPS 3, GLONASS 2-3, Galileo 3, BeiDou 2 (~10),
signal 28-31 dB-Hz (open sky: 40-50). Measurements continue in the 'no satellites' second half
(that was the receiver's own solution giving up). So a multi-constellation base (NOAA CORS, or a
state network's MSM stream set once in the scanner app) would double the usable satellites,
but with signals this weak, centimetre fixes are unlikely here. Options for multi-state
automation: (1) recorded stream, MSM mountpoint per state; (2) NOAA CORS auto-download
(no login); (3) align to USGS 3DEP airborne lidar, which needs no GNSS at all (experiment).

## Placement from USGS 3DEP airborne lidar (2026-12-03)

`fetch_3dep` (network, run by Fen) found MA_Western_B24 (2024; NAD83(2011) UTM 18N, NAVD88
GEOID18; one 254 MB tile; rockyweb answered 429 three times, the S3 mirror path 404).
`align_3dep` fits our cleaned cloud to it.

First version, 3D point-to-plane ICP over ground and buildings: moved 2.2 m, left ground 0.9 m
apart, a third of the scan near any 3DEP surface. Rejected. Two reasons, found by looking:
(a) airborne lidar sees roofs and the scanner sees walls, so walls were matched to roofs, which
constrains height but hardly position; (b) the true offset (5 m) was beyond its 3 m search.

Second version, split: east/north/heading from our wall points vs 3DEP building outlines
(exhaustive search, +-10 m, +-3 deg); height from our up-facing points vs 3DEP ground below.
Result on Courtyard, **accepted by all four checks**:

- shift from the GNSS placement: **east +3.95 m, north -3.10 m (5.0 m), up +4.92 m**,
  heading -0.2 deg;
- wall points within 30 cm of an outline: 4.4 % at the GNSS placement, 48 % after (the rest
  are trees, fences and walls 3DEP has no roof for); mean distance 1.34 -> 0.62 m;
- next separate candidate position 52 % worse (not ambiguous);
- height: 290k ground comparisons, interquartile range -5.08 to -4.78 m (tight).
- `overlay.png`: walls match outlines on both sides of the street, so the eave overhang bias
  cancels.

Independent of the fit: the scanner's own GGA altitude is, median, 7 m *below* the USGS ground
under it (p10 -44 m). Its heights are wrong by metres, and its horizontal positions by about
5 m with a consistent direction, which is what a wrong base position or datum would do (the
DGPS base, station 21, is ~10 km NE). This matches Fen's "sometimes 10 ft off".

**Checked over aerial photos (Fen, QGIS, Esri World Imagery, 2026-12-03):** at the GNSS
placement the scanned walls cut across roofs and sit in yards; at the 3DEP placement they run
along the building edges. Fen: "The 3DEP seems very close."

### Decision (Fen, 2026-12-03): 3DEP placement is the default where 3DEP exists

- **What:** the scan is placed by the 3DEP fit whenever USGS tiles are in `3dep/` and the fit
  passes its four checks; otherwise the GNSS placement stands. The GNSS (DGPS/PPK) placement
  is still computed: it is the starting point the fit searches from (+-10 m, +-3 deg).
- **Why:** on Courtyard the GNSS placement was 5.0 m off horizontally and 4.9 m low; the 3DEP
  fit agreed with independent aerial photos. It needs no base station, subscription or field
  work, so it works the same in every state with 3DEP coverage, which answers the multi-state
  automation question. The antenna lever arm stops mattering for 3DEP-placed scans.
- **How:** stage `align3dep` (after `clean`) and stage `export` (`export_geo.py`), which writes
  the georeferenced deliverables `export/cloud.laz` and `export/cloud_clean.laz` and
  `export/placement.json`. Mesh, texture and splats stay in local metres; the correction is a
  rigid transform applied in UTM (`common.placement`, `local_to_utm`), so changing the placement
  re-runs only `export`. `cloud/cloud.las` remains the GNSS placement (an intermediate).
  `fetch_3dep` is the one network step and is run by hand.
- **What would change it:** a scan where the accepted 3DEP fit disagrees with aerial photos or
  surveyed check points; areas with old or sparse 3DEP (the report names the collection); a
  one-sided street where the eave overhang bias does not cancel (it would show as a consistent
  offset toward the street); scans with few walls (fields, forest), where the fit should fail
  its checks and fall back to GNSS, and that fallback should be tested once.

## Splat A/B result (2026-12-02)

Brush 30k steps each on the 5090: A 36 min (614 MB), B 33 min (588 MB). PSNR on held-out
centre views, scored with the same (B's person + sky) masks: A 18.82 dB, B 19.24 dB; on the
36 held-out frames both share, B - A = +0.47 dB median. **But the renders show B's sky full of
dark/green streaks**: masking the sky left it undefined, and PSNR (which skips masked pixels)
could not see it. A's sky is clean. Decision: keep person masks and down views, do not mask
the sky for splats (C); mask it only for colouring and texturing. Lesson: a metric that
ignores the masked area cannot judge what happens in it; look at the renders.

**Run C (2026-12-02/03)**: B's settings without the sky mask, 34.6 min, 604 MB (586 MB
trimmed, 2.48 M splats). Its own headline (20.08 dB) is not comparable with B's (20.30): B's
excludes the sky, C's includes it. Rescored on identical pixels (C's masks, 143 held-out frames
both share; sky = `is_sky` on the photo):

| pixels | B | C | C better in |
|---|---|---|---|
| sky | 11.4 dB | 20.8 dB | 126 / 131 |
| everything but sky | 20.3 dB | 19.6 dB | 26 / 143 |
| all | 17.0 dB | 20.1 dB | 99 / 143 |

C pays about 0.65 dB on buildings and ground for a clean sky; the renders
(`checks/splat_BC_sky.jpg`: photo | B | C) show B's sky as a grey/pink smear and C's as plain
sky, buildings comparable. **C is the default** (config presets). The Blender importer now loads
the newest trimmed splat from `splats/` or `splats_*/`, one file only.

## Point quality and the deliverables (2026-12-03)

Fen's review in Blender: buildings in the mesh good; thin and curved objects (posts, cars,
bushes) crumpled, tree canopies and roof scraps floating; points hazy; RayStudio's own cloud
looks much cleaner (its "Filter Type: Medium").

Measured on the raw cloud (`wall_passes` check, 28 walls found by the planes stage):
- **Separate passes agree**: 21 walls seen in 2-4 passes put the wall in the same place to
  2.4 cm (median), worst 8.4 cm. The trajectory is not what makes the cloud fuzzy.
- **Within one pass** half of a wall's points spread over 9.1 cm (median); plainest wall
  4.5-5 cm. That is sensor range noise and edge spray, plus real relief (siding, windows).
- The clean stage removes this on flat surfaces only (local planes; under 1 cm after), which
  is why walls and ground mesh well and curved objects (cars, foliage) do not.
- Blender showed the raw cloud until now, so the visual comparison with RayStudio was
  unfiltered vs filtered. The importer now shows the cleaned cloud.

Mesh: floating pieces dropped after all trimming (lowest point > 1.5 m above the ground under
or beside it), plus slivers; 121 pieces, 576 m2 on Courtyard, mostly two tree canopies and
vines; a distant garage and a fence (they reach the ground) kept. Previous mesh in `mesh_v3/`.
The photo texture has not been rebuilt on the new mesh yet.

**Decision (Fen, 2026-12-03): mesh and points are refined separately; a hybrid is a separate
option.** (1) Full mesh: everything meshed, refined. (2) Point cloud: refined on its own.
(3) Hybrid, later: hard surfaces as mesh, vegetation/cars/posts as points or splat, chosen by
shape (planar / linear / scattered), photo labels (cars) and colour, tested against a hand-
labelled sample before it is offered; a misclassification affects only this output.

Next: a curved-surface de-noise (moving least squares) for the points, measured against
RayStudio's exported cloud with the same wall-thickness and car-surface measures.

## COLMAP camera refinement, first run (2026-12-03)

`refine_cameras.py` (COLMAP 3.12.6, Ubuntu package, CPU build), workspace `colmap/`, starting
from our lidar camera positions (D27). Started by Fen with `nohup` from another project's folder.

| Step | Result | Time |
|---|---|---|
| features | 2,136 forward views (the down views are not matched) | about 3 min |
| matching | overlap 20 neighbours | 62.6 min (`DONE_ba100.json`: 3,759 s) |
| triangulation | 349,957 points from the known positions | 63 s |
| bundle adjustment, 100 iterations | stopped at the cap, not converged | 33 s |
| bundle adjustment, re-run (`--redo-adjust`, cap 300) | **1.00 → 0.374 px, converged in 116 iterations** | 33 s |

- Cameras moved **5.4 cm** (p90 11.6 cm) and turned **0.49°** (p90 0.96°) from the lidar
  positions; the similarity back to lidar scale is 1.0002, so scale is kept.
- New dataset **`splat_D/`**: `splat_C`'s images (hard-linked) with the refined
  `sparse/0/images.txt`, written at 23:00:10, after the converged adjustment (22:59:48). Each
  down view takes its forward view's correction. 4,272 views in all.
- The move and turn medians are the same after 100 and after 116 iterations to the precision
  recorded (0.1 cm, 0.001°): the last iterations changed little in camera positions.
- `bundle_adjuster` does not update the per-point error in `points3D.txt` (it read 1.664 px
  before and "after"): the cost in COLMAP's own log is the figure to use, which the stage now
  reports.
- Not yet shown: whether the refined positions make sharper splats. That is run D, compared
  with run C on the same held-out frames.

## Out-of-date stages found; texture rebuilt; 3DEP refit (2026-12-03/04)

The runner's new out-of-date check (DECISIONS D28) found two stages built on old inputs:

**Texture** (built 12-02 on the old mesh). Rebuilt on the current mesh: 47.0 min (projection
46.1), 7.2 GB peak, 1M triangles, 1.66 cm per texel, **81.1 %** of texels seen by photos (80.8 %
before). It now projects 2,136 views, not 1,068: the splat dataset it reads was rebuilt with the
preset's centre + down views (the old one had centre views only). Twice the photos, almost the
same coverage, nearly twice the time. Rendered from three photo cameras in Blender beside the
photos (`checks/texture_20261204_photo_vs_render_*.jpg`):
- registration is good: walls, posts, porch and car sit where the photos have them;
- ground, lower walls, red base and windows are right, softer than the photos;
- **the mesh limits it, not the texture**: blotchy upper wall and gable, ragged roof edges,
  foliage close up as crumpled shards, the car's windscreen crumpled, one thin green sliver
  floating in the sky (a tree remnant the floating-piece filter kept). Matches Fen's Blender
  review and the planned hybrid (D19).

**3DEP fit** (12-03 16:24, on the cleaned cloud from before the PCL upgrade at 20:21). Redone on
the current cloud in `check-align3dep-20261204/` (72 s, 2.8 GB): accepted by all checks and better
on each wall measure: walls within 30 cm of an outline 48 → 56 %, mean 0.62 → 0.52 m, next
candidate 1.52 → 1.87× worse. Ground comparisons 290k → 418k; their spread widened slightly
(IQR 0.30 → 0.41 m). Shift from GNSS east 4.00, north −3.05, up 5.00 m, heading −0.05° (was
3.95 / −3.10 / 4.92 / −0.2°). Against the current placement it moves the scan **0.09 m
horizontally** (median, max 0.19) and **0.08 m up**: below what the aerial-photo check can see.
**Adopted (Fen, 2026-12-04):** the runner redid `align3dep` (1.2 min) and `export` (0.1 min) as
out-of-date stages; the new `align3dep/transform.json` is byte-identical to the trial's, and
`export/` (cloud.laz, cloud_clean.laz, placement.json) now uses it. The trial folder was then
deleted.

## Splat run D: COLMAP-refined cameras (2026-12-04)

Brush 30k steps on `splat_D` (run by Fen, 40 min, 708 MB). Rescored with run C on identical
frames, photos and masks (143 held-out, every 30th):

| pixels | C | D | D better in |
|---|---|---|---|
| all | 20.08 dB | **21.54 dB** | 130 / 143 |
| everything but sky | 19.61 | 21.08 | 131 / 143 |
| sky | 20.19 | 21.86 | 100 / 136 |
| centre views, non-sky | 18.70 | 20.00 | n = 71 |
| down views, non-sky | 20.33 | 22.31 | n = 72 |

Renders (`checks/splat_CD_heldout_20261204.jpg`): D shows window frames and glazing bars,
siding lines, a porch railing and parked cars that C blurs; ground right in front of the camera
streaky in both. Run R (RayStudio's cameras, 23.1 dB) uses other held-out names, so it cannot be
lined up frame by frame; D closes roughly half of that gap. Next per the plan: `refine_cameras` into
the runner between `splat_dataset` and `splats`; trim D.

## Point filtering measured against RayStudio's export (2026-12-04)

Fen: our points have much more errant noise than RayStudio's; use its export as the goal.
`compare_reference` aligns RayStudio's cloud (heading search + ICP, refined per 15 m tile; the two
scanner paths differ) and counts **artifacts** (our points >20 cm from any RayStudio point) and
**missing** surfaces (RayStudio points >20 cm from ours). Trials, each in its own `derived/` folder
with a NOTE.md:

| trial | points | artifacts | missing | walls (flattest/all) | isolated |
|---|---|---|---|---|---|
| current cleaning (baseline) | 6.72 M | 2.88 % | 1.71 % | 0.80 / 1.32 cm | 0.63 % |
| + see-through filter | 6.40 M | **1.79 %** | 1.76 % | 0.82 / 1.37 | 0.58 % |
| 6 cm smoothing instead of 12 | 5.80 M | 2.12 % | 3.24 % | 1.70 / 2.38 | 0.21 % |
| dense (1 cm, uncoloured kept) | 9.24 M | 4.18 % | 0.92 % | 0.70 / 1.20 | 0.78 % |
| dense + see-through | 8.86 M | 3.29 % | **0.96 %** | **0.70** / 1.23 | 0.66 % |
| hybrid (uncoloured beyond 10 m) + see-through | 7.54 M | 2.21 % | 1.24 % | 0.73 / 1.25 | 0.85 % |
| RayStudio | 9.78 M | – | – | 0.46 / 0.87 | 0.08 % |

- **Where the artifacts are:** sparse (median 41 neighbours within 15 cm vs 154), rarely on the
  ground, not sky-coloured. Porch plan view at post height: RayStudio has empty air between posts
  and wall; ours has a dusting of points there, and 12 cm smoothing smears the posts.
- **See-through filter** (prototype, session scratchpad): for each point, every 2nd sweep; does a
  beam pass within 2 cm (+0.2 % of range), and did it stop there or carry on past? Dropped if >80 %
  of such beams saw through and >=2 did. Removes ~41 % of artifacts, ~12 % of the 5-20 cm fuzz,
  1.7 % of points within 5 cm of RayStudio's surface. 15-26 min. The best single filter.
- **Mixed-pixel edge filter** (a point between a near and a far run on the same beam): only 0.3 %
  of raw points qualify; not the source of the artifacts. Dropped.
- **Hit counts** (sweeps that hit a point) as an extra rule: costs 3-10x more real surface than
  artifacts. Not used.
- **Dense clouds:** RayStudio keeps ~all raw points; we drop 22 % (no photo saw them) and thin to
  2 cm. Keeping them halves missing surfaces and flattens walls, but near-scanner uncoloured points
  are often spray (the dense trial's extra artifacts sit 2-5 m from the path).
- **Mesh from the hybrid cloud** (`mesh-hybrid-20261204/`), rendered from photo cameras beside the
  current mesh: almost the same. **Cleaner points barely change the mesh**; its weaknesses
  (crumpled cars and foliage, blotchy gable, floating sliver) come mostly from how it is built.
- None of the trials reaches RayStudio. Not adopted yet; Fen to choose.

## RayStudio's points as splat seeds: no effect (run E, 2026-12-04)

Fen's stopgap idea: train on RayStudio's filtered points instead of ours. Dataset `splat_E` = run
D's cameras, images and masks + 500k seeds from RayStudio's cloud (one rigid alignment); run E,
same settings as D (a scratch folder, `rs-points-trial-20261204`). On the same 143 held-out
photos: D 21.54, E 21.44 dB, median difference 0.0, E better in 71/143 (non-sky 68/143, sky
65/136). Renders indistinguishable. **Seeds only start the training; Brush moves, adds and
prunes splats over 30k steps.** Cleaner points matter for the cloud and the mesh (the mesh from
RayStudio's points, `mesh-rspoints-20261204/`, has straighter porch columns and a fuller gable),
not for splats. Both D and E stopped at exactly 3,000,000 splats (708 MB): Brush's cap.

## Scoring any splat with one renderer; RayStudio's splat; a bad start of the path (2026-12-04/05)

New: `splat_render.py` (draws a 3DGS .ply from a COLMAP pinhole camera on the processor, numpy;
standard EWA projection, SH up to degree 3, depth-sorted 16 px tiles; ~50 s per 1200x1600 view
for 3 M splats) and `compare_splats.py` (scores splats, or folders of renders, on the same
held-out photos and masks; three scores: exact colours; colours matched per photo (gain+offset
per channel); and also each render turned by the best small camera rotation, to forgive camera-
angle disagreement). **Check: on run D it reproduces Brush's own renders to 42 dB.** Tests in
`scan/tests/test_splat_render.py`. Results in `derived/checks/compare-splats-rs-20261204/`.

RayStudio's splat (`reference/gaussiansplat second.ply`) is stored in RayStudio's cloud frame
minus the LAS file's offset (fitted heading equals the cloud's to 0.03°; implied origin equals the
LAS offset to 1-4 cm); saved as `reference/rs_splat_to_local_20261204.npy`. Contents vs ours:
3.54 M splats vs 3.00 M (our cap), median longest axis 2.4 cm vs 7.2 cm, median opacity 0.18 vs
0.07 (63 % of ours nearly transparent vs 31 %): ours are big faint blobs.

Scores on the 116 held-out photos after the first minute (colours matched, views aligned):

| splat | dB | better than D in |
|---|---|---|
| D (our cameras, our seeds) | 23.08 | – |
| E (our cameras, RayStudio's seeds) | 23.20 | 65/116 |
| RayStudio's, seen through our cameras | 20.06 | 4/116 |

**Not a fair verdict on RayStudio's splat.** D and E were trained on exactly these camera poses;
RayStudio's was trained on its own, which differ from ours by ~1° and ~15 cm (the alignment turn
fixes the angle, not the position, so near objects stay offset). From its *own* cameras on its
*own* (training) photos it scores only ~17 dB (5 photos): sharp buildings and distant detail, but
blurry close to the scanner (bushes, ground). By eye (`side_by_side.jpg`) RayStudio's is clearly
sharper in the distance (houses, cars, trees down the street, where ours smears) and no better up
close. The earlier 23.1 dB (run R) was Brush on RayStudio's *cameras*: its advantage is camera
poses, not its trainer.

**Found on the way: our path is wrong for the first ~30 s of the scan.** Our camera poses against
RayStudio's (same photos, 2,136): 0-5 s median 24° and 1.5 m off; 5-15 s 40°; 15-30 s 5.7°;
30-60 s 2.0° and 0.24 m; after 60 s 0.96° and 0.14 m. 358 photos are more than 3° off. In the first
photo our own cleaned cloud does not line up with the photo through our camera, while RayStudio's
splat through RayStudio's camera does. COLMAP refinement did not fix it (it moved these cameras
<1°; with poses that wrong their features never triangulate). Run D's held-out score rises from
21.54 to 22.66 dB when the first minute is left out. Likely effects: smeared points where the scan
starts, and blurrier splats there. **Next: find out why the trajectory goes wrong at the start**
(start-up of the lidar odometry and gyro, operator standing still or turning) and fix it.

## Trajectory start fixed: the gyro leads the rotation (2026-12-06)

**Cause.** For the first ~25 s Fen stood in one spot and turned (RayStudio's path: <0.4 m moved,
turns of 20-68°). KISS-ICP loses rotation in such turns with this 16-ring, upward-looking lidar
and a still sparse map: turn angles 9-15 s, gyro / RayStudio / ours = 33.4 / 33.5 / 28.4°;
17-23 s 80.6 / 80.7 / 77.9°. It also invented 0.5-1.6 m of movement and a 1 m jump up. The gyro
itself matches RayStudio to ~0.1° per turn. Not fixed by KISS-ICP settings (fixed thresholds
0.3/0.5 m, voxel 0.25, a tighter starting threshold, running backwards in time: all 17-55° off).

**Fix** (`trajectory.py`, `register_gyro_led`, `--icp-rotation-share`, default 0.3): the
gyro-predicted rotation leads; each sweep keeps only 30 % of ICP's rotation correction (a
complementary filter that cancels gyro drift); translation is ICP's. Whole scan vs RayStudio's
path (a scratch folder, `trajectory-start-20261206`):

| ICP rotation share | start (0-25 s vs 55 s) | 10 s windows, median (p90) | rigid fit median / p90 / max |
|---|---|---|---|
| 1.0 (plain, before) | 25.1° 1.46 m | 1.55° (5.57°) 0.17 m | 0.18 / 0.51 / 1.56 m |
| 0.6 | 2.2° 0.17 m | 1.17° (2.61°) | 0.11 / 0.19 / 0.67 m |
| 0.45 | 2.7° 0.26 m | 1.08° (2.37°) | 0.11 / 0.19 / 0.41 m |
| **0.3** | **1.6° 0.11 m** | **1.02° (2.17°)** 0.13 m | **0.12 / 0.23 / 0.47 m** |
| 0.2 | 1.7° 0.15 m | 1.05° (2.30°) | 0.15 / 0.29 / 0.52 m |
| 0.1 | 2.6° 0.23 m | 1.26° (2.36°) | 0.46 / 0.68 / 1.02 m |
| 0 (gyro only) | 11.8° 1.08 m | 2.98° (3.58°) | 2.07 / 4.41 / 5.24 m |

A broad optimum (0.2-0.6), so not tuned to a knife edge; voxel 0.25 adds little. Stage rerun:
path length 370.7 → 342.8 m (the invented movement gone), start-end gap 35.95 m vs RayStudio's
35.91 (was 37.11). Old path kept in `derived/trajectory-kiss-plain-20261202/`. Synthetic test:
`scan/tests/test_trajectory.py` (turning on the spot in a box room). Every later stage is now
out of date (`run --status`); rebuild pending Fen's go-ahead.

## Courtyard rebuilt on the gyro-led path (2026-12-06)

`run` redid georeference → textured in 74 min (log `derived/rebuild_20261206.log`); all stages
done, splats not yet (Fen, Brush). Results against the 12-04 build:

| | 12-04 (plain KISS path) | 12-06 (gyro leads) |
|---|---|---|
| path vs RayStudio's, first 30 s, median / max | 1.29 / 1.56 m | 0.12 / 0.47 m |
| path vs RayStudio's, 30-60 s | 0.31 / 1.26 m | 0.07 / 0.21 m |
| path vs RayStudio's, after 60 s (per minute) | 0.12-0.19 m | 0.09-0.14 m |
| refine: time offset; coloured share | (see above) | -0.0125 s; 85.3 % |
| 3DEP fit: walls within 30 cm of outlines; mean | 56 %; 0.52 m | 56.4 %; 0.50 m |
| cloud points after cleaning | 6.72 M | 7.15 M |
| residue (ours, nothing of RayStudio's within) 5 / 10 / 20 cm | 20.7 / 8.1 / 2.9 % | 15.5 / 5.2 / 2.0 % |
| missing (RayStudio's, nothing of ours within) 5 / 10 / 20 cm | 15.5 / 4.7 / 1.7 % | 14.0 / 4.9 / 2.7 % |
| isolated points; wall thickness flattest half | 0.63 %; 0.80 cm | 0.51 %; 0.82 cm |

(`checks/compare-clean-gyro-20261206/`, fresh alignment `reference/rs_to_local_20261206.npy`.)
Less of our cloud disagrees with RayStudio at every distance; the 15 m tile round the start agrees
to 2.4 cm median (no per-tile figure was kept for 12-04, so that is not a before/after). "Missing at 20 cm" rose 1.7 → 2.7 %: those reference points lie 30-60 m south
of the path (it never goes below y = -12 m; tiles at y -30 to -60 m are 14-56 cm apart), distant
surfaces seen only at range, where 0.2° of heading is 15 cm. Not the start; the tile refinement
skips four such tiles. Per-tile alignment moves: median 8.4 → 7.7 cm, max 32 → 31 cm, so the
path's remaining shape difference from RayStudio's is about the same away from the start.
The 3DEP shift from GNSS changed (up 4.92 → 6.19 m) because the GNSS placement itself moved with
the new path shape; the 3DEP fit, which is what is used, agrees as before (ground IQR -6.35 to
-6.10 m).

**A trap found on the way:** reusing the 12-04 alignment, `compare_reference` reported residue
15 % at 20 cm and still passed its 3 cm check, because the per-tile refinement (moves up to 49 cm)
hid that the alignment no longer fitted the new frame. The tool now checks the single rigid
alignment before the tiles (stale 7.2 cm, fresh 3.1 cm; refused above 5 cm) and reports it as
`median_distance_before_tiles_cm`. After any trajectory change, pass a new `--align` name.

## Garden, the first scan the pipeline was not tuned on: the path (2026-12-06)

Fen's second scan (`~/data/garden`, 6.5 min, 578 m walk, open suburban lawns with houses 20-50 m
away; 1,300 lidar points per sweep at the start against Courtyard's 3,200). GNSS clean: 387
fixes, none with 0 satellites, DGPS, 12 satellites. Default settings (gyro leads, D29).

**Against RayStudio's path (`shading/trj.txt`): median 1.51 m, max 18.0 m**, the error in the
first 20 s (16 m). But **RayStudio's path is the wrong one there**. Net movement over the first
20 s: GPS 17.5 m, ours 15.4 m, RayStudio 4.4 m; from 20 s on all three agree (e.g. 20-40 s: 15.2 /
15.4 / 16.4 m). Against GPS (2D fit): ours median 1.69 m, max 5.8 m; RayStudio's median 2.37 m,
max 18.4 m (`recalculate_trj.txt` is the same path). The photos agree (gravel drive, then
well out on the lawn). Plain KISS (share 1.0) gives the same start as ours, so this is not D29.
Tried on the first 60 s against RayStudio before the GPS check: map voxel 0.15-0.5 m, max range
60-100 m, min range 1-2 m, damping the constant-speed guess (x0.5, x0): all within 0.7 m of each
other; ICP itself finds the movement.

After 30 s, ours vs RayStudio: **median 1.03 m, max 2.59 m** (Courtyard: 0.12 m), so the two
paths still differ by about a metre, vertical swings ±1.4 m and horizontal 0.5-1.2 m per 40 s
window. Who is right is not settled: GPS horizontal noise is about 2 m (both fit it equally,
1.8 m median), GPS heights are unusable. Straight-line distance 30 s → end: GPS 112.1 m,
RayStudio 110.9 m, ours 108.6 m: ours may be ~3 % short in the open (ICP under-measuring motion
where only flat ground constrains it), within the GPS's ±3 m on two points. **3DEP ground and
building outlines should arbitrate** (heights especially), once `fetch_3dep` has run.

Bug found and fixed on the way: `georeference` crashed when a scan has no 0-satellite fixes
(statistics of an empty list); now reports `null`.

**Our Garden path is 2.0 % small.** A similarity fit (rotation, shift and scale) of RayStudio's
path onto ours after 30 s gives scale 0.9801 (Courtyard: 1.0000); residual with scale still 0.84 m
median, 2.34 m max (Courtyard 0.12 / 0.38 m). The GPS agrees with RayStudio on distance (above).
Likely cause: on open lawn ICP sees mostly flat ground, which does not constrain movement along
it, and under-measures each sweep's translation a little; the error adds up. Local shape stays
sharp (walls below), so the cloud is consistent but shrunk. Not tested yet: whether it is the
open part of the walk only (would show as scale varying along the path).

**Points vs RayStudio (`checks/compare-clean-rs-20261206/`, `--diagnose`):** RayStudio's cloud
(`recalculate_result.pcd`, its first pass, placed by fitting its path to ours,
`reference/rs_cloud_placed_by_path.las`) does not align with ours: one rigid ICP 13.7 cm median,
after 15 m tiles still 11.3 cm (tiles moved 39-50 cm; Courtyard 2.2 cm), residue at 20 cm 35 %,
missing 42 %. Consistent with the 2 % scale difference (1 m at 50 m). Wall thickness, each cloud on
its own (`cloud_quality`): ours 0.80 / 1.43 cm (flattest half / all; Courtyard 0.82 / 1.47),
RayStudio's 1.61 / 2.21 cm with 3.4 % isolated points (its Courtyard export: 0.46 / 0.89, 0.1 %),
so this RayStudio file is an unfiltered first pass, not a fair quality goal for our filtering.
Tool changes: `compare_reference --max-rigid-cm` (loosen the rigid check knowingly) and
`--diagnose` (draw even when the checks fail; never saves a failed alignment).

**Next:** 3DEP (downloading) to arbitrate scale and heights: building outlines 100+ m apart will
show 2 % directly. Then the fix, if ours is the short one: a constraint on translation where the
lidar cannot give one (GNSS is good on this scan: a pose graph with GNSS, or scale from GNSS
distance per segment).

**Settled by post-processed GNSS (2026-12-06):** the ppk stage accepted RTKLIB on the recorded
correction stream (`diff_data.rtcm`): 347 epochs, 26 fixed, 321 float, 1.25 m against our path
(DGPS 1.71). Similarity fit of each path to the 317 fixed+float epochs after 30 s: **ours needs
x1.0237, RayStudio's x0.9969**. DGPS says x1.0134 / x0.9861 (noisier). So our Garden path is
~2.4 % short and RayStudio's scale is right. Also: every GGA fix in both scans is quality 2
(DGPS); the scanner never reached an RTK fix (Fen to check the app's RTK status next time).
3DEP: `align3dep` rejected its fit (walls only 10 % closer, 0.895 → 0.809 m; runner-up ratio
1.26 < 1.30), so the GNSS placement stands. Fitting with scale allowed, Garden prefers x1.02-1.03,
but the same test on Courtyard (scale known right) prefers x0.97-0.98: the outline fit is biased
(roof eaves), so it cannot settle scale. The 30 % "walls much closer" check is too strict when
GNSS is already good (it was designed for Courtyard's 5 m GNSS error); to revisit.

**Garden camera refinement (2026-12-07):** COLMAP, 2,527 forward views, matching 101 min;
reprojection 1.03 → 0.34 px; cameras moved 14.7 cm median (p90 28.3), turned 0.78° (Courtyard:
5.4 cm, 0.49°); similarity back to lidar scale 1.0004. Dataset `splat_D`; Brush run pending (Fen).

## A second splat trainer (gsplat), surface splats, lidar-anchored splats (2026-12-06/07)

**gsplat 1.5.3 set up** (`scan/README.md`: CUDA 12.8, gcc 14, a plain-PyTorch SSIM stand-in;
wrapper `train_gsplat.py`, in a scratch folder). Traps found: its pycolmap fork cannot read
`images.txt` (binary copies `splat_D_bin`, `splat_dataset_bin`); its MCMC mode collapsed on our
data (transparent, zero-thickness splats, held-out views flat grey, 14 dB), in metres and after
our shift-and-scale alike, so MCMC is set aside; classic mode works. Normalisation is our own
shift-and-scale (no rotation, so SH stays valid), undone on export (`splat_metres_*.ply`).

**Courtyard, on dataset D (refined cameras), 116 held-out photos after 60 s, colours matched and
views aligned (`checks/compare-splats-gsplat-20261206/`):** Brush D 23.1 dB, RayStudio 20.1,
gsplat classic 19.4 (750k splats; Brush 3M); Brush better in 110/116. gsplat trains in 10 min
(Brush 40) but leaves haze. Brush stays the main trainer.

**Surface splats** (`scan/pipeline/surface_splats.py`, Fen's idea): each cleaned-cloud point
becomes a flat disc in its surface plane, round or oval (oval: sized along the lidar stripe and
across the gap to the next one); written in Brush's PLY layout (Blender 5.3 reads a file without
`f_rest` as a plain grey point cloud). No training, 45 s. From the photo positions poor (non-sky
15.9 dB): the lidar has almost nothing within 1 m of the scanner, and no sky. From above,
recognisable but blotchy; Fen in Blender: "very bad". The siding shows pink speckle from the
point colours (a colouring-stage weakness the cloud hides at a distance).

**All six on the rebuilt dataset (unrefined cameras, 28 held-out photos after 60 s, every 4th;
`checks/compare-splats-all-20261206/`), median PSNR, colours matched and views aligned:**

| | all | non-sky | sky | exact colours, all |
|---|---|---|---|---|
| Brush D (refined cameras; moved into this frame) | 21.54 | 20.05 | 21.77 | 18.84 |
| **lidar-anchored (gsplat, positions fixed on the lidar points, 10 min)** | 20.51 | **20.12** | 21.48 | **19.95** |
| gsplat classic from seed points | 19.93 | 19.51 | 19.82 | 18.53 |
| RayStudio (its own splat, moved into this frame) | 19.10 | 18.48 | 20.28 | 17.47 |
| hybrid (gsplat starting from surface splats, free to move) | 18.37 | 17.78 | 19.72 | 17.59 |
| surface splats (no training) | 16.68 | 15.86 | 16.66 | 11.47 |

Anchored: positions unchanged after training (max 8.5 µm), 7.15M splats, gsplat's own LPIPS 0.494
(seeds 0.568, hybrid 0.544). It ties Brush D on non-sky pixels although trained on UNREFINED
cameras and with gsplat; Brush D needs a 1.3° view alignment here (trained on other camera
positions), the anchored one 0.59°. In the side-by-side pictures Brush D and RayStudio still look
best (anchored keeps sky smears and some haze), so numbers and eye do not fully agree yet.
Fen, in Blender: Brush D looks much better against a white world (the "fog" is mostly sky splats
hanging over roofs). Next: anchored on the refined cameras, sky by a background colour, Brush
with fixed positions if it allows it. Comparison file: `blender/compare_splats_20261207.blend`.

## Order of work

1. Stages 0–1 (ingest, masks), CPU only. Can start as soon as the environment exists.
2. Stage 2 (trajectory) and stage 3 (georeference with the junk dropped), checked against
   RayStudio's trajectory and the GNSS residuals.
3. Stage 4 (coloured cloud). First real deliverable for Blender/QGIS.
4. Stages 5–6 (splats) on the workstation with gsplat; then Brush, to prove the laptop path.
5. Stage 7 (mesh).
6. PPK once the base file is in hand (in parallel, any time).

## Open questions for Fen

1. Output coordinate system: suggested NAD83(2011) / UTM 18N (EPSG:6347), heights NAVD88
   (GEOID18). MaCORS works in NAD83(2011).
2. The Raven's GNSS antenna position relative to the lidar (spec sheet or ruler).
3. Which laptop: a Mac with Apple Silicon? How much memory? This sets the resolution for laptop
   splat training.
4. Whether the release is a goal from the start, which affects naming and the repository's home.

## Feet, splat choice, 3DEP height, Garden stretch (2026-12-08)

**Feet (D31):** stage `feet` writes `feet/` (cloud, mesh, textured mesh, chosen splat) with
lengths x 3.28084; 3 s on Garden, 4 s on Courtyard. Checked: Blender 5.3 still reads the feet
splat as a splat (POINTCLOUD with `radiance:*`, 3M), the cloud spans 234 x 483 x 98 ft. Tests:
mesh faces copied byte for byte, splat size and rotation under a 4x4 (2 new, 22 in total).
**Blender importer:** `SPLAT_FILE` / 2nd argument / `splat_choice.txt` / newest finished stage;
display in feet. Both scans written a `splat_choice.txt` (run D; Courtyard's with the old→new
path 4x4). Headless imports of both verified.

**3DEP height on its own (D30):** Garden: horizontal still rejected (walls 10 % closer, runner-up
1.26), height accepted: 325,286 ground points, middle half of differences -1.26 to -0.95 m, up
1.08 m (3.5 ft). Export redone: placement `gnss_3dep_height`. Courtyard: full fit accepted as
before; its height-only check gives 6.19 m, the same as the full fit.

**Garden stretched by the PPK scale (experiment, not adopted):** path x1.0192 about its first
pose, cloud and clean redone (`trajectory-scaled-gnss-20261208/`). Walls not blurred (0.80 →
0.65 cm after smoothing). Against RayStudio's first-pass cloud (weak reference): median after
tiles 11.3 → 13.6 cm, residue at 20 cm 35.1 → 39.1 %, missing at 20 cm 41.5 → 34.8 %: mixed.
GNSS over 60 s windows: scale 0.96-1.06, too noisy to locate the shortfall. Next: GNSS inside the
path where the lidar is weak, judged against a better reference.

## New sites: Longwalk, Coastal, Woodland; no-GNSS scans; merging (2026-12-09)

Fen brought 11 scans (`~/data/{longwalk,coastal,woodland}`, SOURCE.md each); points only for now
(Fen: "just interested in the colored points"). 9 of 11 have no GNSS: new local-frame mode
(D32). Runner: `--skip person_masks` (the 1 h person masks are only for splats/texture).
Fen asked to run Longwalk, then the Coastal merge, unattended while driving (2026-12-09).

**Recordings are identical in every setting** (all five Coastal scans: lidar 10 sweeps/s at
the same size, IMU 200 Hz, photos 3.3/s per camera, same exposure/gain/white balance,
`acquisition_mode 0`): Fen's "high accuracy" is a RayStudio processing choice, not recorded.
`is_need_rtk = False` in all of them, which explains why no scan reached an RTK fix.

**Bug: trajectory was quadratic in scan length.** It indexed the lidar NpzFile inside the
per-sweep loop, which re-reads the whole array each time (Garden: about a minute lost; Longwalk,
19,290 sweeps and 49 M points: still running after 56 min). Fixed: arrays loaded once; a
progress line every 2,000 sweeps.

**Coastal Porch (no GNSS):** 85 m path, 2.35 M coloured points, walls 3.63 → 0.51 cm.

**Coastal Farmhouse (GNSS, EPSG:26864 Maine West ftUS):** 443 m path, 8.6 M points, walls 3.48 →
0.67 cm; GNSS residual 1.97 m median (DGPS; no corrections file, PPK not possible); 3DEP not
fetched yet (needs Fen, network).

**Merge test, Porch onto Farmhouse (`merged-Farmhouse-Porch-test-20261209/`, 50 s):** coarse heading
239.5°, ICP then moved only 4 cm; 78.8 % of Porch within 10 cm of Farmhouse in the common region,
median 4.3 cm. Wall tiles where most overlap is: 2.5-2.9 cm median; outer, sparse tiles 8-28 cm.
A waist-height slice shows the walls on top of each other except one long wall at Porch's far
edge, doubled by about 20 cm: drift/tilt that a rigid placement cannot remove (D33 limits).
**Levelling finding:** after ICP the two scans were tilted 1.6-1.9° relative to each other.
Walls (vertical) say Farmhouse's accelerometer levelling is 0.57° off and Porch's 0.72° (opposite
directions); Garden 0.25°, Courtyard 0.39°. Levelling each by its walls first did not remove the
relative tilt (1.94° after), and Farmhouse's walls per 25 m tile scatter 0.2-1.7° (trees and sloped
things count as walls), so it is not settled whether Farmhouse bends inside or the wall estimate is
noisy. Checks set from this: relative tilt up to 2.5°, median up to 5 cm, a weak coarse ratio
accepted when overlap is >= 50 %.

**Coastal, all five (`merged-all-20261209/`, 12 min):** Farmhouse anchor; Porch (overlap 79 %,
4.3 cm), PorchHigh (91 %, 2.8 cm, round 2 via Porch), BarnPorch (87 %, 2.6 cm, round 3) placed;
FarmhouseSec refused every round (60-63 %, median 7 cm, ICP pulled it 0.6 m): two 390-440 m walks of
the whole property drifted differently; a rigid fit cannot match both everywhere. It is the
case for the multi-scan path adjustment. Wall-levelling tilts: 0.42-0.80°. GIS files (D35):
`merged-all-20261209/gis/`, EPSG:26864, elevations (D34).
**Heights were ellipsoidal in every map export until today (D34):** fixed, exports of
Courtyard, Garden and Farmhouse redone.

**Woodland house trio (no GNSS):** WoodlandHouse (Oct, 225 x 184 m: road, trees, a small house
cluster), HouseOldSecond and HouseNewSecond (Dec, close-ups of the houses). Neither December scan
placed on WoodlandHouse (coarse ratio 1.01, overlap 10-15 %), nor on each other (ratio 1.01,
overlap 37 %, 16 cm). Why: the coarse step correlates all vertical points, and trees outnumber
walls; compact rectangular buildings also look alike turned 90/180°. HouseOldSecond's walls say
3.0° tilt (others 0.3-0.4°): check that scan's path. Next for Woodland: Fen's reference points,
RayStudio's processed paths, or a coarse step on planar walls only. Per-scan local-feet LAZ in
`<scan>/gis/`.

**Wall lean in merged Coastal (Fen's QGIS profiles, 2026-12-09):** in `merged-all-20261209`
the add-on scans' walls lean 1.1-1.7° (Porch 1.39, PorchHigh 1.14, BarnPorch 1.70; Farmhouse 0.29):
the 6-dof ICP tilted them about 2° to fit lawn. A level-only fit (4 dof, after wall levelling)
keeps walls vertical but matches worse (Porch 4.3 → 5.7 cm median, overlap 79 → 70 %), so the
scans' tilt varies inside each walk: the real fix is the path correction. Both versions kept
(`merged-all-20261209`, `merged-all-level-20261209` with an 8 cm limit) for Fen to compare.
**Barn:** BarnPorch's walls run 53.6° where they meet Farmhouse's (52.0°) but 56.5° inside the barn:
about 3° of heading drift through the door, inside one scan.
**Longwalk:** our path drifts against post-processed GPS by up to 10-30 m over 32 min of open
fields (median 3.5 m; systematic per minute, not noise); where the walk returns, the same fence,
benches and buildings appear twice (Fen's screenshots). Case for the doubled-area flag and the
path correction (GPS + returns). Exports now carry `path.gpkg` (gis_paths).
WoodlandFields quick look (uncoloured, laser strength) in `WoodlandFields/gis/`.

## Merge tier 2b "shared walls" tried on Woodland (2026-12-09/10)

Fen: "only judge the fit based on what is shared", as a further automatic tier before the
transform points (D38). Built as `merge_walls.py`, called from `merge_scans.place_one` after
tiers 1 and 2 refuse. Trials: each Woodland scan (rerun-20261209 outputs, 5 cm voxels, levelled by
walls) against WoodlandHouse; outputs and logs in
`~/data/woodland/derived/merge-walls-20261209/` (not a deliverable). About 2-6 min and 2.3-3.3 GB
per pair (WoodlandFields 5.4 GB while loading).

**Rough ground truth for one pair only:** BarnField -> WoodlandHouse from Fen's transform points
(BarnField's new placement; WoodlandHouse's from the earlier run, carried onto the rerun cloud by a
level-only ICP that itself matched only to a 16.5 cm median, 27.5 % within 10 cm: the two runs'
paths differ). Refined by ICP from there (moved 1.6 m, 1.1 deg): heading -149.1 deg. At that
pose the two scans share 130 m2 of wall in two directions, with no wall standing on the other's
open ground, but the shared walls agree badly: median 21 cm, 17 % within 10 cm (3,726 wall
points compared). That is the scans' own drift, not the merge: WoodlandHouse's own path returns
are 0.63 m apart (median, 2 returns), HouseNewSecond's 3.5 m (21), HouseOldSecond's 1.6 m (6).
No rigid placement of these scans can meet a 5-8 cm closeness check.

| Scan | Best answer | Shared wall | Wall median / within 10 cm | Clear winner | Result |
|---|---|---|---|---|---|
| WoodlandBarnField | heading 36.8 deg, about 140 m from the truth (a look-alike corner) | 43 m2, one direction (25 deg) | 28.6 cm / 6 % | no (217 vs 188 m) | refused |
| HouseNewSecond | heading 72.3 deg (no truth) | 152 m2, two directions | 24.4 cm / 10 % | no (374 vs 304 m) | refused |
| HouseOldSecond | heading 63.2 deg (no truth) | 33 m2, one direction | 23.6 cm / 12 % | no (160 vs 129 m) | refused |
| WoodlandFields | - | one flat wall segment in the whole scan (hedges, trees) | - | - | refused |

What was learned while building it:
- **Hypotheses:** voting by wall pairs first lost the true BarnField answer: right-angled
  buildings everywhere outvote it. Every corner-onto-corner pairing is now scored on a top-view
  wall raster instead (up to ~1M pairings, seconds).
- **The truth is not the top-scoring answer on BarnField.** Poses 94-143 m away put more wall on
  wall (about 137 m of segment against 71 m at the truth), because drift spreads the true match
  beyond the 25 cm raster and the look-alike poses land where WoodlandHouse saw nothing, so nothing
  contradicts them. The free-space check (a wall placed on the other scan's open ground) works
  on synthetic scenes but sees only 2-3 % of each Woodland grid as open ground, too little to rule
  those out here.
- **The checks did their job:** every Woodland answer was refused, the wrong BarnField one
  included (no clear winner, one wall direction, far too loose), so nothing was placed wrongly.
- **The start crop** (the part near the first 90/180 s of the walk, for Fen's outdoor starts of
  the indoor scans) cannot separate the rooms from the outdoor start inside a small house: the
  cleaned cloud has no per-point time, and every point of the house is within a few metres of
  the start. It is skipped when it keeps over 90 % of the scan. Doing it properly needs the
  points' times kept through `cloud`/`clean` (or the start's sweeps re-accumulated).

Next, in order: the path correction (pose graph) on WoodlandHouse and the indoor scans, to remove
the 0.6-3.5 m doubling that no rigid fit can absorb; then this tier again, with the per-point
start crop. Until then, Woodland is placed with Fen's transform points (BarnField done, WoodlandHouse
needs its S points re-picked on the rerun file).
