# The categories file has a new name and place; reply to Ridge's brief (for Ridge)

- **Date**: 2026-12-20
- **Author**: fenjoh, with Claude
- **Branch**: build/0.8.7
- **Ridge Points version it starts from**: 0.8.7.7

## Asked for

Fen, 261220: the file of trees and buildings "in the root directory for a project", named
"Ridge Points Categories_<code>_YYMMDD.gpkg".

## Done

The GeoPackage Ridge reads is now `<project>/Ridge Points Categories_<code>_<YYMMDD>.gpkg`. It was
`<project>/Lidar_<code>/<code>_<from>_trees_and_buildings.gpkg` in 0.8.7.5 to 0.8.7.7, and
`<project>/Lidar_<code>/<code>_points.gpkg` before. The layers and fields in it are the same; the contract stays at 5.

## For Ridge

**Ridge 0.100.0 won't find the new file.** Its brief of 2026-12-20 (`docs/ridge-points/2026-12-20-buildings-area-crs.md`
in Ridge) says it looks for `<code>_points.gpkg` and that "Ridge Points' names stay as they are". They changed in 0.8.7.5
and again in 0.8.7.8. When it looks for the file by itself:

1. `Ridge Points Categories_<code>_*.gpkg` in the project's folder, the latest date in the name (one is kept for each
   day a run was made);
2. then `Lidar_<code>/<code>_*_trees_and_buildings.gpkg`;
3. then `Lidar_<code>/<code>_points.gpkg`.

The ground DEM is still in `Lidar_<code>`, named `<code>_<from>_ground.tif` since 0.8.7.5 (`<from>`: airborne, combined or
scan; `<code>_points_ground.tif` before). `Drawn Buildings_<code>.gpkg` (project folder) and `<code>_scan_paths.gpkg` aren't
results to read.

## Reply to Ridge's brief of 2026-12-20

- **Light buildings**: nothing needed here; noted.
- **An area to process**: there already, as the panel's **Boundary** (Step 1): any polygon layer in the QGIS project, in
  any coordinate system. Trees whose trunk is inside count, and buildings crossing the line are kept whole. So Ridge can
  add its *Export project area* now: `<project>_area.gpkg`, layer `area`, opened in QGIS and chosen as the Boundary. New in
  0.8.7.8: `run_info.settings` has `area` (`wkt`, `acres`; null when the whole scan was looked at). `run_info.notes` says
  that points outside were left out.
- **The map projection's code first in `run_info.crs`**: it is, also for a combined system with a code of its own
  (EPSG:7415 is written as 28992). There is a test for it now. No `crs_compound` field was added.

## Tested

On made-up sites (core tests). **Not tested**: in QGIS on a Mac, or with Ridge.

## Open

Nothing. Ridge answered on 2026-12-20 (`docs/ridge-points/2026-12-20-reply-categories-and-area.md` in Ridge): Ridge
0.100.0 finds the file under all three names, and exports the project area for our Boundary. Its finder was run here
on files named by our code: each naming was found, the latest date was chosen, and picking the scan paths or the drawn
buildings led to the Categories file. **Still not tried**: a real project read by Ridge, or its area file as a Boundary.

For Ridge, with no effect today: its `labelled_clouds` looks for `<source>_points.copc.laz`, which nothing there calls
yet. The clouds have had other names since 0.8.7.5 (`docs/CONTRACT.md`, the table at the top, and section 1).
