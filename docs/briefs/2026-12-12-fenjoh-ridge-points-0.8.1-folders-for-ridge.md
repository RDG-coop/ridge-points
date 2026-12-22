# Brief: Ridge Points 0.8.1, where the files are, for the Ridge thread

*Ridge Points, 12 Dec 2026. Fen tested 0.8.0 on the Mac and asked for folders a person can read.
The contents of the files Ridge reads are unchanged (contract v5, `run_info.contract_version` still
5). What changed is where some of them are. The full list is `docs/CONTRACT.md` section 4.*

## In short

With a project folder and code set in the panel, Ridge Points writes into two folders inside it:
`Lidar_<code>/` (what was found) and `Lidar Scan_<code>/` (the built ground scans). From 0.8.1 the
files in each folder itself are only the finished ones; everything else is in subfolders.

## What to check in Ridge

1. **GeoPackage and ground DEM: no change.** `Lidar_<code>/<code>_points.gpkg` and
   `Lidar_<code>/<code>_points_ground.tif`, as in 0.8.0.
2. **Labelled clouds may be in a different place.** They were always beside their source. In a
   project they are now:
   - the airborne scan's: `Lidar_<code>/<airborne name>_points.copc.laz`;
   - the ground scans': `Lidar Scan_<code>/<code>_scans_points.copc.laz` (the merged scans are
     `<code>_scans.laz` beside it; 0.8.0 had them deep in the engine's folders as
     `merged_asmeasured.laz`).
   If Ridge finds labelled clouds by looking beside the source, look in these two folders as well.
   The names still end `_points.copc.laz`. Without a project folder nothing changed.
3. **The ground flags moved** to `Lidar_<code>/details/<code>_points_ground_flags.tif` (with the
   weight raster and the run's record). If Ridge reads the flags, look there first, then beside the
   ground for older runs.
4. **Never read from `working/`.** It holds what was made on the way and the person can clear it
   from the panel at any time. In 0.8.0 it was `<code>_points_work`.
5. **`HeightAboveGround`** is on every labelled point (a float, in the CRS's vertical unit). It has
   been written since the first version and is now listed in the contract, so Ridge may rely on it.
6. **New beside the clouds: QGIS style files** (`<cloud> - by class.qml`, `- by tree.qml`,
   `- by scan.qml`, `- colour.qml`). Ridge can ignore them, or offer them.

## Not changed

Every layer and field of the GeoPackage; classes; TreeID and BuildingID; units; the rule that a
value that couldn't be measured is empty.
