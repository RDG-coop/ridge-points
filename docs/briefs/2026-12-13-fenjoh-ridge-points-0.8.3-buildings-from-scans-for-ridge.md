# Brief: Ridge Points 0.8.3, buildings found from the ground scan, for the Ridge thread

*Ridge Points, 13 Dec 2026 (branch `buildings-from-scans`, not released yet). Fen found a newly built
house classed as trees: it isn't in the airborne scan, so no roof was found for it. The contract stays
version 5 (`run_info.contract_version` 5); everything below is added, nothing is taken away. The full
text is `docs/CONTRACT.md`.*

## What to check in Ridge

1. **`buildings.footprint_from` has two new values.** `scan_walls`: a building found from the ground
   scan's walls where the airborne scan has no roof; its footprint is the walls' outer faces. `drawn`:
   a building the person drew in the panel (Post processing), which replaces any found building it
   overlaps. If Ridge switches on `footprint_from`, treat both like `walls` (the footprint is the walls).
2. **New field `buildings.roof_from`**: `airborne`, `scan` or `not seen`. With `not seen` the building
   has **no rows in `building_roofs`**, and `roof_z` equals `eave_z` (the walls' top). Ridge should not
   draw a roof for it, or should draw it as unknown, rather than a flat roof at the eaves.
3. **`building_walls` rows exist for these buildings** too, from the ground to the eaves (`top_z` =
   `peak_z`), with `thickness_measured` 0.
4. **Class 1 in the labelled clouds** now means an upright structure that isn't a building (a fence, a
   freestanding wall). Their points have `TreeID` 0. Ridge may show them as structures, or ignore them;
   they are no longer vegetation.
5. A GeoPackage from 0.8.2 or earlier has no `roof_from` column: read it as `airborne`.
