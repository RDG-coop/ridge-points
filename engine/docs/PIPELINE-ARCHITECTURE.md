# Scan pipeline: scope, architecture and findings

*Working name; the release name is on hold. Written 2026-12-03, after three days of work, to
give the project the scope-and-architecture write-up it did not start with. Companion
documents: [DECISIONS.md](DECISIONS.md) (every decision, with its reasoning and what would
change it), [PIPELINE.md](PIPELINE.md) (the lab notebook: every measurement as it happened),
[README.md](README.md) (how to install and run).*

---

## 1. What this is

An open-source replacement for the processing part of **RayStudio**, the desktop software that
comes with 3DMakerPro's handheld lidar scanners (we use the **Raven**). A scan comes off the
scanner as a RayStudio project folder. This pipeline turns it into:

1. a **coloured, georeferenced point cloud** (LAS in the chosen coordinate system, EPSG:3586
   by default; PLY for Blender);
2. a **mesh** with flat walls (vertex-coloured PLY, and a photo-textured OBJ);
3. **Gaussian splats** (3DGS PLY, which Blender 5.3 opens);
4. a **Blender import script** and a **report page** for checking each result.

A second front end takes **existing point clouds** (E57, LAS, PLY, text: tripod surveys such
as the Machu Picchu 2005 laser survey) through the same cleaning and meshing.

### Goals

