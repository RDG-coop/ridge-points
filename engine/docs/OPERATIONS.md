# Operations: what each step does and what it costs

Fen asked (2026-12-09) for "a list of all the operations and what the computation cost / time
is". Measured on this machine (Ryzen 9 9950X3D, 24 threads, RTX 5090; Ubuntu under WSL sees 27 GB
of memory), on 13 real scans, 2026-12-04 to 12-09. **Times were taken with other jobs running at
the same time** (up to four scans at once on 12-09), so they are upper bounds; one scan alone is
faster. "Per recorded minute" = minutes of computing per minute of scanning (the scanner records
10 lidar sweeps and about 6.6 photos per second).

Keep this file up to date when a step changes or a new one is added (times from each stage's
`DONE.json`, field `seconds`).

## The pipeline, in order (one scan)

| Step (`run` stage) | What it does | Runs on | Time per recorded minute | Example (scan length → time) | Needed for |
|---|---|---|---|---|---|
| `ingest` | reads the scanner's recording (lidar, motion sensor, photos, GPS) | CPU, disk | ~0.06 min | Longwalk 32 min → 1.9 min | everything |
| `masks` | fixed masks for the scanner's own body in the photos | CPU | seconds | | everything with photos |
| `person_masks` | finds the operator in every photo (a photo model), so they are left out | CPU (GPU-capable) | ~8.5 min | Garden 6.5 → 55 min | splats, texture only (**skip for points**: `--skip person_masks`) |
| `trajectory` | the walking path from lidar + motion sensor (KISS-ICP, gyro-led, D29) | CPU | ~0.1-0.2 min | Longwalk 32 → 3.7 min; Woodland Fields 20 → 2.6 min | everything |
| `georeference` | levels the path by gravity; places it with GPS (or local frame without GPS, D32) | CPU | seconds | | everything |
| `ppk` | post-processes GPS with the recorded corrections (RTKLIB), kept only if better | CPU | seconds | | placement |
| `refine` | fine-tunes camera timing and angles against the lidar | CPU | ~2-3 min | Longwalk 32 → 54 min; Garden 6.5 → 10 min | colour |
| `cloud` (colorize) | builds the cloud and colours each point from the photos | CPU | ~2-3 min (up to 6 under load) | Longwalk 32 → 71 min; Farmhouse 6.4 → 16 min | points |
| `clean` | removes stray points, sharpens walls (PCL moving least squares) | CPU, **memory** | ~0.2-0.3 min | Longwalk 32 → 4.8 min | points |
| `align3dep` | places the scan on USGS airborne lidar (D11, D30); needs tiles from `fetch_3dep` (internet, Fen) | CPU | ~1-2 min total | Courtyard 1.2 min | placement |
| `export` | map files: LAZ in state plane feet with elevations (D34), `path.gpkg` | CPU | ~0.1 min total | Longwalk 0.4 min | GIS |
| `planes`, `mesh` | flat patches, then a vertex-coloured mesh | CPU | ~0.3 min | Garden 6.5 → 2.7 min | mesh (lowest priority) |
| `splat_dataset` | straightened photos and masks for splat training | CPU | ~0.6 min | Garden 6.5 → 4.1 min | splats, texture |
| `textured` | photo texture on the mesh | CPU | ~7-8 min | Garden 6.5 → 50 min | mesh |
| `refine_cameras` (separate) | COLMAP: refines every camera from the photos (+1.35 dB splats, D27) | CPU | photo matching grows faster than linearly | Garden 6.5 → 108 min (matching 101) | splats |
| `splats` (Brush) | trains the Gaussian splat | **GPU** (Windows program) | ~35-45 min per scan (30,000 steps) | Garden → 40 min | splats |
| `feet` | copies of the local deliverables in feet (D31) | CPU | seconds | | Fen's files |

**Points only (Fen's current focus)**, `--skip person_masks --until export`: about
**5-6 minutes of computing per recorded minute**, mostly `refine` and `cloud`. A 5-minute scan
is ready in about 25-30 minutes; Longwalk's 32 minutes took about 2.3 hours (with other jobs).
**Everything including splats** adds person masks (~8.5 min per recorded minute), camera
refinement (1-2 hours) and Brush (~40 min GPU).

## Several scans of one site

| Step | What it does | Time | Notes |
|---|---|---|---|
| `merge_scans` | places every scan on an anchor scan by overlap, combines them (D33) | Coastal, 5 scans (25 M points): 12 min | each round tries every unplaced scan again |
| `gis_export` | combined LAZ, one LAZ per scan, paths GeoPackage (D35) | Coastal: 16 s | |

## Quick looks and checks

| Tool | What it does | Time |
|---|---|---|
| uncoloured cloud from lidar + path (ad hoc, WoodlandFields 2026-12-09) | grey points by laser return strength, before colouring | WoodlandFields 20 min → about 2 min |
| `compare_reference` | our cloud against RayStudio's | a few minutes |
| `compare_splats` | scores splats against held-back photos | 28 frames: ~18 min (6 workers) |

## Memory

- Ubuntu sees 27 GB. `clean` on Longwalk (31.9 M points) was killed for lack of memory while
  other scans were running (2026-12-09); alone it took 4.8 min. Rule of thumb: one large scan's
  `cloud`/`clean` at a time.
- A Python job pushed into the background inside a sandboxed command dies with it; long jobs are
  started as tracked background tasks (or by Fen with `nohup`).

## Known speed fixes

- 2026-12-09: `trajectory` was quadratic in scan length (it re-read the lidar file every sweep):
  Longwalk's path took over an hour, now 3.7 min. Times for runs before that date include it
  (Courtyard, Garden, Farmhouse, FarmhouseSec, Porch, PorchHigh, WoodlandHouse: 0.6-17 min).

## Planned (not built yet)

| Step | What it will do | Expected cost |
|---|---|---|
| doubled-area flag | finds every place a walk returns to, lines up the two passes, maps how far apart they landed | minutes per scan (estimate) |
| path correction (option, maybe default) | bends paths so returns, overlaps between scans and GPS agree and walls stay vertical (pose graph; also loop closure) | minutes per scan, then `cloud` and `clean` again (estimate) |
