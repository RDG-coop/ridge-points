# The ground photo (0.8.9.8)

- **Date**: 2026-12-23
- **Author**: fenjoh, with Claude (the maintainers')
- **Branch**: build/0.8.9.8
- **Ridge Points version it starts from**: 0.8.9.7

## Asked for

Fen: "would it be possible to use the lidar ground scan and its photos to make a raster in QGIS that is just a geolocated
photo of the ground, similar to an ortho image from satellite (but using the scanner photos)", and "Open Drone Map might
be a resource for this?" Then: "Yes build it and release".

## Done

- `engine/.../scan/ground_photo.py`: the photos laid on the ground (exposure, occlusion, blending, what is left empty).
- `core/.../groundphoto.py`: the ground without buildings, taken back through the adjustments; the engine run; the GeoTIFF.
- The panel: section D under Post Processing (`panel.py`, `step_post.py`), `PhotoTask`, the layer among the results.
- A run, an adjustment, clearing working files and the ground photo now wait for each other.

## Decisions

- Our own, not OpenDroneMap: the lidar already gives the camera places and the surface that it would work out again; it is
  AGPL and a large install. Its ideas of evening the light and hiding seams are used.
- Empty rather than blurred: over 7.5 m from the camera or edge-on, under buildings, and where something stands.
- Of photos taken within 14 in and 15 degrees of each other only the steadiest is used (Farmhouse: 1,726 of 3,711).
- Not in the contract with Ridge. Proposed only if Ridge wants to read it.

## Tested

- Made-up clouds: colours land where they are, the wall isn't smeared, dark photos leave no patches, the adjustments are
  taken back, the GeoTIFF's place and gaps, stopping, failing, and the button.
- Farmhouse, two recordings: 0.65 acre in under 4 minutes with 8 processes, looked at whole and close up, and in QGIS off
  screen. Against the coloured ground points of the final cloud, 28 places: no shift overall, typically within 2.4 in and
  9 in 10 within 4.5 in (measured in steps of 2 in).
- **Not tested**: a Mac, Windows, other sites, a site whose merged scan was adjusted (only made up), snow or night.

## Open

- Trees' shadows that moved between passes blend on paving. Lawns walked past at a distance look soft.
- Steps and ledges beside walls come out ragged.
