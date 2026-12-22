# Brief: RidgePoints 0.7 (contract v5), for the Ridge thread

*RidgePoints (was Ridge-PCC), 6 Dec 2026. What changed in the files Ridge reads. The full contract
is `docs/CONTRACT.md` (v5); every change there is marked (v5).*

## In short

The plugin is now **RidgePoints** (repository fenjoh/ridge-points) and its files are renamed. Trees
can now be selected whole in 3D, there is a trunks layer, and buildings come with closed 3D wall faces
and the steps between roof levels, so Ridge can build them directly. Nothing Ridge reads today was
taken away; `run_info.contract_version` is **5**.

## What to change in Ridge

1. **File names.** Look for `<site>_points.gpkg` (was `_pcc.gpkg`), `<source>_points.copc.laz` (was
   `_pcc.copc.laz`) and `<site>_points_ground.tif`. Accepting both old and new names for a while would
   be kind to older runs.
2. **Several ground-based scans.** A site may have more than one; each gets its own labelled cloud
   beside its source. `run_info.sources` lists them with roles `state`, `scan1`, `scan2` … The TreeID
   of a tree is the same in all of them.
3. **Trees.**
   - New field `method`: `traced` (followed from the trunk up in the ground-based scans; its crown
     grown in 3D from its trunk) or `canopy` (from the state scan's canopy, as before). Also `forks`,
     `dbh_estimated` and `trunk_sure` (0 = a short or partly hidden stem kept as its own tree).
     `trunk_found` gains the value `traced`.
   - **TreeID per point is now 3D** where the ground-based scans cover the trees: interleaving crowns
     keep their own points, and every point of a tree, trunk to top, has its number. Selecting by
     TreeID in Blender selects the whole tree (Fen asked for this). Low growth near a trunk that
     belongs to no tree has TreeID 0.
   - New layer **`trunks`**: each traced tree's stems as 3D lines up their centres (real
     elevations), `tree_id`, `kind` (`ground` or `fork`), `dbh`. Good for drawing trunks.
   - The `stems` layer now holds only traced trees' stems at breast height.
4. **Buildings.**
   - The default is now **walls straight down from the roof's edge** (Fen: the state scan's roof
     points are the most accurate thing we have). `footprint_from` = `roof_edge`, `overhang` = 0, and
     the footprint is the roof's outline. `walls` (from the ground-based scan) is an experimental
     option; `roof` means no faces could be made (roofer not installed), the outline only.
   - Roof faces come from **roofer** (TU Delft) on the state scan's roof points, checked against them.
     `building_roofs` is unchanged in form.
   - New layer **`building_wall_faces`** (Polygon Z): each wall's outer face from the ground up to the
     roof's underside along it (gable ends rise to their peak), same `wall_id` as `building_walls`.
   - New layer **`building_roof_steps`** (Polygon Z): the vertical faces where two roof faces meet at
     different heights.
   - With the roofs, steps and wall faces a building is closed; Ridge can build IfcWall from
     `building_walls` (line, `base_z`, `top_z`, `peak_z`, thickness) or take the faces as they are.
   - Windows and doors are still to come (`building_openings`).

## Sample

`home_points_0.7_sample.gpkg` (sent to Fen with this brief) is a real v5 GeoPackage from RDG's house
and barn: 3 buildings with roofs, steps and wall faces; 1,004 trees (188 traced) with their trunks
and crowns.