- **Better results than RayStudio where it matters to us**: placement in the real world
  (RayStudio's GPS placement was off by several metres on our test scan), and meshes and splats
  we can use in Blender and, later, in VR.
- **Runs on ordinary computers**: every stage works on a processor alone, including Apple
  Silicon Macs down to 16 GB of memory; an NVIDIA card only makes it faster.
- **Automated across states**: no per-state base station or subscription where public data can
  do the job.
- **Releasable as open source** on GitHub, eventually, under its own name.

### Not in scope (for now)

- RayStudio's user interface, panorama stitching, or live scanning.
- Changing or reading RayStudio's programs: the pipeline reads only the files RayStudio
  writes, in open formats. No decompiling or reverse engineering (Fen's rule from day one).
- Survey-grade accuracy guarantees. The pipeline reports how good each result is; it does not
  certify it.

---

## 2. How it fits together

```
 RayStudio project folder (read-only)
   ROS 1 bags (lidar 10 Hz, IMU 200 Hz, 2 fisheye cameras, GNSS), calib.json, GNSS logs
        │
        ▼
 ingest ─► masks ─► person masks ─► trajectory ─► georeference ─► ppk (tested) ─► refine
                                    (lidar+gyro)   (GNSS, rough)                  (photo timing,
        │                                                                          camera angles)
        ▼
 cloud (colour every lidar point from the photos that really see it)
        │
        ▼
 clean (remove stray points, de-noise) ──► align3dep ──► export
        │                                  (place by USGS    (georeferenced LAS
        │                                   airborne lidar)   at the chosen placement)
        ├──► planes (find walls) ──► mesh ──► textured mesh (photo texture)
        │
        └──► splat dataset (photos + camera positions) ──► splats (Brush) ──► trimmed splats

 Separately:  fetch_3dep (the one internet step: downloads USGS tiles)
              ingest_pointcloud (second front end: existing E57/LAS/PLY/text clouds)
              report.html (every stage's numbers and check pictures)
              blender/import_scan.py (opens everything in Blender)
```

### Design principles

1. **The lidar provides the geometry; photos provide the colour.** The scanner's lidar and
   gyro give the path and shape directly, so the expensive photo-only reconstruction that
   photogrammetry needs is optional, not required. This is what makes a laptop feasible.
2. **Slowly but surely.** Each stage writes its result to disk and marks itself done. A run can
   stop and resume, and a laptop can grind overnight.
3. **Every stage checks itself and shows its work.** Each writes key numbers and a picture to
   look at. A passing number is not success: renders get looked at (house rule).
4. **Judged, not trusted.** Where a stage can be wrong in a way that looks right (GNSS
   post-processing, the 3DEP fit), it tests its own result and falls back if the test fails.
5. **Existing open-source tools before our own code** (Fen, 2026-12-03). Our code glues them
   together and measures the results.
6. **Permissive licences** (MIT, BSD, Apache) so the release is unencumbered.

### Where things live

| What | Where |
|---|---|
| Code | `scan/pipeline/` (29 modules, ~4,800 lines in all with the Blender script), then in a private repository; now `engine/` in Ridge Points |
| Scanner data | `~/data/<project>/raw/` (read-only) and `~/data/<project>/derived/` (results) |
| Settings per project | `<work>/config.json` (presets: `desktop`, `laptop`) |
| Results to hand over | `<work>/export/` (georeferenced clouds), `mesh/`, `textured/`, `splats*/` |
| Fen's to-do items | the studio's `docs/operator-todo.md`, section "Scan" |
| Rules and hard-won facts for Claude Code | `scan/CLAUDE.md` |
| History | git: ~60 commits, each with what changed and why |

### Third-party software

| Tool | Licence | Used for |
|---|---|---|
| rosbags | Apache-2.0 | reading the scanner's bag files |
| KISS-ICP | MIT | following the scanner's path from lidar |
| Open3D | MIT | normals, outlier removal, Poisson meshing, ray casting |
| PCL (Point Cloud Library) | BSD | point smoothing (moving least squares), chosen 2026-12-03 |
| COLMAP | BSD | refining camera positions from the photos (first run 2026-12-03) |
| Brush | Apache-2.0 | Gaussian splat training (runs on Mac and NVIDIA) |
| RTKLIB | BSD-2 | GNSS post-processing |
| pyproj, laspy, numpy, scipy, Pillow | MIT/BSD | coordinates, LAS files, maths, images |
| torch, torchvision | BSD | finding people in the photos (optional) |
| USGS 3DEP | public domain data | placing the scan in the world |
| MeshLab / pymeshlab | GPL | tested for smoothing; its smoothing filters crash here (2026-12-03) |

---

## 3. Key findings so far (Courtyard scan, July 2026)

The test scan: a 370 m walk round buildings in Massachusetts, 10.5 million lidar points and
2,136 photo pairs.

### Placement in the world

- **The scanner's GPS was the weakest link.** 44% of its position fixes were junk (no
  satellites, up to 21 m off); the rest were code-based DGPS, about 1.7 m scatter. Its
  recorded heights put the antenna about 7 m *below* the ground.
- **Re-processing the GNSS (PPK) did not help on this scan**: its "fixed" solutions were
  confidently wrong (3.6 m), and the pipeline's own test rejected them.
- **USGS airborne lidar (3DEP) placed it**: the scan was 5.0 m off sideways and 4.9 m too low
  at the GPS placement. Fitting our walls to USGS building outlines and our ground to USGS
  ground fixed it; Fen confirmed it over aerial photos in QGIS. This works with no base station
  in any state with 3DEP coverage, and is now the default.

### Geometry

- **The path is consistent**: separate passes past the same wall agree to 2.4 cm.
- **The sensor is noisy**: within one pass a wall is about 9 cm thick. RayStudio's filter
  smooths this to about 0.5 cm (its export kept 93% of the points, so it moves points rather
  than deleting them).
- **PCL's moving least squares smoothing** brings our walls to about 0.9 cm while moving points
  only ~1.4 cm and keeping corners (first test, 2026-12-03).
- **Meshes**: buildings come out well; thin and curved things (posts, cars, bushes) crumple
  unless the points are smoothed first. Floating pieces (tree canopies, roof scraps) are now
  removed.

### Splats

- **Sky**: masking the sky made it streaky; leaving it in is better (fair rescoring: sky
  20.8 dB vs 11.4 dB).
- **Camera positions are the main limit on sharpness**: the same trainer on RayStudio's
  refined camera positions scored 23.1 dB against 20.1 dB on ours. COLMAP has refined ours
  (2026-12-03: cameras moved 5.4 cm and turned 0.49° at the median; dataset `splat_D`); the
  splat trained on them (run D) is next.

### Comparison with RayStudio (measured on exported files, no internals)

| | RayStudio | Ours today | Status |
|---|---|---|---|
| Placement | GPS, several metres off | USGS 3DEP fit, checked over aerial photos | ours better |
| Wall thickness (point noise) | 0.5 cm | 0.8 cm with PCL smoothing (adopted 2026-12-03; 2.2 cm before) | closing |
| Stray points | 0.13% | 0.5% | closing |
| Point density | 0.9 cm spacing | 2.1 cm | to do (keep more points) |
| Splat sharpness | refined camera positions | lidar camera positions (−3 dB) | COLMAP-refined positions ready; run D to measure |

---

## 4. Status of each part

| Part | State |
|---|---|
| Ingest, masks, person masks | working |
| Trajectory | working (lidar + gyro; 0.18 m from RayStudio's path) |
| Georeference: GNSS / PPK | working; PPK tested and rejected on Courtyard |
| Georeference: USGS 3DEP | working, default (Fen, 2026-12-03) |
| Coloured cloud | working |
| Point cleaning | PCL smoothing and adaptive outlier test adopted (walls 3.35 → 0.79 cm on Courtyard); denser points to do |
| Mesh | rebuilt on the cleaned cloud (2026-12-03); not yet reviewed by Fen |
| Photo-textured mesh | working; **still built on the old mesh**, to be rebuilt |
| Splats | working with Brush; COLMAP camera refinement done, **run D (trained on it) next** |
| Hybrid output (mesh + points) | planned (Fen, 2026-12-03), needs a tested classifier |
| Blender import, report page | working |
| Second front end (existing clouds) | working on Machu Picchu 2005 core; streaming E57 reader tested on one Portara scan, full read next |
| Laptop (Mac) | designed for, presets exist; **not yet tested on a Mac** |
| Release | on hold for the name; licence checks to do |

---

## 5. Open questions

1. Release name, repository and licence; RayStudio and scanner licence terms; whether to ship
   sample data (private houses and people are visible). (Fen)
2. MeshLab: worth keeping as an option if its smoothing can be made to work? Its GPL licence
   conflicts with the permissive-only rule. (Fen)
3. Fallback placement where 3DEP is missing or old: NOAA CORS download, state networks.
4. How this pipeline relates to Not Travel, its sister project in the studio
   (`../not-travel/`), which supplies heritage datasets such as Portara. (Fen)
5. Hybrid output: how reliably cars, vegetation and posts can be told from buildings.
6. Mac performance at 16 GB: measured on the workstation only so far.

## 6. Size and complexity, honestly

- About 4,800 lines of our own code over 29 modules, built in three days on one scan. It is a
  working prototype, not a product: it has been run end to end on one Raven scan and on one
  tripod survey.
- The heavy lifting is done by mature open-source tools (above). Our code's job is the glue,
  the checks, and the measured choices between methods.
- Before a release it needs: a second and third scan (another site, another state), a Mac test,
  installers (Windows and Mac), the licence review, and its own repository.
