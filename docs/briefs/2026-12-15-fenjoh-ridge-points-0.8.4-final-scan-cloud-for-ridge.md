# Ridge Points 0.8.4: the ground scans' files are renamed, and there is a final cloud (brief for Ridge)

From the Ridge Points session, 2026-12-15, at Fen's request ("give the file names for the LAZ in the folder
more descriptive names, making it clear which the final one is"; the merged scans' walls were up to 6 in
thick). `docs/CONTRACT.md` §1 and §4 have the details.

## What changes for Ridge

In `Lidar Scan_<code>/`:

| Until 0.8.3 | From 0.8.4 | What it is |
|---|---|---|
| (none) | `<code>_scan_final.copc.laz` | **Read this one.** The scan engine's smoothed scans (noise taken out, one scan per 3 cm spot, points at least half an inch apart), each point labelled from the nearest point of the every-point cloud: walls about a third thinner, about 40% fewer points. Points moved about half an inch: measure on the every-point cloud. |
| `<code>_scans_points.copc.laz` | `<code>_scan_classified_all_points.copc.laz` | Labelled, every point of every scan (thick where scans overlap). |
| `<code>_scans.laz` | `<code>_scan_unclassified.laz` | The merged scans, not classified. |
| `<code>_scans_smoothed.laz` | `<code>_scan_smoothed_unclassified.laz` | For looking at; not classified. |

The labels (Classification, TreeID, BuildingID, HeightAboveGround) mean exactly what they did. The
GeoPackage, the ground raster and the airborne scan's labelled cloud (`Lidar_<code>/`) are unchanged.

A ground scan that isn't the scan engine's keeps `<source>_points.copc.laz`, and gets
`<source>_final.copc.laz` beside it only when the scan engine made a smoothed copy of it.

## Also new in 0.8.4 (no change to the files' form)

- The finished ground scans may carry an extra dimension `HeightShift` (float, the CRS's vertical unit)
  when the person sheared them onto the airborne ground: how far each point was moved up or down. It is
  not carried into the labelled clouds.
- `buildings.roof_from` has a new value, `walls`: a building found from the ground scan's walls whose roof
  wasn't seen, but whose two end walls rise to a peak (gables). It gets two pitched faces in
  `building_roofs`, its ridge at the gables' peak; `eave_z` is now the lower walls' top (it was the
  highest, the gables', for such a house).
- An airborne "roof" that the ground scan saw all round with no wall under it (a hedge, trees) is no
  longer a building, so it is not in the `buildings` layer.

## Suggested for Ridge

Look for `<code>_scan_final.copc.laz` first; fall back to `<code>_scan_classified_all_points.copc.laz`,
then the 0.8.3 name `<code>_scans_points.copc.laz` for projects made before.
